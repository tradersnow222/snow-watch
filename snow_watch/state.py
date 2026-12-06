"""Dedupe state. The same alert is not sent twice unless the total moves by 3 inches."""

from __future__ import annotations

import json
from pathlib import Path


class StateError(Exception):
    pass


def empty_state() -> dict:
    return {"version": 1, "sent": {}}


def load_state(path: Path | str) -> dict:
    file = Path(path)
    if not file.exists():
        return empty_state()
    try:
        data = json.loads(file.read_text())
    except json.JSONDecodeError as exc:
        raise StateError("State file is not valid JSON.") from exc
    if (
        not isinstance(data, dict)
        or data.get("version") != 1
        or not isinstance(data.get("sent"), dict)
    ):
        raise StateError("State file must be version 1 with a sent map.")
    return data


def save_state(path: Path | str, state: dict) -> None:
    file = Path(path)
    file.parent.mkdir(parents=True, exist_ok=True)
    tmp = file.with_suffix(file.suffix + ".tmp")
    tmp.write_text(json.dumps(state, indent=2) + "\n")
    tmp.replace(file)
