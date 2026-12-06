"""Local learning: bias, weights, nudges, resolve, and OpenSnow export rules."""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml

from snow_watch.calibration import (
    BIAS_RULE,
    WEIGHT_RULE,
    calibrate,
    empty_calibration,
    fold,
)
from snow_watch.catalog import load_catalog
from snow_watch.cli import main
from snow_watch.learn import LOWERED, NUDGE_RULE, RAISED, LearnError, propose_nudge, undo_document
from snow_watch.models import HourPoint
from snow_watch.profile import load_profile
from snow_watch.providers.snotel import observation_channel
from snow_watch.resolve import resolve_document, resolve_profile_text
from snow_watch.tags import export_calibration, export_entries, export_values
from snow_watch.verify import VerifyError, append_event, read_log
from tests.factory import forecast

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "learn_log.jsonl"
NOW = datetime(2026, 12, 20, 12, tzinfo=timezone.utc)


def _events():
    return read_log(FIXTURE)


def _profile_doc():
    text = (ROOT / "examples" / "riders" / "park_snowboarder.yaml").read_text()
    return resolve_document(yaml.safe_load(text))


def test_saved_log_covers_each_rule():
    events = _events()
    checks = [row for row in events if row["kind"] == "forecast_check"]
    taps = [row for row in events if row["kind"] == "morning"]
    brighton = [
        row
        for row in checks
        if row["source_id"] == "open_meteo" and row["resort_id"] == "brighton"
    ]
    assert len(brighton) == 10
    assert sum(row["source_id"] == "nws" for row in checks) == 10
    assert len(taps) == 10
    cal = calibrate(events)
    assert cal.bias_in("brighton", "open_meteo", 24) == 2
    assert cal.bias_in("stevens-pass", "open_meteo", 48) == 0
    assert cal.bias_in("brighton", "nws", 24) == 2
    assert cal.raw_weight("open_meteo") == 2
    assert cal.raw_weight("nws") == 0.4
    nudged, announcement, changed = propose_nudge(_profile_doc(), events, NOW)
    assert changed is True
    assert announcement == RAISED
    assert nudged["tuning"]["storm_min_in"] == {"offset_in": 0.5, "origin": "learned"}
    assert "undo" in nudged["learning"]


def test_rebuilding_calibration_matches_incremental_fold():
    events = _events()
    state = empty_calibration()
    for index, event in enumerate(events, start=1):
        state = fold(state, event)
        rebuilt = calibrate(events[:index])
        assert state.biases == rebuilt.biases
        assert state.weights == rebuilt.weights
    extra = []
    for index in range(25):
        error = 9 if index < 5 else 2
        extra.append(
            {
                "kind": "forecast_check",
                "at": "2026-09-01T00:00:00+00:00",
                "resort_id": "alta",
                "source_id": "open_meteo",
                "lead_h": 12,
                "shareable": True,
                "forecast_in": error,
                "observed_in": 0,
                "observed_from": "snotel",
                "window_start": None,
                "window_end": None,
            }
        )
    state = empty_calibration()
    for index, event in enumerate(extra, start=1):
        state = fold(state, event)
        assert state.biases == calibrate(extra[:index]).biases
    assert state.bias_in("alta", "open_meteo", 12) == 2


def test_bias_stays_zero_until_three_checks_and_then_caps():
    def checks(count, error):
        return [
            {
                "kind": "forecast_check",
                "resort_id": "alta",
                "source_id": "nws",
                "lead_h": 6,
                "forecast_in": error,
                "observed_in": 0,
                "shareable": True,
            }
            for _ in range(count)
        ]

    assert calibrate(checks(2, 4)).bias_in("alta", "nws", 6) == 0
    assert calibrate(checks(10, 9)).bias_in("alta", "nws", 6) == 6


