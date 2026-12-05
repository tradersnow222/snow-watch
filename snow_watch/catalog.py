"""Resort catalog. Names resolve to coordinates, elevations, and public links."""

from __future__ import annotations

import json
from difflib import get_close_matches
from pathlib import Path

from snow_watch.models import Resort, SnotelSite

DATA_PATH = Path(__file__).resolve().parent / "data" / "resorts.json"


class CatalogError(Exception):
    pass


def _norm(text: str) -> str:
    cleaned = "".join(ch.lower() if ch.isalnum() else " " for ch in text)
    return " ".join(cleaned.split())


class Catalog:
    def __init__(self, resorts: list[Resort]):
        self.resorts = resorts
        self._by_id = {r.id: r for r in resorts}

    def get(self, resort_id: str) -> Resort | None:
        return self._by_id.get(resort_id)

    def resolve(self, query: str) -> Resort:
        key = _norm(query)
        if not key:
            raise CatalogError("Mountain name is empty.")
        if key in self._by_id:
            return self._by_id[key]
        exact: list[Resort] = []
        for resort in self.resorts:
            names = [_norm(resort.name), _norm(resort.id.replace("-", " "))]
            names.extend(_norm(a) for a in resort.aliases)
            if key in names:
                exact.append(resort)
        if len(exact) == 1:
            return exact[0]
        if len(exact) > 1:
            names = ", ".join(r.name for r in exact)
            raise CatalogError(f"'{query}' matches more than one resort: {names}.")
        tokens = set(key.split())
        partial = []
        for resort in self.resorts:
            blob = _norm(resort.name)
            if tokens and tokens <= set(blob.split()):
                partial.append(resort)
        if len(partial) == 1:
            return partial[0]
        labels = [r.name for r in self.resorts]
        hints = get_close_matches(query, labels, n=4, cutoff=0.4)
        hint = f" Closest: {', '.join(hints)}." if hints else ""
        raise CatalogError(f"No resort named '{query}'.{hint}")


def _snotel(item: dict) -> SnotelSite:
    raw = item.get("snotel")
    if not isinstance(raw, dict):
        raise CatalogError(f"{item.get('id', 'resort')} needs a snotel block.")
    extra = set(raw) - {"station_id", "distance_km", "elevation_diff_m", "valid"}
    if extra:
        raise CatalogError(f"Unknown snotel fields: {', '.join(sorted(extra))}.")
    valid = raw.get("valid")
    if valid is not None and not isinstance(valid, bool):
        raise CatalogError(f"{item.get('id')} snotel.valid must be true, false, or null.")
    station_id = raw.get("station_id")
    distance = raw.get("distance_km")
    elev = raw.get("elevation_diff_m")
    if valid is None and any(value is not None for value in (station_id, distance, elev)):
        raise CatalogError(f"{item.get('id')} snotel fields must be null when valid is null.")
    if valid is not None and (station_id is None or distance is None or elev is None):
        raise CatalogError(f"{item.get('id')} snotel needs a station when valid is set.")
    return SnotelSite(
        station_id=station_id,
        distance_km=None if distance is None else float(distance),
        elevation_diff_m=None if elev is None else int(elev),
        valid=valid,
    )


def load_catalog(path: Path | None = None) -> tuple[Catalog, dict]:
    raw = json.loads((path or DATA_PATH).read_text())
    resorts = []
    seen: set[str] = set()
    for item in raw["resorts"]:
        if item["id"] in seen:
            raise CatalogError(f"Duplicate resort id '{item['id']}'.")
        seen.add(item["id"])
        resorts.append(
            Resort(
                id=item["id"],
                name=item["name"],
                aliases=list(item.get("aliases") or []),
                lat=float(item["lat"]),
                lon=float(item["lon"]),
                base_m=int(item["base_m"]),
                summit_m=int(item["summit_m"]),
                timezone=item["timezone"],
                country=item["country"],
                region=item["region"],
                opensnow_slug=item.get("opensnow_slug"),
                avalanche_center=dict(item["avalanche_center"]),
                snotel=_snotel(item),
            )
        )
    return Catalog(resorts), raw.get("meta") or {}
