"""Command line. `snow-watch check` prints one JSON object."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from snow_watch.catalog import CatalogError, load_catalog
from snow_watch.engine import collect_and_score
from snow_watch.http import FileCache
from snow_watch.profile import ProfileError, load_profile
from snow_watch.providers.files import ForecastFileError
from snow_watch.providers.opensnow import OpenSnowError
from snow_watch.state import StateError, load_state, save_state


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="snow-watch")
    sub = parser.add_subparsers(dest="cmd", required=True)
    check = sub.add_parser("check", help="Score a rider profile and print alert JSON")
    check.add_argument("--profile", required=True)
    check.add_argument("--state", required=True)
    check.add_argument("--opensnow")
    check.add_argument("--open-meteo")
    check.add_argument("--nws")
    check.add_argument("--now", help="ISO timestamp used as the clock")
    check.add_argument("--dry-run", action="store_true", help="Use fixtures and do not write state")
    check.add_argument("--cache-dir", default=str(Path.home() / ".cache" / "snow-watch"))
    args = parser.parse_args(argv)
    if args.cmd == "check":
        return _check(args)
    return 2


def _check(args) -> int:
    try:
        catalog, _meta = load_catalog()
        profile = load_profile(args.profile, catalog)
        state = load_state(args.state)
        now = _now(args.now, profile.timezone)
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
        )
    except (ProfileError, CatalogError, StateError, OpenSnowError, ForecastFileError) as exc:
        json.dump({"ok": False, "error": str(exc)}, sys.stdout)
        sys.stdout.write("\n")
        return 2
    if not args.dry_run:
        save_state(args.state, new_state)
    json.dump(result, sys.stdout, indent=2)
    sys.stdout.write("\n")
    return 0


def _now(value: str | None, timezone: str) -> datetime:
    if not value:
        return datetime.now(ZoneInfo(timezone))
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=ZoneInfo(timezone))
    return parsed
