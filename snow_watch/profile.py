"""Rider profile loader. YAML in, a validated profile out."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

from snow_watch.catalog import Catalog, CatalogError
from snow_watch.models import Learning, Profile, TuningValue, WatchedMountain
from snow_watch.thresholds import (
    ABILITY,
    OVERRIDE_KEYS,
    STYLES,
    TUNING_KEYS,
    build_thresholds,
)

TOP_KEYS = {
    "name",
    "sport",
    "styles",
    "ability",
    "units",
    "timezone",
    "has_opensnow",
    "quiet_hours",
    "alert_windows",
    "mountains",
    "learning",
    "tuning",
}
MOUNTAIN_KEYS = {"name", "id", "travel", "thresholds", "opensnow_slug"}
TRAVEL_KEYS = {"mode", "lead_time_hours"}
QUIET_KEYS = {"start", "end"}
WINDOW_KEYS = {"week_out_min_days", "week_out_max_days", "storm_hours"}


class ProfileError(Exception):
    pass


def load_profile(path: Path | str, catalog: Catalog) -> Profile:
    raw = yaml.safe_load(Path(path).read_text())
    if not isinstance(raw, dict):
        raise ProfileError("Profile must be a YAML mapping.")
    extra = set(raw) - TOP_KEYS
    if extra:
        raise ProfileError(f"Unknown profile fields: {', '.join(sorted(extra))}.")
    sport = _choice(raw.get("sport"), {"ski", "snowboard"}, "sport")
    styles = raw.get("styles")
    if not isinstance(styles, list) or not styles:
        raise ProfileError(f"styles must list at least one of: {', '.join(STYLES)}.")
    unknown = [s for s in styles if s not in STYLES]
    if unknown:
        raise ProfileError(
            f"Unknown styles: {', '.join(map(str, unknown))}. Known: {', '.join(STYLES)}."
        )
    ability = _choice(raw.get("ability"), set(ABILITY), "ability")
    units = raw.get("units") or "imperial"
    if units not in {"imperial", "metric"}:
        raise ProfileError("units must be imperial or metric.")
    timezone = raw.get("timezone")
    if not isinstance(timezone, str):
        raise ProfileError("timezone is required, for example America/Denver.")
    try:
        ZoneInfo(timezone)
    except Exception as exc:
        raise ProfileError(f"timezone '{timezone}' is not a known zone.") from exc
    if "has_opensnow" not in raw or not isinstance(raw["has_opensnow"], bool):
        raise ProfileError("has_opensnow must be true or false.")
    quiet = _quiet(raw.get("quiet_hours"))
    windows = _windows(raw.get("alert_windows") or {})
    mountains_raw = raw.get("mountains")
    if not isinstance(mountains_raw, list) or not mountains_raw:
        raise ProfileError("mountains must list at least one resort.")
    learning = _learning(raw.get("learning"))
    tuning = _tuning(raw.get("tuning"))
    mountains = [
        _mountain(item, catalog, units, ability, styles, windows, learning, tuning)
        for item in mountains_raw
    ]
    return Profile(
        name=raw.get("name"),
        sport=sport,
        styles=list(styles),
        ability=ability,
        units=units,
        timezone=timezone,
        has_opensnow=raw["has_opensnow"],
        quiet_start=quiet[0],
        quiet_end=quiet[1],
        mountains=mountains,
        learning=learning,
        tuning=tuning,
    )


def _choice(value, allowed: set[str], label: str) -> str:
    if value not in allowed:
        raise ProfileError(f"{label} must be one of: {', '.join(sorted(allowed))}.")
    return value


def _clock(value: object, label: str) -> tuple[int, int]:
    if not isinstance(value, str) or len(value) != 5 or value[2] != ":":
        raise ProfileError(f"{label} must be HH:MM.")
    hour, minute = value.split(":")
    if not (hour.isdigit() and minute.isdigit()):
        raise ProfileError(f"{label} must be HH:MM.")
    h, m = int(hour), int(minute)
    if h > 23 or m > 59:
        raise ProfileError(f"{label} must be HH:MM.")
    return h, m


def _quiet(raw: object) -> tuple[tuple[int, int], tuple[int, int]]:
    if not isinstance(raw, dict):
        raise ProfileError("quiet_hours must set start and end.")
    extra = set(raw) - QUIET_KEYS
    if extra:
        raise ProfileError(f"Unknown quiet_hours fields: {', '.join(sorted(extra))}.")
    return _clock(raw.get("start"), "quiet_hours.start"), _clock(raw.get("end"), "quiet_hours.end")


def _windows(raw: object) -> dict:
    if not isinstance(raw, dict):
        raise ProfileError("alert_windows must be a mapping.")
    extra = set(raw) - WINDOW_KEYS
    if extra:
        raise ProfileError(f"Unknown alert_windows fields: {', '.join(sorted(extra))}.")
    min_days = int(raw.get("week_out_min_days", 4))
    max_days = int(raw.get("week_out_max_days", 10))
    storm_hours = int(raw.get("storm_hours", 48))
    if not 1 <= min_days <= max_days <= 14:
        raise ProfileError("week_out days must run from 1 to 14, with min on or before max.")
    if not 24 <= storm_hours <= 72:
        raise ProfileError("storm_hours must be from 24 to 72.")
    return {
        "week_out_min_days": min_days,
        "week_out_max_days": max_days,
        "storm_hours": storm_hours,
    }


def _learning(raw: object) -> Learning:
    if raw is None:
        return Learning(True, None, None, None)
    if not isinstance(raw, dict):
        raise ProfileError("learning must be a mapping.")
    extra = set(raw) - {"enabled", "tuned_at", "announcement", "undo"}
    if extra:
        raise ProfileError(f"Unknown learning fields: {', '.join(sorted(extra))}.")
    enabled = raw.get("enabled", True)
    if not isinstance(enabled, bool):
        raise ProfileError("learning.enabled must be true or false.")
    tuned = raw.get("tuned_at")
    announcement = raw.get("announcement")
    if tuned is not None and not isinstance(tuned, str):
        raise ProfileError("learning.tuned_at must be an ISO time or null.")
    if announcement is not None and not isinstance(announcement, str):
        raise ProfileError("learning.announcement must be a string or null.")
    undo = raw.get("undo")
    if undo is not None and not isinstance(undo, dict):
        raise ProfileError("learning.undo must be a mapping or null.")
    return Learning(enabled, tuned, announcement, undo)


def _tuning(raw: object) -> dict[str, TuningValue]:
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ProfileError("tuning must be a mapping.")
    extra = set(raw) - set(TUNING_KEYS)
    if extra:
        raise ProfileError(f"Unknown tuning fields: {', '.join(sorted(extra))}.")
    found = {}
    for key in TUNING_KEYS:
        item = raw.get(key) or {}
        if not isinstance(item, dict):
            raise ProfileError(f"tuning.{key} must be a mapping.")
        unknown = set(item) - {"offset_in", "origin"}
        if unknown:
            raise ProfileError(f"Unknown tuning.{key} fields: {', '.join(sorted(unknown))}.")
        offset_raw = item.get("offset_in", 0)
        if isinstance(offset_raw, bool) or not isinstance(offset_raw, (int, float)):
            raise ProfileError(f"tuning.{key}.offset_in must be a number.")
        origin = item.get("origin")
        if origin is None:
            origin = "learned" if float(offset_raw) != 0 else "preset"
        if origin not in {"preset", "learned", "rider-set"}:
            raise ProfileError("tuning origin must be preset, learned, or rider-set.")
        found[key] = TuningValue(float(offset_raw), origin)
    return found


def _plain_override(key: str, value: object) -> float:
    if isinstance(value, dict):
        extra = set(value) - {"value", "origin"}
        if extra:
            raise ProfileError(f"Unknown fields on {key}.")
        if value.get("origin", "rider-set") != "rider-set":
            raise ProfileError(f"{key} on a mountain must stay rider-set.")
        value = value.get("value")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ProfileError(f"{key} must be a number.")
    return float(value)


def _apply_tuning(
    thresholds, learning: Learning, tuning: dict[str, TuningValue], rider_fields: set[str]
):
    if not learning.enabled:
        return thresholds
    updates = {}
    for key, item in tuning.items():
        if key in rider_fields or item.origin == "rider-set" or item.offset_in == 0:
            continue
        updates[key] = max(0.0, getattr(thresholds, key) + item.offset_in)
    if not updates:
        return thresholds
    return replace(thresholds, **updates)


def _mountain(
    raw: object,
    catalog: Catalog,
    units: str,
    ability: str,
    styles: list[str],
    windows: dict,
    learning: Learning,
    tuning: dict[str, TuningValue],
) -> WatchedMountain:
    if not isinstance(raw, dict):
        raise ProfileError("Each mountain must be a mapping.")
    extra = set(raw) - MOUNTAIN_KEYS
    if extra:
        raise ProfileError(f"Unknown mountain fields: {', '.join(sorted(extra))}.")
    if not raw.get("id") and not raw.get("name"):
        raise ProfileError("Each mountain needs an id or a name.")
    try:
        resort = catalog.resolve(str(raw.get("id") or raw["name"]))
    except CatalogError as exc:
        raise ProfileError(str(exc)) from exc
    travel = raw.get("travel")
    if not isinstance(travel, dict):
        raise ProfileError(f"{resort.name} needs travel.mode and travel.lead_time_hours.")
    extra_t = set(travel) - TRAVEL_KEYS
    if extra_t:
        raise ProfileError(f"Unknown travel fields: {', '.join(sorted(extra_t))}.")
    mode = travel.get("mode")
    if mode not in {"drive", "fly"}:
        raise ProfileError(f"{resort.name} travel.mode must be drive or fly.")
    lead = travel.get("lead_time_hours")
    if isinstance(lead, bool) or not isinstance(lead, (int, float)) or lead < 0:
        raise ProfileError(f"{resort.name} travel.lead_time_hours must be a number of hours.")
    overrides = raw.get("thresholds") or {}
    if not isinstance(overrides, dict):
        raise ProfileError(f"{resort.name} thresholds must be a mapping.")
    unknown = set(overrides) - set(OVERRIDE_KEYS)
    if unknown:
        known = ", ".join(sorted(OVERRIDE_KEYS))
        raise ProfileError(f"Unknown thresholds: {', '.join(sorted(unknown))}. Known: {known}.")
    plain = {key: _plain_override(key, value) for key, value in overrides.items()}
    rider_fields = {OVERRIDE_KEYS[key] for key in plain}
    slug = raw.get("opensnow_slug", resort.opensnow_slug)
    if slug is not None and not isinstance(slug, str):
        raise ProfileError(f"{resort.name} opensnow_slug must be a string.")
    thresholds = build_thresholds(
        styles,
        ability,
        plain,
        units=units,
        lead_time_hours=float(lead),
        week_out_min_days=windows["week_out_min_days"],
        week_out_max_days=windows["week_out_max_days"],
        storm_hours=windows["storm_hours"],
    )
    thresholds = _apply_tuning(thresholds, learning, tuning, rider_fields)
    if thresholds.week_out_min_days > thresholds.week_out_max_days:
        raise ProfileError(f"{resort.name} lead time starts the week-out after its max day.")
    return WatchedMountain(resort, mode, float(lead), thresholds, slug)


def in_quiet_hours(now: datetime, profile: Profile) -> bool:
    local = now.astimezone(ZoneInfo(profile.timezone))
    start = profile.quiet_start
    end = profile.quiet_end
    minute = local.hour * 60 + local.minute
    start_m = start[0] * 60 + start[1]
    end_m = end[0] * 60 + end[1]
    if start_m == end_m:
        return False
    if start_m < end_m:
        return start_m <= minute < end_m
    return minute >= start_m or minute < end_m


def quiet_until(now: datetime, profile: Profile) -> datetime | None:
    if not in_quiet_hours(now, profile):
        return None
    local = now.astimezone(ZoneInfo(profile.timezone))
    end_h, end_m = profile.quiet_end
    candidate = local.replace(hour=end_h, minute=end_m, second=0, microsecond=0)
    if candidate <= local:
        candidate = candidate + timedelta(days=1)
    return candidate
