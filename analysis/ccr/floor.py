"""The simplex floor.

For any K-way normalised scorer P(.|x) (a point of the probability simplex) and nonconformity
s(x,y) = 1 - P(y|x), the best label y* has P >= 1/K, i.e. s(x,y*) <= 1 - 1/K for EVERY x (in-scope or not).
With calibration scores of class y*, its conformal p-value therefore satisfies
        p_{y*}(x) >= (1 + M_{y*}) / (n_{y*} + 1),   M_y = #{i in cal_y : s_i >= 1 - 1/K},
so a router that escalates when every p_y <= alpha can only ever fire if (1+M)/(n+1) <= alpha for the
relevant class; it does not improve with more calibration data.
"""
from __future__ import annotations

import numpy as np


def gamma_by_class(P_true: np.ndarray, y: np.ndarray, K: int):
    """Per-class M_y, n_y and gamma_y = M_y/n_y, using the tie-inclusive cutoff P <= 1/K."""
    thr = 1.0 / K
    M = np.zeros(K, int)
    n = np.zeros(K, int)
    for c in range(K):
        sel = y == c
        n[c] = sel.sum()
        M[c] = (P_true[sel] <= thr + 1e-12).sum()
    return M, n, M / np.maximum(n, 1)


def floor_pvalues(M: np.ndarray, n: np.ndarray) -> np.ndarray:
    return (1.0 + M) / (n + 1.0)


def global_floor(P_true: np.ndarray, K: int):
    M = int((P_true <= 1.0 / K + 1e-12).sum())
    n = len(P_true)
    return M, n, M / n, (1.0 + M) / (n + 1.0)