def test_opensnow_values_are_tagged_and_left_out_of_exports():
    issued = datetime(2026, 12, 7, 12, tzinfo=timezone.utc)
    private = forecast(
        "opensnow",
        "brighton",
        {issued: HourPoint(snow_in=17.25)},
    )
    public = forecast("nws", "brighton", {issued: HourPoint(snow_in=4)})
    assert private.shareable is False
    point = next(iter(private.hours.values()))
    assert point.source_id == "opensnow"
    assert point.shareable is False
    assert point.lead_h == 0
    exported = export_values([private, public])
    blob = str(exported)
    assert "17.25" not in blob
    assert "opensnow" not in blob
    assert exported[0]["source_id"] == "nws"
    assert exported[0]["shareable"] is True
    events = _events()
    assert any(row["source_id"] == "opensnow" and row["shareable"] is False for row in events)
    assert "17.25" not in str(export_entries(events))
    assert "17.25" not in str(export_calibration(calibrate(events).to_dict()))


def test_append_only_log_and_observation_channel(tmp_path):
    catalog, _meta = load_catalog()
    path = tmp_path / "verify.jsonl"
    brighton = catalog.get("brighton")
    whistler = catalog.get("whistler-blackcomb")
    assert observation_channel(brighton) == "snotel"
    assert observation_channel(whistler) == "rider"
    row = {
        "kind": "forecast_check",
        "at": "2026-12-01T12:00:00+00:00",
        "resort_id": "brighton",
        "source_id": "opensnow",
        "lead_h": 12,
        "shareable": True,
        "forecast_in": 17.25,
        "observed_in": 9,
        "observed_from": "snotel",
    }
    append_event(path, row)
    first = path.read_text()
    assert '"shareable":false' in first
    append_event(
        path,
        {
            "kind": "useful",
            "at": "2026-12-02T12:00:00+00:00",
            "alert_id": "brighton|storm_48h|2026-12-02",
            "useful": False,
        },
    )
    assert path.read_text().startswith(first)
    with pytest.raises(VerifyError, match="rider"):
        append_event(
            path,
            {
                **row,
                "resort_id": "whistler-blackcomb",
                "source_id": "nws",
                "observed_from": "snotel",
            },
            whistler,
        )


def test_resolve_is_idempotent(tmp_path):
    path = tmp_path / "rider.yaml"
    path.write_text(
        """
name: Sample
sport: ski
styles: [groomers]
ability: intermediate
units: imperial
timezone: America/Denver
has_opensnow: false
quiet_hours: {start: "21:00", end: "07:00"}
mountains:
  - id: brighton
    travel: {mode: drive, lead_time_hours: 2}
    thresholds: {min_new_snow: 5}
"""
    )
    code = main(["resolve", "--profile", str(path)])
    assert code == 0
    first = path.read_bytes()
    code = main(["resolve", "--profile", str(path)])
    assert code == 0
    assert path.read_bytes() == first
    loaded = yaml.safe_load(path.read_text())
    assert loaded["learning"]["enabled"] is True
    assert loaded["tuning"]["storm_min_in"]["origin"] == "preset"
    assert loaded["mountains"][0]["thresholds"]["min_new_snow"]["origin"] == "rider-set"
    again, changed = resolve_profile_text(path.read_text())
    assert changed is False
    assert again == path.read_text()


def test_learn_dry_run_undo_and_weekly_lock(tmp_path, capsys):
    source = ROOT / "examples" / "riders" / "park_snowboarder.yaml"
    path = tmp_path / "rider.yaml"
    path.write_text(source.read_text())
    before = path.read_bytes()
    code = main(
        [
            "learn",
            "--profile",
            str(path),
            "--log",
            str(FIXTURE),
            "--now",
            "2026-12-20T12:00:00+00:00",
            "--dry-run",
        ]
    )
    assert code == 0
    assert path.read_bytes() == before
    body = json.loads(capsys.readouterr().out)
    assert body["changed"] is True
    assert body["dry_run"] is True
    assert body["announcement"] == RAISED

    code = main(
        [
            "learn",
            "--profile",
            str(path),
            "--log",
            str(FIXTURE),
            "--now",
            "2026-12-20T12:00:00+00:00",
            "--calibration-out",
            str(tmp_path / "cal.json"),
        ]
    )
    assert code == 0
    json.loads(capsys.readouterr().out)
    catalog, _meta = load_catalog()
    profile = load_profile(path, catalog)
    assert profile.mountains[0].thresholds.storm_min_in == pytest.approx(6.5)
    assert profile.tuning["storm_min_in"].origin == "learned"
    saved = (tmp_path / "cal.json").read_text()
    assert "open_meteo" in saved

    code = main(
        [
            "learn",
            "--profile",
            str(path),
            "--log",
            str(FIXTURE),
            "--now",
            "2026-12-21T12:00:00+00:00",
        ]
    )
    assert code == 0
    body = json.loads(capsys.readouterr().out)
    assert body["changed"] is False
    assert load_profile(path, catalog).mountains[0].thresholds.storm_min_in == pytest.approx(6.5)

    code = main(["undo-last-tuning", "--profile", str(path)])
    assert code == 0
    json.loads(capsys.readouterr().out)
    assert load_profile(path, catalog).mountains[0].thresholds.storm_min_in == pytest.approx(6)
    code = main(["undo-last-tuning", "--profile", str(path)])
    assert code == 2
    assert "No tuning" in json.loads(capsys.readouterr().out)["error"]


