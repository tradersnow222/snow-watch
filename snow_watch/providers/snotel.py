"""SNOTEL hook. v1 does not fetch observations.

The catalog records a nearby station when one is within 15 km. NRCS publishes
the public observations. fetch_snotel still returns None. The verification log
uses observation_channel to choose snotel or the rider's own report.
"""

from __future__ import annotations

from snow_watch.models import Resort


def fetch_snotel(resort: Resort) -> None:
    del resort
    return None


def observation_channel(resort: Resort) -> str:
    """snotel when the catalog station is valid. Otherwise the rider reports the snow."""
    site = resort.snotel
    if site.valid is True and site.station_id:
        return "snotel"
    return "rider"
