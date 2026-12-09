"""Alert types, three riders, consensus, and dedupe."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from snow_watch.calibration import Calibration
from snow_watch.catalog import load_catalog
from snow_watch.consensus import blend
from snow_watch.models import Period
from snow_watch.profile import load_profile
from snow_watch.score import SAFETY_TEXT, build_result
from snow_watch.state import empty_state
from snow_watch.windows import utc_hour
from tests.factory import forecast, series

ROOT = Path(__file__).resolve().parents[1]
DENVER = ZoneInfo("America/Denver")
NOW = datetime(2026, 12, 7, 12, tzinfo=DENVER)


@pytest.fixture
def catalog():
    catalog, _meta = load_catalog()
    return catalog


def _profile(catalog, name):
    return load_profile(ROOT / "examples" / "riders" / f"{name}.yaml", catalog)


def _models(resort_id, hours, members=None):
    return [
        forecast("open_meteo", resort_id, hours, members=members or []),
        forecast("nws", resort_id, hours),
    ]


def test_three_riders_small_storm_only_wakes_the_groomer(catalog):
    start = utc_hour(NOW)
    hours = series(start, 80, events=[(start, start + timedelta(hours=48), 4)])
    groom = _run(catalog, "groomer_cruiser", hours)
    park = _run(catalog, "park_snowboarder", hours)
    back = _run(catalog, "backcountry_skier", hours)
    assert [item["type"] for item in groom["alerts"]] == ["storm_48h"]
    assert park["alerts"] == []
    assert park["mountains"][0]["status"] == "below_threshold"
    assert back["alerts"] == []


def test_three_riders_big_storm_and_backcountry_stays_weather_only(catalog):
    start = utc_hour(NOW)
    hours = series(start, 80, events=[(start, start + timedelta(hours=48), 16)])
    for name in ("groomer_cruiser", "park_snowboarder", "backcountry_skier"):
        result = _run(catalog, name, hours)
        assert result["deliver"] is True
        assert result["alerts"][0]["type"] == "storm_48h"
        assert "\u2014" not in " ".join(result["alerts"][0]["why"])
    back = _run(catalog, "backcountry_skier", hours)
    alert = back["alerts"][0]
    text = " ".join(alert["why"])
    assert SAFETY_TEXT in text
    assert "good to go" not in text
    assert "you should go" not in text
    assert alert["safety"]["decision"] is None
    assert alert["safety"]["avalanche_center"]["url"].startswith("https://")
    assert "nwac.us" in alert["safety"]["avalanche_center"]["url"]


def test_consensus_agree_and_disagree(catalog):
    start = utc_hour(NOW)
    end = start + timedelta(hours=48)
    low = series(start, 48, events=[(start, end, 6)])
    high = series(start, 48, events=[(start, end, 9)])
    mid = series(start, 48, events=[(start, end, 12)])
    period = [Period(start=start, end=end, snow_in=14)]
    disagree = blend(
        [
            forecast("opensnow", "brighton", periods=period),
            forecast("open_meteo", "brighton", mid, members=[low, high]),
        ],
        start,
        end,
        "imperial",
    )
    assert disagree.label == "low"
    assert disagree.agree is False
    assert disagree.note == "OpenSnow 14 in, models 6 to 9 in, low confidence"

    agree = blend(
        [
            forecast("opensnow", "brighton", periods=[Period(start=start, end=end, snow_in=12)]),
            forecast(
                "open_meteo",
                "brighton",
                mid,
                members=[
                    series(start, 48, events=[(start, end, 11)]),
                    series(start, 48, events=[(start, end, 13)]),
                ],
            ),
            forecast("nws", "brighton", mid),
        ],
        start,
        end,
        "imperial",
    )
    assert agree.label == "high"
    assert agree.agree is True
    assert "low confidence" not in agree.note
    assert agree.note == "OpenSnow 12 in, models 11 to 13 in"

    profile = _profile(catalog, "park_snowboarder")
    cold = series(start, 80, temp=22, level=500, events=[(start, end, 8)])
    result, _state = build_result(
        profile,
        [
            forecast("opensnow", "brighton", periods=period),
            forecast("open_meteo", "brighton", cold, members=[low, high]),
            forecast("nws", "brighton", series(start, 80, events=[(start, end, 6)])),
        ],
        [],
        [],
        empty_state(),
        NOW,
    )
    assert result["alerts"]
    assert result["alerts"][0]["confidence"] == "low"
    assert "low confidence" in result["alerts"][0]["consensus"]["note"]


def test_each_alert_type(catalog):
    profile = _profile(catalog, "park_snowboarder")
    start = utc_hour(NOW)

    storm_hours = series(start, 80, events=[(start, start + timedelta(hours=48), 10)])
    storm, _state = build_result(
        profile, _models("brighton", storm_hours), [], [], empty_state(), NOW
    )
    assert [item["type"] for item in storm["alerts"]] == ["storm_48h"]
    assert storm["alerts"][0]["confidence"] == "high"
    assert storm["alerts"][0]["enough_lead_time"] is True

    # Snow only on the morning of day 6. Park week-out line is 8 inches.
    day = NOW.date() + timedelta(days=6)
    end = datetime(day.year, day.month, day.day, 6, tzinfo=DENVER)
    week_hours = series(
        start - timedelta(hours=6), 24 * 12, events=[(end - timedelta(hours=24), end, 12)]
    )
    week, _state = build_result(
        profile, _models("brighton", week_hours), [], [], empty_state(), NOW
    )
    kinds = [item["type"] for item in week["alerts"]]
    assert kinds == ["week_out"]
    assert "enough lead time" in " ".join(week["alerts"][0]["why"])

    blue_now = datetime(2026, 12, 9, 12, tzinfo=DENVER)
    morning = datetime(2026, 12, 9, 6, tzinfo=DENVER)
    blue_hours = series(
        utc_hour(blue_now) - timedelta(hours=72),
        120,
        cloud=10,
        events=[(morning - timedelta(hours=48), morning, 12)],
    )
    blue, _state = build_result(
        profile, _models("brighton", blue_hours), [], [], empty_state(), blue_now
    )
    assert [item["type"] for item in blue["alerts"]] == ["bluebird"]
    assert "Bluebird" in blue["alerts"][0]["why"][0]

    window_end = start + timedelta(hours=48)
    fizzle_hours = series(start, 80, events=[(start, window_end, 2)])
    sent = empty_state()
    sent["sent"]["brighton|week_out|x"] = {
        "resort_id": "brighton",
        "type": "week_out",
        "window_start": start.isoformat(),
        "window_end": window_end.isoformat(),
        "snow_in": 12.0,
        "threshold_in": 8.0,
        "sent_at": NOW.isoformat(),
        "fizzle_noted": False,
    }
    fizzle, new_state = build_result(profile, _models("brighton", fizzle_hours), [], [], sent, NOW)
    assert [item["type"] for item in fizzle["alerts"]] == ["fizzle"]
    assert "fell apart" in fizzle["alerts"][0]["why"][0]
    assert new_state["sent"]["brighton|week_out|x"]["fizzle_noted"] is True
    again, _state = build_result(profile, _models("brighton", fizzle_hours), [], [], new_state, NOW)
    assert again["alerts"] == []


def test_dedupe_and_quiet_hours(catalog):
    profile = _profile(catalog, "park_snowboarder")
    start = utc_hour(NOW)
    hours = series(start, 80, events=[(start, start + timedelta(hours=48), 10)])
    sources = _models("brighton", hours)
    first, state = build_result(profile, sources, [], [], empty_state(), NOW)
    second, _state = build_result(profile, sources, [], [], state, NOW + timedelta(hours=1))
    assert first["deliver"] is True
    assert second["reason"] == "nothing_due"

    bigger = series(start, 80, events=[(start, start + timedelta(hours=48), 14)])
    updated, _state = build_result(profile, _models("brighton", bigger), [], [], state, NOW)
    assert updated["alerts"][0]["type"] == "storm_48h"
    assert any("updated from" in line for line in updated["alerts"][0]["why"])

    night = datetime(2026, 12, 7, 22, tzinfo=DENVER)
    # A steady rate keeps the morning window over the line after the clock moves.
    steady = series(utc_hour(night) - timedelta(hours=6), 96, snow=0.4)
    held, held_state = build_result(
        profile, _models("brighton", steady), [], [], empty_state(), night
    )
    assert held["deliver"] is False
    assert held["reason"] == "quiet_hours"
    assert held["alerts"][0]["deliver_now"] is False
    assert held["hold_until"].endswith("07:00:00-07:00") or "07:00:00" in held["hold_until"]
    assert held_state["sent"] == {}
    morning = datetime(2026, 12, 8, 8, tzinfo=DENVER)
    delivered, saved = build_result(
        profile, _models("brighton", steady), [], [], held_state, morning
    )
    assert delivered["deliver"] is True
    assert saved["sent"]


def test_storm_wind_hold_counts_overnight_gusts(catalog):
    profile = _profile(catalog, "park_snowboarder")
    start = utc_hour(NOW)
    hours = series(start, 80, events=[(start, start + timedelta(hours=48), 12)])
    _gusts_by_local_day(hours, daytime=10, overnight=80)
    held, _state = build_result(profile, _models("brighton", hours), [], [], empty_state(), NOW)
    assert held["alerts"] == []
    assert held["mountains"][0]["status"] == "wind_hold"

    # Under the park gust line, the storm still alerts and max_wind is the window max.
    _gusts_by_local_day(hours, daytime=10, overnight=20)
    fired, _state = build_result(profile, _models("brighton", hours), [], [], empty_state(), NOW)
    alert = fired["alerts"][0]
    assert alert["type"] == "storm_48h"
    assert alert["factors"]["max_wind"] == 20
    assert "gusts about 20 mph" in alert["why"]


def test_wind_rain_and_short_notice(catalog, tmp_path):
    profile = _profile(catalog, "park_snowboarder")
    start = utc_hour(NOW)
    windy = series(start, 80, gust=30, events=[(start, start + timedelta(hours=48), 12)])
    blocked, _state = build_result(profile, _models("brighton", windy), [], [], empty_state(), NOW)
    assert blocked["alerts"] == []
    assert blocked["mountains"][0]["status"] == "wind_hold"

    back = _profile(catalog, "backcountry_skier")
    strong = series(start, 80, gust=55, events=[(start, start + timedelta(hours=48), 16)])
    toured, _state = build_result(back, _models("stevens-pass", strong), [], [], empty_state(), NOW)
    assert toured["alerts"][0]["factors"]["wind_hold_risk"] is True
    assert toured["alerts"][0]["safety"]["decision"] is None

    wet = series(start, 80, level=12000, events=[(start, start + timedelta(hours=48), 12)])
    rain, _state = build_result(profile, _models("brighton", wet), [], [], empty_state(), NOW)
    assert rain["alerts"] == []
    assert rain["mountains"][0]["status"] == "failed_quality"

    path = tmp_path / "fly.yaml"
    path.write_text(
        """
