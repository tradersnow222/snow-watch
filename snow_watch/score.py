"""Turn a profile and forecasts into alert JSON. This module decides. The bot does not."""

from __future__ import annotations

import copy
from dataclasses import dataclass
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from snow_watch.calendar import day_name, is_busy
from snow_watch.consensus import Consensus, blend
from snow_watch.models import Profile, SourceForecast, WatchedMountain
from snow_watch.profile import in_quiet_hours, quiet_until
from snow_watch.units import (
    elev_to_display,
    fmt_num,
    snow_to_display,
    temp_to_display,
    wind_to_display,
)
from snow_watch.windows import Facts, assess, bluebird_days, merge_hours, storm_windows

SAFETY_TEXT = (
    "Weather only. This is not a go or no-go. "
    "Read the avalanche forecast before you leave the gate."
)
INCH_CHANGE = 3.0


@dataclass
class _Hit:
    kind: str
    start: datetime
    end: datetime
    ski_day: datetime
    consensus: Consensus
    facts: Facts
    threshold_in: float
    updated_from: float | None = None
    replace_key: str | None = None
    fizzle_key: str | None = None
    prior_snow_in: float | None = None


def build_result(
    profile: Profile,
    forecasts: list[SourceForecast],
    notes: list[dict],
    gaps: list[str],
    state: dict,
    now: datetime,
    calibration=None,
) -> tuple[dict, dict]:
    new_state = copy.deepcopy(state)
    quiet = in_quiet_hours(now, profile)
    alerts = []
    mountains = []
    by_resort: dict[str, list[SourceForecast]] = {}
    for forecast in forecasts:
        by_resort.setdefault(forecast.resort_id, []).append(forecast)
    for mountain in profile.mountains:
        sources = by_resort.get(mountain.resort.id, [])
        hits, status = _mountain_hits(
            mountain, sources, new_state, now, profile.units, calibration
        )
        if hits:
            status = "alert"
        site = mountain.resort.snotel
        mountains.append(
            {
                "id": mountain.resort.id,
                "name": mountain.resort.name,
                "status": status,
                "snotel": {
                    "station_id": site.station_id,
                    "distance_km": site.distance_km,
                    "elevation_diff_m": site.elevation_diff_m,
                    "valid": site.valid,
                },
            }
        )
        if status == "no_data":
            gaps.append(f"No snowfall data for {mountain.resort.name}.")
        for hit in hits:
            alerts.append(_alert(profile, mountain, hit, sources, now, deliver_now=not quiet))
            if not quiet:
                _commit(new_state, mountain, hit, now)
    _prune(new_state, now)
    deliver = bool(alerts) and not quiet
    if alerts and quiet:
        reason = "quiet_hours"
    elif alerts:
        reason = "alert"
    else:
        reason = "nothing_due"
    result = {
        "ok": True,
        "schema_version": 1,
        "generated_at": now.isoformat(),
        "rider": profile.name,
        "sport": profile.sport,
        "styles": profile.styles,
        "units": profile.units,
        "deliver": deliver,
        "reason": reason,
        "hold_until": quiet_until(now, profile).isoformat() if quiet and alerts else None,
        "alerts": alerts,
        "mountains": mountains,
        "opensnow_notes": notes,
        "attribution": _attribution(forecasts),
        "data_gaps": gaps,
    }
    return result, new_state


def _mountain_hits(
    mountain, sources, state, now, units, calibration=None
) -> tuple[list[_Hit], str]:
    thresholds = mountain.thresholds
    merged = merge_hours(sources)
    hits: list[_Hit] = []
    storm_status = "no_data"
    storm = _best_storm(mountain, sources, merged, now, units, calibration)
    if storm is not None:
        snow, start, end, consensus, facts = storm
        blocked = _blocked(facts, thresholds, sources, start, end, mountain.resort.base_ft)
        gust = _gust(facts, storm=True)
        wind_risk = gust is not None and gust > thresholds.max_wind_mph
        if snow < thresholds.storm_min_in:
            storm_status = "below_threshold"
        elif blocked:
            storm_status = "failed_quality"
        elif wind_risk and thresholds.wind_blocks:
            storm_status = "wind_hold"
        else:
            hits.append(
                _Hit("storm_48h", start, end, end, consensus, facts, thresholds.storm_min_in)
            )
            storm_status = "alert"
    week = _best_week(mountain, sources, merged, now, units, calibration)
    if week is not None:
        start, end, consensus, facts = week
        hits.append(_Hit("week_out", start, end, end, consensus, facts, thresholds.week_out_min_in))
    blue = _bluebird(mountain, sources, merged, now, units, calibration)
    if blue is not None:
        hits.append(blue)
    kept, used = _dedupe(hits, state, mountain.resort.id)
    kept.extend(_fizzles(mountain, sources, state, used, now, units, calibration))
    if kept:
        return kept, "alert"
    return [], storm_status


