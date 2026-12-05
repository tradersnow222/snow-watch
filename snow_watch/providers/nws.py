"""National Weather Service grid parser. US only. Public domain data."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

from snow_watch.http import NWS_TTL_S, USER_AGENT, FetchError, FileCache, get_json
from snow_watch.models import HourPoint, Resort, SourceForecast
from snow_watch.units import c_to_f, kmh_to_mph, lapse_f, m_to_ft, mm_to_in

SOURCE = {
    "id": "nws",
    "name": "National Weather Service",
    "attribution": "Forecasts from the National Weather Service, api.weather.gov",
    "url": "https://www.weather.gov/",
    "license": "US government work, public domain",
}

_DURATION = re.compile(r"P(?:(\d+)D)?(?:T(?:(\d+)H)?)?")


def parse_nws_grid(properties: dict, resort: Resort) -> dict[datetime, HourPoint]:
    """Expand NWS validTime blocks into hourly values adjusted to mid-mountain."""
    if "properties" in properties and "snowfallAmount" not in properties:
        properties = properties["properties"]
    grid_m = (properties.get("elevation") or {}).get("value")
    grid_ft = m_to_ft(grid_m) if isinstance(grid_m, (int, float)) else resort.mid_ft
    snow = _expand(properties.get("snowfallAmount"), spread=True, conv=mm_to_in)
    qpf = _expand(properties.get("quantitativePrecipitation"), spread=True, conv=mm_to_in)
    temp = _expand(properties.get("temperature"), spread=False, conv=c_to_f)
    level = _expand(properties.get("snowLevel"), spread=False, conv=m_to_ft)
    wind = _expand(properties.get("windSpeed"), spread=False, conv=kmh_to_mph)
    gust = _expand(properties.get("windGust"), spread=False, conv=kmh_to_mph)
    sky = _expand(properties.get("skyCover"), spread=False, conv=lambda x: x)
    hours: dict[datetime, HourPoint] = {}
    keys = set(snow) | set(temp) | set(qpf) | set(level) | set(wind) | set(gust) | set(sky)
    for ts in keys:
        temp_f = temp.get(ts)
        if temp_f is not None:
            temp_f = lapse_f(temp_f, grid_ft, resort.mid_ft)
        snow_level = level.get(ts)
        qpf_in = qpf.get(ts)
        rain = None
        if qpf_in is not None and snow_level is not None:
            rain = qpf_in if snow_level > resort.base_ft else 0.0
        hours[ts] = HourPoint(
            snow_in=snow.get(ts),
            temp_f=temp_f,
            precip_in=qpf_in,
            rain_in=rain,
            snow_level_ft=snow_level,
            wind_mph=wind.get(ts),
            gust_mph=gust.get(ts),
            cloud_pct=sky.get(ts),
        )
    return hours


def _expand(block: dict | None, spread: bool, conv) -> dict[datetime, float]:
    out: dict[datetime, float] = {}
    if not block:
        return out
    for item in block.get("values") or []:
        raw = item.get("value")
        if raw is None:
            continue
        valid = item.get("validTime") or ""
        if "/" not in valid:
            continue
        start_s, duration = valid.split("/", 1)
        count = _hours(duration)
        start = (
            datetime.fromisoformat(start_s)
            .astimezone(timezone.utc)
            .replace(minute=0, second=0, microsecond=0)
        )
        value = conv(float(raw))
        for i in range(count):
            hour = start + timedelta(hours=i)
            out[hour] = (value / count) if spread else value
    return out


def _hours(duration: str) -> int:
    match = _DURATION.match(duration)
    if not match:
        return 1
    days = int(match.group(1) or 0)
    hours = int(match.group(2) or 0)
    return max(days * 24 + hours, 1)


def fetch_nws(resort: Resort, cache: FileCache, opener=None) -> SourceForecast:
    if resort.country != "US":
        raise FetchError(f"NWS does not cover {resort.name}. It is outside the United States.")
    headers = {"User-Agent": USER_AGENT, "Accept": "application/geo+json"}
    points_url = f"https://api.weather.gov/points/{resort.lat:.4f},{resort.lon:.4f}"
    kwargs = {"opener": opener} if opener is not None else {}
    points = get_json(points_url, headers, cache, NWS_TTL_S, **kwargs)
    grid_url = points["properties"]["forecastGridData"]
    grid = get_json(grid_url, headers, cache, NWS_TTL_S, **kwargs)
    return _forecast(resort.id, parse_nws_grid(grid, resort))


def _forecast(resort_id: str, hours: dict[datetime, HourPoint]) -> SourceForecast:
    return SourceForecast(
        source_id=SOURCE["id"],
        resort_id=resort_id,
        hours=hours,
        attribution=SOURCE["attribution"],
        url=SOURCE["url"],
        license=SOURCE["license"],
        source_name=SOURCE["name"],
    )
