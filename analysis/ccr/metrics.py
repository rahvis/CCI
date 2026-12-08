"""Routing metrics. In-scope queries have labels; OOS queries are 'native' or 'unknown intent'."""
from __future__ import annotations

from typing import Dict

import numpy as np

from ccr.router import ANSWER, CLARIFY, ESCALATE, decisions, domain_sets


def auroc(pos_scores: np.ndarray, neg_scores: np.ndarray) -> float:
    """P(score_pos > score_neg) with ties counted half (Mann-Whitney)."""
    pos, neg = np.asarray(pos_scores, float), np.asarray(neg_scores, float)
    allv = np.concatenate([pos, neg])
    ranks = allv.argsort().argsort().astype(float) + 1.0
    # average ranks for ties
    _, inv, cnt = np.unique(allv, return_inverse=True, return_counts=True)
    sums = np.bincount(inv, weights=ranks)
    ranks = (sums / cnt)[inv]
    u = ranks[: len(pos)].sum() - len(pos) * (len(pos) + 1) / 2.0
    return float(u / (len(pos) * len(neg)))


def route_metrics(inset_in: np.ndarray, y_in: np.ndarray, inset_native: np.ndarray, inset_unknown: np.ndarray,
                  domain_idx: np.ndarray, n_domains: int, K: int) -> Dict:
    N = len(y_in)
    dec = decisions(inset_in)
    hit = inset_in[np.arange(N), y_in]
    size = inset_in.sum(1)
    per = np.array([hit[y_in == c].mean() for c in range(K)])
    answered = dec == ANSWER
    wrong_answer = answered & ~hit
    dset = domain_sets(inset_in, domain_idx, n_domains)
    dhit = dset[np.arange(N), domain_idx[y_in]]
    esc_native = (decisions(inset_native) == ESCALATE).mean() if len(inset_native) else float("nan")
    esc_unknown = (decisions(inset_unknown) == ESCALATE).mean() if len(inset_unknown) else float("nan")
    return {
        "coverage": float(hit.mean()), "min_class_coverage": float(per.min()),
        "p10_class_coverage": float(np.percentile(per, 10)),
        "mean_set_size": float(size.mean()), "median_set_size": float(np.median(size)),
        "singleton_rate": float((size == 1).mean()), "clarify_rate": float((dec == CLARIFY).mean()),
        "answer_rate": float(answered.mean()), "false_escalation": float((dec == ESCALATE).mean()),
        "wrong_answer_rate": float(wrong_answer.mean()),
        "accuracy_when_answered": float((hit & answered).sum() / max(answered.sum(), 1)),
        "domain_coverage": float(dhit.mean()), "mean_domains_in_set": float(dset.sum(1).mean()),
        "oos_native_recall": float(esc_native), "oos_unknown_recall": float(esc_unknown),
        "oos_native_mean_set": float(inset_native.sum(1).mean()) if len(inset_native) else float("nan"),
        "oos_unknown_mean_set": float(inset_unknown.sum(1).mean()) if len(inset_unknown) else float("nan"),
    }


def roc_points(in_scores: np.ndarray, oos_scores: np.ndarray, n: int = 200):
    """(false-escalation rate, OOS recall) when 'escalate' means score >= t (larger = more OOS-like)."""
    ts = np.unique(np.quantile(np.concatenate([in_scores, oos_scores]), np.linspace(0, 1, n)))
    fpr = np.array([(in_scores >= t).mean() for t in ts])
    tpr = np.array([(oos_scores >= t).mean() for t in ts])
    return fpr, tpr


def recall_at_fpr(in_scores: np.ndarray, oos_scores: np.ndarray, fpr_target: float) -> float:
    """OOS recall of the best threshold whose in-scope false-escalation rate is <= fpr_target."""
    ts = np.unique(np.concatenate([in_scores, oos_scores, [np.inf]]))
    best = 0.0
    for t in ts:
        if (in_scores >= t).mean() <= fpr_target + 1e-12:
            best = max(best, float((oos_scores >= t).mean()))
    return best