def _best_storm(mountain, sources, merged, now, units, calibration=None):
    best = None
    for start, end in storm_windows(now, mountain.thresholds.storm_hours):
        consensus = blend(sources, start, end, units, calibration)
        if consensus.snow_in is None:
            continue
        if best is None or consensus.snow_in > best[0]:
            facts = assess(merged, start, end, mountain.resort.base_ft, mountain.resort.timezone)
            best = (consensus.snow_in, start, end, consensus, facts)
    return best


def _best_week(mountain, sources, merged, now, units, calibration=None):
    tz = ZoneInfo(mountain.resort.timezone)
    local_date = now.astimezone(tz).date()
    best = None
    thresholds = mountain.thresholds
    for offset in range(thresholds.week_out_min_days, thresholds.week_out_max_days + 1):
        day = local_date + timedelta(days=offset)
        end = datetime(day.year, day.month, day.day, 6, tzinfo=tz)
        start = end - timedelta(hours=24)
        if end <= now + timedelta(hours=48):
            continue
        consensus = blend(sources, start, end, units, calibration)
        if consensus.snow_in is None or consensus.snow_in < thresholds.week_out_min_in:
            continue
        facts = assess(merged, start, end, mountain.resort.base_ft, mountain.resort.timezone)
        if _blocked(facts, thresholds, sources, start, end, mountain.resort.base_ft):
            continue
        gust = _gust(facts)
        if gust is not None and gust > thresholds.max_wind_mph and thresholds.wind_blocks:
            continue
        if best is None or consensus.snow_in > best[2].snow_in:
            best = (start, end, consensus, facts)
    return best


def _bluebird(mountain, sources, merged, now, units, calibration=None) -> _Hit | None:
    thresholds = mountain.thresholds
    tz = mountain.resort.timezone
    for morning in bluebird_days(now, tz):
        prior_start = morning - timedelta(hours=48)
        prior = blend(sources, prior_start, morning, units, calibration)
        if prior.snow_in is None or prior.snow_in < thresholds.bluebird_min_in:
            continue
        prior_facts = assess(merged, prior_start, morning, mountain.resort.base_ft, tz)
        if prior_facts.rain_risk or _level_above_base(
            sources, prior_start, morning, mountain.resort.base_ft
        ):
            continue
        day_start = morning.replace(hour=8)
        day_end = morning.replace(hour=16)
        facts = assess(merged, day_start, day_end, mountain.resort.base_ft, tz)
        if facts.daytime_cloud_pct is None or facts.daytime_cloud_pct > thresholds.max_cloud_pct:
            continue
        if facts.daytime_snow_in is None or facts.daytime_snow_in >= 1:
            continue
        gust = facts.daytime_gust_mph if facts.daytime_gust_mph is not None else facts.max_gust_mph
        if gust is not None and gust > thresholds.max_wind_mph and thresholds.wind_blocks:
            continue
        temp_cap = min(thresholds.max_temp_f + 8, 45)
        if facts.daytime_max_temp_f is not None and facts.daytime_max_temp_f > temp_cap:
            continue
        return _Hit(
            "bluebird",
            day_start,
            day_end,
            morning,
            prior,
            facts,
            thresholds.bluebird_min_in,
            prior_snow_in=prior.snow_in,
        )
    return None


def _blocked(facts: Facts, thresholds, sources, start, end, base_ft: float) -> list[str]:
    reasons = []
    if facts.rain_risk or _level_above_base(sources, start, end, base_ft):
        reasons.append("freezing level or rain reaches the base")
    if facts.max_temp_f is not None and facts.max_temp_f > thresholds.max_temp_f:
        reasons.append("mid-mountain temperature is above the rider line")
    if facts.slr is not None and facts.slr < thresholds.min_slr:
        reasons.append("snow-to-liquid ratio is below the rider line")
    return reasons


