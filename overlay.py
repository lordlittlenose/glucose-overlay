#!/usr/bin/env python3
"""SteamVR dashboard overlay that shows your latest Dexcom glucose reading.

It adds an icon to the SteamVR dashboard/menu. The reading is fetched when the
dashboard opens and refreshed while it stays open. Nothing is drawn in-game.
"""
import ctypes
import json
import os
import sys
import threading
import time
from pathlib import Path

from alerts import AlertEngine, URGENT
from dexcom import DexcomClient, DexcomError, Reading
from render import H, W, button_at, render_alert, render_icon, render_panel

HERE = Path(__file__).resolve().parent
OVERLAY_KEY = "local.glucose.overlay"
OVERLAY_NAME = "Glucose"
ALERT_KEY = "local.glucose.alert"

DEFAULTS = {
    "username": "",
    "password": "",
    "region": "us",          # us | ous (outside US) | jp
    "units": "mgdl",         # mgdl | mmol
    "low": 70,
    "high": 180,
    "urgent_low": 55,
    "urgent_high": 250,
    "stale_minutes": 10,
    "refresh_seconds": 30,   # while the menu is open
    "overlay_width_meters": 1.8,
    "poll_seconds": 60,              # background fetch interval (needed for alerts)
    "alerts_enabled": True,
    "alert_low": 70,                 # alert when below this
    "alert_clear_margin": 5,         # must recover to alert_low + this to reset
    "alert_seconds": 8,              # how long the banner stays up
    "alert_repeat_low_minutes": 10,  # re-alert while still low
    "alert_repeat_urgent_minutes": 5,
    "alert_width_meters": 0.9,
    "alert_distance_meters": 1.3,
    "alert_height_offset_meters": -0.15,   # negative = below eye level
}


def load_config(need_credentials: bool = True) -> dict:
    cfg = dict(DEFAULTS)
    candidates = [Path(os.environ["GLUCOSE_CONFIG"])] if "GLUCOSE_CONFIG" in os.environ else [
        Path.home() / ".config" / "glucose-overlay" / "config.json",
        HERE / "config.json",
    ]
    path = next((p for p in candidates if p.exists()), candidates[0])
    if path.exists():
        try:
            cfg.update(json.loads(path.read_text()))
        except json.JSONDecodeError as e:
            sys.exit(f"{path} is not valid JSON ({e}). Check commas and quotes.")
    cfg["username"] = os.environ.get("DEXCOM_USERNAME", cfg["username"])
    cfg["password"] = os.environ.get("DEXCOM_PASSWORD", cfg["password"])
    if need_credentials and (not cfg["username"] or not cfg["password"]):
        sys.exit(f"Missing Dexcom credentials. Copy config.example.json to {path.name} "
                 "and fill in username and password.")
    return cfg


STATE_FILE = Path.home() / ".config" / "glucose-overlay" / "state.json"


def load_paused() -> bool:
    try:
        return bool(json.loads(STATE_FILE.read_text()).get("paused", False))
    except (OSError, ValueError):
        return False


def save_paused(paused: bool):
    try:
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        STATE_FILE.write_text(json.dumps({"paused": paused}))
    except OSError as e:
        print(f"Could not save on/off state: {e}")


class State:
    """Shared between the fetch thread and the render loop."""

    def __init__(self):
        self.lock = threading.Lock()
        self.reading = None
        self.error = None
        self.loading = True
        self.version = 0

    def update(self, **kw):
        with self.lock:
            for k, v in kw.items():
                setattr(self, k, v)
            self.version += 1

    def snapshot(self):
        with self.lock:
            return self.reading, self.error, self.loading, self.version


def fetch_worker(client: DexcomClient, state: State, wake: threading.Event,
                 stop: threading.Event, poll_seconds: float, paused: threading.Event):
    """Fetches in the background every poll_seconds, or right away when `wake` is set.

    After repeated failures it backs off (up to 15 min) so a wrong password or a Dexcom
    outage doesn't turn into hundreds of login attempts.
    """
    failures, last_fetch = 0, 0.0
    while not stop.is_set():
        delay = poll_seconds if failures == 0 else min(poll_seconds * 2 ** failures, 900)
        woke = wake.wait(timeout=max(1.0, delay - (time.time() - last_fetch)))
        wake.clear()
        if stop.is_set():
            return
        if paused.is_set():
            continue  # switched OFF from the panel: make no requests at all
        now = time.time()
        if woke and (now - last_fetch < 10 or failures >= 3):
            continue  # menu opened again too soon, or we're backing off
        last_fetch = now
        try:
            reading = client.latest()
            failures = 0
            state.update(reading=reading, error=None if reading else "No readings in the last 24 h",
                         loading=False)
        except DexcomError as e:
            failures += 1
            # Keep showing the last good reading, with the error underneath.
            state.update(error=str(e), loading=False)
        except Exception as e:  # never let the thread die
            failures += 1
            state.update(error=f"Unexpected error: {e}", loading=False)


