"""OpenSnow reading guard. The script still does not fetch OpenSnow."""

from datetime import datetime, timedelta, timezone

import pytest

from snow_watch.opensnow_safety import (
    ReadingError,
    append_read,
    judge,
    maintainer_allows,
    read_log,
    reading_guard,
)

NOW = datetime(2026, 12, 7, 12, tzinfo=timezone.utc)


def test_maintainer_flag_is_on_in_the_repo():
    assert maintainer_allows() is True


def test_judge_stops_on_block_signals():
    assert judge(200, {})["action"] == "ok"
    assert judge(429, {})["action"] == "stop"
    assert judge(403, {})["action"] == "stop"
    assert judge(200, {"Retry-After": "30"})["action"] == "stop"
    assert judge(200, {"cf-mitigated": "challenge"})["action"] == "stop"
    assert judge(200, {}, marker="captcha")["action"] == "stop"
    assert judge(200, {}, marker="login wall")["action"] == "stop"
    assert judge(200, {"X-Note": "please login-wall"})["action"] == "stop"
    stopped = judge(429, {"Retry-After": "30"})
    assert stopped["backoff_hours"] == 24


def test_read_log_keeps_status_only_and_guard_backs_off(tmp_path):
    path = tmp_path / "reads.jsonl"
    append_read(path, at=NOW, page="brighton", http_status=200)
    append_read(path, at=NOW, page="brighton", http_status=429)
    rows = read_log(path)
    assert rows[0].keys() == {"at", "page", "http_status"}
    assert rows[1]["stop"] is True
    assert "snow" not in path.read_text()
    with pytest.raises(ReadingError):
        append_read(path, at=NOW, page="<html>captcha</html>", http_status=200)
    guard = reading_guard(rows, NOW + timedelta(hours=1), maintainer_enabled=True)
    assert guard["allow"] is False
    assert guard["reason"] == "backoff"
    assert guard["disabled"] is False
    later = reading_guard(rows, NOW + timedelta(hours=25), maintainer_enabled=True)
    assert later["allow"] is True


def test_two_stops_in_seven_days_disable_and_the_flag_overrides(tmp_path):
    first = NOW - timedelta(days=3)
    second = NOW - timedelta(days=1)
    events = [
        {"at": first.isoformat(), "page": "brighton", "http_status": 403, "stop": True},
        {"at": second.isoformat(), "page": "brighton", "http_status": 429, "stop": True},
    ]
    guard = reading_guard(events, NOW, maintainer_enabled=True)
    assert guard["disabled"] is True
    assert guard["reason"] == "auto"
    held = reading_guard(events, NOW, maintainer_enabled=False)
    assert held["reason"] == "maintainer"
    assert held["allow"] is False
    # A stop older than 7 days does not count toward the pair.
    old = [
        {
            "at": (NOW - timedelta(days=8)).isoformat(),
            "page": "alta",
            "http_status": 429,
            "stop": True,
        },
        {"at": NOW.isoformat(), "page": "alta", "http_status": 429, "stop": True},
    ]
    one = reading_guard(old, NOW, maintainer_enabled=True)
    assert one["disabled"] is False
    assert one["reason"] == "backoff"