def test_rider_set_lines_and_disabled_learning_stay_put(tmp_path):
    path = tmp_path / "rider.yaml"
    path.write_text(
        """
sport: snowboard
styles: [park]
ability: intermediate
units: imperial
timezone: America/Denver
has_opensnow: false
quiet_hours: {start: "21:00", end: "07:00"}
mountains:
  - id: brighton
    travel: {mode: drive, lead_time_hours: 2}
    thresholds: {min_new_snow: 5}
"""
    )
    code = main(
        [
            "learn",
            "--profile",
            str(path),
            "--log",
            str(FIXTURE),
            "--now",
            "2026-12-20T12:00:00+00:00",
        ]
    )
    assert code == 0
    catalog, _meta = load_catalog()
    profile = load_profile(path, catalog)
    assert profile.mountains[0].thresholds.storm_min_in == pytest.approx(5)
    assert profile.mountains[0].thresholds.week_out_min_in == pytest.approx(8.5)

    capped = resolve_document(yaml.safe_load(path.read_text()))
    for key in ("storm_min_in", "week_out_min_in", "bluebird_min_in"):
        capped["tuning"][key] = {"offset_in": 2, "origin": "learned"}
    later = NOW + timedelta(days=8)
    _doc, announcement, changed = propose_nudge(capped, _events(), later)
    assert changed is False
    assert announcement is None

    lowered_events = [
        {
            "kind": "useful",
            "at": "2026-12-01T12:00:00+00:00",
            "alert_id": f"a{i}",
            "useful": True,
        }
        for i in range(4)
    ]
    doc, announcement, changed = propose_nudge(_profile_doc(), lowered_events, NOW)
    assert changed is True
    assert announcement == LOWERED
    assert doc["tuning"]["storm_min_in"]["offset_in"] == -0.5

    disabled = _profile_doc()
    disabled["learning"]["enabled"] = False
    _doc, announcement, changed = propose_nudge(disabled, _events(), NOW)
    assert changed is False
    with pytest.raises(LearnError):
        undo_document({"learning": {"undo": None}, "tuning": {}})


def test_explain_prints_rules_and_does_not_write(tmp_path, capsys):
    source = ROOT / "examples" / "riders" / "groomer_cruiser.yaml"
    path = tmp_path / "rider.yaml"
    path.write_text(source.read_text())
    before = path.read_bytes()
    code = main(
        [
            "explain",
            "--profile",
            str(path),
            "--log",
            str(FIXTURE),
            "--now",
            "2026-12-20T12:00:00+00:00",
        ]
    )
    assert code == 0
    assert path.read_bytes() == before
    body = json.loads(capsys.readouterr().out)
    assert BIAS_RULE in body["rules"]
    assert WEIGHT_RULE in body["rules"]
    assert NUDGE_RULE in body["rules"]
    assert body["would_announce"] == RAISED


def test_docs_include_the_learning_rules():
    text = (ROOT / "README.md").read_text()
    assert BIAS_RULE in text
    assert WEIGHT_RULE in text
    assert NUDGE_RULE in text
