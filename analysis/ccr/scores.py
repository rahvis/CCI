"""From raw teacher-forced log-probabilities to nonconformity scores.

A scored record holds, for each candidate in ``cands``, the SUM of token log-probabilities of the
query span under the prompt ``Intent: <label>\\nQuery:`` and the number of scored tokens ``n`` (the
same query tokens for every candidate).  Label index ``K`` is the generic label.

Nonconformity (smaller = more typical for intent y):
  plain_mean  -mean_lp(y)                         plain_sum  -sum_lp(y)
  llr_mean    mean_lp(generic) - mean_lp(y)       llr_sum    sum_lp(generic) - sum_lp(y)
"""
from __future__ import annotations

from typing import Dict, List

import numpy as np

VARIANTS = ("llr_mean", "llr_sum", "plain_mean", "plain_sum")


def nonconf(variant: str, s_y, s_g, n):
    s_y, s_g, n = np.asarray(s_y, float), np.asarray(s_g, float), np.asarray(n, float)
    if variant == "plain_mean":
        return -(s_y / n)
    if variant == "plain_sum":
        return -s_y
    if variant == "llr_mean":
        return (s_g - s_y) / n
    if variant == "llr_sum":
        return s_g - s_y
    raise ValueError(variant)


def full_matrix(records: List[dict], K: int) -> Dict[str, np.ndarray]:
    """Records scored against all K+1 labels -> dict with S (N,K+1), n (N,), y, kind, ids."""
    if not records:
        raise ValueError("no records")
    for r in records:
        if len(r["s"]) != K + 1 or list(r["cands"]) != list(range(K + 1)):
            raise ValueError(f"record {r['id']} is not a full K+1 record")
    S = np.array([r["s"] for r in records], float)
    Nn = np.array([r["n"] for r in records], int)
    n = Nn[:, 0]
    if not (Nn == n[:, None]).all():
        raise ValueError("scored span length differs across candidates")
    return {"S": S, "n": n, "y": np.array([r["y"] for r in records]),
            "kind": np.array([r["kind"] for r in records]), "ids": np.array([r["id"] for r in records])}


def true_generic(records: List[dict], K: int) -> Dict[str, np.ndarray]:
    """Calibration-style records: returns s_true, s_gen, n, y (works for [y,K] and full records)."""
    s_true, s_gen, nn, y, ids = [], [], [], [], []
    for r in records:
        c = list(r["cands"])
        d = dict(zip(c, r["s"]))
        dn = dict(zip(c, r["n"]))
        yy = int(r["y"])
        if yy not in d or K not in d:
            raise ValueError(f"record {r['id']} lacks the true or generic candidate")
        if dn[yy] != dn[K]:
            raise ValueError("scored span length differs between true and generic prompt")
        s_true.append(d[yy]); s_gen.append(d[K]); nn.append(dn[yy]); y.append(yy); ids.append(r["id"])
    return {"s_true": np.array(s_true), "s_gen": np.array(s_gen), "n": np.array(nn),
            "y": np.array(y), "ids": np.array(ids)}


def nonconf_matrix(variant: str, full: Dict[str, np.ndarray], K: int) -> np.ndarray:
    S, n = full["S"], full["n"]
    return nonconf(variant, S[:, :K], S[:, K:K + 1], n[:, None])


def nonconf_true(variant: str, tg: Dict[str, np.ndarray]) -> np.ndarray:
    return nonconf(variant, tg["s_true"], tg["s_gen"], tg["n"])
