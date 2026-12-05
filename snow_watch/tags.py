"""Forecast tags and the only shareable export of those values.

Every snow value carries source_id, lead_h, and shareable. OpenSnow is always
shareable false. export_values and export_entries drop those rows. The alert
JSON stays on the rider's machine and may still show an OpenSnow number there.
"""

from __future__ import annotations

from snow_watch.models import SourceForecast

PRIVATE = "opensnow"


def export_values(forecasts: list[SourceForecast]) -> list[dict]:
    """Snow totals that are safe to copy off the machine. OpenSnow is omitted."""
    rows = []
    for forecast in forecasts:
        if forecast.source_id == PRIVATE or not forecast.shareable:
            continue
        for stamp, point in forecast.hours.items():
            if point.snow_in is None or not point.shareable or point.source_id == PRIVATE:
                continue
            rows.append(
                {
                    "source_id": point.source_id,
                    "resort_id": forecast.resort_id,
                    "lead_h": point.lead_h,
                    "shareable": True,
                    "valid_at": stamp.isoformat(),
                    "snow_in": point.snow_in,
                }
            )
    return rows


def export_entries(entries: list[dict]) -> list[dict]:
    """Verification rows that are safe to copy off the machine."""
    exported = []
    for entry in entries:
        if entry.get("source_id") == PRIVATE or entry.get("shareable") is False:
            continue
        exported.append(dict(entry))
    return exported


def export_calibration(payload: dict) -> dict:
    """Drop OpenSnow bias rows from a calibration document."""
    biases = []
    for row in payload.get("biases") or []:
        if row.get("source_id") == PRIVATE or row.get("shareable") is False:
            continue
        biases.append(dict(row))
    weights = {
        source: weight
        for source, weight in (payload.get("weights") or {}).items()
        if source != PRIVATE
    }
    return {"biases": biases, "weights": weights}
