"""Per-source bias and weights. Pure functions. No files and no network.

Rules, also stated in the README:

Bias is the mean of forecast minus observed snow for one mountain, one source,
and one 24 hour lead bucket, using the last 20 checks. Fewer than 3 checks
leaves the bias at 0. The bias is capped at 6 inches either way.

A source weight is 1 divided by the mean absolute residual of its last 20
checks plus 0.5 inch. The residual is forecast minus observed minus that
bucket's bias. Fewer than 3 checks leaves the source unlearned, and an
unlearned source keeps a raw weight of 1. At score time the weights of the
sources in that blend are scaled so they sum to 1.

OpenSnow rows in the local log count toward local bias. They stay shareable
false and are omitted from export_calibration.
"""

from __future__ import annotations

from dataclasses import dataclass, field

MIN_SAMPLES = 3
WINDOW = 20
BIAS_CAP_IN = 6.0
WEIGHT_PAD_IN = 0.5
LEAD_CAP_H = 168

BIAS_RULE = (
    "Bias is the mean of forecast minus observed snow for one mountain, one source, "
    "and one 24 hour lead bucket, using the last 20 checks. Fewer than 3 checks "
    "leaves the bias at 0. The bias is capped at 6 inches either way."
)
WEIGHT_RULE = (
    "A source weight is 1 divided by the mean absolute residual of its last 20 "
    "checks plus 0.5 inch. The residual is forecast minus observed minus that "
    "bucket's bias. Fewer than 3 checks leaves the source unlearned, and an "
    "unlearned source keeps a raw weight of 1. At score time the weights of the "
    "sources in that blend are scaled so they sum to 1."
)


def lead_bucket(lead_h: float) -> int:
    if lead_h < 0:
        lead_h = 0
    return min(LEAD_CAP_H, int(lead_h // 24) * 24)


def _clamp(value: float, limit: float) -> float:
    return max(-limit, min(limit, value))


def _mean(values: list[float]) -> float:
    return sum(values) / len(values)


@dataclass
class Calibration:
    biases: dict[tuple[str, str, int], float] = field(default_factory=dict)
    counts: dict[tuple[str, str, int], int] = field(default_factory=dict)
    weights: dict[str, float] = field(default_factory=dict)
    bias_rows: dict[tuple[str, str, int], list[dict]] = field(default_factory=dict)
    source_rows: dict[str, list[dict]] = field(default_factory=dict)

    def bias_in(self, resort_id: str, source_id: str, lead_h: float) -> float:
        return self.biases.get((resort_id, source_id, lead_bucket(lead_h)), 0.0)

    def raw_weight(self, source_id: str) -> float:
        return self.weights.get(source_id, 1.0)

    def to_dict(self) -> dict:
        biases = []
        for (resort_id, source_id, bucket), bias in sorted(self.biases.items()):
            biases.append(
                {
                    "resort_id": resort_id,
                    "source_id": source_id,
                    "lead_h": bucket,
                    "bias_in": bias,
                    "n": self.counts.get((resort_id, source_id, bucket), 0),
                    "shareable": source_id != "opensnow",
                }
            )
        return {"biases": biases, "weights": dict(sorted(self.weights.items()))}


def empty_calibration() -> Calibration:
    return Calibration()


def _check_row(event: dict) -> dict | None:
    if event.get("kind") != "forecast_check":
        return None
    return {
        "resort_id": event["resort_id"],
        "source_id": event["source_id"],
        "lead_h": float(event["lead_h"]),
        "forecast_in": float(event["forecast_in"]),
        "observed_in": float(event["observed_in"]),
        "shareable": event.get("shareable", event["source_id"] != "opensnow"),
    }


def _biases_from(rows: dict[tuple[str, str, int], list[dict]]) -> tuple[dict, dict]:
    biases = {}
    counts = {}
    for key, items in rows.items():
        counts[key] = len(items)
        if len(items) < MIN_SAMPLES:
            biases[key] = 0.0
            continue
        errors = [item["forecast_in"] - item["observed_in"] for item in items]
        biases[key] = round(_clamp(_mean(errors), BIAS_CAP_IN), 4)
    return biases, counts


def _weights_from(rows: dict[str, list[dict]], biases: dict) -> dict[str, float]:
    weights = {}
    for source_id, items in rows.items():
        if len(items) < MIN_SAMPLES:
            continue
        residuals = []
        for item in items:
            key = (item["resort_id"], source_id, lead_bucket(item["lead_h"]))
            bias = biases.get(key, 0.0)
            residuals.append(abs(item["forecast_in"] - item["observed_in"] - bias))
        weights[source_id] = round(1.0 / (_mean(residuals) + WEIGHT_PAD_IN), 4)
    return weights


def _windows(events: list[dict]) -> tuple[dict, dict]:
    bias_rows: dict[tuple[str, str, int], list[dict]] = {}
    source_rows: dict[str, list[dict]] = {}
    for event in events:
        row = _check_row(event)
        if row is None:
            continue
        key = (row["resort_id"], row["source_id"], lead_bucket(row["lead_h"]))
        bias_rows[key] = (bias_rows.get(key, []) + [row])[-WINDOW:]
        source_rows[row["source_id"]] = (source_rows.get(row["source_id"], []) + [row])[-WINDOW:]
    return bias_rows, source_rows


def calibrate(events: list[dict]) -> Calibration:
    """Rebuild bias and weights from a whole log. Ignores tap events."""
    bias_rows, source_rows = _windows(events)
    biases, counts = _biases_from(bias_rows)
    return Calibration(
        biases=biases,
        counts=counts,
        weights=_weights_from(source_rows, biases),
        bias_rows=bias_rows,
        source_rows=source_rows,
    )


def fold(state: Calibration, event: dict) -> Calibration:
    """One more log row. The last 20 checks in each bucket are kept."""
    bias_rows = {key: list(rows) for key, rows in state.bias_rows.items()}
    source_rows = {key: list(rows) for key, rows in state.source_rows.items()}
    row = _check_row(event)
    if row is not None:
        key = (row["resort_id"], row["source_id"], lead_bucket(row["lead_h"]))
        bias_rows[key] = (bias_rows.get(key, []) + [row])[-WINDOW:]
        source_rows[row["source_id"]] = (source_rows.get(row["source_id"], []) + [row])[-WINDOW:]
    biases, counts = _biases_from(bias_rows)
    return Calibration(
        biases=biases,
        counts=counts,
        weights=_weights_from(source_rows, biases),
        bias_rows=bias_rows,
        source_rows=source_rows,
    )


def calibration_from_dict(payload: dict) -> Calibration:
    biases = {}
    counts = {}
    for row in payload.get("biases") or []:
        key = (row["resort_id"], row["source_id"], int(row["lead_h"]))
        biases[key] = float(row["bias_in"])
        counts[key] = int(row.get("n") or 0)
    weights = {source: float(value) for source, value in (payload.get("weights") or {}).items()}
    return Calibration(biases=biases, counts=counts, weights=weights)
