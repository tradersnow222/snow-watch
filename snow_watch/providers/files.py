"""Read forecast files the bot already has. No network."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from snow_watch.catalog import Catalog
from snow_watch.models import HourPoint, Resort, SourceForecast
from snow_watch.providers.nws import SOURCE as NWS_SOURCE
from snow_watch.providers.nws import parse_nws_grid
from snow_watch.providers.open_meteo import SOURCE as OM_SOURCE
from snow_watch.providers.open_meteo import average_members, parse_open_meteo


class ForecastFileError(Exception):
    pass


def load_model_file(path: Path | str, catalog: Catalog) -> list[SourceForecast]:
    payload = json.loads(Path(path).read_text())
    if not isinstance(payload, dict):
        raise ForecastFileError("Forecast file must be a JSON object.")
    if payload.get("format") == "snow-watch-hourly-v1":
        return _hourly_v1(payload, catalog)
    if _is_om_bundle(payload):
        return _om_bundle(payload, catalog)
    if "hourly" in payload and isinstance(payload.get("hourly"), dict):
        raise ForecastFileError(
            "A single Open-Meteo response needs a resort id. Use the hourly v1 format."
        )
    if _is_nws_bundle(payload):
        return _nws_bundle(payload, catalog)
    if "snowfallAmount" in payload:
        raise ForecastFileError("A single NWS grid needs a resort id. Use the hourly v1 format.")
    raise ForecastFileError(
        "Unrecognized forecast file. Expected hourly v1, an Open-Meteo bundle, or an NWS bundle."
    )


def _hourly_v1(payload: dict, catalog: Catalog) -> list[SourceForecast]:
    source = payload.get("source")
    if source not in {"open_meteo", "nws"}:
        raise ForecastFileError("hourly v1 source must be open_meteo or nws.")
    meta = OM_SOURCE if source == "open_meteo" else NWS_SOURCE
    out = []
    for series in payload.get("series") or []:
        resort = catalog.get(series["resort_id"])
        if resort is None:
            raise ForecastFileError(f"Unknown resort id '{series.get('resort_id')}'.")
        out.append(_series_forecast(series, resort, meta))
    return out


def _series_forecast(series: dict, resort: Resort, meta: dict) -> SourceForecast:
    start = datetime.fromisoformat(series["start"])
    if start.tzinfo is None:
        start = start.replace(tzinfo=timezone.utc)
    length = _length(series)
    hours: dict[datetime, HourPoint] = {}
    for i in range(length):
        ts = (
            (start + timedelta(hours=i))
            .astimezone(timezone.utc)
            .replace(minute=0, second=0, microsecond=0)
        )
        hours[ts] = HourPoint(
            snow_in=_at(series, "snow_in", i),
            temp_f=_at(series, "temp_f", i),
            precip_in=_at(series, "precip_in", i),
            rain_in=_at(series, "rain_in", i),
            snow_level_ft=_at(series, "snow_level_ft", i),
            wind_mph=_at(series, "wind_mph", i),
            gust_mph=_at(series, "gust_mph", i),
            cloud_pct=_at(series, "cloud_pct", i),
        )
    return SourceForecast(
        source_id=meta["id"],
        resort_id=resort.id,
        hours=hours,
        attribution=meta["attribution"],
        url=meta["url"],
        license=meta["license"],
        source_name=meta["name"],
    )


def _om_bundle(payload: dict, catalog: Catalog) -> list[SourceForecast]:
    grouped: dict[str, dict[str, dict]] = {}
    for key, value in payload.items():
        if not isinstance(value, dict) or "hourly" not in value:
            continue
        name, _, which = key.partition("|")
        grouped.setdefault(name, {})[which or "top"] = value
    out = []
    for name, parts in grouped.items():
        resort = catalog.resolve(name)
        chosen = parts.get("top") or parts.get("base") or next(iter(parts.values()))
        members = [parse_open_meteo(item, resort) for item in parts.values()]
        # Top is the skiing elevation when both exist. Members stay for spread.
        primary = parse_open_meteo(chosen, resort)
        if len(members) > 1:
            primary = average_members(members)
        out.append(
            SourceForecast(
                source_id=OM_SOURCE["id"],
                resort_id=resort.id,
                hours=primary,
                members=members,
                attribution=OM_SOURCE["attribution"],
                url=OM_SOURCE["url"],
                license=OM_SOURCE["license"],
                source_name=OM_SOURCE["name"],
            )
        )
    return out


def _nws_bundle(payload: dict, catalog: Catalog) -> list[SourceForecast]:
    out = []
    for name, grid in payload.items():
        if not isinstance(grid, dict) or "snowfallAmount" not in grid:
            continue
        resort = catalog.resolve(name)
        out.append(
            SourceForecast(
                source_id=NWS_SOURCE["id"],
                resort_id=resort.id,
                hours=parse_nws_grid(grid, resort),
                attribution=NWS_SOURCE["attribution"],
                url=NWS_SOURCE["url"],
                license=NWS_SOURCE["license"],
                source_name=NWS_SOURCE["name"],
            )
        )
    return out


def _is_om_bundle(payload: dict) -> bool:
    return any(isinstance(k, str) and "|" in k and isinstance(v, dict) for k, v in payload.items())


def _is_nws_bundle(payload: dict) -> bool:
    return any(isinstance(v, dict) and "snowfallAmount" in v for v in payload.values())


def _length(series: dict) -> int:
    for key in ("snow_in", "temp_f", "precip_in", "cloud_pct", "wind_mph"):
        values = series.get(key)
        if isinstance(values, list):
            return len(values)
    raise ForecastFileError(f"{series.get('resort_id')} series has no hourly arrays.")


def _at(series: dict, key: str, index: int) -> float | None:
    values = series.get(key)
    if not isinstance(values, list) or index >= len(values) or values[index] is None:
        return None
    return float(values[index])
