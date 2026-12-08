"""Baselines that use a K-way NORMALISED posterior (what a softmax classifier, e.g. CICC, provides).

Because every candidate scores the same query tokens, softmax over the summed log-probabilities of
the K intents is the Bayes posterior under a uniform prior; temperature scaling can only flatten it.
"""
from __future__ import annotations

import math

import numpy as np
from scipy.optimize import minimize_scalar


def posterior(S_sum: np.ndarray, T: float = 1.0) -> np.ndarray:
    Z = S_sum / T
    Z = Z - Z.max(1, keepdims=True)
    P = np.exp(Z)
    return P / P.sum(1, keepdims=True)


def fit_temperature(S_cal: np.ndarray, y_cal: np.ndarray) -> float:
    def nll(logT):
        P = posterior(S_cal, math.exp(logT))
        return -np.log(np.clip(P[np.arange(len(y_cal)), y_cal], 1e-300, None)).mean()
    r = minimize_scalar(nll, bounds=(math.log(0.2), math.log(50.0)), method="bounded")
    return float(math.exp(r.x))


def lac_nonconformity(P: np.ndarray) -> np.ndarray:
    return 1.0 - P


def marginal_set(P: np.ndarray, cal_true_nc: np.ndarray, alpha: float) -> np.ndarray:
    """Split-conformal LAC set with a single global quantile (the CICC-style marginal baseline)."""
    n = len(cal_true_nc)
    k = int(math.ceil((n + 1) * (1 - alpha)))
    q = np.inf if k > n else np.sort(cal_true_nc)[k - 1]
    return lac_nonconformity(P) <= q
