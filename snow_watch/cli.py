"""Command line. `snow-watch check` prints one JSON object."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

from snow_watch.calibration import calibrate, calibration_from_dict
from snow_watch.catalog import CatalogError, load_catalog
from snow_watch.engine import collect_and_score
from snow_watch.http import FileCache
from snow_watch.learn import LearnError, explain_document, propose_nudge, undo_document
from snow_watch.profile import ProfileError, load_profile
from snow_watch.providers.files import ForecastFileError
from snow_watch.providers.opensnow import OpenSnowError
from snow_watch.resolve import resolve_document, resolve_profile_text
from snow_watch.state import StateError, load_state, save_state
from snow_watch.verify import VerifyError, read_log


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="snow-watch")
    sub = parser.add_subparsers(dest="cmd", required=True)
    check = sub.add_parser("check", help="Score a rider profile and print alert JSON")
    check.add_argument("--profile", required=True)
    check.add_argument("--state", required=True)
    check.add_argument("--opensnow")
    check.add_argument("--open-meteo")
    check.add_argument("--nws")
    check.add_argument("--calibration", help="Local bias and weight file from learn")
    check.add_argument("--now", help="ISO timestamp used as the clock")
    check.add_argument("--dry-run", action="store_true", help="Use fixtures and do not write state")
    check.add_argument("--cache-dir", default=str(Path.home() / ".cache" / "snow-watch"))
    resolve = sub.add_parser("resolve", help="Fill learning and tuning origins")
    resolve.add_argument("--profile", required=True)
    learn = sub.add_parser("learn", help="Fit bias, weights, and a snow-line nudge")
    learn.add_argument("--profile", required=True)
    learn.add_argument("--log", required=True)
    learn.add_argument("--now")
    learn.add_argument("--dry-run", action="store_true", help="Print the nudge and skip writes")
    learn.add_argument("--calibration-out", help="Write the local calibration JSON")
    explain = sub.add_parser("explain", help="Print the rules, origins, and current calibration")
    explain.add_argument("--profile", required=True)
    explain.add_argument("--log")
    explain.add_argument("--now")
    undo = sub.add_parser("undo-last-tuning", help="Put the previous snow-line offsets back")
    undo.add_argument("--profile", required=True)
    args = parser.parse_args(argv)
    try:
        if args.cmd == "check":
            return _check(args)
        if args.cmd == "resolve":
            return _resolve(args)
        if args.cmd == "learn":
            return _learn(args)
        if args.cmd == "explain":
            return _explain(args)
        if args.cmd == "undo-last-tuning":
            return _undo(args)
    except (
        ProfileError,
        CatalogError,
        StateError,
        OpenSnowError,
        ForecastFileError,
        LearnError,
        VerifyError,
        json.JSONDecodeError,
        OSError,
    ) as exc:
        _fail(str(exc))
        return 2
    return 2


def _check(args) -> int:
    catalog, _meta = load_catalog()
    profile = load_profile(args.profile, catalog)
    state = load_state(args.state)
    now = _now(args.now, profile.timezone)
    calibration = None
    if args.calibration:
        calibration = calibration_from_dict(json.loads(Path(args.calibration).read_text()))
    result, new_state = collect_and_score(
        profile,
        catalog,
        state,
        now,
        opensnow_path=Path(args.opensnow) if args.opensnow else None,
        open_meteo_path=Path(args.open_meteo) if args.open_meteo else None,
        nws_path=Path(args.nws) if args.nws else None,
        dry_run=args.dry_run,
        cache=FileCache(Path(args.cache_dir)),
        calibration=calibration,
    )
    if not args.dry_run:
        save_state(args.state, new_state)
    _print(result)
    return 0


def _resolve(args) -> int:
    path = Path(args.profile)
    text, changed = resolve_profile_text(path.read_text())
    if changed:
        path.write_text(text)
    _print({"ok": True, "changed": changed})
    return 0


def _learn(args) -> int:
    path = Path(args.profile)
    raw = yaml.safe_load(path.read_text())
    base = resolve_document(raw)
    events = read_log(args.log)
    now = _now(args.now, base.get("timezone") or "UTC")
    nudged, announcement, changed = propose_nudge(base, events, now)
    calibration = calibrate(events).to_dict()
    if not args.dry_run and changed:
        _write_yaml(path, nudged)
    if not args.dry_run and args.calibration_out:
        Path(args.calibration_out).write_text(json.dumps(calibration, indent=2) + "\n")
    _print(
        {
            "ok": True,
            "changed": changed,
            "dry_run": bool(args.dry_run),
            "announcement": announcement,
            "tuning": nudged.get("tuning"),
            "learning": nudged.get("learning"),
            "calibration": calibration,
        }
    )
    return 0


def _explain(args) -> int:
    raw = yaml.safe_load(Path(args.profile).read_text())
    base = resolve_document(raw)
    events = read_log(args.log) if args.log else []
    now = _now(args.now, base.get("timezone") or "UTC")
    _print(explain_document(base, events, now))
    return 0


def _undo(args) -> int:
    path = Path(args.profile)
    raw = yaml.safe_load(path.read_text())
    updated = undo_document(raw)
    _write_yaml(path, updated)
    _print({"ok": True, "announcement": updated["learning"]["announcement"]})
    return 0


def _write_yaml(path: Path, document: dict) -> None:
    path.write_text(yaml.safe_dump(document, sort_keys=False, allow_unicode=True))


def _now(value: str | None, timezone: str) -> datetime:
    if not value:
        return datetime.now(ZoneInfo(timezone))
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=ZoneInfo(timezone))
    return parsed


def _print(payload: dict) -> None:
    json.dump(payload, sys.stdout, indent=2)
    sys.stdout.write("\n")


def _fail(message: str) -> None:
    json.dump({"ok": False, "error": message}, sys.stdout)
    sys.stdout.write("\n")
