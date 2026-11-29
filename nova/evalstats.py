"""Paired statistics for `nova eval --compare` (pure, numpy only).

Two runs of the same rows give a pair of outcomes per row. Accuracy changes are judged with the exact McNemar
test (a two-sided binomial test on the discordant rows: right before / wrong after and the reverse), and the
size of a change with a paired bootstrap 95 % interval. With ~400 rows, a swing of a few rows is noise; the
p-value says so.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np


def mcnemar_exact(b: int, c: int) -> float:
    """Two-sided exact McNemar p-value. ``b``: rows right only in A; ``c``: rows right only in B."""
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    tail = sum(math.comb(n, i) for i in range(k + 1)) / 2.0**n
    return min(1.0, 2.0 * tail)


@dataclass(frozen=True)
class Interval:
    estimate: float
    low: float
    high: float


def paired_bootstrap(a: Sequence[bool], b: Sequence[bool], *, rounds: int, seed: int,
                     level: float = 0.95) -> Interval:
    """Bootstrap interval for mean(b) - mean(a) over the same rows (resampling rows, keeping pairs)."""
    if len(a) != len(b):
        raise ValueError("paired runs need the same rows")
    if not a:
        return Interval(math.nan, math.nan, math.nan)
    diff = np.asarray(b, dtype=float) - np.asarray(a, dtype=float)
    rng = np.random.default_rng(seed)
    picks = rng.integers(0, len(diff), size=(rounds, len(diff)))
    means = diff[picks].mean(axis=1)
    tail = (1.0 - level) / 2.0
    return Interval(float(diff.mean()), float(np.quantile(means, tail)), float(np.quantile(means, 1.0 - tail)))


def interval(values: Sequence[bool], *, rounds: int, seed: int, level: float = 0.95) -> Interval:
    """Bootstrap interval for a single rate."""
    if not values:
        return Interval(math.nan, math.nan, math.nan)
    data = np.asarray(values, dtype=float)
    rng = np.random.default_rng(seed)
    means = data[rng.integers(0, len(data), size=(rounds, len(data)))].mean(axis=1)
    tail = (1.0 - level) / 2.0
    return Interval(float(data.mean()), float(np.quantile(means, tail)), float(np.quantile(means, 1.0 - tail)))