def push_image(overlay, handle, img):
    raw = img.convert("RGBA").tobytes()
    buf = (ctypes.c_char * len(raw)).from_buffer_copy(raw)
    overlay.setOverlayRaw(handle, buf, img.width, img.height, 4)


SERVICE_NAME = "glucose-overlay.service"


def service_path() -> Path:
    return Path.home() / ".config" / "systemd" / "user" / SERVICE_NAME


def set_service(enable: bool):
    """Install/remove a systemd user service that starts the overlay at login."""
    import subprocess

    def sc(*args):
        try:
            return subprocess.run(["systemctl", "--user", *args], check=False)
        except FileNotFoundError:
            print("systemctl not found; skipping service step.")

    if enable:
        unit = (
            "[Unit]\n"
            "Description=Glucose overlay for SteamVR\n\n"
            "[Service]\n"
            f"WorkingDirectory={HERE}\n"
            f"ExecStart={sys.executable} {HERE / 'overlay.py'}\n"
            "Restart=always\n"
            "RestartSec=5\n\n"
            "[Install]\n"
            "WantedBy=default.target\n"
        )
        path = service_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(unit)
        sc("daemon-reload")
        sc("enable", "--now", SERVICE_NAME)
        print(f"Service installed: {path}\n"
              f"Check it with: systemctl --user status {SERVICE_NAME}")
    else:
        sc("disable", "--now", SERVICE_NAME)
        if service_path().exists():
            service_path().unlink()
        sc("daemon-reload")
        print("Service removed.")


def place_in_front_of_head(overlay, handle, cfg):
    """Pin an overlay to the headset so it appears in front of the player, wherever they look."""
    import openvr

    m = openvr.HmdMatrix34_t()
    m[0][0] = m[1][1] = m[2][2] = 1.0
    m[1][3] = float(cfg["alert_height_offset_meters"])
    m[2][3] = -float(cfg["alert_distance_meters"])  # -z is forward
    overlay.setOverlayTransformTrackedDeviceRelative(handle, openvr.k_unTrackedDeviceIndex_Hmd, m)
    overlay.setOverlayWidthInMeters(handle, float(cfg["alert_width_meters"]))
    overlay.setOverlaySortOrder(handle, 1000)


def wait_for_steamvr(openvr):
    while True:  # SteamVR may not be running yet; keep waiting for it
        try:
            return openvr.init(openvr.VRApplication_Overlay)
        except openvr.error_code.OpenVRError as e:
            print(f"Waiting for SteamVR ({e})...", flush=True)
            time.sleep(5)


def test_alert(level: str):
    """Show a fake alert for a few seconds: python overlay.py --test-alert [urgent]"""
    import openvr

    cfg = load_config(need_credentials=False)
    wait_for_steamvr(openvr)
    try:
        overlay = openvr.VROverlay()
        handle = overlay.createOverlay(ALERT_KEY + ".test", "Glucose alert test")
        place_in_front_of_head(overlay, handle, cfg)
        fake = Reading(mgdl=48 if level == URGENT else 62, trend=6, timestamp=time.time() - 30)
        push_image(overlay, handle, render_alert(fake, cfg, level))
        overlay.showOverlay(handle)
        print(f"Showing a test {level} alert for {cfg['alert_seconds']} s...")
        time.sleep(float(cfg["alert_seconds"]))
        overlay.hideOverlay(handle)
        overlay.destroyOverlay(handle)
    finally:
        openvr.shutdown()


