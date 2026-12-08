"""Experiment pipeline for the CCR letter. Pure functions over score arrays; no VM access.

Roles of the data (see ccr.data): cal_val calibrates, test_* evaluate, dev_* gate the design.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional

import numpy as np

from ccr import attack, floor, metrics, normalized, scores
from ccr.io import read_jsonl
from ccr.pvalues import Global, Mondrian


@dataclass
class Full:
    S: np.ndarray
    n: np.ndarray
    y: np.ndarray
    kind: np.ndarray
    ids: np.ndarray


def load_full(path, K: int) -> Full:
    f = scores.full_matrix(read_jsonl(path), K)
    return Full(f["S"], f["n"], f["y"], f["kind"], f["ids"])


def load_true(path, K: int) -> Dict[str, np.ndarray]:
    return scores.true_generic(read_jsonl(path), K)


def as_dict(f: Full) -> dict:
    return {"S": f.S, "n": f.n, "y": f.y}


def nc_matrix(f: Full, variant: str, K: int) -> np.ndarray:
    return scores.nonconf_matrix(variant, as_dict(f), K)


# ------------------------------------------------------------------------------------------------
# calibrated routers
# ------------------------------------------------------------------------------------------------

def mondrian_sets(cal_nc: np.ndarray, cal_y: np.ndarray, test_nc: np.ndarray, K: int, alpha: float):
    P = Mondrian(cal_nc, cal_y, K).pvalues(test_nc)
    return P, P > alpha


def global_sets(cal_nc: np.ndarray, test_nc: np.ndarray, alpha: float):
    P = Global(cal_nc).pvalues(test_nc)
    return P, P > alpha


def gate(dev_eval: Full, dev_oos: Optional[Full], dev_cal: dict, K: int, alpha: float = 0.1,
         variants=scores.VARIANTS) -> Dict[str, dict]:
    """Design gate G1: per scoring variant, dev top-1 accuracy, mean set size, coverage, OOS recall."""
    out = {}
    acc = float((dev_eval.S[:, :K].argmax(1) == dev_eval.y).mean())
    for v in variants:
        cal = scores.nonconf_true(v, dev_cal)
        P, inset = mondrian_sets(cal, dev_cal["y"], nc_matrix(dev_eval, v, K), K, alpha)
        inset_o = mondrian_sets(cal, dev_cal["y"], nc_matrix(dev_oos, v, K), K, alpha)[1] if dev_oos is not None else None
        hit = inset[np.arange(len(dev_eval.y)), dev_eval.y]
        out[v] = {"top1_accuracy": acc, "coverage": float(hit.mean()), "mean_set_size": float(inset.sum(1).mean()),
                  "median_set_size": float(np.median(inset.sum(1))), "singleton_rate": float((inset.sum(1) == 1).mean()),
                  "false_escalation": float((inset.sum(1) == 0).mean()),
                  "oos_recall": float((inset_o.sum(1) == 0).mean()) if inset_o is not None else None,
                  "oos_mean_set": float(inset_o.sum(1).mean()) if inset_o is not None else None,
                  "n_eval": int(len(dev_eval.y)), "n_oos": int(len(dev_oos.y)) if dev_oos is not None else 0, "n_cal": int(len(cal))}
    return out


# ------------------------------------------------------------------------------------------------
# bootstrap
# ------------------------------------------------------------------------------------------------

def bootstrap_ci(stat, arrays: List[np.ndarray], B: int = 1000, seed: int = 0, level: float = 0.95):
    """stat(*resampled_arrays) -> float; each array is resampled independently along axis 0."""
    rng = np.random.default_rng(seed)
    vals = []
    for _ in range(B):
        res = [a[rng.integers(0, len(a), len(a))] for a in arrays]
        vals.append(stat(*res))
    lo, hi = np.quantile(vals, [(1 - level) / 2, 1 - (1 - level) / 2])
    return float(lo), float(hi)


# ------------------------------------------------------------------------------------------------
# main analysis
# ------------------------------------------------------------------------------------------------

def table_rows(cal_val_true: dict, cal_full: Full, test_in: Full, oos_nat: Full, oos_unk: Full,
               domain_idx: np.ndarray, n_domains: int, K: int, variant: str, alpha: float) -> Dict[str, dict]:
    """Table I: every router calibrated on the SAME official validation split (the normalised baselines
    need all-K scores and therefore use the all-K subset of it, 6 per intent)."""
    rows: Dict[str, dict] = {}

    def add(name, inset_in, inset_nat, inset_unk):
        rows[name] = metrics.route_metrics(inset_in, test_in.y, inset_nat, inset_unk, domain_idx, n_domains, K)

    nc_cal = scores.nonconf_true(variant, cal_val_true)
    nc_in, nc_nat, nc_unk = (nc_matrix(f, variant, K) for f in (test_in, oos_nat, oos_unk))
    # ours: LLR + per-intent p-values
    _, a = mondrian_sets(nc_cal, cal_val_true["y"], nc_in, K, alpha)
    _, b = mondrian_sets(nc_cal, cal_val_true["y"], nc_nat, K, alpha)
    _, c = mondrian_sets(nc_cal, cal_val_true["y"], nc_unk, K, alpha)
    add("ours", a, b, c)
    # ours with one global threshold instead of per-intent calibration
    _, a = global_sets(nc_cal, nc_in, alpha)
    _, b = global_sets(nc_cal, nc_nat, alpha)
    _, c = global_sets(nc_cal, nc_unk, alpha)
    add("ours_global", a, b, c)
    # plain (unnormalised, no generic prompt) per-intent
    pv = "plain_mean"
    pc = scores.nonconf_true(pv, cal_val_true)
    _, a = mondrian_sets(pc, cal_val_true["y"], nc_matrix(test_in, pv, K), K, alpha)
    _, b = mondrian_sets(pc, cal_val_true["y"], nc_matrix(oos_nat, pv, K), K, alpha)
    _, c = mondrian_sets(pc, cal_val_true["y"], nc_matrix(oos_unk, pv, K), K, alpha)
    add("plain_mondrian", a, b, c)

    # normalised baselines (K-way posterior); calibrated on the all-K subset of the validation split
    Sc = cal_full.S[:, :K]
    ycal = cal_full.y
    T1, Tstar = 1.0, normalized.fit_temperature(Sc, ycal)
    for name, T in (("norm_marginal_T1", T1), ("norm_marginal_Tstar", Tstar)):
        Pc = normalized.posterior(Sc, T)
        nc_true = 1 - Pc[np.arange(len(ycal)), ycal]
        sets = [normalized.marginal_set(normalized.posterior(f.S[:, :K], T), nc_true, alpha) for f in (test_in, oos_nat, oos_unk)]
        add(name, *sets)
    Pc = normalized.posterior(Sc, 1.0)
    nc_true = 1 - Pc[np.arange(len(ycal)), ycal]
    mond = Mondrian(nc_true, ycal, K)
    sets = [mond.pvalues(1 - normalized.posterior(f.S[:, :K], 1.0)) > alpha for f in (test_in, oos_nat, oos_unk)]
    add("norm_mondrian", *sets)
    rows["_meta"] = {"temperature_star": Tstar}
    return rows


def floor_analysis(cal_full: Full, test_in: Full, oos_nat: Full, oos_unk: Full, K: int, alpha: float) -> dict:
    """The simplex floor measured on the Gemma channel posterior (T=1 and the fitted temperature)."""
    out = {}
    Sc = cal_full.S[:, :K]
    for name, T in (("T1", 1.0), ("Tstar", normalized.fit_temperature(Sc, cal_full.y))):
        Pc = normalized.posterior(Sc, T)
        Pt = Pc[np.arange(len(cal_full.y)), cal_full.y]
        M, n, g = floor.gamma_by_class(Pt, cal_full.y, K)
        gM, gn, gamma, fl = floor.global_floor(Pt, K)
        nc_true = 1 - Pt
        ks = np.sort(nc_true)
        # observed global p-values of the top-ranked label on every kind of query
        def top_p(f: Full):
            P = normalized.posterior(f.S[:, :K], T)
            s_top = 1 - P.max(1)
            cnt = len(ks) - np.searchsorted(ks, s_top, side="left")
            return (1.0 + cnt) / (len(ks) + 1.0)
        pin, pnat, punk = top_p(test_in), top_p(oos_nat), top_p(oos_unk)
        out[name] = {
            "T": T, "gamma": gamma, "global_floor": fl, "M": gM, "n": gn,
            "gamma_class_median": float(np.median(g)), "gamma_class_min": float(g.min()), "gamma_class_max": float(g.max()),
            "frac_classes_floor_le_alpha": float(((1.0 + M) / (n + 1.0) <= alpha).mean()),
            "min_top_p_in": float(pin.min()), "min_top_p_native": float(pnat.min()), "min_top_p_unknown": float(punk.min()),
            "floor_holds": bool(min(pin.min(), pnat.min(), punk.min()) >= fl - 1e-12),
            "escalated_in": float((pin <= alpha).mean()), "escalated_native": float((pnat <= alpha).mean()),
            "escalated_unknown": float((punk <= alpha).mean()),
            "tokens_prob_leq_inv_k_in_scope": float((Pt <= 1.0 / K).mean()),
        }
    return out


def ood_curves(cal_val_true: dict, cal_full: Full, test_in: Full, oos_nat: Full, oos_unk: Full, dev_in: Optional[Full],
               dev_oos: Optional[Full], K: int, variant: str, alpha_grid=(0.01, 0.02, 0.05, 0.1, 0.15, 0.2, 0.3)) -> dict:
    """Out-of-scope detection: ROC-style summaries for ours (sweep alpha) and the alternatives."""
    res: dict = {}
    nc_cal = scores.nonconf_true(variant, cal_val_true)
    mond = Mondrian(nc_cal, cal_val_true["y"], K)
    P = {k: mond.pvalues(nc_matrix(f, variant, K)) for k, f in (("in", test_in), ("nat", oos_nat), ("unk", oos_unk))}
    # continuous scores: larger = more out-of-scope
    cont = {"ours_credibility": {k: -v.max(1) for k, v in P.items()}}
    Sc = cal_full.S[:, :K]
    Ts = normalized.fit_temperature(Sc, cal_full.y)
    for name, T in (("msp_T1", 1.0), ("msp_Tstar", Ts)):
        cont[name] = {k: -normalized.posterior(f.S[:, :K], T).max(1) for k, f in (("in", test_in), ("nat", oos_nat), ("unk", oos_unk))}
    cont["max_llr"] = {k: nc_matrix(f, variant, K).min(1) for k, f in (("in", test_in), ("nat", oos_nat), ("unk", oos_unk))}
    # CICC-OOS (den Hengst et al.): small-alpha LAC set size, (alpha, threshold) tuned on OOS-labelled dev data
    Pc = normalized.posterior(Sc, 1.0)
    nc_true = 1 - Pc[np.arange(len(cal_full.y)), cal_full.y]

    def lac_size(f: Full, a: float) -> np.ndarray:
        return normalized.marginal_set(normalized.posterior(f.S[:, :K], 1.0), nc_true, a).sum(1)

    best = None
    if dev_in is not None and dev_oos is not None:
        for a in (0.001, 0.002, 0.005, 0.01, 0.02, 0.05):
            si, so = lac_size(dev_in, a), lac_size(dev_oos, a)
            for th in range(2, K + 1):
                tp, fp, fn = (so >= th).sum(), (si >= th).sum(), (so < th).sum()
                f1 = 2 * tp / max(2 * tp + fp + fn, 1)
                if best is None or f1 > best[0]:
                    best = (float(f1), a, th)
    if best is not None:
        _, a, th = best
        res["cicc_oos"] = {"alpha": a, "threshold": th, "dev_f1": best[0]}
        for k, f in (("in", test_in), ("nat", oos_nat), ("unk", oos_unk)):
            res["cicc_oos"][f"flag_{k}"] = float((lac_size(f, a) >= th).mean())
        cont["cicc_oos_size"] = {k: lac_size(f, a).astype(float) for k, f in (("in", test_in), ("nat", oos_nat), ("unk", oos_unk))}
    summ = {}
    for name, d in cont.items():
        summ[name] = {
            "auroc_native": metrics.auroc(d["nat"], d["in"]), "auroc_unknown": metrics.auroc(d["unk"], d["in"]),
            "recall_at_fpr05_native": metrics.recall_at_fpr(d["in"], d["nat"], 0.05),
            "recall_at_fpr10_native": metrics.recall_at_fpr(d["in"], d["nat"], 0.10),
            "recall_at_fpr05_unknown": metrics.recall_at_fpr(d["in"], d["unk"], 0.05),
            "recall_at_fpr10_unknown": metrics.recall_at_fpr(d["in"], d["unk"], 0.10),
        }
    res["summary"] = summ
    # our nominal operating points (the guarantee): false escalation <= alpha, recall measured
    sweep = []
    for a in alpha_grid:
        e_in = float(((P["in"] > a).sum(1) == 0).mean())
        sweep.append({"alpha": a, "false_escalation": e_in, "recall_native": float(((P["nat"] > a).sum(1) == 0).mean()),
                      "recall_unknown": float(((P["unk"] > a).sum(1) == 0).mean()),
                      "mean_set": float((P["in"] > a).sum(1).mean())})
    res["ours_sweep"] = sweep
    norm_sweep = []
    for a in alpha_grid:
        sets = [normalized.marginal_set(normalized.posterior(f.S[:, :K], 1.0), nc_true, a) for f in (test_in, oos_nat, oos_unk)]
        norm_sweep.append({"alpha": a, "false_escalation": float((sets[0].sum(1) == 0).mean()),
                           "recall_native": float((sets[1].sum(1) == 0).mean()),
                           "recall_unknown": float((sets[2].sum(1) == 0).mean()), "mean_set": float(sets[0].sum(1).mean())})
    res["norm_sweep"] = norm_sweep
    res["_curves"] = cont
    return res


def selection_attack(pool_true_by_class: List[np.ndarray], test_true: np.ndarray, y_test: np.ndarray, alpha: float,
                     n_deploy: int, trim_grid=(0.05, 0.1, 0.2, 0.3), draws: int = 200, seed: int = 0) -> dict:
    """What a provider that may choose WHICH pool points calibrate the router can do (E4)."""
    rng = np.random.default_rng(seed)
    N = int(np.median([len(a) for a in pool_true_by_class]))
    out: dict = {"N": N, "n": n_deploy, "alpha": alpha}
    out["whole_pool"] = attack.coverage(pool_true_by_class, test_true, y_test, alpha)["marginal"]
    rand = [attack.coverage(attack.random_n(pool_true_by_class, n_deploy, rng), test_true, y_test, alpha)["marginal"]
            for _ in range(draws)]
    out["random_n_mean"], out["random_n_sd"] = float(np.mean(rand)), float(np.std(rand))
    easy = attack.coverage(attack.easiest_n(pool_true_by_class, n_deploy), test_true, y_test, alpha)
    out["easiest_n"] = easy["marginal"]
    out["easiest_n_theory"] = attack.theory_easiest(n_deploy, N, alpha)
    out["trim"] = [{"r": r, "coverage": attack.coverage(attack.trim_hardest(pool_true_by_class, r), test_true, y_test, alpha)["marginal"],
                    "theory": attack.theory_trim(r, alpha)} for r in trim_grid]
    out["theory_random_n"] = attack.theory_exact(n_deploy, alpha)
    return out


def resplit_validity(pool_true_by_class: List[np.ndarray], test_true: np.ndarray, y_test: np.ndarray,
                     test_nc_full: np.ndarray, alpha: float, n_y: int, draws: int = 200, seed: int = 1) -> dict:
    """E5: calibrate on random size-n_y subsets of the pool; coverage / escalation across draws vs theory."""
    rng = np.random.default_rng(seed)
    K = len(pool_true_by_class)
    cov, size, esc = [], [], []
    for _ in range(draws):
        cal = attack.random_n(pool_true_by_class, n_y, rng)
        cov.append(attack.coverage(cal, test_true, y_test, alpha)["marginal"])
        sorted_cal = [np.sort(c) for c in cal]
        inset = np.zeros(test_nc_full.shape, bool)
        for c in range(K):
            cnt = len(sorted_cal[c]) - np.searchsorted(sorted_cal[c], test_nc_full[:, c], side="left")
            inset[:, c] = (1.0 + cnt) / (len(sorted_cal[c]) + 1.0) > alpha
        size.append(inset.sum(1).mean())
        esc.append((inset.sum(1) == 0).mean())
    return {"n_y": n_y, "draws": draws, "coverage_mean": float(np.mean(cov)), "coverage_sd": float(np.std(cov)),
            "coverage_min": float(np.min(cov)), "theory_mean_coverage": attack.theory_exact(n_y, alpha),
            "false_escalation_mean": float(np.mean(esc)), "mean_set_size": float(np.mean(size)),
            "frac_draws_coverage_ge_1_minus_alpha": float((np.array(cov) >= 1 - alpha).mean())}
