"""SNOTEL hook. v1 does not fetch observations.

NRCS publishes public snowpack data. A later version can read a station here.
The function returns None so callers stay on forecast sources.
"""

from __future__ import annotations

from snow_watch.models import Resort


def fetch_snotel(resort: Resort) -> None:
    del resort
    return None
