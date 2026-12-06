"""OpenSnow reading guard for the bot. This module does not fetch or log in.

The bot may record a read log of time, page id, and HTTP status. It must not
record page content. snow_watch/data/opensnow_reading.json is the maintainer
switch. Set opensnow_reading to false to turn tier 3 reading off for everyone
who pulls that file.

judge returns stop on 429, a Retry-After header, cf-mitigated: challenge, 403,
or a captcha or login-wall marker. A stop starts a 24 hour backoff. Two stops
in 7 days disable reading until the log no longer shows that.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

CONFIG_PATH = Path(__file__).resolve().parent / "data" / "opensnow_reading.json"
BACKOFF = timedelta(hours=24)
DISABLE_WINDOW = timedelta(days=7)
DISABLE_AFTER = 2
READ_KEYS = {"at", "page", "http_status", "stop"}


class ReadingError(Exception):
    pass


def maintainer_allows(path: Path | None = None) -> bool:
    payload = json.loads((path or CONFIG_PATH).read_text(encoding="utf-8"))
    if set(payload) != {"opensnow_reading"} or not isinstance(payload["opensnow_reading"], bool):
        raise ReadingError("opensnow_reading.json must be {\"opensnow_reading\": true or false}.")
    return payload["opensnow_reading"]


def judge(status: int | None, headers: dict | None = None, marker: str | None = None) -> dict:
    """Return action ok or stop. marker is not stored."""
    lowered = {str(key).lower(): str(value).lower() for key, value in (headers or {}).items()}
    reasons = []
    if status == 429:
        reasons.append("429")
    if status == 403:
        reasons.append("403")
    if "retry-after" in lowered:
        reasons.append("retry-after")
    if lowered.get("cf-mitigated") == "challenge":
        reasons.append("cf-mitigated")
    blob = " ".join(lowered.values())
    if marker:
        blob = f"{blob} {marker.lower()}"
    if "captcha" in blob or "login wall" in blob or "login-wall" in blob:
        reasons.append("challenge")
    if reasons:
        return {"action": "stop", "reasons": reasons, "backoff_hours": 24}
    return {"action": "ok", "reasons": [], "backoff_hours": 0}


def append_read(path: Path | str, *, at: datetime, page: str, http_status: int) -> None:
    if at.tzinfo is None:
        raise ReadingError("at must include a timezone.")
    if not isinstance(page, str) or not page or len(page) > 80 or any(ch in page for ch in " \n<>"):
        raise ReadingError("page must be a short id, not page content.")
    if isinstance(http_status, bool) or not isinstance(http_status, int):
        raise ReadingError("http_status must be an integer.")
    decision = judge(http_status, {})
    row = {"at": at.isoformat(), "page": page, "http_status": http_status}
    if decision["action"] == "stop":
        row["stop"] = True
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, separators=(",", ":")) + "\n")


def read_log(path: Path | str) -> list[dict]:
    target = Path(path)
    if not target.exists():
        return []
    rows = []
    for number, line in enumerate(target.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ReadingError(f"Line {number} is not JSON.") from exc
        if not isinstance(item, dict) or set(item) - READ_KEYS:
            raise ReadingError("A read log row is only time, page, and HTTP status.")
        rows.append(item)
    return rows


def reading_guard(events: list[dict], now: datetime, *, maintainer_enabled: bool) -> dict:
    if now.tzinfo is None:
        raise ReadingError("now must include a timezone.")
    if not maintainer_enabled:
        return {"allow": False, "disabled": True, "reason": "maintainer", "backoff_until": None}
    stops = []
    for event in events:
        status = event.get("http_status")
        stopped = event.get("stop") is True or judge(status, {}).get("action") == "stop"
        if not stopped:
            continue
        at = datetime.fromisoformat(event["at"])
        stops.append(at)
    recent = [at for at in stops if timedelta(0) <= now - at <= DISABLE_WINDOW]
    if len(recent) >= DISABLE_AFTER:
        return {"allow": False, "disabled": True, "reason": "auto", "backoff_until": None}
    if stops:
        latest = max(stops)
        until = latest + BACKOFF
        if now < until:
            return {
                "allow": False,
                "disabled": False,
                "reason": "backoff",
                "backoff_until": until.isoformat(),
            }
    return {"allow": True, "disabled": False, "reason": None, "backoff_until": None}