def _level_above_base(sources, start, end, base_ft: float) -> bool:
    for forecast in sources:
        for period in forecast.periods:
            if period.snow_level_ft is None:
                continue
            if period.end <= start or period.start >= end:
                continue
            if period.snow_level_ft > base_ft:
                return True
    return False


def _gust(facts: Facts, *, storm: bool = False) -> float | None:
    # A storm wind hold uses the max gust in the scored window, overnight included.
    if storm and facts.max_gust_mph is not None:
        return facts.max_gust_mph
    if facts.daytime_gust_mph is not None:
        return facts.daytime_gust_mph
    return facts.max_gust_mph


def _dedupe(hits: list[_Hit], state: dict, resort_id: str) -> tuple[list[_Hit], set[str]]:
    kept = []
    used: set[str] = set()
    for hit in hits:
        key, prior = _overlap_prior(state, resort_id, hit.kind, hit.start, hit.end)
        if prior is not None:
            used.add(key)
            previous = prior.get("snow_in") or 0
            current = hit.consensus.snow_in or 0
            if abs(current - previous) < INCH_CHANGE:
                continue
            hit.updated_from = previous
            hit.replace_key = key
        kept.append(hit)
    return kept, used


def _fizzles(mountain, sources, state, used: set[str], now, units, calibration=None) -> list[_Hit]:
    found = []
    for key, rec in state["sent"].items():
        if rec.get("resort_id") != mountain.resort.id or key in used or rec.get("fizzle_noted"):
            continue
        if rec.get("type") not in {"week_out", "storm_48h"}:
            continue
        end = datetime.fromisoformat(rec["window_end"])
        start = datetime.fromisoformat(rec["window_start"])
        if end <= now:
            continue
        consensus = blend(sources, start, end, units, calibration)
        if consensus.snow_in is None:
            continue
        shrunk = consensus.snow_in <= rec["snow_in"] * 0.6
        if consensus.snow_in < rec["threshold_in"] and shrunk:
            facts = assess(
                merge_hours(sources), start, end, mountain.resort.base_ft, mountain.resort.timezone
            )
            hit = _Hit("fizzle", start, end, end, consensus, facts, rec["threshold_in"])
            hit.fizzle_key = key
            hit.updated_from = rec["snow_in"]
            hit.kind = "fizzle"
            found.append(hit)
    return found


def _overlap_prior(state, resort_id, kind, start, end):
    stored_kind = kind
    for key, rec in state["sent"].items():
        if rec.get("resort_id") != resort_id or rec.get("type") != stored_kind:
            continue
        if rec.get("fizzle_noted"):
            continue
        prev_start = datetime.fromisoformat(rec["window_start"])
        prev_end = datetime.fromisoformat(rec["window_end"])
        overlap = min(end, prev_end) - max(start, prev_start)
        if overlap >= timedelta(hours=12):
            return key, rec
    return None, None


def _commit(state: dict, mountain: WatchedMountain, hit: _Hit, now: datetime) -> None:
    if hit.kind == "fizzle" and hit.fizzle_key:
        if hit.fizzle_key in state["sent"]:
            state["sent"][hit.fizzle_key]["fizzle_noted"] = True
        return
    key = hit.replace_key or f"{mountain.resort.id}|{hit.kind}|{hit.end.isoformat()}"
    state["sent"][key] = {
        "resort_id": mountain.resort.id,
        "type": hit.kind,
        "window_start": hit.start.isoformat(),
        "window_end": hit.end.isoformat(),
        "snow_in": hit.consensus.snow_in,
        "threshold_in": hit.threshold_in,
        "prior_snow_in": hit.prior_snow_in,
        "sent_at": now.isoformat(),
        "fizzle_noted": False,
    }


def _prune(state: dict, now: datetime) -> None:
    keep = {}
    for key, rec in state["sent"].items():
        end = datetime.fromisoformat(rec["window_end"])
        if end >= now - timedelta(days=10):
            keep[key] = rec
    state["sent"] = keep


