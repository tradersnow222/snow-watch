"""Append-only verification log. It stays on the rider's machine.

A forecast_check row stores one source total, the lead time, and the snow that
fell. observed_from is snotel when the catalog marks a station valid, and rider
when it does not. useful is the "was this useful?" tap. morning is the
"how was it?" tap the next morning. The file is never rewritten, only appended.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from snow_watch.models import Resort
from snow_watch.providers.snotel import observation_channel

KINDS = {"forecast_check", "useful", "morning"}
BANNED = {
    "body",
    "html",
    "content",
    "text",
    "email",
    "password",
    "cookie",
    "token",
    "secret",
    "authorization",
}
CHECK_KEYS = {
    "kind",
    "at",
    "resort_id",
    "source_id",
    "lead_h",
    "shareable",
    "forecast_in",
    "observed_in",
    "observed_from",
    "window_start",
    "window_end",
}


class VerifyError(Exception):
    pass


def append_event(path: Path | str, event: dict, resort: Resort | None = None) -> None:
    row = validate_event(event, resort)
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
            raise VerifyError(f"Line {number} is not JSON.") from exc
        if not isinstance(item, dict):
            raise VerifyError(f"Line {number} must be an object.")
        rows.append(validate_event(item))
    return rows


def validate_event(event: dict, resort: Resort | None = None) -> dict:
    if not isinstance(event, dict):
        raise VerifyError("A log event must be an object.")
    banned = [key for key in event if str(key).lower() in BANNED]
    if banned:
        raise VerifyError("The verification log stores snow totals, not page content.")
    kind = event.get("kind")
    if kind not in KINDS:
        raise VerifyError("kind must be forecast_check, useful, or morning.")
    at = event.get("at")
    if not isinstance(at, str):
        raise VerifyError("at must be an ISO time.")
    _aware(at)
    if kind == "forecast_check":
        return _check(event, resort)
    if kind == "useful":
        if not isinstance(event.get("useful"), bool) or not isinstance(event.get("alert_id"), str):
            raise VerifyError("useful needs alert_id and useful true or false.")
        return {
            "kind": "useful",
            "at": at,
            "alert_id": event["alert_id"],
            "useful": event["useful"],
        }
    rating = event.get("rating")
    alert_id = event.get("alert_id")
    if rating not in {"great", "ok", "poor"} or not isinstance(alert_id, str):
        raise VerifyError("morning needs alert_id and rating great, ok, or poor.")
    return {
        "kind": "morning",
        "at": at,
        "alert_id": alert_id,
        "rating": rating,
    }


def _check(event: dict, resort: Resort | None) -> dict:
    extra = set(event) - CHECK_KEYS
    if extra:
        raise VerifyError(f"Unknown forecast_check fields: {', '.join(sorted(extra))}.")
    source_id = event.get("source_id")
    if not isinstance(source_id, str) or not source_id:
        raise VerifyError("forecast_check needs a source_id.")
    observed_from = event.get("observed_from")
    if observed_from not in {"snotel", "rider"}:
        raise VerifyError("observed_from must be snotel or rider.")
    if resort is not None and observed_from != observation_channel(resort):
        channel = observation_channel(resort)
        raise VerifyError(f"Use observed_from '{channel}' for {resort.name}.")
    for key in ("forecast_in", "observed_in", "lead_h"):
        if isinstance(event.get(key), bool) or not isinstance(event.get(key), (int, float)):
            raise VerifyError(f"{key} must be a number.")
    shareable = source_id != "opensnow"
    return {
        "kind": "forecast_check",
        "at": event["at"],
        "resort_id": str(event.get("resort_id") or ""),
        "source_id": source_id,
        "lead_h": float(event["lead_h"]),
        "shareable": shareable,
        "forecast_in": float(event["forecast_in"]),
        "observed_in": float(event["observed_in"]),
        "observed_from": observed_from,
        "window_start": event.get("window_start"),
        "window_end": event.get("window_end"),
    }


def _aware(value: str) -> None:
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise VerifyError("at must be an ISO time.") from exc
    if parsed.tzinfo is None:
        raise VerifyError("at must include a timezone.")
