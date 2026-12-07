"""OpenSnow input. The rider supplies JSON or forwarded Daily Snow text.

This module does not log in, scrape, or store credentials.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from email import message_from_string
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo

from snow_watch.catalog import Catalog, CatalogError
from snow_watch.models import Period, SourceForecast

SOURCE = {
    "id": "opensnow",
    "name": "OpenSnow",
    "attribution": (
        "OpenSnow forecast supplied by the rider from their own access. "
        "snow-watch does not log in or scrape OpenSnow."
    ),
    "url": "https://opensnow.com/",
    "license": "rider-supplied",
}

BANNED_KEYS = {
    "password",
    "passwd",
    "cookie",
    "set-cookie",
    "authorization",
    "api_key",
    "apikey",
    "token",
    "secret",
    "credentials",
}

WEEKDAYS = {
    "monday": 0,
    "tuesday": 1,
    "wednesday": 2,
    "thursday": 3,
    "friday": 4,
    "saturday": 5,
    "sunday": 6,
}

RESORT_LINE = re.compile(
    r"^([A-Za-z][A-Za-z0-9 .'-]{1,40}?):\s*"
    r"(\d+(?:\.\d+)?)"
    r"(?:\s*(?:-|to)\s*(\d+(?:\.\d+)?))?"
    r"\s*(?:\"|in\b|inches\b|cm\b)?\s*$",
    re.I,
)
SNOW_LEVEL = re.compile(r"snow level[^.\n]{0,80}?([\d,]{3,7})", re.I)
BY_LINE = re.compile(r"^By\s+(.+)$", re.I)
REGION_SUBJECT = re.compile(r"Daily Snow:\s*([^-|\n]+)", re.I)


class OpenSnowError(Exception):
    pass


def load_opensnow_text(
    text: str, now: datetime, catalog: Catalog | None = None
) -> tuple[list[dict], list[dict], list[str]]:
    """Return location dicts, daily-snow notes, and gap strings."""
    stripped = text.strip()
    if stripped.startswith("{"):
        try:
            payload = json.loads(stripped)
        except json.JSONDecodeError as exc:
            raise OpenSnowError("OpenSnow file is not valid JSON.") from exc
        return _from_json(payload, now)
    locations = _from_email(text, now, catalog)
    notes = _notes_from_email(text)
    gaps: list[str] = []
    _body, posted = _body_and_date(text)
    if posted is not None and posted.tzinfo is None:
        posted = posted.replace(tzinfo=timezone.utc)
    # Every OpenSnow input path, including Daily Snow email, ignores numbers older than 24 hours.
    if posted is not None and (now - posted).total_seconds() > 24 * 3600:
        gaps.append("OpenSnow input is older than 24 hours. Numbers were not used.")
        locations = []
    return locations, notes, gaps


def _from_json(payload: dict, now: datetime) -> tuple[list[dict], list[dict], list[str]]:
    _reject_secrets(payload)
    gaps = []
    captured = _parse_time(payload.get("captured_at"))
    stale = False
    if captured is not None and (now - captured).total_seconds() > 24 * 3600:
        stale = True
        gaps.append("OpenSnow input is older than 24 hours. Numbers were not used.")
    notes = []
    locations = []
    for loc in payload.get("locations") or []:
        if not isinstance(loc, dict):
            raise OpenSnowError("Each OpenSnow location must be a mapping.")
        note = loc.get("daily_snow")
        if isinstance(note, dict):
            notes.append(
                {
                    "region": note.get("region"),
                    "title": note.get("title"),
                    "summary": note.get("summary"),
                    "author": note.get("author"),
                    "url": note.get("url"),
                }
            )
        if stale:
            continue
        periods = []
        for period in loc.get("periods") or []:
            start = _parse_time(period.get("start"))
            end = _parse_time(period.get("end"))
            if start is None or end is None:
                raise OpenSnowError("Each OpenSnow period needs start and end.")
            snow = period.get("snow_in", period.get("snow"))
            periods.append(
                {
                    "start": start,
                    "end": end,
                    "snow_in": _num(snow),
                    "snow_min_in": _num(period.get("snow_min_in")),
                    "snow_max_in": _num(period.get("snow_max_in")),
                    "snow_level_ft": _num(period.get("snow_level_ft")),
                    "temp_f": _num(period.get("temp_f")),
                    "wind_mph": _num(period.get("wind_mph")),
                }
            )
        locations.append(
            {
                "name": loc.get("name"),
                "slug": loc.get("slug"),
                "resort_id": loc.get("resort_id"),
                "periods": periods,
                "blocks": loc.get("blocks") or {},
                "issued_at": captured,
            }
        )
    top_note = payload.get("daily_snow")
    if isinstance(top_note, dict):
        notes.append(top_note)
    return locations, notes, gaps


def _from_email(text: str, now: datetime, catalog: Catalog | None = None) -> list[dict]:
    body, posted = _body_and_date(text)
    lines = [line.strip() for line in body.splitlines()]
    prose = []
    resorts = []
    for line in lines:
        if not line or BY_LINE.match(line) or line.lower().startswith("posted "):
            continue
        match = RESORT_LINE.match(line)
        if match:
            low = float(match.group(2))
            high = float(match.group(3)) if match.group(3) else low
            resorts.append((match.group(1).strip(), low, high))
            continue
        if "test fixture" in line.lower():
            continue
        prose.append(line)
    joined = " ".join(prose)
    level_match = SNOW_LEVEL.search(joined)
    level = float(level_match.group(1).replace(",", "")) if level_match else None
    region = _email_region(text)
    locations = []
    for name, low, high in resorts:
        start, end = _storm_window(
            joined, posted, now, _location_timezone(name, region, catalog)
        )
        locations.append(
            {
                "name": name,
                "slug": None,
                "resort_id": None,
                "periods": [
                    {
                        "start": start,
                        "end": end,
                        "snow_in": (low + high) / 2,
                        "snow_min_in": low,
                        "snow_max_in": high,
                        "snow_level_ft": level,
                        "temp_f": None,
                        "wind_mph": None,
                    }
                ],
                "blocks": {},
                "issued_at": posted,
            }
        )
    return locations


def _notes_from_email(text: str) -> list[dict]:
    body, _posted = _body_and_date(text)
    msg = message_from_string(text)
    subject = msg.get("Subject") or ""
    region = _email_region(text)
    author = None
    prose = []
    for line in body.splitlines():
        line = line.strip()
        by = BY_LINE.match(line)
        if by:
            author = by.group(1).strip()
            continue
        if not line or line.lower().startswith("posted ") or RESORT_LINE.match(line):
            continue
        if "test fixture" in line.lower():
            continue
        prose.append(line)
    summary = " ".join(prose).strip()
    title = summary.split(".")[0].strip() if summary else subject
    if not title and not summary:
        return []
    return [{"region": region, "title": title, "summary": summary, "author": author, "url": None}]


def _body_and_date(text: str) -> tuple[str, datetime | None]:
    msg = message_from_string(text)
    posted = None
    if msg.get("Date"):
        try:
            posted = parsedate_to_datetime(msg.get("Date"))
        except (TypeError, ValueError):
            posted = None
    if msg.get("Subject") or msg.get("From") or msg.get("Date"):
        payload = msg.get_payload()
        body = payload if isinstance(payload, str) else text
    else:
        body = text
    return body, posted


# Only when the place is not a catalog resort or a single-zone catalog region.
# Matched Daily Snow locations use that resort's or region's own zone.
FALLBACK_STORM_TZ = "America/Denver"

# Daily Snow subjects name a region. Catalog regions are codes such as WA.
# Each label is one catalog area whose resorts share a single time zone.
DAILY_SNOW_REGION_LABELS = {
    "cascades": "WA",
    "olympics": "WA",
    "washington": "WA",
    "oregon": "OR",
    "tahoe": "CA",
    "mammoth": "CA",
    "southern california": "CA",
    "british columbia": "BC",
    "wasatch": "UT",
    "utah": "UT",
    "teton": "WY",
    "montana": "MT",
    "colorado": "CO",
    "new mexico": "NM",
    "new england": "VT",
}


def _email_region(text: str) -> str | None:
    body, _posted = _body_and_date(text)
    msg = message_from_string(text)
    subject = msg.get("Subject") or ""
    match = REGION_SUBJECT.search(subject) or REGION_SUBJECT.search(body)
    if match is None:
        return None
    region = match.group(1).strip()
    return region or None


def _catalog_region_code(region: str) -> str:
    key = " ".join(region.lower().split())
    return DAILY_SNOW_REGION_LABELS.get(key, region)


def _location_timezone(name: str, region: str | None, catalog: Catalog | None) -> str:
    """Resort timezone, else one zone shared by that catalog region, else fallback."""
    if catalog is None:
        return FALLBACK_STORM_TZ
    try:
        return catalog.resolve(name).timezone
    except CatalogError:
        pass
    if not region:
        return FALLBACK_STORM_TZ
    code = _catalog_region_code(region)
    zones = {
        resort.timezone
        for resort in catalog.resorts
        if resort.region.lower() == code.lower()
    }
    if len(zones) == 1:
        return next(iter(zones))
    return FALLBACK_STORM_TZ


def _storm_window(
    prose: str, posted: datetime | None, now: datetime, tz: str = FALLBACK_STORM_TZ
) -> tuple[datetime, datetime]:
    zone = ZoneInfo(tz)
    anchor = posted or now
    if anchor.tzinfo is None:
        anchor = anchor.replace(tzinfo=timezone.utc)
    local = anchor.astimezone(zone)
    day = local.date()
    for name, index in WEEKDAYS.items():
        if name in prose.lower():
            delta = (index - day.weekday()) % 7
            day = day + timedelta(days=delta)
            break
    start = datetime(day.year, day.month, day.day, 16, tzinfo=zone)
    if "night" not in prose.lower():
        start = start.replace(hour=6)
        end = start + timedelta(hours=24)
    else:
        end = start + timedelta(hours=16)
    return start, end


def locations_to_forecasts(locations: list[dict], resort_id: str) -> SourceForecast | None:
    matched = [loc for loc in locations if loc.get("_resort_id") == resort_id]
    if not matched:
        return None
    periods: list[Period] = []
    blocks: dict = {}
    issued_at = None
    for loc in matched:
        blocks.update(loc.get("blocks") or {})
        issued_at = loc.get("issued_at") or issued_at
        for period in loc["periods"]:
            periods.append(Period(**period))
    return SourceForecast(
        source_id=SOURCE["id"],
        resort_id=resort_id,
        periods=periods,
        blocks=blocks,
        attribution=SOURCE["attribution"],
        url=SOURCE["url"],
        license=SOURCE["license"],
        source_name=SOURCE["name"],
        issued_at=issued_at,
    )


def _reject_secrets(value: object) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            if str(key).lower() in BANNED_KEYS:
                raise OpenSnowError("OpenSnow input must not include credentials.")
            _reject_secrets(item)
    elif isinstance(value, list):
        for item in value:
            _reject_secrets(item)


def _parse_time(value: object) -> datetime | None:
    if not value or not isinstance(value, str):
        return None
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _num(value: object) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    return None
