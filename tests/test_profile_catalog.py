from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from snow_watch.catalog import load_catalog
from snow_watch.profile import ProfileError, in_quiet_hours, load_profile, quiet_until

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples" / "riders"


@pytest.fixture
def catalog():
    catalog, _meta = load_catalog()
    return catalog


def test_catalog_license_and_shape(catalog):
    _catalog, meta = load_catalog()
    assert "ODbL" in meta["license"]
    assert "not a copy" in meta["license"]
    ids = [resort.id for resort in catalog.resorts]
    assert len(ids) == len(set(ids))
    assert len(ids) >= 20
    for resort in catalog.resorts:
        assert 24 <= resort.lat <= 70
        assert -170 <= resort.lon <= -50
        assert resort.summit_m > resort.base_m
        ZoneInfo(resort.timezone)
        assert resort.avalanche_center["url"].startswith("https://")
        site = resort.snotel
        assert site.valid in {True, False, None}
        if site.valid is None:
            assert site.station_id is None
        else:
            assert site.station_id.endswith(":SNTL")
            assert site.distance_km <= 15
    assert catalog.get("brighton").snotel.station_id == "366:UT:SNTL"
    assert catalog.get("brighton").snotel.valid is True
    assert catalog.get("whistler-blackcomb").snotel.valid is None
    assert catalog.get("killington").snotel.valid is None


def test_resolve_aliases(catalog):
    assert catalog.resolve("stevens pass").id == "stevens-pass"
    assert catalog.resolve("Mt. Baker").id == "mount-baker"
    assert catalog.resolve("mount-baker").id == "mount-baker"
    with pytest.raises(Exception, match="No resort"):
        catalog.resolve("Not A Real Hill")


def test_example_riders_load(catalog):
    park = load_profile(EXAMPLES / "park_snowboarder.yaml", catalog)
    groom = load_profile(EXAMPLES / "groomer_cruiser.yaml", catalog)
    back = load_profile(EXAMPLES / "backcountry_skier.yaml", catalog)
    assert park.sport == "snowboard"
    assert park.mountains[0].resort.id == "brighton"
    assert groom.mountains[0].thresholds.storm_min_in < park.mountains[0].thresholds.storm_min_in
    assert back.mountains[0].thresholds.weather_only
    assert back.mountains[0].thresholds.storm_min_in > park.mountains[0].thresholds.storm_min_in
    assert park.mountains[0].thresholds.wind_blocks
    assert not back.mountains[0].thresholds.wind_blocks
    assert "nwac.us" in back.mountains[0].resort.avalanche_center["url"]


def test_threshold_override_and_metric(catalog, tmp_path):
    path = tmp_path / "rider.yaml"
    path.write_text(
        """
sport: ski
styles: [park]
ability: intermediate
units: metric
timezone: America/Denver
has_opensnow: false
quiet_hours:
  start: "21:00"
  end: "07:00"
mountains:
  - id: brighton
    travel: {mode: drive, lead_time_hours: 2}
    thresholds:
      min_new_snow: 10
"""
    )
    profile = load_profile(path, catalog)
    # 10 cm is about 3.9 inches, under the park preset of 6 inches.
    assert profile.mountains[0].thresholds.storm_min_in == pytest.approx(10 / 2.54)


def test_profile_rejects_unknown_fields(catalog, tmp_path):
    path = tmp_path / "bad.yaml"
    path.write_text(
        """
sport: ski
styles: [powder]
ability: intermediate
timezone: America/Denver
has_opensnow: false
quiet_hours: {start: "21:00", end: "07:00"}
favorite_color: blue
mountains:
  - name: Brighton
    travel: {mode: drive, lead_time_hours: 1}
"""
    )
    with pytest.raises(ProfileError, match="Unknown profile fields"):
        load_profile(path, catalog)


def test_quiet_hours_wrap_midnight():
    class Dummy:
        timezone = "America/Denver"
        quiet_start = (21, 0)
        quiet_end = (7, 0)

    evening = datetime(2026, 12, 7, 22, 0, tzinfo=ZoneInfo("America/Denver"))
    morning = datetime(2026, 12, 8, 6, 30, tzinfo=ZoneInfo("America/Denver"))
    noon = datetime(2026, 12, 7, 12, 0, tzinfo=ZoneInfo("America/Denver"))
    assert in_quiet_hours(evening, Dummy)
    assert in_quiet_hours(morning, Dummy)
    assert not in_quiet_hours(noon, Dummy)
    assert quiet_until(evening, Dummy).hour == 7
    assert quiet_until(evening, Dummy).day == 8
    assert quiet_until(morning, Dummy).hour == 7
    assert quiet_until(morning, Dummy).day == 8
    assert quiet_until(noon, Dummy) is None