name: Fly sample
sport: ski
styles: [powder]
ability: intermediate
units: imperial
timezone: America/Denver
has_opensnow: false
quiet_hours: {start: "21:00", end: "07:00"}
mountains:
  - id: jackson-hole
    travel: {mode: fly, lead_time_hours: 120}
"""
    )
    flyer = load_profile(path, catalog)
    flew, _state = build_result(
        flyer,
        _models(
            "jackson-hole", series(start, 80, events=[(start, start + timedelta(hours=48), 12)])
        ),
        [],
        [],
        empty_state(),
        NOW,
    )
    assert flew["alerts"][0]["enough_lead_time"] is False
    assert any("short notice" in line for line in flew["alerts"][0]["why"])


def test_holiday_is_likely_busy(catalog):
    profile = _profile(catalog, "groomer_cruiser")
    now = datetime(2026, 12, 23, 12, tzinfo=DENVER)
    start = utc_hour(now)
    hours = series(start, 80, events=[(start, start + timedelta(hours=48), 8)])
    result, _state = build_result(profile, _models("park-city", hours), [], [], empty_state(), now)
    assert result["alerts"][0]["factors"]["likely_busy"] is True
    assert "likely busy" in " ".join(result["alerts"][0]["why"])


def test_forecaster_text_alone_does_not_alert(catalog):
    profile = _profile(catalog, "park_snowboarder")
    start = utc_hour(NOW)
    hours = series(start, 80, snow=0)
    notes = [
        {"region": "Wasatch", "title": "Huge storm", "summary": "Best day ever.", "author": "Sam"}
    ]
    result, _state = build_result(
        profile, _models("brighton", hours), notes, [], empty_state(), NOW
    )
    assert result["alerts"] == []
    assert result["opensnow_notes"][0]["title"] == "Huge storm"


def _gusts_by_local_day(hours, daytime, overnight):
    for stamp, point in hours.items():
        hour = stamp.astimezone(DENVER).hour
        point.gust_mph = daytime if hour in range(8, 16) else overnight


def _run(catalog, name, hours):
    profile = _profile(catalog, name)
    resort_id = profile.mountains[0].resort.id
    # Shift the series onto utc_hour(NOW) even if the profile timezone differs.
    result, _state = build_result(profile, _models(resort_id, hours), [], [], empty_state(), NOW)
    return result


def test_median_over_line_and_blend_under_does_not_alert(catalog):
    """Park storm line is 6 in. Raw median is 8. Bias of +3 leaves the blend at 5."""
    profile = _profile(catalog, "park_snowboarder")
    start = utc_hour(NOW)
    end = start + timedelta(hours=48)
    hours = series(start, 80, events=[(start, end, 8)])
    calibration = Calibration(
        biases={
            ("brighton", "open_meteo", 0): 3.0,
            ("brighton", "nws", 0): 3.0,
        }
    )
    scored = blend(_models("brighton", hours), start, end, "imperial", calibration)
    assert scored.median_in == pytest.approx(8)
    assert scored.snow_in == pytest.approx(5)
    result, _state = build_result(
        profile, _models("brighton", hours), [], [], empty_state(), NOW, calibration
    )
    assert result["alerts"] == []
    assert result["deliver"] is False
    assert result["mountains"][0]["status"] == "below_threshold"


def test_blend_over_line_and_median_under_alerts(catalog):
    """Park storm line is 6 in. Raw median is 3. The weighted corrected blend is 7.8."""
    profile = _profile(catalog, "park_snowboarder")
    start = utc_hour(NOW)
    end = start + timedelta(hours=48)
    sources = [
        forecast("opensnow", "brighton", periods=[Period(start=start, end=end, snow_in=3)]),
        forecast("open_meteo", "brighton", series(start, 80, events=[(start, end, 3)])),
        forecast("nws", "brighton", series(start, 80, events=[(start, end, 8)])),
    ]
    calibration = Calibration(
        biases={
            ("brighton", "opensnow", 0): 1.0,
            ("brighton", "open_meteo", 0): 1.0,
            ("brighton", "nws", 0): -1.0,
        },
        weights={"nws": 10.0},
    )
    scored = blend(sources, start, end, "imperial", calibration)
    assert scored.median_in == pytest.approx(3)
    assert scored.snow_in == pytest.approx(94 / 12)
    result, _state = build_result(profile, sources, [], [], empty_state(), NOW, calibration)
    assert result["deliver"] is True
    assert [item["type"] for item in result["alerts"]] == ["storm_48h"]
    alert = result["alerts"][0]
    assert alert["consensus"]["median"] == pytest.approx(3)
    assert alert["consensus"]["snow"] == pytest.approx(7.8)
    assert alert["factors"]["new_snow"] == pytest.approx(7.8)
    assert "consensus 7.8 in (threshold 6 in)" in alert["why"][0]


def test_single_source_is_medium_confidence():
    start = datetime(2026, 12, 7, 19, tzinfo=timezone.utc)
    end = start + timedelta(hours=48)
    hours = series(start, 48, events=[(start, end, 8)])
    result = blend([forecast("open_meteo", "brighton", hours)], start, end, "imperial")
    assert result.label == "medium"
    assert result.agree is None
    assert result.note.startswith("only Open-Meteo")
