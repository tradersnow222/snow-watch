"""Shared forecast types. Hour keys are timezone-aware UTC."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime


@dataclass
class HourPoint:
    snow_in: float | None = None
    temp_f: float | None = None
    precip_in: float | None = None
    rain_in: float | None = None
    snow_level_ft: float | None = None
    wind_mph: float | None = None
    gust_mph: float | None = None
    cloud_pct: float | None = None
    source_id: str = ""
    lead_h: float | None = None
    shareable: bool = True


@dataclass
class Period:
    start: datetime
    end: datetime
    snow_in: float | None = None
    snow_min_in: float | None = None
    snow_max_in: float | None = None
    snow_level_ft: float | None = None
    temp_f: float | None = None
    wind_mph: float | None = None
    source_id: str = ""
    lead_h: float | None = None
    shareable: bool = True


@dataclass
class SourceForecast:
    source_id: str
    resort_id: str
    hours: dict[datetime, HourPoint] = field(default_factory=dict)
    periods: list[Period] = field(default_factory=list)
    members: list[dict[datetime, HourPoint]] = field(default_factory=list)
    blocks: dict = field(default_factory=dict)
    attribution: str = ""
    url: str = ""
    license: str = ""
    source_name: str = ""
    issued_at: datetime | None = None
    shareable: bool = field(init=False, default=True)

    def __post_init__(self) -> None:
        # OpenSnow is never shareable, even if a caller tries to mark it so.
        self.shareable = self.source_id != "opensnow"
        issued = self.issued_at or _earliest(self)
        self.issued_at = issued
        _tag_points(self.hours, self.source_id, self.shareable, issued)
        for period in self.periods:
            _tag_period(period, self.source_id, self.shareable, issued)
        for member in self.members:
            _tag_points(member, self.source_id, self.shareable, issued)


@dataclass
class SnotelSite:
    """Nearest NRCS station. valid is null when none is near."""

    station_id: str | None
    distance_km: float | None
    elevation_diff_m: int | None
    valid: bool | None


@dataclass
class Resort:
    id: str
    name: str
    aliases: list[str]
    lat: float
    lon: float
    base_m: int
    summit_m: int
    timezone: str
    country: str
    region: str
    opensnow_slug: str | None
    avalanche_center: dict
    snotel: SnotelSite

    @property
    def base_ft(self) -> float:
        return self.base_m * 3.28084

    @property
    def summit_ft(self) -> float:
        return self.summit_m * 3.28084

    @property
    def mid_ft(self) -> float:
        return (self.base_ft + self.summit_ft) / 2


def _earliest(forecast: SourceForecast) -> datetime | None:
    stamps: list[datetime] = list(forecast.hours)
    for member in forecast.members:
        stamps.extend(member)
    stamps.extend(period.start for period in forecast.periods)
    if not stamps:
        return None
    return min(stamps)


def _lead(valid_at: datetime, issued_at: datetime | None) -> float | None:
    if issued_at is None:
        return None
    return (valid_at - issued_at).total_seconds() / 3600


def _tag_points(hours: dict, source_id: str, shareable: bool, issued_at: datetime | None) -> None:
    for stamp, point in hours.items():
        point.source_id = source_id
        point.shareable = shareable
        point.lead_h = _lead(stamp, issued_at)


def _tag_period(
    period: Period, source_id: str, shareable: bool, issued_at: datetime | None
) -> None:
    period.source_id = source_id
    period.shareable = shareable
    period.lead_h = _lead(period.start, issued_at)


@dataclass(frozen=True)
class Thresholds:
    storm_min_in: float
    week_out_min_in: float
    bluebird_min_in: float
    min_slr: float
    max_temp_f: float
    max_wind_mph: float
    max_cloud_pct: float
    wind_blocks: bool
    weather_only: bool
    week_out_min_days: int
    week_out_max_days: int
    storm_hours: int


@dataclass
class WatchedMountain:
    resort: Resort
    travel_mode: str
    lead_time_hours: float
    thresholds: Thresholds
    opensnow_slug: str | None


@dataclass
class TuningValue:
    offset_in: float
    origin: str


@dataclass
class Learning:
    enabled: bool
    tuned_at: str | None
    announcement: str | None
    undo: dict | None


@dataclass
class Profile:
    name: str | None
    sport: str
    styles: list[str]
    ability: str
    units: str
    timezone: str
    has_opensnow: bool
    quiet_start: tuple[int, int]
    quiet_end: tuple[int, int]
    mountains: list[WatchedMountain]
    learning: Learning
    tuning: dict[str, TuningValue]
