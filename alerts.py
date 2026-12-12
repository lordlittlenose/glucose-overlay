"""Decides when to show a low-glucose alert. Pure logic, no VR code, so it can be tested.

Rules:
  * A reading below alert_low is "low"; below urgent_low is "urgent".
  * Alert once when glucose first drops low, then repeat on a timer while it stays low.
  * Going from low to urgent alerts immediately.
  * The state only resets after a reading recovers to alert_low + clear_margin, so a
    reading bouncing between 69 and 71 doesn't alert over and over.
  * Stale readings (sensor or phone out of range) never trigger an alert.
"""
from typing import Optional

LOW = "low"
URGENT = "urgent"


class AlertEngine:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.level: Optional[str] = None     # last level we were in (None = in range)
        self.last_alert: Optional[float] = None

    def reset(self):
        self.level = None
        self.last_alert = None

    def check(self, reading, now: float) -> Optional[str]:
        """Return LOW or URGENT if an alert should be shown right now, else None."""
        c = self.cfg
        if not c.get("alerts_enabled", True) or reading is None:
            return None
        if now - reading.timestamp > c["stale_minutes"] * 60:
            return None

        v = reading.mgdl
        if v < c["urgent_low"]:
            level = URGENT
        elif v < c["alert_low"]:
            level = LOW
        else:
            level = None

        if level is None:
            if v >= c["alert_low"] + c.get("alert_clear_margin", 5):
                self.reset()
            return None

        repeat = c["alert_repeat_urgent_minutes" if level == URGENT else
                   "alert_repeat_low_minutes"] * 60
        fire = (
            self.level is None
            or (level == URGENT and self.level == LOW)
            or (self.last_alert is not None and now - self.last_alert >= repeat)
        )
        self.level = level
        if fire:
            self.last_alert = now
            return level
        return None