def _alert(
    profile: Profile,
    mountain: WatchedMountain,
    hit: _Hit,
    sources: list[SourceForecast],
    now: datetime,
    deliver_now: bool,
) -> dict:
    units = profile.units
    snow, snow_unit = snow_to_display(hit.consensus.snow_in, units)
    temp, temp_unit = temp_to_display(hit.facts.max_temp_f, units)
    gust = _gust(hit.facts, storm=hit.kind == "storm_48h")
    wind, wind_unit = wind_to_display(gust, units)
    level, level_unit = elev_to_display(hit.facts.max_snow_level_ft, units)
    ski_day = hit.ski_day.astimezone(ZoneInfo(mountain.resort.timezone)).date()
    lead_ok = _enough_lead(hit, mountain, now)
    wind_risk = gust is not None and gust > mountain.thresholds.max_wind_mph
    by_source = {
        source_id: snow_to_display(inches, units)[0]
        for source_id, inches in hit.consensus.by_source.items()
    }
    model_low = snow_to_display(hit.consensus.model_low_in, units)[0]
    model_high = snow_to_display(hit.consensus.model_high_in, units)[0]
    safety = None
    if mountain.thresholds.weather_only:
        center = mountain.resort.avalanche_center
        safety = {
            "decision": None,
            "statement": SAFETY_TEXT,
            "avalanche_center": {"name": center["name"], "url": center["url"]},
        }
    return {
        "id": f"{mountain.resort.id}|{hit.kind}|{ski_day.isoformat()}",
        "type": hit.kind,
        "mountain_id": mountain.resort.id,
        "mountain_name": mountain.resort.name,
        "due": True,
        "deliver_now": deliver_now,
        "confidence": hit.consensus.label,
        "confidence_score": round(hit.consensus.score, 2),
        "enough_lead_time": lead_ok,
        "window": {"start": hit.start.isoformat(), "end": hit.end.isoformat()},
        "consensus": {
            "agree": hit.consensus.agree,
            "snow": snow,
            "median": snow_to_display(hit.consensus.median_in, units)[0],
            "snow_unit": snow_unit,
            "by_source": by_source,
            "model_low": model_low,
            "model_high": model_high,
            "note": hit.consensus.note,
            "low": snow_to_display(hit.consensus.low_in, units)[0],
            "high": snow_to_display(hit.consensus.high_in, units)[0],
            "confidence": hit.consensus.label,
            "sources": _terms(hit.consensus, units),
        },
        "factors": {
            "new_snow": snow,
            "snow_unit": snow_unit,
            "slr": None if hit.facts.slr is None else round(hit.facts.slr, 1),
            "max_temp": temp,
            "temp_unit": temp_unit,
            "snow_level": level,
            "elevation_unit": level_unit,
            "rain_risk": hit.facts.rain_risk
            or _level_above_base(sources, hit.start, hit.end, mountain.resort.base_ft),
            "max_wind": wind,
            "wind_unit": wind_unit,
            "wind_hold_risk": wind_risk,
            "day_of_week": day_name(ski_day),
            "likely_busy": is_busy(ski_day),
        },
        "why": _why(profile, mountain, hit, ski_day, lead_ok, sources, now),
        "safety": safety,
        "sources": _sources(sources, hit.consensus.by_source),
    }


def _terms(consensus: Consensus, units: str) -> list[dict]:
    rows = []
    for term in consensus.terms or []:
        raw, _unit = snow_to_display(term.raw_in, units)
        corrected, _unit = snow_to_display(term.corrected_in, units)
        rows.append(
            {
                "source_id": term.source_id,
                "raw": raw,
                "bias_corrected": corrected,
                "weight": round(term.weight, 4),
                "lead_h": None if term.lead_h is None else round(term.lead_h, 1),
                "shareable": term.shareable,
            }
        )
    return rows


def _enough_lead(hit: _Hit, mountain: WatchedMountain, now: datetime) -> bool:
    if hit.kind == "week_out":
        return True
    remaining_h = (hit.end - now).total_seconds() / 3600
    return remaining_h >= mountain.lead_time_hours


