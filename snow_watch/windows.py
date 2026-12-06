"""Hourly windows and the weather facts inside them."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from snow_watch.models import HourPoint, Period, SourceForecast


@dataclass
class Facts:
    snow_in: float | None
    precip_in: float | None
    rain_in: float
    slr: float | None
    slr_suspect: bool
    max_temp_f: float | None
    max_snow_level_ft: float | None
    rain_risk: bool
    snow_to_base: bool | None
    max_wind_mph: float | None
    max_gust_mph: float | None
    mean_cloud_pct: float | None
    ends_colder: bool | None
    daytime_snow_in: float | None
    daytime_cloud_pct: float | None
    daytime_gust_mph: float | None
    daytime_max_temp_f: float | None


def utc_hour(stamp: datetime) -> datetime:
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp.astimezone(timezone.utc).replace(minute=0, second=0, microsecond=0)


def iter_hours(start: datetime, end: datetime) -> list[datetime]:
    hours = []
    cursor = utc_hour(start)
    stop = utc_hour(end)
    while cursor < stop:
        hours.append(cursor)
        cursor += timedelta(hours=1)
    return hours


def coverage_total(
    hours: dict[datetime, HourPoint], start: datetime, end: datetime, field: str
) -> float | None:
    slots = iter_hours(start, end)
    if not slots:
        return None
    present = []
    for ts in slots:
        point = hours.get(ts)
        value = getattr(point, field) if point else None
        if value is not None:
            present.append(value)
    if len(present) < max(1, int(0.7 * len(slots))):
        return None
    if field in {"snow_in", "precip_in", "rain_in"}:
        # Missing hours inside a mostly complete window count as zero.
        return sum(present)
    if field in {"temp_f", "snow_level_ft", "wind_mph", "gust_mph"}:
        return max(present)
    return sum(present) / len(present)


def period_snow(periods: list[Period], start: datetime, end: datetime) -> float | None:
    total = 0.0
    saw = False
    for period in periods:
        overlap = _overlap_hours(period.start, period.end, start, end)
        if overlap <= 0:
            continue
        if period.snow_in is None:
            if overlap >= 6:
                return None
            continue
        length = max((period.end - period.start).total_seconds() / 3600, 1)
        total += period.snow_in * (overlap / length)
        saw = True
    return total if saw else None


def source_snow(forecast: SourceForecast, start: datetime, end: datetime) -> float | None:
    if forecast.periods:
        return period_snow(forecast.periods, start, end)
    if forecast.hours:
        return coverage_total(forecast.hours, start, end, "snow_in")
    return None


def member_snows(forecast: SourceForecast, start: datetime, end: datetime) -> list[float]:
    totals = []
    for member in forecast.members:
        total = coverage_total(member, start, end, "snow_in")
        if total is not None:
            totals.append(total)
    return totals


def merge_hours(forecasts: list[SourceForecast]) -> dict[datetime, HourPoint]:
    """NWS wins a field when it has a value. Open-Meteo fills the gaps."""
    rank = {"nws": 2, "open_meteo": 1}
    merged: dict[datetime, HourPoint] = {}
    origin: dict[tuple[datetime, str], int] = {}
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
    ordered = sorted(forecasts, key=lambda item: rank.get(item.source_id, 0))
    for forecast in ordered:
        if forecast.source_id == "opensnow":
            continue
        weight = rank.get(forecast.source_id, 0)
        for ts, point in forecast.hours.items():
            current = merged.setdefault(ts, HourPoint())
            for field in fields:
                value = getattr(point, field)
                if value is None:
                    continue
                if origin.get((ts, field), -1) <= weight:
                    setattr(current, field, value)
                    origin[(ts, field)] = weight
    return merged


def assess(
    hours: dict[datetime, HourPoint], start: datetime, end: datetime, base_ft: float, tz: str
) -> Facts:
    slots = iter_hours(start, end)
    snows = []
    temps = []
    precips = []
    rains = []
    levels = []
    winds = []
    gusts = []
    clouds = []
    timed_temps = []
    for ts in slots:
        point = hours.get(ts)
        if point is None:
            continue
        if point.snow_in is not None:
            snows.append((ts, point.snow_in))
        if point.temp_f is not None:
            temps.append(point.temp_f)
            timed_temps.append((ts, point.temp_f))
        if point.precip_in is not None:
            precips.append(point.precip_in)
        if point.rain_in is not None:
            rains.append(point.rain_in)
        if point.snow_level_ft is not None and (point.snow_in or 0) >= 0.1:
            levels.append(point.snow_level_ft)
        if point.wind_mph is not None:
            winds.append(point.wind_mph)
        if point.gust_mph is not None:
            gusts.append(point.gust_mph)
        if point.cloud_pct is not None:
            clouds.append(point.cloud_pct)
    snow = sum(v for _, v in snows) if snows else None
    precip = sum(precips) if precips else None
    rain = sum(rains) if rains else 0.0
    slr = None
    suspect = False
    if snow is not None and precip is not None and precip >= 0.05 and snow > 0:
        raw = snow / precip
        if raw < 2 or raw > 40:
            suspect = True
        else:
            slr = raw
    max_level = max(levels) if levels else None
    snow_to_base = None if max_level is None else max_level <= base_ft
    rain_risk = rain >= 0.10 or snow_to_base is False
    day_slots = [ts for ts in slots if _local_hour(ts, tz) in range(8, 16)]
    return Facts(
        snow_in=snow,
        precip_in=precip,
        rain_in=rain,
        slr=slr,
        slr_suspect=suspect,
        max_temp_f=max(temps) if temps else None,
        max_snow_level_ft=max_level,
        rain_risk=rain_risk,
        snow_to_base=snow_to_base,
        max_wind_mph=max(winds) if winds else None,
        max_gust_mph=max(gusts) if gusts else None,
        mean_cloud_pct=(sum(clouds) / len(clouds)) if clouds else None,
        ends_colder=_ends_colder(timed_temps, snows),
        daytime_snow_in=_sum_field(hours, day_slots, "snow_in"),
        daytime_cloud_pct=_mean_field(hours, day_slots, "cloud_pct"),
        daytime_gust_mph=_max_field(hours, day_slots, "gust_mph"),
        daytime_max_temp_f=_max_field(hours, day_slots, "temp_f"),
    )


def storm_windows(now: datetime, length_hours: int) -> list[tuple[datetime, datetime]]:
    start = utc_hour(now)
    windows = []
    for offset in range(0, 25, 6):
        begin = start + timedelta(hours=offset)
        windows.append((begin, begin + timedelta(hours=length_hours)))
    return windows


def weekout_window(day_start: datetime) -> tuple[datetime, datetime]:
    """24 h ending at 06:00 local on the target morning."""
    end = day_start
    return end - timedelta(hours=24), end


def bluebird_days(now: datetime, tz: str) -> list[datetime]:
    """06:00 local on today (while the day is still open) and on tomorrow."""
    from zoneinfo import ZoneInfo

    local = now.astimezone(ZoneInfo(tz))
    days = []
    if local.hour < 15:
        days.append(local.replace(hour=6, minute=0, second=0, microsecond=0))
    tomorrow = (local + timedelta(days=1)).replace(hour=6, minute=0, second=0, microsecond=0)
    days.append(tomorrow)
    return days


def _ends_colder(
    temps: list[tuple[datetime, float]], snows: list[tuple[datetime, float]]
) -> bool | None:
    snowy = [ts for ts, amount in snows if amount >= 0.1]
    if len(snowy) < 6 or len(temps) < 6:
        return None
    span = [temp for ts, temp in temps if snowy[0] <= ts <= snowy[-1]]
    if len(span) < 6:
        return None
    third = max(1, len(span) // 3)
    return sum(span[-third:]) / third <= sum(span[:third]) / third


def _overlap_hours(a0: datetime, a1: datetime, b0: datetime, b1: datetime) -> float:
    start = max(a0, b0)
    end = min(a1, b1)
    return max(0.0, (end - start).total_seconds() / 3600)


def _local_hour(ts: datetime, tz: str) -> int:
    from zoneinfo import ZoneInfo

    return ts.astimezone(ZoneInfo(tz)).hour


def _sum_field(hours, slots, field) -> float | None:
    vals = []
    for ts in slots:
        point = hours.get(ts)
        if point is not None and getattr(point, field) is not None:
            vals.append(getattr(point, field))
    if not vals:
        return None
    return sum(vals)


def _mean_field(hours, slots, field) -> float | None:
    total = _sum_field(hours, slots, field)
    count = sum(
        1 for ts in slots if hours.get(ts) is not None and getattr(hours.get(ts), field) is not None
    )
    if total is None or not count:
        return None
    return total / count


def _max_field(hours, slots, field) -> float | None:
    vals = [
        getattr(hours[ts], field)
        for ts in slots
        if hours.get(ts) is not None and getattr(hours[ts], field) is not None
    ]
    return max(vals) if vals else None
