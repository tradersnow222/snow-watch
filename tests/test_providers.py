import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from snow_watch.catalog import load_catalog
from snow_watch.consensus import blend
from snow_watch.engine import _opensnow
from snow_watch.http import FileCache, get_json
from snow_watch.profile import load_profile
from snow_watch.providers.files import load_model_file
from snow_watch.providers.nws import parse_nws_grid
from snow_watch.providers.open_meteo import build_url, parse_open_meteo
from snow_watch.providers.opensnow import (
    DAILY_SNOW_REGION_LABELS,
    OpenSnowError,
    _catalog_region_code,
    load_opensnow_text,
)
from snow_watch.providers.snotel import fetch_snotel

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = Path(__file__).resolve().parent / "fixtures"


@pytest.fixture
def catalog():
    catalog, _meta = load_catalog()
    return catalog


def test_open_meteo_url_is_elevation_aware_and_has_no_key(catalog):
    resort = catalog.resolve("Brighton")
    url = build_url(resort, "gfs_seamless")
    assert "elevation=" in url
    assert "api_key" not in url
    assert "apikey" not in url
    mid = int(round((resort.base_m + resort.summit_m) / 2))
    assert f"elevation={mid}" in url


def test_open_meteo_freezing_level_is_feet_and_lapsed(catalog):
    resort = catalog.resolve("Brighton")
    payload = {
        "elevation": 0,
        "hourly_units": {"freezing_level_height": "ft"},
        "hourly": {
            "time": ["2026-12-07T19:00"],
            "snowfall": [1.0],
            "temperature_2m": [40.0],
            "rain": [0.0],
            "precipitation": [0.1],
            "freezing_level_height": [4000.0],
            "cloud_cover": [10],
            "wind_speed_10m": [5],
            "wind_gusts_10m": [8],
        },
    }
    point = parse_open_meteo(payload, resort)[datetime(2026, 12, 7, 19, tzinfo=timezone.utc)]
    assert point.snow_level_ft == pytest.approx(3000)
    # Grid at sea level, mid-mountain is colder.
    assert point.temp_f < 40


def test_nws_spreads_snow_and_converts_units(catalog):
    resort = catalog.resolve("Mount Baker")
    grid_m = resort.mid_ft / 3.28084
    props = {
        "elevation": {"value": grid_m},
        "snowfallAmount": {
            "values": [{"validTime": "2026-12-07T19:00:00+00:00/PT2H", "value": 25.4}]
        },
        "temperature": {"values": [{"validTime": "2026-12-07T19:00:00+00:00/PT2H", "value": -5}]},
        "snowLevel": {"values": [{"validTime": "2026-12-07T19:00:00+00:00/PT2H", "value": 1000}]},
    }
    hours = parse_nws_grid(props, resort)
    assert hours[datetime(2026, 12, 7, 19, tzinfo=timezone.utc)].snow_in == pytest.approx(0.5)
    assert hours[datetime(2026, 12, 7, 20, tzinfo=timezone.utc)].snow_in == pytest.approx(0.5)
    assert hours[datetime(2026, 12, 7, 19, tzinfo=timezone.utc)].snow_level_ft == pytest.approx(
        3280.84, rel=0.01
    )


def test_real_open_meteo_sample_parses(catalog):
    sample = FIXTURES / "om_sample.json"
    forecasts = load_model_file(sample, catalog)
    baker = next(item for item in forecasts if item.resort_id == "mount-baker")
    snow = [point.snow_in for point in baker.hours.values() if point.snow_in]
    levels = [point.snow_level_ft for point in baker.hours.values() if point.snow_level_ft]
    assert max(snow) > 0
    assert any(1000 < level < 15000 for level in levels)


def test_open_meteo_scores_top_series_when_base_is_present(catalog):
    forecasts = load_model_file(FIXTURES / "om_sample.json", catalog)
    baker = next(item for item in forecasts if item.resort_id == "mount-baker")
    stamp = datetime(2026, 12, 8, 15, tzinfo=timezone.utc)
    assert baker.hours[stamp].snow_in == pytest.approx(1.626)
    member_snow = sorted(member[stamp].snow_in for member in baker.members)
    assert member_snow == pytest.approx([0.0, 1.626])
    scored = blend([baker], stamp, stamp + timedelta(hours=1), "imperial")
    assert scored.snow_in == pytest.approx(1.626)
    assert scored.model_low_in == pytest.approx(0.0)
    assert scored.model_high_in == pytest.approx(1.626)


