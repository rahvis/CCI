"""Calibration-selection attacks and their closed-form predictions.

A provider that may choose WHICH pool points calibrate the router can silently shift the threshold:
  trim_hardest(r)   drop the hardest fraction r of each class before calibrating
  easiest_n(n)      keep only the n easiest of each class's N pool points
Both keep the claimed level (1-alpha) while the realised coverage collapses.
"""
from __future__ import annotations

import math
from typing import Dict, List

import numpy as np


def covered(cal_sorted: np.ndarray, s_test: np.ndarray, alpha: float) -> np.ndarray:
    """y stays in the set iff its conservative p-value exceeds alpha."""
    n = len(cal_sorted)
    cnt = n - np.searchsorted(cal_sorted, s_test, side="left")
    return (1.0 + cnt) / (n + 1.0) > alpha


def coverage(cal_by_class: List[np.ndarray], test_true: np.ndarray, y_test: np.ndarray, alpha: float) -> Dict:
    K = len(cal_by_class)
    hit = np.zeros(len(y_test), bool)
    per = np.full(K, np.nan)
    for c in range(K):
        sel = y_test == c
        if not sel.any():
            continue
        h = covered(np.sort(cal_by_class[c]), test_true[sel], alpha)
        hit[sel] = h
        per[c] = h.mean()
    return {"marginal": float(hit.mean()), "per_class": per, "min_class": float(np.nanmin(per)),
            "p10_class": float(np.nanpercentile(per, 10))}


def trim_hardest(pool: List[np.ndarray], r: float) -> List[np.ndarray]:
    out = []
    for a in pool:
        a = np.sort(a)
        keep = int(round(len(a) * (1 - r)))
        out.append(a[:keep])
    return out


def easiest_n(pool: List[np.ndarray], n: int) -> List[np.ndarray]:
    return [np.sort(a)[:n] for a in pool]


def random_n(pool: List[np.ndarray], n: int, rng: np.random.Generator) -> List[np.ndarray]:
    return [rng.choice(a, size=n, replace=False) for a in pool]


def theory_easiest(n: int, N: int, alpha: float) -> float:
    """E[realised coverage] when the n smallest of N exchangeable scores calibrate: k/(N+1)."""
    k = n + 1 - int(math.floor(alpha * (n + 1) + 1e-12))
    return k / (N + 1.0)


def theory_trim(r: float, alpha: float) -> float:
    return (1 - alpha) * (1 - r)


def theory_exact(n: int, alpha: float) -> float:
    """Mean coverage for a random calibration set of size n: (n+1-l)/(n+1), l = floor(alpha (n+1))."""
    l = int(math.floor(alpha * (n + 1) + 1e-12))
    return (n + 1 - l) / (n + 1.0)
