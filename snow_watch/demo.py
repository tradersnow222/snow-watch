"""Offline weather for --dry-run. Same storm on every watched mountain."""

from __future__ import annotations

from datetime import datetime, timedelta

from snow_watch.models import HourPoint, SourceForecast, WatchedMountain
from snow_watch.providers.nws import SOURCE as NWS
from snow_watch.providers.open_meteo import SOURCE as OM
from snow_watch.windows import utc_hour


def demo_forecasts(mountains: list[WatchedMountain], now: datetime) -> list[SourceForecast]:
    forecasts = []
    for mountain in mountains:
        forecasts.append(_series(mountain, now, OM))
        if mountain.resort.country == "US":
            forecasts.append(_series(mountain, now, NWS))
    return forecasts


def _series(mountain: WatchedMountain, now: datetime, meta: dict) -> SourceForecast:
    origin = utc_hour(now) - timedelta(hours=48)
    hours: dict[datetime, HourPoint] = {}
    level = mountain.resort.base_ft - 1500
    for index in range(120):
        stamp = origin + timedelta(hours=index)
        age = (stamp - utc_hour(now)).total_seconds() / 3600
        snow = 0.6 if 6 <= age < 30 else 0.0
        hours[stamp] = HourPoint(
            snow_in=snow,
            temp_f=22.0,
            precip_in=snow / 15 if snow else 0.0,
            rain_in=0.0,
            snow_level_ft=level,
            wind_mph=12.0,
            gust_mph=15.0,
            cloud_pct=95.0 if snow else 80.0,
        )
    return SourceForecast(
        source_id=meta["id"],
        resort_id=mountain.resort.id,
        hours=hours,
        attribution=meta["attribution"],
        url=meta["url"],
        license=meta["license"],
        source_name=meta["name"],
    )
