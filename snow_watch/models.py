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

    @property
    def base_ft(self) -> float:
        return self.base_m * 3.28084

    @property
    def summit_ft(self) -> float:
        return self.summit_m * 3.28084

    @property
    def mid_ft(self) -> float:
        return (self.base_ft + self.summit_ft) / 2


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