def main():
    import openvr  # imported late so tests can run without a VR runtime

    cfg = load_config()
    client = DexcomClient(cfg["username"], cfg["password"], cfg["region"])
    state, wake, stop = State(), threading.Event(), threading.Event()
    paused = threading.Event()
    if load_paused():
        paused.set()
    threading.Thread(target=fetch_worker,
                     args=(client, state, wake, stop, float(cfg["poll_seconds"]), paused),
                     daemon=True).start()

    system = wait_for_steamvr(openvr)
    overlay = openvr.VROverlay()
    main_h, thumb_h = overlay.createDashboardOverlay(OVERLAY_KEY, OVERLAY_NAME)
    overlay.setOverlayWidthInMeters(main_h, float(cfg["overlay_width_meters"]))
    # Let the menu panel receive pointer clicks, reported in panel pixels.
    overlay.setOverlayInputMethod(main_h, openvr.VROverlayInputMethod_Mouse)
    scale = openvr.HmdVector2_t()
    scale.v[0], scale.v[1] = float(W), float(H)
    overlay.setOverlayMouseScale(main_h, scale)

    icon_path = HERE / "icon.png"
    render_icon().save(icon_path)
    overlay.setOverlayFromFile(thumb_h, str(icon_path))

    alert_h = overlay.createOverlay(ALERT_KEY, "Glucose alert")
    place_in_front_of_head(overlay, alert_h, cfg)
    engine = AlertEngine(cfg)
    alert_hide_at = 0.0

    visible = False
    ui_version, pressed, pressed_until, last_click = 0, None, 0.0, 0.0
    test_pending = False
    last_version, last_draw, last_fetch = (-1, -1), 0.0, 0.0
    event = openvr.VREvent_t()

    def request_fetch():
        nonlocal last_fetch
        last_fetch = time.time()
        wake.set()

    try:
        while True:
            # Quit requests from SteamVR
            while system.pollNextEvent(event):
                if event.eventType in (openvr.VREvent_Quit, openvr.VREvent_ProcessQuit,
                                       openvr.VREvent_DriverRequestedQuit):
                    system.acknowledgeQuit_Exiting()
                    return

            # Overlay events: refresh on show
            while True:
                got, ev = overlay.pollNextOverlayEvent(main_h, event)
                if not got:
                    break
                if ev.eventType == openvr.VREvent_OverlayShown:
                    visible = True
                    request_fetch()
                elif ev.eventType == openvr.VREvent_OverlayHidden:
                    visible = False
                elif ev.eventType == openvr.VREvent_MouseButtonDown:
                    x, y = ev.data.mouse.x, ev.data.mouse.y
                    name = button_at(x)
                    print(f"click x={x:.0f} y={y:.0f} -> {name}", flush=True)
                    if name and time.time() - last_click > 0.5:
                        last_click = time.time()
                        pressed, pressed_until = name, last_click + 0.4
                        ui_version += 1
                        if name == "test":
                            test_pending = True
                        else:  # toggle on/off
                            if paused.is_set():
                                paused.clear()
                                engine.reset()
                                request_fetch()
                            else:
                                paused.set()
                                if alert_hide_at:
                                    overlay.hideOverlay(alert_h)
                                    alert_hide_at = 0.0
                            save_paused(paused.is_set())
                            print("Switched", "OFF (paused)" if paused.is_set() else "ON", flush=True)

            now = time.time()
            reading, error, loading, version = state.snapshot()

            # Low-glucose alert: works whether or not the menu is open, including in games.
            level = None if paused.is_set() else engine.check(reading, now)
            if test_pending:
                test_pending = False
                fake = Reading(mgdl=62, trend=6, timestamp=now - 30)
                push_image(overlay, alert_h, render_alert(fake, cfg, "low"))
                overlay.showOverlay(alert_h)
                alert_hide_at = now + float(cfg["alert_seconds"])
            elif level:
                push_image(overlay, alert_h, render_alert(reading, cfg, level))
                overlay.showOverlay(alert_h)
                alert_hide_at = now + float(cfg["alert_seconds"])
            elif alert_hide_at and now >= alert_hide_at:
                overlay.hideOverlay(alert_h)
                alert_hide_at = 0.0

            if visible:
                if now - last_fetch >= cfg["refresh_seconds"]:
                    request_fetch()
                # Redraw on new data, or every 10 s so "x min ago" stays right.
                if pressed and now >= pressed_until:
                    pressed = None
                    ui_version += 1
                if (version, ui_version) != last_version or now - last_draw >= 10:
                    push_image(overlay, main_h,
                               render_panel(reading, cfg, error=error, loading=loading,
                                            paused=paused.is_set(), pressed=pressed))
                    last_version, last_draw = (version, ui_version), now
                time.sleep(0.1)
            else:
                time.sleep(0.1 if alert_hide_at else 0.5)
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        wake.set()
        openvr.shutdown()


if __name__ == "__main__":
    if "--install-service" in sys.argv:
        set_service(True)
    elif "--remove-service" in sys.argv:
        set_service(False)
    elif "--test-alert" in sys.argv:
        test_alert(URGENT if "urgent" in sys.argv else "low")
    else:
        if not sys.stdout or not sys.stdout.isatty():
            # Started by SteamVR: keep output in a log file for troubleshooting.
            log_path = HERE / "overlay.log"
            if log_path.exists() and log_path.stat().st_size > 1_000_000:
                log_path.unlink()  # keep the log from growing forever
            log = open(log_path, "a", buffering=1)
            sys.stdout = sys.stderr = log
            print(f"--- started {time.ctime()} ---")
        main()
