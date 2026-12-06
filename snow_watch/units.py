"""Unit conversion. Scoring uses inches, Fahrenheit, and mph."""

from __future__ import annotations

M_TO_FT = 3.28084
MM_TO_IN = 1 / 25.4
KMH_TO_MPH = 1 / 1.60934
LAPSE_F_PER_KFT = 3.5


def c_to_f(celsius: float) -> float:
    return celsius * 9 / 5 + 32


def f_to_c(fahrenheit: float) -> float:
    return (fahrenheit - 32) * 5 / 9


def mm_to_in(mm: float) -> float:
    return mm * MM_TO_IN


def m_to_ft(meters: float) -> float:
    return meters * M_TO_FT


def kmh_to_mph(kmh: float) -> float:
    return kmh * KMH_TO_MPH


def in_to_cm(inches: float) -> float:
    return inches * 2.54


def mph_to_kmh(mph: float) -> float:
    return mph * 1.60934


def lapse_f(temp_f: float, from_ft: float, to_ft: float) -> float:
    """Move a temperature to another elevation. Higher is colder."""
    return temp_f - LAPSE_F_PER_KFT * (to_ft - from_ft) / 1000.0


def snow_to_display(inches: float | None, units: str) -> tuple[float | None, str]:
    if inches is None:
        return None, "cm" if units == "metric" else "in"
    if units == "metric":
        return round(in_to_cm(inches), 1), "cm"
    return round(inches, 1), "in"


def temp_to_display(temp_f: float | None, units: str) -> tuple[float | None, str]:
    if temp_f is None:
        return None, "C" if units == "metric" else "F"
    if units == "metric":
        return round(f_to_c(temp_f), 1), "C"
    return round(temp_f, 1), "F"


def wind_to_display(mph: float | None, units: str) -> tuple[float | None, str]:
    if mph is None:
        return None, "km/h" if units == "metric" else "mph"
    if units == "metric":
        return round(mph_to_kmh(mph), 0), "km/h"
    return round(mph, 0), "mph"


def elev_to_display(feet: float | None, units: str) -> tuple[float | None, str]:
    if feet is None:
        return None, "m" if units == "metric" else "ft"
    if units == "metric":
        return round(feet / M_TO_FT), "m"
    return round(feet), "ft"


def fmt_num(value: float) -> str:
    rounded = round(float(value), 1)
    if abs(rounded - round(rounded)) < 0.05:
        return str(int(round(rounded)))
    return f"{rounded:.1f}"
