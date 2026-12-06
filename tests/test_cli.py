import json
from pathlib import Path

from snow_watch.cli import main

ROOT = Path(__file__).resolve().parents[1]
RIDERS = ROOT / "examples" / "riders"


def test_dry_run_prints_json_and_does_not_write_state(capsys, tmp_path):
    state = tmp_path / "state.json"
    code = main(
        [
            "check",
            "--profile",
            str(RIDERS / "park_snowboarder.yaml"),
            "--state",
            str(state),
            "--dry-run",
            "--now",
            "2026-12-07T12:00:00-07:00",
            "--opensnow",
            str(ROOT / "examples" / "opensnow.json"),
        ]
    )
    assert code == 0
    assert not state.exists()
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert payload["deliver"] is True
    assert payload["alerts"][0]["type"] == "storm_48h"
    assert payload["alerts"][0]["confidence"] == "high"
    assert "OpenSnow" in payload["alerts"][0]["consensus"]["note"]
    block = payload["alerts"][0]["consensus"]
    assert block["confidence"] == "high"
    assert block["low"] <= block["snow"] <= block["high"]
    assert {row["source_id"] for row in block["sources"]} >= {"opensnow", "open_meteo", "nws"}
    assert abs(sum(row["weight"] for row in block["sources"]) - 1) < 0.01
    for row in block["sources"]:
        assert {"raw", "bias_corrected", "weight", "lead_h", "shareable"} <= set(row)
        if row["source_id"] == "opensnow":
            assert row["shareable"] is False
        else:
            assert row["shareable"] is True
    assert payload["mountains"][0]["snotel"]["station_id"] == "366:UT:SNTL"
    assert payload["opensnow_notes"]


def test_dry_run_covers_each_sample_rider(capsys, tmp_path):
    for name in ("park_snowboarder", "backcountry_skier", "groomer_cruiser"):
        code = main(
            [
                "check",
                "--profile",
                str(RIDERS / f"{name}.yaml"),
                "--state",
                str(tmp_path / f"{name}.json"),
                "--dry-run",
                "--now",
                "2026-12-07T12:00:00-07:00",
            ]
        )
        assert code == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["alerts"][0]["type"] == "storm_48h"
        assert payload["attribution"]


def test_check_writes_state_from_hourly_files(capsys, tmp_path):
    om = tmp_path / "om.json"
    nws = tmp_path / "nws.json"
    _write_hourly(om, "open_meteo")
    _write_hourly(nws, "nws")
    state = tmp_path / "state.json"
    code = main(
        [
            "check",
            "--profile",
            str(RIDERS / "groomer_cruiser.yaml"),
            "--state",
            str(state),
            "--open-meteo",
            str(om),
            "--nws",
            str(nws),
            "--now",
            "2026-12-07T12:00:00-07:00",
            "--cache-dir",
            str(tmp_path / "cache"),
        ]
    )
    assert code == 0
    assert state.exists()
    payload = json.loads(capsys.readouterr().out)
    assert payload["deliver"] is True
    saved = json.loads(state.read_text())
    assert saved["version"] == 1
    assert saved["sent"]


def test_bad_profile_is_json_error(capsys, tmp_path):
    bad = tmp_path / "bad.yaml"
    bad.write_text("sport: skateboard\n")
    code = main(
        [
            "check",
            "--profile",
            str(bad),
            "--state",
            str(tmp_path / "state.json"),
            "--dry-run",
        ]
    )
    assert code == 2
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is False


def _write_hourly(path: Path, source: str) -> None:
    count = 80
    path.write_text(
        json.dumps(
            {
                "format": "snow-watch-hourly-v1",
                "source": source,
                "series": [
                    {
                        "resort_id": "park-city",
                        "start": "2026-12-07T19:00:00+00:00",
                        "snow_in": [0.3] * count,
                        "temp_f": [22] * count,
                        "precip_in": [0.02] * count,
                        "rain_in": [0] * count,
                        "snow_level_ft": [500] * count,
                        "wind_mph": [8] * count,
                        "gust_mph": [12] * count,
                        "cloud_pct": [50] * count,
                    }
                ],
            }
        )
    )
