"""Fill learning and tuning provenance. Running it twice changes nothing."""

from __future__ import annotations

import copy

import yaml

from snow_watch.profile import ProfileError
from snow_watch.thresholds import OVERRIDE_KEYS, TUNING_KEYS

LEARNING_KEYS = ("enabled", "tuned_at", "announcement", "undo")
ORIGINS = {"preset", "learned", "rider-set"}


def resolve_document(raw: dict) -> dict:
    if not isinstance(raw, dict):
        raise ProfileError("Profile must be a YAML mapping.")
    out = copy.deepcopy(raw)
    out["learning"] = _learning(out.get("learning"))
    out["tuning"] = _tuning(out.get("tuning"))
    mountains = out.get("mountains")
    if not isinstance(mountains, list):
        raise ProfileError("mountains must list at least one resort.")
    out["mountains"] = [_mountain(item) for item in mountains]
    return out


def resolve_profile_text(text: str) -> tuple[str, bool]:
    raw = yaml.safe_load(text)
    resolved = resolve_document(raw)
    changed = raw != resolved
    dumped = yaml.safe_dump(resolved, sort_keys=False, allow_unicode=True)
    return dumped, changed


def _learning(raw: object) -> dict:
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ProfileError("learning must be a mapping.")
    extra = set(raw) - set(LEARNING_KEYS)
    if extra:
        raise ProfileError(f"Unknown learning fields: {', '.join(sorted(extra))}.")
    enabled = raw.get("enabled", True)
    if not isinstance(enabled, bool):
        raise ProfileError("learning.enabled must be true or false.")
    tuned = raw.get("tuned_at")
    announcement = raw.get("announcement")
    undo = raw.get("undo")
    if tuned is not None and not isinstance(tuned, str):
        raise ProfileError("learning.tuned_at must be an ISO time or null.")
    if announcement is not None and not isinstance(announcement, str):
        raise ProfileError("learning.announcement must be a string or null.")
    if undo is not None and not isinstance(undo, dict):
        raise ProfileError("learning.undo must be a mapping or null.")
    return {
        "enabled": enabled,
        "tuned_at": tuned,
        "announcement": announcement,
        "undo": copy.deepcopy(undo),
    }


def _number(value: object, label: str) -> float | int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ProfileError(f"{label} must be a number.")
    number = round(float(value), 4)
    if abs(number - round(number)) < 1e-9:
        return int(round(number))
    return number


def _tuning(raw: object) -> dict:
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ProfileError("tuning must be a mapping.")
    extra = set(raw) - set(TUNING_KEYS)
    if extra:
        raise ProfileError(f"Unknown tuning fields: {', '.join(sorted(extra))}.")
    out = {}
    for key in TUNING_KEYS:
        item = raw.get(key) or {}
        if not isinstance(item, dict):
            raise ProfileError(f"tuning.{key} must be a mapping.")
        unknown = set(item) - {"offset_in", "origin"}
        if unknown:
            raise ProfileError(f"Unknown tuning.{key} fields: {', '.join(sorted(unknown))}.")
        offset = _number(item.get("offset_in", 0), f"tuning.{key}.offset_in")
        origin = item.get("origin")
        if origin is None:
            origin = "learned" if offset not in {0, 0.0} else "preset"
        if origin not in ORIGINS:
            raise ProfileError("tuning origin must be preset, learned, or rider-set.")
        out[key] = {"offset_in": offset, "origin": origin}
    return out


def _mountain(raw: object) -> dict:
    if not isinstance(raw, dict):
        raise ProfileError("Each mountain must be a mapping.")
    out = copy.deepcopy(raw)
    thresholds = out.get("thresholds")
    if thresholds is None:
        return out
    if not isinstance(thresholds, dict):
        raise ProfileError("thresholds must be a mapping.")
    unknown = set(thresholds) - set(OVERRIDE_KEYS)
    if unknown:
        raise ProfileError(f"Unknown thresholds: {', '.join(sorted(unknown))}.")
    tagged = {}
    for key, value in thresholds.items():
        if isinstance(value, dict):
            extra = set(value) - {"value", "origin"}
            if extra:
                raise ProfileError(f"Unknown threshold fields on {key}.")
            origin = value.get("origin", "rider-set")
            if origin != "rider-set":
                raise ProfileError(f"{key} on a mountain must stay rider-set.")
            tagged[key] = {"value": _number(value.get("value"), key), "origin": "rider-set"}
        else:
            tagged[key] = {"value": _number(value, key), "origin": "rider-set"}
    out["thresholds"] = tagged
    return out
