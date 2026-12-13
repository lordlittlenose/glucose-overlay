"""Offline tests: mocked Dexcom Share responses + panel rendering. Run: python3 test_glucose.py"""
import time
import unittest
from pathlib import Path

from dexcom import (APPLICATION_ID, NULL_SESSION, DexcomClient, DexcomError, Reading,
                    parse_dexcom_date, parse_trend)
from alerts import LOW, URGENT, AlertEngine
from render import W, button_at, render_alert, render_icon, render_panel

CFG = {"units": "mgdl", "low": 70, "high": 180, "urgent_low": 55, "urgent_high": 250,
       "stale_minutes": 10, "alerts_enabled": True, "alert_low": 70, "alert_clear_margin": 5,
       "alert_repeat_low_minutes": 10, "alert_repeat_urgent_minutes": 5}


class FakeResp:
    def __init__(self, status, body):
        self.status_code, self._body = status, body

    def json(self):
        if isinstance(self._body, Exception):
            raise self._body
        return self._body


class FakeHttp:
    """Scripted replies, recording each request."""

    def __init__(self, replies):
        self.replies, self.calls = list(replies), []

    def post(self, url, json=None, headers=None, timeout=None):
        self.calls.append((url, json))
        return self.replies.pop(0)


def item(value=112, trend="Flat", age_s=120):
    ms = int((time.time() - age_s) * 1000)
    return {"Value": value, "Trend": trend, "ST": f"Date({ms})", "DT": f"Date({ms}-0500)"}


class ParseTests(unittest.TestCase):
    def test_trend(self):
        self.assertEqual(parse_trend("Flat"), 4)
        self.assertEqual(parse_trend("DoubleDown"), 7)
        self.assertEqual(parse_trend(2), 2)
        self.assertEqual(parse_trend("3"), 3)
        self.assertEqual(parse_trend(None), 0)
        self.assertEqual(parse_trend("weird"), 0)

    def test_date(self):
        self.assertEqual(parse_dexcom_date("Date(1700000000000)"), 1700000000.0)
        self.assertEqual(parse_dexcom_date("Date(1700000000000-0500)"), 1700000000.0)
        with self.assertRaises(DexcomError):
            parse_dexcom_date("nope")


class ClientTests(unittest.TestCase):
    def test_login_and_latest(self):
        http = FakeHttp([FakeResp(200, "acct-1"), FakeResp(200, "sess-1"),
                         FakeResp(200, [item(112, "FortyFiveUp")])])
        r = DexcomClient("u", "p", session=http).latest()
        self.assertEqual((r.mgdl, r.trend), (112, 3))
        self.assertLess(abs(r.age_seconds - 120), 5)
        self.assertIn("AuthenticatePublisherAccount", http.calls[0][0])
        self.assertEqual(http.calls[0][1]["applicationId"], APPLICATION_ID)
        self.assertIn("LoginPublisherAccountById", http.calls[1][0])
        self.assertEqual(http.calls[1][1]["accountId"], "acct-1")
        self.assertIn("sessionId=sess-1", http.calls[2][0])

    def test_phone_and_email_logins_use_account_lookup(self):
        for who in ("+15551234567", "me@example.com"):
            http = FakeHttp([FakeResp(200, "a"), FakeResp(200, "s"), FakeResp(200, [item()])])
            DexcomClient(who, "p", session=http).latest()
            self.assertEqual(http.calls[0][1]["accountName"], who)

    def test_bad_login(self):
        for replies in ([FakeResp(200, NULL_SESSION)],
                        [FakeResp(200, "acct"), FakeResp(200, NULL_SESSION)],
                        [FakeResp(500, {"Code": "AccountPasswordInvalid"})]):
            with self.assertRaises(DexcomError):
                DexcomClient("u", "bad", session=FakeHttp(replies)).latest()

    def test_relogin_on_expired_session(self):
        http = FakeHttp([FakeResp(200, "a"), FakeResp(200, "s1"),
                         FakeResp(500, {"Code": "SessionNotValid"}),
                         FakeResp(200, "a"), FakeResp(200, "s2"), FakeResp(200, [item(99)])])
        c = DexcomClient("u", "p", session=http)
        self.assertEqual(c.latest().mgdl, 99)
        self.assertEqual(c.session_id, "s2")

    def test_no_readings(self):
        http = FakeHttp([FakeResp(200, "a"), FakeResp(200, "s1"), FakeResp(200, [])])
        self.assertIsNone(DexcomClient("u", "p", session=http).latest())

    def test_other_http_error_not_retried(self):
        http = FakeHttp([FakeResp(200, "a"), FakeResp(200, "s1"), FakeResp(503, ValueError())])
        with self.assertRaises(DexcomError):
            DexcomClient("u", "p", session=http).latest()
        self.assertEqual(len(http.calls), 3)

    def test_bad_region(self):
        with self.assertRaises(ValueError):
            DexcomClient("u", "p", region="mars")


