"""The three-outcome router: C(x) = {y : p_y(x) > alpha}; empty -> escalate, one -> answer, else clarify."""
from __future__ import annotations

from typing import Dict, List

import numpy as np

ESCALATE, ANSWER, CLARIFY = 0, 1, 2
NAMES = {ESCALATE: "escalate", ANSWER: "answer", CLARIFY: "clarify"}


def prediction_sets(P: np.ndarray, alpha: float) -> np.ndarray:
    return P > alpha


def decisions(inset: np.ndarray) -> np.ndarray:
    size = inset.sum(1)
    return np.where(size == 0, ESCALATE, np.where(size == 1, ANSWER, CLARIFY))


def domain_sets(inset: np.ndarray, domain_idx: np.ndarray, n_domains: int) -> np.ndarray:
    """Project intent sets to domain sets (boolean, N x n_domains); coverage can only increase."""
    out = np.zeros((inset.shape[0], n_domains), bool)
    for d in range(n_domains):
        out[:, d] = inset[:, domain_idx == d].any(1)
    return out


def menu(inset_row: np.ndarray, p_row: np.ndarray, domain_idx: np.ndarray, menu_max: int) -> Dict:
    """What the UI shows for a clarify outcome: intents if few, otherwise the domain projection."""
    idx = [int(i) for i in np.argsort(-p_row) if inset_row[i]]
    if len(idx) <= menu_max:
        return {"level": "intent", "items": idx}
    doms: List[int] = []
    for i in idx:
        d = int(domain_idx[i])
        if d not in doms:
            doms.append(d)
    return {"level": "domain", "items": doms}
