"""Small cached HTTP GET. No API keys."""

from __future__ import annotations

import json
from pathlib import Path
from urllib.request import Request, urlopen

USER_AGENT = "snow-watch/0.1 (personal powder alerts; +https://github.com/tradersnow222/snow-watch)"

NWS_TTL_S = 30 * 60
OPEN_METEO_TTL_S = 60 * 60


class FetchError(Exception):
    pass


class FileCache:
    def __init__(self, root: Path):
        self.root = root

    def _path(self, url: str) -> Path:
        import hashlib

        digest = hashlib.sha256(url.encode()).hexdigest()
        return self.root / digest

    def get(self, url: str, max_age_s: int) -> bytes | None:
        path = self._path(url)
        if not path.exists():
            return None
        import time

        if time.time() - path.stat().st_mtime > max_age_s:
            return None
        return path.read_bytes()

    def put(self, url: str, data: bytes) -> None:
        path = self._path(url)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(data)
        tmp.replace(path)


def get_json(url: str, headers: dict, cache: FileCache, ttl_s: int, opener=urlopen) -> dict:
    cached = cache.get(url, ttl_s)
    if cached is not None:
        return json.loads(cached)
    req = Request(url, headers=headers)
    try:
        with opener(req, timeout=30) as resp:
            raw = resp.read()
    except Exception as exc:
        raise FetchError(str(exc)) from exc
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise FetchError(f"response was not JSON for {url}") from exc
    cache.put(url, raw)
    return payload