def _why(profile, mountain, hit: _Hit, ski_day, lead_ok: bool, sources, now: datetime) -> list[str]:
    units = profile.units
    lines = []
    threshold, unit = snow_to_display(hit.threshold_in, units)
    snow, _ = snow_to_display(hit.consensus.snow_in, units)
    if hit.kind == "storm_48h":
        lines.append(
            f"48 h new snow consensus {fmt_num(snow)} {unit}"
            f" (threshold {fmt_num(threshold)} {unit})"
        )
    elif hit.kind == "week_out":
        days_out = (ski_day - now.astimezone(ZoneInfo(mountain.resort.timezone)).date()).days
        lines.append(f"Week-out outlook for {ski_day.isoformat()} ({days_out} days out)")
        lines.append(f"consensus {fmt_num(snow)} {unit} (threshold {fmt_num(threshold)} {unit})")
    elif hit.kind == "bluebird":
        prior, _ = snow_to_display(hit.prior_snow_in, units)
        lines.append(
            f"Bluebird day on {ski_day.isoformat()} after {fmt_num(prior)} {unit} of new snow"
        )
        if hit.facts.daytime_cloud_pct is not None:
            lines.append(f"daytime cloud cover about {hit.facts.daytime_cloud_pct:.0f} percent")
    elif hit.kind == "fizzle":
        old, _ = snow_to_display(hit.updated_from, units)
        label = "week-out" if hit.fizzle_key and "week_out" in hit.fizzle_key else "48 h"
        lines.append(
            f"The {label} heads-up for {mountain.resort.name} on {ski_day.isoformat()} fell apart"
        )
        lines.append(
            f"It was {fmt_num(old)} {unit} and the latest consensus is {fmt_num(snow)} {unit}"
        )
    if hit.consensus.note:
        lines.append(hit.consensus.note)
    if hit.facts.slr is not None and hit.kind in {"storm_48h", "week_out"}:
        lines.append(f"snow-to-liquid ratio {hit.facts.slr:.0f} to 1")
    if hit.facts.max_temp_f is not None and hit.kind in {"storm_48h", "week_out"}:
        shown, temp_unit = temp_to_display(hit.facts.max_temp_f, units)
        lines.append(f"mid-mountain high {fmt_num(shown)} {temp_unit}")
    if hit.facts.snow_to_base is True and hit.kind in {"storm_48h", "week_out"}:
        lines.append("snow level stays below the base")
    if hit.facts.ends_colder is False and hit.kind == "storm_48h":
        lines.append("temperature rises through the storm")
    gust = _gust(hit.facts, storm=hit.kind == "storm_48h")
    if gust is not None and hit.kind != "fizzle":
        shown, wind_unit = wind_to_display(gust, units)
        lines.append(f"gusts about {fmt_num(shown)} {wind_unit}")
    if is_busy(ski_day):
        lines.append(f"{day_name(ski_day)}, weekend or holiday, likely busy")
    else:
        lines.append(f"{day_name(ski_day)}, weekday")
    if hit.updated_from is not None and hit.kind != "fizzle":
        old, _ = snow_to_display(hit.updated_from, units)
        lines.append(f"updated from {fmt_num(old)} {unit}")
    if not lead_ok:
        lines.append(
            f"travel lead time is {fmt_num(mountain.lead_time_hours)} hours, "
            "so this is short notice"
        )
    if hit.kind == "week_out" and lead_ok:
        lines.append("there is enough lead time to book travel")
        block = _block_line(_open_blocks(sources), units)
        if block:
            lines.append(block)
    if mountain.thresholds.weather_only:
        center = mountain.resort.avalanche_center
        lines.append(SAFETY_TEXT)
        lines.append(f"Avalanche forecast: {center['name']} {center['url']}")
    return lines


def _open_blocks(sources: list[SourceForecast]) -> dict:
    blocks: dict = {}
    for forecast in sources:
        if forecast.source_id == "opensnow":
            blocks.update(forecast.blocks)
    return blocks


def _block_line(blocks: dict, units: str) -> str | None:
    chunk = blocks.get("days_1_to_5") or blocks.get("d1_5") or {}
    if not isinstance(chunk, dict) or chunk.get("snow_in") is None:
        return None
    shown, unit = snow_to_display(float(chunk["snow_in"]), units)
    return f"OpenSnow multi-day total, context only: next 5 days {fmt_num(shown)} {unit}"


def _attribution(forecasts: list[SourceForecast]) -> list[dict]:
    return _sources(forecasts, {item.source_id: True for item in forecasts})


def _sources(forecasts: list[SourceForecast], used: dict) -> list[dict]:
    seen = []
    for forecast in forecasts:
        if forecast.source_id not in used or forecast.source_id in {item["id"] for item in seen}:
            continue
        seen.append(
            {
                "id": forecast.source_id,
                "name": forecast.source_name,
                "attribution": forecast.attribution,
                "url": forecast.url,
                "license": forecast.license,
            }
        )
    return seen
