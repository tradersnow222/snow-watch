"""Weekends, a short holiday list, and the day name used in alert reasons."""

from __future__ import annotations

from datetime import date, timedelta


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    first = date(year, month, 1)
    shift = (weekday - first.weekday()) % 7
    return first + timedelta(days=shift + 7 * (n - 1))


def is_busy(day: date) -> bool:
    if day.weekday() >= 5:
        return True
    if (day.month, day.day) in {(1, 1), (7, 4), (12, 24), (12, 25), (12, 31)}:
        return True
    if day == _nth_weekday(day.year, 1, 0, 3):
        return True
    if day == _nth_weekday(day.year, 2, 0, 3):
        return True
    thanksgiving = _nth_weekday(day.year, 11, 3, 4)
    if day in {thanksgiving, thanksgiving + timedelta(days=1)}:
        return True
    return False


def day_name(day: date) -> str:
    return day.strftime("%A")
