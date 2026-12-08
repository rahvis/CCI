"""Conformal p-values (conservative form) with per-intent (Mondrian) or global calibration."""
from __future__ import annotations

import math
from typing import List

import numpy as np


class Mondrian:
    """p_y(x) = (1 + #{i in cal_y : s_i >= s(x,y)}) / (n_y + 1)."""

    def __init__(self, cal_scores: np.ndarray, cal_labels: np.ndarray, K: int):
        self.K = K
        self.sorted: List[np.ndarray] = [np.sort(cal_scores[cal_labels == c]) for c in range(K)]
        self.n = np.array([len(a) for a in self.sorted])

    def pvalues(self, M: np.ndarray) -> np.ndarray:
        P = np.empty(M.shape, float)
        for c in range(self.K):
            a = self.sorted[c]
            cnt = len(a) - np.searchsorted(a, M[:, c], side="left")
            P[:, c] = (1.0 + cnt) / (len(a) + 1.0)
        return P

    def resolution(self) -> np.ndarray:
        """Smallest attainable p-value per intent, 1/(n_y+1)."""
        return 1.0 / (self.n + 1.0)


class Global:
    def __init__(self, cal_scores: np.ndarray):
        self.sorted = np.sort(cal_scores)

    def pvalues(self, M: np.ndarray) -> np.ndarray:
        n = len(self.sorted)
        cnt = n - np.searchsorted(self.sorted, M.ravel(), side="left")
        return ((1.0 + cnt) / (n + 1.0)).reshape(M.shape)


def threshold_index(n: int, alpha: float) -> int:
    """Number of calibration scores that must be >= s for y to stay in the set: floor(alpha*(n+1))."""
    return int(math.floor(alpha * (n + 1) + 1e-12))
