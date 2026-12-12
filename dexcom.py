"""Minimal Dexcom Share client (unofficial API, same one Dexcom's follower app uses).

Requires Share to be enabled in your Dexcom app. Only the latest reading is
fetched. Sessions expire, so a failed request is retried once after re-login.
"""
import re
import time
from dataclasses import dataclass
from typing import Optional

import requests

APPLICATION_ID = "d89443d2-327c-4a6f-89e5-496bbb0317db"
BASE_URLS = {
    "us": "https://share2.dexcom.com/ShareWebServices/Services",
    "ous": "https://shareous1.dexcom.com/ShareWebServices/Services",
    "jp": "https://share.dexcom.jp/ShareWebServices/Services",
}
NULL_SESSION = "00000000-0000-0000-0000-000000000000"

# Trend codes: older API returns ints, newer returns names.
TREND_BY_NAME = {
    "none": 0, "doubleup": 1, "singleup": 2, "fortyfiveup": 3, "flat": 4,
    "fortyfivedown": 5, "singledown": 6, "doubledown": 7,
    "notcomputable": 8, "rateoutofrange": 9,
}
TREND_TEXT = {
    0: "", 1: "Rising fast", 2: "Rising", 3: "Rising slowly", 4: "Steady",
    5: "Falling slowly", 6: "Falling", 7: "Falling fast",
    8: "Trend unavailable", 9: "Trend unavailable",
}


class DexcomError(Exception):
    pass


@dataclass
class Reading:
    mgdl: int
    trend: int  # 0-9, see TREND_TEXT
    timestamp: float  # unix seconds (UTC)

    @property
    def age_seconds(self) -> float:
        return max(0.0, time.time() - self.timestamp)

    @property
    def mmol(self) -> float:
        return round(self.mgdl / 18.0182, 1)

    @property
    def trend_text(self) -> str:
        return TREND_TEXT.get(self.trend, "")


def parse_trend(value) -> int:
    if isinstance(value, int):
        return value if 0 <= value <= 9 else 0
    if isinstance(value, str):
        if value.isdigit():
            return parse_trend(int(value))
        return TREND_BY_NAME.get(value.strip().lower(), 0)
    return 0


def parse_dexcom_date(value: str) -> float:
    m = re.search(r"Date\((-?\d+)", value or "")
    if not m:
        raise DexcomError(f"Unrecognised timestamp: {value!r}")
    return int(m.group(1)) / 1000.0


class DexcomClient:
    def __init__(self, username: str, password: str, region: str = "us",
                 timeout: float = 10.0, session: Optional[requests.Session] = None):
        if region not in BASE_URLS:
            raise ValueError(f"region must be one of {sorted(BASE_URLS)}")
        self.username = username
        self.password = password
        self.base = BASE_URLS[region]
        self.timeout = timeout
        self.http = session or requests.Session()
        self.session_id: Optional[str] = None

    def _post(self, path: str, json_body: dict):
        try:
            r = self.http.post(
                f"{self.base}/{path}",
                json=json_body,
                headers={"Accept": "application/json", "User-Agent": "Dexcom Share/3.0.2.11"},
                timeout=self.timeout,
            )
        except requests.RequestException as e:
            raise DexcomError(f"Network error: {e}") from e
        if r.status_code != 200:
            code = ""
            try:
                code = r.json().get("Code", "")
            except ValueError:
                pass
            raise DexcomError(f"HTTP {r.status_code} {code}".strip())
        try:
            return r.json()
        except ValueError as e:
            raise DexcomError("Bad response from Dexcom") from e

    def login(self) -> None:
        """Two-step login so username, email or phone (+15551234567) all work."""
        if re.fullmatch(r"[0-9a-fA-F-]{36}", self.username):
            account_id = self.username  # already an account ID
        else:
            account_id = self._post("General/AuthenticatePublisherAccount", {
                "accountName": self.username,
                "password": self.password,
                "applicationId": APPLICATION_ID,
            })
            if not isinstance(account_id, str) or account_id == NULL_SESSION:
                raise DexcomError("Login failed: check username, password and region")
        sid = self._post("General/LoginPublisherAccountById", {
            "accountId": account_id,
            "password": self.password,
            "applicationId": APPLICATION_ID,
        })
        if not isinstance(sid, str) or sid == NULL_SESSION:
            raise DexcomError("Login failed: check username, password and region")
        self.session_id = sid

    def _fetch(self):
        return self._post(
            "Publisher/ReadPublisherLatestGlucoseValues"
            f"?sessionId={self.session_id}&minutes=1440&maxCount=1",
            {},
        )

    def latest(self) -> Optional[Reading]:
        """Return the newest reading, or None if Dexcom has none in the last 24h."""
        if not self.session_id:
            self.login()
        try:
            data = self._fetch()
        except DexcomError as e:
            # Expired/invalid session shows up as HTTP 500; log in again once.
            if str(e).startswith("HTTP 500"):
                self.login()
                data = self._fetch()
            else:
                raise
        if not data:
            return None
        item = data[0]
        try:
            return Reading(
                mgdl=int(item["Value"]),
                trend=parse_trend(item.get("Trend")),
                timestamp=parse_dexcom_date(item.get("ST") or item.get("WT")),
            )
        except (KeyError, ValueError, TypeError) as e:
            raise DexcomError(f"Unexpected data format: {e}") from e
