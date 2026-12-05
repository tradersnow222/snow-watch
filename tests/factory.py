"""Build in-memory forecasts for scorer tests."""

from datetime import datetime, timedelta

from snow_watch.models import HourPoint, Period, SourceForecast
from snow_watch.providers.nws import SOURCE as NWS
from snow_watch.providers.open_meteo import SOURCE as OM
from snow_watch.providers.opensnow import SOURCE as OS
from snow_watch.windows import iter_hours, utc_hour

META = {"open_meteo": OM, "nws": NWS, "opensnow": OS}


def series(
    start: datetime,
    hours: int,
    *,
    snow: float = 0.0,
    temp: float = 22.0,
    gust: float = 12.0,
    wind: float = 10.0,
    cloud: float = 40.0,
    level: float = 500.0,
    rain: float = 0.0,
    events: list[tuple[datetime, datetime, float]] | None = None,
) -> dict[datetime, HourPoint]:
    rates: dict[datetime, float] = {}
    for ev_start, ev_end, total in events or []:
        slots = iter_hours(ev_start, ev_end)
        if not slots:
            continue
        rate = total / len(slots)
        for stamp in slots:
            rates[stamp] = rates.get(stamp, 0.0) + rate
    origin = utc_hour(start)
    out = {}
    for index in range(hours):
        stamp = origin + timedelta(hours=index)
        amount = rates.get(stamp, snow)
        out[stamp] = HourPoint(
            snow_in=amount,
            temp_f=temp,
            precip_in=(amount / 15.0) if amount else 0.0,
            rain_in=rain,
            snow_level_ft=level,
            wind_mph=wind,
            gust_mph=gust,
            cloud_pct=cloud,
        )
    return out


def forecast(
    source_id: str,
    resort_id: str,
    hours: dict[datetime, HourPoint] | None = None,
    periods: list[Period] | None = None,
    members: list[dict[datetime, HourPoint]] | None = None,
    blocks: dict | None = None,
) -> SourceForecast:
    meta = META[source_id]
    return SourceForecast(
        source_id=source_id,
        resort_id=resort_id,
        hours=hours or {},
        periods=periods or [],
        members=members or [],
        blocks=blocks or {},
        attribution=meta["attribution"],
        url=meta["url"],
        license=meta["license"],
        source_name=meta["name"],
    )
