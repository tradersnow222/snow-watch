"""Blend source totals. Agreement raises confidence. A wide gap lowers it.

The decision total is the weighted sum of each source's bias-corrected snow.
The raw median stays on the result for context and does not fire an alert.
"""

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
class SourceTerm:
    source_id: str
    raw_in: float
    bias_in: float
    corrected_in: float
    weight: float
    lead_h: float
    shareable: bool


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
    low_in: float | None = None
    high_in: float | None = None
    terms: list[SourceTerm] | None = None
    median_in: float | None = None


def blend(
    forecasts: list[SourceForecast],
    start: datetime,
    end: datetime,
    units: str,
    calibration=None,
) -> Consensus:
    points: dict[str, float] = {}
    leads: dict[str, float] = {}
    shareable: dict[str, bool] = {}
    model_vals: list[float] = []
    for forecast in forecasts:
        if forecast.source_id == "opensnow":
            total = source_snow(forecast, start, end)
            if total is not None:
                points["opensnow"] = total
                _remember(forecast, start, leads, shareable)
            continue
        if forecast.source_id == "open_meteo":
            members = member_snows(forecast, start, end)
            if members:
                model_vals.extend(members)
                primary = source_snow(forecast, start, end)
                # Top/base files score the skiing series stored on hours.
                # Model runs keep the member mean when hours is not one of them.
                matched = primary is not None and any(
                    abs(primary - item) <= 1e-6 for item in members
                )
                if matched:
                    points["open_meteo"] = primary
                else:
                    points["open_meteo"] = sum(members) / len(members)
                _remember(forecast, start, leads, shareable)
            else:
                total = source_snow(forecast, start, end)
                if total is not None:
                    points["open_meteo"] = total
                    model_vals.append(total)
                    _remember(forecast, start, leads, shareable)
            continue
        total = source_snow(forecast, start, end)
        if total is not None:
            points[forecast.source_id] = total
            _remember(forecast, start, leads, shareable)
            if forecast.source_id == "nws":
                model_vals.append(total)
    if not points:
        return Consensus(
            None, {}, None, None, "none", 0.0, None, "no snowfall data", None, None, []
        )
    values = list(points.values())
    raw_median = float(median(values))
    label, score, agree = _label(values)
    if model_vals and max(model_vals) - min(model_vals) >= 5 and label == "high":
        label, score, agree = "medium", 0.6, False
    model_low = min(model_vals) if model_vals else None
    model_high = max(model_vals) if model_vals else None
    note = _note(points, model_vals, label, agree, units)
    terms = _terms(points, leads, shareable, forecasts, calibration)
    # Reuse the terms blend() already builds. Do not score the raw median.
    decision = sum(term.weight * term.corrected_in for term in terms) if terms else None
    corrected = [term.corrected_in for term in terms]
    low_in = min(corrected) if corrected else None
    high_in = max(corrected) if corrected else None
    return Consensus(
        decision,
        points,
        model_low,
        model_high,
        label,
        score,
        agree,
        note,
        low_in,
        high_in,
        terms,
        raw_median,
    )


def _remember(forecast: SourceForecast, start: datetime, leads: dict, shareable: dict) -> None:
    issued = forecast.issued_at
    lead = 0.0 if issued is None else (start - issued).total_seconds() / 3600
    leads[forecast.source_id] = lead
    shareable[forecast.source_id] = forecast.source_id != "opensnow" and forecast.shareable


def _terms(points, leads, shareable, forecasts, calibration) -> list[SourceTerm]:
    resort_id = forecasts[0].resort_id if forecasts else ""
    raw_weights = []
    order = sorted(points, key=lambda source: (SOURCE_ORDER.get(source, 9), source))
    for source_id in order:
        if calibration is None:
            raw_weights.append(1.0)
        else:
            raw_weights.append(float(calibration.raw_weight(source_id)))
    total = sum(raw_weights) or 1.0
    terms = []
    for source_id, raw_weight in zip(order, raw_weights, strict=True):
        lead = leads.get(source_id, 0.0)
        if calibration is None:
            bias = 0.0
        else:
            bias = float(calibration.bias_in(resort_id, source_id, lead))
        raw = points[source_id]
        terms.append(
            SourceTerm(
                source_id=source_id,
                raw_in=raw,
                bias_in=bias,
                corrected_in=raw - bias,
                weight=raw_weight / total,
                lead_h=lead,
                shareable=shareable.get(source_id, source_id != "opensnow"),
            )
        )
    return terms


SOURCE_ORDER = {"opensnow": 0, "open_meteo": 1, "nws": 2}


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
