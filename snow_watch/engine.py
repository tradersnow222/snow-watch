"""Collect inputs and score them. Network only when a forecast file is missing."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from snow_watch.catalog import Catalog, CatalogError
from snow_watch.demo import demo_forecasts
from snow_watch.http import FetchError, FileCache
from snow_watch.models import Profile, SourceForecast
from snow_watch.providers.files import load_model_file
from snow_watch.providers.nws import fetch_nws
from snow_watch.providers.open_meteo import fetch_open_meteo
from snow_watch.providers.opensnow import OpenSnowError, load_opensnow_text, locations_to_forecasts
from snow_watch.score import build_result


def collect_and_score(
    profile: Profile,
    catalog: Catalog,
    state: dict,
    now: datetime,
    *,
    opensnow_path: Path | None,
    open_meteo_path: Path | None,
    nws_path: Path | None,
    dry_run: bool,
    cache: FileCache,
    opener=None,
    calibration=None,
) -> tuple[dict, dict]:
    forecasts: list[SourceForecast] = []
    notes: list[dict] = []
    gaps: list[str] = []
    if opensnow_path:
        locations, notes, gaps = _opensnow(opensnow_path, profile, catalog, now)
        for mountain in profile.mountains:
            forecast = locations_to_forecasts(locations, mountain.resort.id)
            if forecast:
                forecasts.append(forecast)
    elif profile.has_opensnow:
        gaps.append("OpenSnow input was not provided. Model totals only.")
    demo = demo_forecasts(profile.mountains, now) if dry_run else []
    if open_meteo_path:
        forecasts.extend(load_model_file(open_meteo_path, catalog))
    elif dry_run:
        forecasts.extend(item for item in demo if item.source_id == "open_meteo")
    else:
        forecasts.extend(_fetch_open_meteo(profile, cache, opener, gaps))
    if nws_path:
        forecasts.extend(load_model_file(nws_path, catalog))
    elif dry_run:
        forecasts.extend(item for item in demo if item.source_id == "nws")
    else:
        forecasts.extend(_fetch_nws(profile, cache, opener, gaps))
    return build_result(profile, forecasts, notes, gaps, state, now, calibration)


def _opensnow(path: Path, profile: Profile, catalog: Catalog, now: datetime):
    try:
        locations, notes, gaps = load_opensnow_text(path.read_text(), now, catalog)
    except OpenSnowError:
        raise
    matched = []
    for loc in locations:
        resort_id = _match_location(loc, profile, catalog)
        if resort_id is None:
            label = loc.get("name") or loc.get("slug") or "unknown"
            gaps.append(f"OpenSnow location '{label}' is not a watched resort.")
            continue
        loc["_resort_id"] = resort_id
        matched.append(loc)
    return matched, notes, gaps


def _match_location(loc: dict, profile: Profile, catalog: Catalog) -> str | None:
    resort_id = loc.get("resort_id")
    slug = (loc.get("slug") or "").lower()
    for mountain in profile.mountains:
        if resort_id and resort_id == mountain.resort.id:
            return mountain.resort.id
        if slug and mountain.opensnow_slug and slug == mountain.opensnow_slug.lower():
            return mountain.resort.id
    name = loc.get("name")
    if not name:
        return None
    try:
        found = catalog.resolve(str(name))
    except CatalogError:
        return None
    watched = {mountain.resort.id for mountain in profile.mountains}
    return found.id if found.id in watched else None


def _fetch_open_meteo(profile, cache, opener, gaps) -> list[SourceForecast]:
    out = []
    for mountain in profile.mountains:
        try:
            out.append(fetch_open_meteo(mountain.resort, cache, opener))
        except FetchError as exc:
            gaps.append(f"{mountain.resort.name}: Open-Meteo fetch failed ({exc}).")
    return out


def _fetch_nws(profile, cache, opener, gaps) -> list[SourceForecast]:
    out = []
    for mountain in profile.mountains:
        if mountain.resort.country != "US":
            gaps.append(
                f"NWS does not cover {mountain.resort.name}. It is outside the United States."
            )
            continue
        try:
            out.append(fetch_nws(mountain.resort, cache, opener))
        except FetchError as exc:
            gaps.append(f"{mountain.resort.name}: NWS fetch failed ({exc}).")
    return out
