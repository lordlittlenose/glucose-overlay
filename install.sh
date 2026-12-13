#!/usr/bin/env bash
# Glucose Overlay installer for the Steam Frame (and other Linux SteamVR setups).
#
#   Install or update:  curl -fsSL https://raw.githubusercontent.com/lordlittlenose/glucose-overlay/main/install.sh | bash
#   Uninstall:          ~/.local/share/glucose-overlay/install.sh --uninstall
#
# Everything lives in your home folder. Nothing outside it is touched, and no sudo is used.
set -euo pipefail

REPO="${GLUCOSE_REPO:-lordlittlenose/glucose-overlay}"
BRANCH="${GLUCOSE_BRANCH:-main}"
APP_DIR="$HOME/.local/share/glucose-overlay"
CONF_DIR="$HOME/.config/glucose-overlay"
CONF="$CONF_DIR/config.json"
SERVICE="glucose-overlay.service"

say()  { printf '\n==> %s\n' "$*"; }
warn() { printf '\n!! %s\n' "$*" >&2; }
die()  { warn "$*"; exit 1; }

# systemctl --user needs this on the Frame when run from a terminal window
if [ -z "${XDG_RUNTIME_DIR:-}" ] && [ -d "/run/user/$(id -u)" ]; then
  XDG_RUNTIME_DIR="/run/user/$(id -u)"
  export XDG_RUNTIME_DIR
fi

# ---------------------------------------------------------------- uninstall
if [ "${1:-}" = "--uninstall" ] || [ "${1:-}" = "--purge" ]; then
  say "Removing Glucose Overlay"
  systemctl --user disable --now "$SERVICE" 2>/dev/null || true
  rm -f "$HOME/.config/systemd/user/$SERVICE"
  systemctl --user daemon-reload 2>/dev/null || true
  rm -f "$HOME/.local/bin/glucose-overlay"
  rm -rf "$APP_DIR"
  if [ "${1:-}" = "--purge" ]; then
    rm -rf "$CONF_DIR"
    echo "Removed the app and your saved settings."
  else
    echo "Removed the app. Your settings are still in $CONF"
    echo "(run with --purge to delete them too)."
  fi
  exit 0
fi

# ---------------------------------------------------------------- checks
[ "$(id -u)" -ne 0 ] || die "Please run this as your normal user, not with sudo."
for tool in python3 curl tar; do
  command -v "$tool" >/dev/null 2>&1 || die "'$tool' is required but was not found."