class AlertTests(unittest.TestCase):
    def setUp(self):
        self.e = AlertEngine(dict(CFG))
        self.t = 1_000_000.0

    def chk(self, v, dt=0, age=30):
        """Check a reading of v mg/dL taken `age` s before the moment dt seconds after t."""
        now = self.t + dt
        return self.e.check(Reading(v, 4, now - age), now)

    def test_in_range_never_alerts(self):
        self.assertIsNone(self.chk(110))

    def test_alerts_once_then_repeats_on_timer(self):
        self.assertEqual(self.chk(65), LOW)
        self.assertIsNone(self.chk(64, 60))
        self.assertIsNone(self.chk(63, 9 * 60))
        self.assertEqual(self.chk(63, 10 * 60), LOW)
        self.assertIsNone(self.chk(63, 11 * 60))

    def test_urgent_repeats_faster(self):
        self.assertEqual(self.chk(50), URGENT)
        self.assertIsNone(self.chk(50, 4 * 60))
        self.assertEqual(self.chk(50, 5 * 60), URGENT)

    def test_low_to_urgent_alerts_immediately(self):
        self.assertEqual(self.chk(65), LOW)
        self.assertEqual(self.chk(52, 30), URGENT)

    def test_urgent_back_to_low_does_not_realert(self):
        self.chk(50)
        self.assertIsNone(self.chk(60, 30))

    def test_no_flapping_near_threshold(self):
        self.assertEqual(self.chk(69), LOW)
        self.assertIsNone(self.chk(71, 60))   # inside the margin
        self.assertIsNone(self.chk(69, 120))  # still the same episode

    def test_recovery_then_new_drop_alerts_again(self):
        self.assertEqual(self.chk(65), LOW)
        self.assertIsNone(self.chk(90, 60))   # recovered, resets
        self.assertEqual(self.chk(66, 120), LOW)

    def test_stale_reading_never_alerts(self):
        self.assertIsNone(self.chk(40, age=11 * 60))

    def test_disabled_and_missing(self):
        self.assertIsNone(self.e.check(None, self.t))
        e = AlertEngine({**CFG, "alerts_enabled": False})
        self.assertIsNone(e.check(Reading(40, 4, self.t - 30), self.t))

    def test_alert_images(self):
        out = Path(__file__).parent / "previews"
        out.mkdir(exist_ok=True)
        for lvl, v, tr in ((LOW, 62, 6), (URGENT, 48, 7), (URGENT, 40, 7)):
            img = render_alert(Reading(v, tr, time.time() - 30), CFG, lvl)
            self.assertEqual(img.size, (1024, 360))
            img.save(out / f"alert_{lvl}_{v}.png")


class ButtonTests(unittest.TestCase):
    def test_hit_zones_use_x_only(self):
        self.assertEqual(button_at(10), "test")
        self.assertEqual(button_at(220), "test")
        self.assertIsNone(button_at(221))
        self.assertIsNone(button_at(W / 2))
        self.assertIsNone(button_at(W - 221))
        self.assertEqual(button_at(W - 220), "toggle")
        self.assertEqual(button_at(W), "toggle")
        self.assertIsNone(button_at(-5))
        self.assertIsNone(button_at(W + 5))


class RenderTests(unittest.TestCase):
    def test_previews(self):
        out = Path(__file__).parent / "previews"
        out.mkdir(exist_ok=True)
        now = time.time()
        cases = {
            "normal_flat": (Reading(112, 4, now - 120), None),
            "high_up": (Reading(215, 2, now - 60), None),
            "low_doubledown": (Reading(58, 7, now - 30), None),
            "urgent_low_text": (Reading(40, 7, now - 30), None),
            "stale": (Reading(130, 4, now - 1500), "HTTP 503"),
            "no_trend": (Reading(120, 0, now - 10), None),
        }
        for name, (r, err) in cases.items():
            img = render_panel(r, CFG, error=err)
            self.assertEqual(img.size, (1280, 640))
            img.save(out / f"{name}.png")
        render_panel(Reading(112, 4, now - 60), CFG, pressed="test").save(out / "panel_test_pressed.png")
        render_panel(Reading(112, 4, now - 60), CFG, paused=True).save(out / "panel_paused.png")
        render_panel(None, CFG, loading=True).save(out / "loading.png")
        render_panel(None, CFG, error="Login failed").save(out / "error.png")
        render_panel(Reading(6 * 18, 4, now), {**CFG, "units": "mmol"}).save(out / "mmol.png")
        render_icon().save(out / "icon.png")


if __name__ == "__main__":
    unittest.main(verbosity=2)
