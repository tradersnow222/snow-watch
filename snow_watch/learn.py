"""Rider threshold nudges. Pure functions. No files and no network.

Rule, also stated in the README:

A snow-line nudge moves storm, week-out, and bluebird minimums by 0.5 inch,
and only if the last nudge was at least 7 days ago. Three or more "not useful"
or "poor" taps, and more of those than positive taps, raise the lines. Three
or more positive taps, and more of those than negative taps, lower the lines.
The offset stays within 2 inches of the preset. Rider-set thresholds are left
alone. The change is written into the profile with a sentence, and
undo-last-tuning puts the old offsets back.

Positive taps are useful true, or a next-morning rating of great. Negative taps
are useful false, or a rating of poor. A rating of ok does not vote.
"""

from __future__ import annotations

import copy
from datetime import datetime, timedelta

from snow_watch.calibration import BIAS_RULE, WEIGHT_RULE, calibrate
from snow_watch.thresholds import TUNING_KEYS

NUDGE_KEYS = ("storm_min_in", "week_out_min_in", "bluebird_min_in")
STEP_IN = 0.5
CAP_IN = 2.0
MIN_VOTES = 3
MIN_GAP = timedelta(days=7)

NUDGE_RULE = (
    "A snow-line nudge moves storm, week-out, and bluebird minimums by 0.5 inch, "
    "and only if the last nudge was at least 7 days ago. Three or more "
    '"not useful" or "poor" taps, and more of those than positive taps, raise '
    "the lines. Three or more positive taps, and more of those than negative taps, "
    "lower the lines. The offset stays within 2 inches of the preset. Rider-set "
    "thresholds are left alone. The change is written into the profile with a "
    "sentence, and undo-last-tuning puts the old offsets back."
)

RAISED = (
    "Raised the snow lines by 0.5 in. Run snow-watch undo-last-tuning to put them back."
)
LOWERED = (
    "Lowered the snow lines by 0.5 in. Run snow-watch undo-last-tuning to put them back."
)
UNDID = "Undid the last snow-line change."


class LearnError(Exception):
    pass


def _offset_num(value: float) -> float | int:
    number = round(float(value), 1)
    if abs(number - round(number)) < 1e-9:
        return int(round(number))
    return number


def votes(events: list[dict], since: datetime | None) -> tuple[int, int]:
    up = 0
    down = 0
    for event in events:
        kind = event.get("kind")
        if kind not in {"useful", "morning"}:
            continue
        at = datetime.fromisoformat(event["at"])
        if since is not None and at <= since:
            continue
        if kind == "useful":
            if event.get("useful") is True:
                up += 1
            elif event.get("useful") is False:
                down += 1
        elif event.get("rating") == "great":
            up += 1
        elif event.get("rating") == "poor":
            down += 1
    return up, down


def _since(learning: dict) -> datetime | None:
    tuned = learning.get("tuned_at")
    if not tuned:
        return None
    parsed = datetime.fromisoformat(tuned)
    if parsed.tzinfo is None:
        raise LearnError("learning.tuned_at must include a timezone.")
    return parsed


def propose_nudge(
    document: dict, events: list[dict], now: datetime
) -> tuple[dict, str | None, bool]:
    """Return a new profile document, the announcement, and whether it changed."""
    if now.tzinfo is None:
        raise LearnError("now must include a timezone.")
    learning = document.get("learning") or {}
    if learning.get("enabled") is False:
        return document, None, False
    since = _since(learning)
    if since is not None and now - since < MIN_GAP:
        return document, None, False
    up, down = votes(events, since)
    if down >= MIN_VOTES and down > up:
        step = STEP_IN
        announcement = RAISED
    elif up >= MIN_VOTES and up > down:
        step = -STEP_IN
        announcement = LOWERED
    else:
        return document, None, False
    tuning = document.get("tuning") or {}
    updated = copy.deepcopy(tuning)
    moved = False
    for key in NUDGE_KEYS:
        item = dict(updated.get(key) or {"offset_in": 0, "origin": "preset"})
        if item.get("origin") == "rider-set":
            continue
        nxt = _offset_num(max(-CAP_IN, min(CAP_IN, float(item.get("offset_in") or 0) + step)))
        if nxt == _offset_num(float(item.get("offset_in") or 0)):
            continue
        item["offset_in"] = nxt
        item["origin"] = "learned"
        updated[key] = item
        moved = True
    if not moved:
        return document, None, False
    out = copy.deepcopy(document)
    out["tuning"] = updated
    out["learning"] = {
        "enabled": True if learning.get("enabled") is not False else False,
        "tuned_at": now.isoformat(),
        "announcement": announcement,
        "undo": {
            "tuned_at": learning.get("tuned_at"),
            "announcement": learning.get("announcement"),
            "tuning": copy.deepcopy(tuning),
        },
    }
    for key in TUNING_KEYS:
        out["tuning"].setdefault(key, {"offset_in": 0, "origin": "preset"})
    return out, announcement, True


def undo_document(document: dict) -> dict:
    learning = document.get("learning") or {}
    undo = learning.get("undo")
    if not isinstance(undo, dict):
        raise LearnError("No tuning to undo.")
    out = copy.deepcopy(document)
    out["tuning"] = copy.deepcopy(undo.get("tuning") or {})
    out["learning"] = {
        "enabled": learning.get("enabled", True),
        "tuned_at": undo.get("tuned_at"),
        "announcement": UNDID if undo.get("tuning") else undo.get("announcement"),
        "undo": None,
    }
    if undo.get("tuning"):
        out["learning"]["announcement"] = UNDID
    return out


def explain_document(document: dict, events: list[dict], now: datetime) -> dict:
    calibration = calibrate(events)
    _unused, announcement, changed = propose_nudge(document, events, now)
    learning = document.get("learning") or {}
    return {
        "ok": True,
        "rules": [BIAS_RULE, WEIGHT_RULE, NUDGE_RULE],
        "learning_enabled": learning.get("enabled", True),
        "announcement": learning.get("announcement"),
        "would_announce": announcement if changed else None,
        "tuning": document.get("tuning") or {},
        "calibration": calibration.to_dict(),
    }
