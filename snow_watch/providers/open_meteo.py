"""Open-Meteo hourly forecast. Elevation is sent on the request. No API key."""

from __future__ import annotations

from datetime import datetime, timezone
from urllib.parse import urlencode

from snow_watch.http import OPEN_METEO_TTL_S, USER_AGENT, FetchError, FileCache, get_json
from snow_watch.models import HourPoint, Resort, SourceForecast
from snow_watch.units import lapse_f, m_to_ft

SOURCE = {
    "id": "open_meteo",
    "name": "Open-Meteo",
    "attribution": (
        "Weather data by Open-Meteo.com, averaged across models and converted for scoring"
    ),
    "url": "https://open-meteo.com/",
    "license": "CC BY 4.0",
}

MODELS = ("gfs_seamless", "ecmwf_ifs025", "gem_seamless")
HOURLY = (
    "snowfall,temperature_2m,rain,precipitation,freezing_level_height,"
    "cloud_cover,wind_speed_10m,wind_gusts_10m"
)


def build_url(resort: Resort, model: str) -> str:
    mid_m = int(round((resort.base_m + resort.summit_m) / 2))
    query = urlencode(
        {
            "latitude": f"{resort.lat:.4f}",
            "longitude": f"{resort.lon:.4f}",
            "elevation": mid_m,
            "hourly": HOURLY,
            "temperature_unit": "fahrenheit",
            "precipitation_unit": "inch",
            "wind_speed_unit": "mph",
            "timezone": "UTC",
            "forecast_days": 10,
            "past_days": 2,
            "models": model,
        }
    )
    return f"https://api.open-meteo.com/v1/forecast?{query}"


def parse_open_meteo(payload: dict, resort: Resort) -> dict[datetime, HourPoint]:
    hourly = payload.get("hourly") or {}
    times = hourly.get("time") or []
    units = payload.get("hourly_units") or {}
    from_ft = (
        m_to_ft(payload["elevation"]) if payload.get("elevation") is not None else resort.mid_ft
    )
    fz_unit = units.get("freezing_level_height", "ft")
    hours: dict[datetime, HourPoint] = {}
    for i, stamp in enumerate(times):
        ts = _stamp(stamp)
        temp = _at(hourly, "temperature_2m", i)
        if temp is not None:
            temp = lapse_f(temp, from_ft, resort.mid_ft)
        freezing = _at(hourly, "freezing_level_height", i)
        snow_level = None
        if freezing is not None:
            freezing_ft = freezing if fz_unit == "ft" else m_to_ft(freezing)
            # Snow reaches the ground about 1,000 ft below the freezing level.
            snow_level = freezing_ft - 1000.0
        hours[ts] = HourPoint(
            snow_in=_at(hourly, "snowfall", i),
            temp_f=temp,
            precip_in=_at(hourly, "precipitation", i),
            rain_in=_at(hourly, "rain", i),
            snow_level_ft=snow_level,
            wind_mph=_at(hourly, "wind_speed_10m", i),
            gust_mph=_at(hourly, "wind_gusts_10m", i),
            cloud_pct=_at(hourly, "cloud_cover", i),
        )
    return hours


def average_members(members: list[dict[datetime, HourPoint]]) -> dict[datetime, HourPoint]:
    keys = set().union(*(m.keys() for m in members)) if members else set()
    out: dict[datetime, HourPoint] = {}
    fields = (
        "snow_in",
        "temp_f",
        "precip_in",
        "rain_in",
        "snow_level_ft",
        "wind_mph",
        "gust_mph",
        "cloud_pct",
    )
    for ts in keys:
        point = HourPoint()
        for field in fields:
            vals = [
                getattr(member[ts], field)
                for member in members
                if ts in member and getattr(member[ts], field) is not None
            ]
            if vals:
                setattr(point, field, sum(vals) / len(vals))
        out[ts] = point
    return out


def fetch_open_meteo(resort: Resort, cache: FileCache, opener=None) -> SourceForecast:
    headers = {"User-Agent": USER_AGENT}
    kwargs = {"opener": opener} if opener is not None else {}
    members = []
    errors = []
    for model in MODELS:
        try:
            payload = get_json(build_url(resort, model), headers, cache, OPEN_METEO_TTL_S, **kwargs)
        except FetchError as exc:
            errors.append(f"{model}: {exc}")
            continue
        members.append(parse_open_meteo(payload, resort))
    if not members:
        raise FetchError(f"Open-Meteo failed for {resort.name}. {'; '.join(errors)}")
    return SourceForecast(
        source_id=SOURCE["id"],
        resort_id=resort.id,
        hours=average_members(members),
        members=members,
        attribution=SOURCE["attribution"],
        url=SOURCE["url"],
        license=SOURCE["license"],
        source_name=SOURCE["name"],
    )


def _stamp(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).replace(minute=0, second=0, microsecond=0)


def _at(hourly: dict, key: str, index: int) -> float | None:
    values = hourly.get(key)
    if not values or index >= len(values) or values[index] is None:
        return None
    return float(values[index])