def test_real_nws_sample_parses(catalog):
    sample = FIXTURES / "nws_sample.json"
    forecasts = load_model_file(sample, catalog)
    baker = next(item for item in forecasts if item.resort_id == "mount-baker")
    temps = [point.temp_f for point in baker.hours.values() if point.temp_f is not None]
    snow = [point.snow_in or 0 for point in baker.hours.values()]
    assert max(snow) > 0
    assert min(temps) > -40
    assert max(temps) < 80


def test_daily_snow_email_parser():
    text = (FIXTURES / "daily_snow_email.txt").read_text()
    now = datetime(2026, 12, 7, 12, tzinfo=timezone.utc)
    locations, notes, gaps = load_opensnow_text(text, now)
    assert gaps == []
    brighton = next(item for item in locations if item["name"] == "Brighton")
    period = brighton["periods"][0]
    assert period["snow_in"] == pytest.approx(10)
    assert period["snow_min_in"] == 8
    assert period["snow_max_in"] == 12
    assert period["snow_level_ft"] == 7500
    assert period["start"].hour == 16
    assert notes[0]["author"] == "Riley Chen"
    assert notes[0]["region"] == "Wasatch"
    assert "Cottonwoods" in notes[0]["summary"]
    assert "test fixture" not in notes[0]["summary"].lower()
    plain = "Brighton: 8 to 12 inches\n"
    again, _notes, _gaps = load_opensnow_text(plain, now)
    assert again[0]["periods"][0]["snow_in"] == pytest.approx(10)


def test_mount_baker_night_window_uses_pacific_time(catalog, tmp_path):
    """Cascades Thursday night opens at 16:00 Pacific, not 16:00 Denver (15:00 Pacific)."""
    now = datetime(2026, 12, 7, 12, tzinfo=timezone.utc)
    email = tmp_path / "cascades.txt"
    email.write_text(
        "From: Daily Snow <snow@example.test>\n"
        "Subject: Daily Snow: Cascades - December 7, 2026\n"
        "Date: Mon, 07 Dec 2026 12:12:00 +0000\n"
        "Content-Type: text/plain; charset=utf-8\n"
        "\n"
        "Cascades Daily Snow\n"
        "By Sam Lee\n"
        "Posted December 7, 2026 at 4:12 AM PT\n"
        "\n"
        "A storm reaches the Cascades Thursday night.\n"
        "\n"
        'Mount Baker: 12-18"\n'
        "\n"
        "This message is an original snow-watch test fixture.\n"
    )
    profile_path = tmp_path / "rider.yaml"
    profile_path.write_text(
        "name: Baker sample\n"
        "sport: ski\n"
        "styles:\n"
        "  - powder\n"
        "ability: intermediate\n"
        "units: imperial\n"
        "timezone: America/Denver\n"
        "has_opensnow: true\n"
        "quiet_hours:\n"
        '  start: "21:00"\n'
        '  end: "07:00"\n'
        "mountains:\n"
        "  - name: Mount Baker\n"
        "    travel:\n"
        "      mode: drive\n"
        "      lead_time_hours: 4\n"
    )
    profile = load_profile(profile_path, catalog)
    locations, _notes, gaps = _opensnow(email, profile, catalog, now)
    assert gaps == []
    start = locations[0]["periods"][0]["start"]
    end = locations[0]["periods"][0]["end"]
    pacific = ZoneInfo("America/Los_Angeles")
    assert locations[0]["_resort_id"] == "mount-baker"
    assert start == datetime(2026, 12, 10, 16, tzinfo=pacific)
    assert end - start == timedelta(hours=16)
    assert start.astimezone(ZoneInfo("America/Denver")).hour == 17

    missed, _notes, _gaps = load_opensnow_text(
        "Thursday night.\nMystery Hill: 5-9\"\n", now, catalog
    )
    fallback = missed[0]["periods"][0]["start"]
    assert fallback.tzinfo == ZoneInfo("America/Denver")
    assert fallback.hour == 16

    regional = (
        "Subject: Daily Snow: WA - December 7, 2026\n"
        "Date: Mon, 07 Dec 2026 12:00:00 +0000\n"
        "\n"
        "Thursday night brings snow.\n"
        "\n"
        'Unknown Peak: 3-6"\n'
    )
    region_locs, _notes, _gaps = load_opensnow_text(regional, now, catalog)
    assert region_locs[0]["periods"][0]["start"] == datetime(2026, 12, 10, 16, tzinfo=pacific)


