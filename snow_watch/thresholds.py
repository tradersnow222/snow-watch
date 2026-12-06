"""Style presets. Numbers are imperial. The profile layer converts rider units."""

from __future__ import annotations

from snow_watch.models import Thresholds

# Snow minimums are not a personal home-mountain ruleset. They are style starting points.
PRESETS: dict[str, dict] = {
    "groomers": {
        "storm_min_in": 3.0,
        "week_out_min_in": 4.0,
        "bluebird_min_in": 3.0,
        "min_slr": 8.0,
        "max_temp_f": 36.0,
        "max_wind_mph": 30.0,
        "max_cloud_pct": 40.0,
        "wind_blocks": True,
    },
    "park": {
        "storm_min_in": 6.0,
        "week_out_min_in": 8.0,
        "bluebird_min_in": 6.0,
        "min_slr": 10.0,
        "max_temp_f": 32.0,
        "max_wind_mph": 25.0,
        "max_cloud_pct": 35.0,
        "wind_blocks": True,
    },
    "trees": {
        "storm_min_in": 8.0,
        "week_out_min_in": 10.0,
        "bluebird_min_in": 8.0,
        "min_slr": 12.0,
        "max_temp_f": 30.0,
        "max_wind_mph": 45.0,
        "max_cloud_pct": 50.0,
        "wind_blocks": False,
    },
    "steeps": {
        "storm_min_in": 8.0,
        "week_out_min_in": 10.0,
        "bluebird_min_in": 8.0,
        "min_slr": 13.0,
        "max_temp_f": 28.0,
        "max_wind_mph": 35.0,
        "max_cloud_pct": 40.0,
        "wind_blocks": False,
    },
    "backcountry": {
        "storm_min_in": 10.0,
        "week_out_min_in": 12.0,
        "bluebird_min_in": 8.0,
        "min_slr": 11.0,
        "max_temp_f": 30.0,
        "max_wind_mph": 40.0,
        "max_cloud_pct": 45.0,
        "wind_blocks": False,
    },
    "powder": {
        "storm_min_in": 8.0,
        "week_out_min_in": 8.0,
        "bluebird_min_in": 6.0,
        "min_slr": 12.0,
        "max_temp_f": 32.0,
        "max_wind_mph": 35.0,
        "max_cloud_pct": 40.0,
        "wind_blocks": False,
    },
}

STYLES = tuple(PRESETS)

# Snow multiplier raises the bar. Wind multiplier raises the gust limit.
ABILITY = {
    "beginner": {"snow": 0.75, "wind": 0.8, "temp": 0.0},
    "intermediate": {"snow": 1.0, "wind": 1.0, "temp": 0.0},
    "advanced": {"snow": 1.1, "wind": 1.15, "temp": -1.0},
    "expert": {"snow": 1.25, "wind": 1.25, "temp": -2.0},
}

OVERRIDE_KEYS = {
    "min_new_snow": "storm_min_in",
    "week_out_min_snow": "week_out_min_in",
    "bluebird_min_snow": "bluebird_min_in",
    "min_slr": "min_slr",
    "max_temp": "max_temp_f",
    "max_wind": "max_wind_mph",
    "max_cloud_pct": "max_cloud_pct",
}

# Profile tuning records an origin for each of these. Learn only moves the snow lines.
TUNING_KEYS = (
    "storm_min_in",
    "week_out_min_in",
    "bluebird_min_in",
    "min_slr",
    "max_temp_f",
    "max_wind_mph",
    "max_cloud_pct",
)


def combine_styles(styles: list[str], ability: str) -> dict:
    """Lowest snow bar, strictest wind and temperature, backcountry if any style says so."""
    rows = [PRESETS[s] for s in styles]
    ability_row = ABILITY[ability]
    snow = min(r["storm_min_in"] for r in rows) * ability_row["snow"]
    week = min(r["week_out_min_in"] for r in rows) * ability_row["snow"]
    blue = min(r["bluebird_min_in"] for r in rows) * ability_row["snow"]
    weather_only = "backcountry" in styles
    wind_blocks = (not weather_only) and any(r["wind_blocks"] for r in rows)
    return {
        "storm_min_in": snow,
        "week_out_min_in": week,
        "bluebird_min_in": blue,
        "min_slr": max(r["min_slr"] for r in rows),
        "max_temp_f": min(r["max_temp_f"] for r in rows) + ability_row["temp"],
        "max_wind_mph": min(r["max_wind_mph"] for r in rows) * ability_row["wind"],
        "max_cloud_pct": min(r["max_cloud_pct"] for r in rows),
        "wind_blocks": wind_blocks,
        "weather_only": weather_only,
    }


def build_thresholds(
    styles: list[str],
    ability: str,
    overrides: dict,
    *,
    units: str,
    lead_time_hours: float,
    week_out_min_days: int,
    week_out_max_days: int,
    storm_hours: int,
) -> Thresholds:
    base = combine_styles(styles, ability)
    converted = _overrides_to_imperial(overrides, units)
    base.update(converted)
    # Week-out starts late enough to book travel, and not inside the 48 h storm window.
    lead_days = int((lead_time_hours + 23) // 24) if lead_time_hours > 0 else 0
    min_days = max(3, week_out_min_days, lead_days)
    return Thresholds(
        storm_min_in=float(base["storm_min_in"]),
        week_out_min_in=float(base["week_out_min_in"]),
        bluebird_min_in=float(base["bluebird_min_in"]),
        min_slr=float(base["min_slr"]),
        max_temp_f=float(base["max_temp_f"]),
        max_wind_mph=float(base["max_wind_mph"]),
        max_cloud_pct=float(base["max_cloud_pct"]),
        wind_blocks=bool(base["wind_blocks"]),
        weather_only=bool(base["weather_only"]),
        week_out_min_days=min_days,
        week_out_max_days=week_out_max_days,
        storm_hours=storm_hours,
    )


def _overrides_to_imperial(overrides: dict, units: str) -> dict:
    out = {}
    for key, raw in overrides.items():
        field = OVERRIDE_KEYS[key]
        value = float(raw)
        if units == "metric" and field in {"storm_min_in", "week_out_min_in", "bluebird_min_in"}:
            value = value / 2.54
        elif units == "metric" and field == "max_temp_f":
            value = value * 9 / 5 + 32
        elif units == "metric" and field == "max_wind_mph":
            value = value / 1.60934
        out[field] = value
    return out