done
PLACEHOLDER="YOUR-GITHUB""-USERNAME"   # split on purpose so find-and-replace of the name skips it
case "$REPO" in "$PLACEHOLDER"/*) die "This copy of the installer has no GitHub username set.";; esac

# ---------------------------------------------------------------- download
say "Downloading the app"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
mkdir -p "$TMP/src" "$APP_DIR"
if [ -n "${GLUCOSE_SRC_DIR:-}" ]; then            # local folder, used for testing
  cp -a "$GLUCOSE_SRC_DIR"/. "$TMP/src/"
else
  curl -fsSL "https://github.com/$REPO/archive/refs/heads/$BRANCH.tar.gz" -o "$TMP/app.tar.gz" \
    || die "Could not download https://github.com/$REPO (is the repository public, and is the name right?)"
  tar -xzf "$TMP/app.tar.gz" -C "$TMP/src" --strip-components=1
fi
[ -f "$TMP/src/overlay.py" ] || die "The download did not contain overlay.py."
cp -a "$TMP/src"/. "$APP_DIR"/                    # keeps your venv, replaces the code
chmod +x "$APP_DIR/install.sh"

# ---------------------------------------------------------------- python environment
say "Setting up Python (this takes a minute)"
if [ ! -x "$APP_DIR/venv/bin/python" ]; then
  python3 -m venv "$APP_DIR/venv" || die "Could not create a Python virtual environment."
fi
PY="$APP_DIR/venv/bin/python"
"$PY" -m pip install --quiet --disable-pip-version-check -r "$APP_DIR/requirements.txt" \
  || die "pip could not install the requirements. Check the Frame's internet connection."

# ---------------------------------------------------------------- ARM64 OpenVR library
if [ "$(uname -m)" = "aarch64" ]; then
  say "Installing the ARM64 SteamVR library"
  PKG_DIR="$("$PY" -c "import importlib.util, os; print(os.path.dirname(importlib.util.find_spec('openvr').origin))")"
  if "$PY" - "$PKG_DIR" "$HOME/.local/share/Steam" <<'PYEOF'
import os, shutil, struct, sys

pkg, steam = sys.argv[1], sys.argv[2]
target = os.path.join(pkg, "libopenvr_api_64.so")

def machine(path):
    with open(path, "rb") as f:
        h = f.read(20)
    return struct.unpack("<H", h[18:20])[0] if h[:4] == b"\x7fELF" else None

if os.path.exists(target) and machine(target) == 183:       # 183 = aarch64
    print("Already installed.")
    sys.exit(0)

candidates = [os.path.join(steam, "steamrtarm64", "libopenvr_api.so")]
for root, _, files in os.walk(steam):
    if "libopenvr_api.so" in files:
        candidates.append(os.path.join(root, "libopenvr_api.so"))

for c in candidates:
    if os.path.exists(c) and machine(c) == 183:
        if os.path.exists(target) and not os.path.exists(target + ".x86bak"):
            shutil.copy2(target, target + ".x86bak")
        shutil.copy2(c, target)
        print("Copied", c)
        sys.exit(0)
sys.exit(1)
PYEOF
  then :; else
    warn "Could not find an ARM64 libopenvr_api.so under ~/.local/share/Steam."
    warn "The overlay will not start without it. Launch SteamVR once, then run this installer again."
  fi
fi

# ---------------------------------------------------------------- settings
mkdir -p "$CONF_DIR"
chmod 700 "$CONF_DIR"
OLD_CONF="$HOME/Documents/glucose-overlay/config.json"
if [ -f "$CONF" ]; then
  say "Keeping your existing settings ($CONF)"
elif [ -f "$OLD_CONF" ]; then
  say "Importing your settings from the earlier manual install"
  cp "$OLD_CONF" "$CONF"
else
  say "Dexcom account setup"
  echo "Dexcom Share must be turned on in your Dexcom app, with at least one follower added."
  U="${DEXCOM_USERNAME:-}"; P="${DEXCOM_PASSWORD:-}"; R="${GLUCOSE_REGION:-}"; N="${GLUCOSE_UNITS:-}"
  if [ -z "$U" ] || [ -z "$P" ]; then
    if [ -r /dev/tty ]; then
      read -r -p "Dexcom username, email, or +phone number: " U </dev/tty
      read -r -s -p "Dexcom password (hidden while typing): " P </dev/tty; echo
      read -r -p "Region: us, ous (outside US) or jp [us]: " R </dev/tty
      read -r -p "Units: mgdl or mmol [mgdl]: " N </dev/tty
    fi
  fi
  if [ -z "$U" ] || [ -z "$P" ]; then
    cp "$APP_DIR/config.example.json" "$CONF"
    warn "No credentials entered. Edit $CONF, then run:  systemctl --user restart $SERVICE"
  else
    G_USER="$U" G_PASS="$P" G_REGION="${R:-us}" G_UNITS="${N:-mgdl}" G_CONF="$CONF" "$PY" - <<'PYEOF'
import json, os
cfg = {"username": os.environ["G_USER"], "password": os.environ["G_PASS"],
       "region": os.environ["G_REGION"], "units": os.environ["G_UNITS"]}
fd = os.open(os.environ["G_CONF"], os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
with os.fdopen(fd, "w") as f:
    json.dump(cfg, f, indent=2)
PYEOF
  fi
fi
chmod 600 "$CONF"

# ---------------------------------------------------------------- on/off command
say "Adding the 'glucose-overlay' command (on / off / status / logs)"
BIN_DIR="$HOME/.local/bin"
mkdir -p "$BIN_DIR"
cat > "$BIN_DIR/glucose-overlay" <<'WRAPEOF'
#!/usr/bin/env bash
# Control the Glucose overlay.  Usage: glucose-overlay on | off | status | logs
APP_DIR="__APP_DIR__"
SERVICE="glucose-overlay.service"
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"

stray() { pgrep -f "python[0-9.]* .*overlay\.py" 2>/dev/null | grep -vx "$$" || true; }

case "${1:-status}" in
  off)
    systemctl --user disable --now "$SERVICE" 2>&1 | grep -v "^Removed" || true
    left="$(stray)"
    if [ -n "$left" ]; then
      echo "Note: another copy of overlay.py is still running (process $(echo "$left" | tr '\n' ' ')),"
      echo "probably one you started by hand. Close that Konsole window or press Ctrl+C in it."
    fi
    echo "Glucose overlay is OFF. It stays off after restarts. Turn it back on with: glucose-overlay on"
    ;;
  on)
    systemctl --user enable --now "$SERVICE" 2>&1 | grep -v "^Created" || true
    echo "Glucose overlay is ON (it starts by itself whenever SteamVR runs)."
    ;;
  status)
    if systemctl --user is-active --quiet "$SERVICE" 2>/dev/null; then
      echo "Glucose overlay: ON (running)"
    else
      echo "Glucose overlay: OFF"
      left="$(stray)"
      [ -n "$left" ] && echo "But a copy started by hand is still running (process $(echo "$left" | tr '\n' ' '))."
    fi
    ;;
  logs)
    tail -n 40 "$APP_DIR/overlay.log" 2>/dev/null || echo "No log yet."
    ;;
  *)
    echo "Usage: glucose-overlay on | off | status | logs"; exit 1
    ;;
esac
WRAPEOF
sed -i "s|__APP_DIR__|$APP_DIR|" "$BIN_DIR/glucose-overlay"
chmod +x "$BIN_DIR/glucose-overlay"

# ---------------------------------------------------------------- start at login
say "Setting it to start automatically"
"$PY" "$APP_DIR/overlay.py" --install-service
systemctl --user restart "$SERVICE" 2>/dev/null || true
sleep 2
if systemctl --user is-active --quiet "$SERVICE" 2>/dev/null; then
  STATE="running"
else
  STATE="not running yet (check with: systemctl --user status $SERVICE)"
fi

cat <<EOF

Done. The Glucose overlay is $STATE.

  * Open the SteamVR menu and look for the blood-drop icon.
  * Turn off / on:     glucose-overlay off   |   glucose-overlay on   |   glucose-overlay status
    (if the command isn't found yet, use $BIN_DIR/glucose-overlay)
  * Try the alert:     $PY $APP_DIR/overlay.py --test-alert
  * Settings file:     $CONF   (restart after editing: systemctl --user restart $SERVICE)
  * Update later:      run the same install command again
  * Uninstall:         $APP_DIR/install.sh --uninstall

This is a convenience display, not a medical device. Keep your Dexcom app's own alarms on.
EOF
