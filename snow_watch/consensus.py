"""Blend source totals. Agreement raises confidence. A wide gap lowers it."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from statistics import median

from snow_watch.models import SourceForecast
from snow_watch.units import fmt_num, snow_to_display
from snow_watch.windows import member_snows, source_snow

SOURCE_LABELS = {
    "opensnow": "OpenSnow",
    "open_meteo": "Open-Meteo",
    "nws": "NWS",
}


@dataclass
class Consensus:
    snow_in: float | None
    by_source: dict[str, float]
    model_low_in: float | None
    model_high_in: float | None
    label: str
    score: float
    agree: bool | None
    note: str


def blend(forecasts: list[SourceForecast], start: datetime, end: datetime, units: str) -> Consensus:
    points: dict[str, float] = {}
    model_vals: list[float] = []
    for forecast in forecasts:
        if forecast.source_id == "opensnow":
            total = source_snow(forecast, start, end)
            if total is not None:
                points["opensnow"] = total
            continue
        if forecast.source_id == "open_meteo":
            members = member_snows(forecast, start, end)
            if members:
                model_vals.extend(members)
                points["open_meteo"] = sum(members) / len(members)
            else:
                total = source_snow(forecast, start, end)
                if total is not None:
                    points["open_meteo"] = total
                    model_vals.append(total)
            continue
        total = source_snow(forecast, start, end)
        if total is not None:
            points[forecast.source_id] = total
            if forecast.source_id == "nws":
                model_vals.append(total)
    if not points:
        return Consensus(None, {}, None, None, "none", 0.0, None, "no snowfall data")
    values = list(points.values())
    snow = float(median(values))
    label, score, agree = _label(values)
    if model_vals and max(model_vals) - min(model_vals) >= 5 and label == "high":
        label, score, agree = "medium", 0.6, False
    model_low = min(model_vals) if model_vals else None
    model_high = max(model_vals) if model_vals else None
    note = _note(points, model_vals, label, agree, units)
    return Consensus(snow, points, model_low, model_high, label, score, agree, note)


def _label(values: list[float]) -> tuple[str, float, bool | None]:
    if len(values) == 1:
        return "medium", 0.55, None
    spread = max(values) - min(values)
    mid = float(median(values))
    relative = spread / mid if mid >= 1 else spread
    if spread <= 2 or relative <= 0.25:
        return "high", 0.85, True
    if spread >= 5 or relative >= 0.5:
        return "low", 0.35, False
    return "medium", 0.6, False


def _note(
    points: dict[str, float], model_vals: list[float], label: str, agree: bool | None, units: str
) -> str:
    if len(points) == 1:
        source_id, inches = next(iter(points.items()))
        shown, unit = snow_to_display(inches, units)
        return f"only {SOURCE_LABELS.get(source_id, source_id)} reports {fmt_num(shown)} {unit}"
    parts = []
    if "opensnow" in points:
        shown, unit = snow_to_display(points["opensnow"], units)
        parts.append(f"OpenSnow {fmt_num(shown)} {unit}")
    if model_vals:
        parts.append(_model_span(model_vals, units))
    text = ", ".join(parts)
    if label == "low":
        text += ", low confidence"
    elif label == "medium" and agree is False:
        text += ", mixed confidence"
    return text


def _model_span(values: list[float], units: str) -> str:
    low, unit = snow_to_display(min(values), units)
    high, _ = snow_to_display(max(values), units)
    if fmt_num(low) == fmt_num(high):
        return f"models {fmt_num(low)} {unit}"
    return f"models {fmt_num(low)} to {fmt_num(high)} {unit}"
