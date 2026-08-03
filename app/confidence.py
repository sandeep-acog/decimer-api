"""Confidence summaries over a SMILES token sequence."""
import math
from collections.abc import Sequence


def summarize(probs: Sequence[float]) -> dict[str, float | int | None]:
    """Three views of the same token probabilities.

    geometric_mean  sequence probability averaged in log space, so long SMILES
                    don't underflow the way a raw product would
    arithmetic_mean plain average
    min_token       weakest link; one shaky ring junction or stereo bond can
                    invalidate the string even when the average looks fine
    """
    values = []
    for p in probs:
        try:
            values.append(min(max(float(p), 0.0), 1.0))
        except (TypeError, ValueError):
            continue

    if not values:
        return {
            "geometric_mean": None,
            "arithmetic_mean": None,
            "min_token": None,
            "min_token_index": None,
            "token_count": 0,
        }

    lowest = min(values)
    if lowest <= 0.0:
        geometric = 0.0
    else:
        geometric = math.exp(sum(math.log(v) for v in values) / len(values))

    return {
        "geometric_mean": geometric,
        "arithmetic_mean": sum(values) / len(values),
        "min_token": lowest,
        "min_token_index": values.index(lowest),
        "token_count": len(values),
    }