def _region_email(label: str) -> str:
    return (
        f"Subject: Daily Snow: {label} - December 7, 2026\n"
        "Date: Mon, 07 Dec 2026 12:00:00 +0000\n"
        "\n"
        "Thursday night brings snow.\n"
        "\n"
        'Unknown Peak: 3-6"\n'
    )


@pytest.mark.parametrize("label,code", sorted(DAILY_SNOW_REGION_LABELS.items()))
def test_daily_snow_region_label_uses_catalog_zone(catalog, label, code):
    """An unknown place still uses the catalog region's zone for that Daily Snow label."""
    now = datetime(2026, 12, 7, 12, tzinfo=timezone.utc)
    shown = label.title()
    zones = {resort.timezone for resort in catalog.resorts if resort.region == code}
    assert len(zones) == 1
    zone = ZoneInfo(next(iter(zones)))
    assert _catalog_region_code(shown) == code
    locations, notes, gaps = load_opensnow_text(_region_email(shown), now, catalog)
    assert gaps == []
    assert locations[0]["name"] == "Unknown Peak"
    assert notes[0]["region"] == shown
    assert locations[0]["periods"][0]["start"] == datetime(2026, 12, 10, 16, tzinfo=zone)


def test_unmatched_daily_snow_region_falls_back_to_denver(catalog):
    now = datetime(2026, 12, 7, 12, tzinfo=timezone.utc)
    locations, notes, _gaps = load_opensnow_text(_region_email("Atlantis"), now, catalog)
    start = locations[0]["periods"][0]["start"]
    assert notes[0]["region"] == "Atlantis"
    assert "atlantis" not in DAILY_SNOW_REGION_LABELS
    assert start == datetime(2026, 12, 10, 16, tzinfo=ZoneInfo("America/Denver"))


def test_stale_daily_snow_email_numbers_are_ignored():
    text = (FIXTURES / "daily_snow_email.txt").read_text()
    # Fixture Date is 2026-12-07 12:12 UTC. Seventy-two hours later is stale.
    now = datetime(2026, 12, 10, 12, 12, tzinfo=timezone.utc)
    locations, _notes, gaps = load_opensnow_text(text, now)
    assert locations == []
    assert any("24 hours" in gap for gap in gaps)


def test_opensnow_rejects_secrets_and_stale_numbers():
    now = datetime(2026, 12, 7, 12, tzinfo=timezone.utc)
    with pytest.raises(OpenSnowError, match="credentials"):
        load_opensnow_text(json.dumps({"password": "nope", "locations": []}), now)
    stale = {
        "captured_at": "2026-12-01T00:00:00Z",
        "locations": [
            {
                "name": "Brighton",
                "periods": [
                    {
                        "start": "2026-12-07T00:00:00Z",
                        "end": "2026-12-08T00:00:00Z",
                        "snow_in": 12,
                    }
                ],
            }
        ],
    }
    locations, _notes, gaps = load_opensnow_text(json.dumps(stale), now)
    assert locations == []
    assert any("24 hours" in gap for gap in gaps)


def test_cache_skips_a_second_fetch(tmp_path):
    calls = {"n": 0}

    def opener(_req, timeout=30):
        del timeout
        calls["n"] += 1

        class Response:
            def read(self):
                return b'{"ok": true}'

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

        return Response()

    cache = FileCache(tmp_path)
    url = "https://api.example.test/grid"
    assert get_json(url, {}, cache, 3600, opener)["ok"] is True
    assert get_json(url, {}, cache, 3600, opener)["ok"] is True
    assert calls["n"] == 1


def test_snotel_is_a_stub(catalog):
    assert fetch_snotel(catalog.resolve("Brighton")) is None
