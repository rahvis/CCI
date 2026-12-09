"""Plan B analysis: ten CLINC150 domain banks (K = 15 intents each), pooled over banks.

Every bank is an independent router (its own label set, calibration split and tables). Test queries are
pooled across banks; per-bank results are kept as well. Out-of-scope = native OOS queries plus queries of
the other domains' intents ('unknown intent').
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np

from scipy.stats import binom

from ccr import analysis, metrics, normalized, scores
from ccr.analysis import Full, mondrian_sets
from ccr.io import read_jsonl
from ccr.pvalues import Mondrian
from ccr.router import ANSWER, ESCALATE, decisions


@dataclass
class Bank:
    name: str
    K: int
    cal_true: dict
    cal_full: Full
    test_in: Full
    nat: Full
    unk: Full
    pool: Optional[dict] = None          # train + val true-label scores (attack / re-split)
    dev_in: Optional[Full] = None
    dev_oos: Optional[Full] = None
    dev_cal: Optional[dict] = None


def load_bank(sd: Path, name: str, K: int = 15) -> Bank:
    d = sd / name
    cal_rec = read_jsonl(d / "cal_val.jsonl")
    cal_true = scores.true_generic(cal_rec, K)
    f = scores.full_matrix([r for r in cal_rec if len(r["cands"]) == K + 1], K)
    cal_full = Full(f["S"], f["n"], f["y"], f["kind"], f["ids"])
    b = Bank(name, K, cal_true, cal_full, analysis.load_full(d / "test_in.jsonl", K), analysis.load_full(d / "test_oos_native.jsonl", K),
             analysis.load_full(d / "test_oos_unknown.jsonl", K))
    if (d / "pool_train.jsonl").exists():
        tr = scores.true_generic(read_jsonl(d / "pool_train.jsonl"), K)
        b.pool = {k: np.concatenate([cal_true[k], tr[k]]) for k in ("s_true", "s_gen", "n", "y")}
    if (d / "dev_eval.jsonl").exists() and (d / "dev_oos.jsonl").exists():
        b.dev_in = analysis.load_full(d / "dev_eval.jsonl", K)
        b.dev_oos = analysis.load_full(d / "dev_oos.jsonl", K)
    if (d / "dev_cal.jsonl").exists():
        b.dev_cal = scores.true_generic(read_jsonl(d / "dev_cal.jsonl"), K)
    return b


# ------------------------------------------------------------------------------------------------
def router_sets(b: Bank, variant: str, alpha: float) -> Tuple[Dict[str, Tuple[np.ndarray, np.ndarray, np.ndarray]], float]:
    """name -> (in-scope sets, native-OOS sets, unknown-intent-OOS sets) for every router of Table I."""
    K = b.K
    out: Dict[str, Tuple[np.ndarray, np.ndarray, np.ndarray]] = {}
    fs = (b.test_in, b.nat, b.unk)
    nc_cal = scores.nonconf_true(variant, b.cal_true)
    out["ours"] = tuple(mondrian_sets(nc_cal, b.cal_true["y"], analysis.nc_matrix(f, variant, K), K, alpha)[1] for f in fs)
    out["ours_global"] = tuple(analysis.global_sets(nc_cal, analysis.nc_matrix(f, variant, K), alpha)[1] for f in fs)
    pc = scores.nonconf_true("plain_mean", b.cal_true)
    out["plain_mondrian"] = tuple(mondrian_sets(pc, b.cal_true["y"], analysis.nc_matrix(f, "plain_mean", K), K, alpha)[1] for f in fs)
    Sc, ycal = b.cal_full.S[:, :K], b.cal_full.y
    Tstar = normalized.fit_temperature(Sc, ycal)
    for name, T in (("norm_marginal_T1", 1.0), ("norm_marginal_Tstar", Tstar)):
        Pc = normalized.posterior(Sc, T)
        nc_true = 1 - Pc[np.arange(len(ycal)), ycal]
        out[name] = tuple(normalized.marginal_set(normalized.posterior(f.S[:, :K], T), nc_true, alpha) for f in fs)
    Pc = normalized.posterior(Sc, 1.0)
    mond = Mondrian(1 - Pc[np.arange(len(ycal)), ycal], ycal, K)
    out["norm_mondrian"] = tuple(mond.pvalues(1 - normalized.posterior(f.S[:, :K], 1.0)) > alpha for f in fs)
    return out, Tstar


def pooled_metrics(items: List[Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]], alpha: float = 0.1) -> dict:
    """items: per bank (in-scope sets, true labels, native-OOS sets, unknown-OOS sets)."""
    hit, size, esc, ans, wrong, per_class, under = [], [], [], [], [], [], []
    nat_esc, unk_esc, nat_size, unk_size = [], [], [], []
    nat_ans, unk_ans = [], []                       # OOS requests that receive a single intent (answered, necessarily wrongly)
    for inset, y, nat, unk in items:
        N = len(y)
        h = inset[np.arange(N), y]
        d = decisions(inset)
        hit.append(h); size.append(inset.sum(1)); esc.append(d == ESCALATE); ans.append(d == ANSWER); wrong.append((d == ANSWER) & ~h)
        per_class += [float(h[y == c].mean()) for c in range(inset.shape[1])]
        for c in range(inset.shape[1]):
            m, k = int((y == c).sum()), int(h[y == c].sum())
            under.append(float(binom.cdf(k, m, 1 - alpha)) <= 0.05)       # significantly below the guaranteed 1 - alpha?
        nat_esc.append(decisions(nat) == ESCALATE); unk_esc.append(decisions(unk) == ESCALATE)
        nat_ans.append(decisions(nat) == ANSWER); unk_ans.append(decisions(unk) == ANSWER)
        nat_size.append(nat.sum(1)); unk_size.append(unk.sum(1))
    cat = np.concatenate
    h, sz, e, a, w = cat(hit), cat(size), cat(esc), cat(ans), cat(wrong)
    pc = np.array(per_class)
    return {"coverage": float(h.mean()), "frac_intents_undercovered": float(np.mean(under)), "n_intents": int(len(under)),
            "min_class_coverage": float(pc.min()), "p10_class_coverage": float(np.percentile(pc, 10)),
            "mean_set_size": float(sz.mean()), "median_set_size": float(np.median(sz)), "singleton_rate": float((sz == 1).mean()),
            "answer_rate": float(a.mean()), "clarify_rate": float((~e & ~a).mean()), "false_escalation": float(e.mean()),
            "wrong_answer_rate": float(w.mean()), "accuracy_when_answered": float(((h & a).sum()) / max(a.sum(), 1)),
            "oos_native_recall": float(cat(nat_esc).mean()), "oos_unknown_recall": float(cat(unk_esc).mean()),
            "oos_native_mean_set": float(cat(nat_size).mean()), "oos_unknown_mean_set": float(cat(unk_size).mean()),
            "oos_native_answered": float(cat(nat_ans).mean()), "oos_unknown_answered": float(cat(unk_ans).mean()),
            "n_in": int(len(h)), "n_native": int(len(cat(nat_esc))), "n_unknown": int(len(cat(unk_esc)))}


def table_pooled(banks: List[Bank], variant: str, alpha: float) -> Tuple[dict, dict]:
    per: List[Dict[str, tuple]] = []
    temps = {}
    for b in banks:
        s, T = router_sets(b, variant, alpha)
        per.append(s)
        temps[b.name] = T
    names = list(per[0].keys())
    rows = {n: pooled_metrics([(per[i][n][0], banks[i].test_in.y, per[i][n][1], per[i][n][2]) for i in range(len(banks))], alpha) for n in names}
    per_bank = {b.name: {n: pooled_metrics([(per[i][n][0], b.test_in.y, per[i][n][1], per[i][n][2])], alpha) for n in names} for i, b in enumerate(banks)}
    rows["_meta"] = {"temperature_star": temps}
    return rows, per_bank


# ------------------------------------------------------------------------------------------------
def floor_pooled(banks: List[Bank], alpha: float) -> dict:
    per = {b.name: analysis.floor_analysis(b.cal_full, b.test_in, b.nat, b.unk, b.K, alpha) for b in banks}
    out = {}
    for key in ("T1", "Tstar"):
        g = np.array([per[b.name][key]["gamma"] for b in banks])
        fl = np.array([per[b.name][key]["global_floor"] for b in banks])
        out[key] = {
            "gamma": float(g.mean()), "gamma_min": float(g.min()), "gamma_max": float(g.max()),
            "global_floor": float(fl.mean()), "banks_floor_gt_alpha": int((fl > alpha).sum()), "n_banks": len(banks),
            "min_top_p_in": float(min(per[b.name][key]["min_top_p_in"] for b in banks)),
            "min_top_p_native": float(min(per[b.name][key]["min_top_p_native"] for b in banks)),
            "min_top_p_unknown": float(min(per[b.name][key]["min_top_p_unknown"] for b in banks)),
            "floor_holds": bool(all(per[b.name][key]["floor_holds"] for b in banks)),
            "escalated_native": float(np.mean([per[b.name][key]["escalated_native"] for b in banks])),
            "escalated_unknown": float(np.mean([per[b.name][key]["escalated_unknown"] for b in banks])),
            "escalated_native_in_floor_banks": (float(np.mean([per[b.name][key]["escalated_native"] for b, f in zip(banks, fl) if f > alpha]))
                                                if (fl > alpha).any() else None),
            "escalated_unknown_in_floor_banks": (float(np.mean([per[b.name][key]["escalated_unknown"] for b, f in zip(banks, fl) if f > alpha]))
                                                 if (fl > alpha).any() else None),
            "tokens_prob_leq_inv_k_in_scope": float(np.mean([per[b.name][key]["tokens_prob_leq_inv_k_in_scope"] for b in banks])),
            "per_bank_gamma": {b.name: float(per[b.name][key]["gamma"]) for b in banks},
        }
    return out


def ood_pooled(banks: List[Bank], variant: str, alpha_grid=(0.01, 0.02, 0.05, 0.1, 0.15, 0.2, 0.3)) -> dict:
    cont: Dict[str, Dict[str, list]] = {k: {"in": [], "nat": [], "unk": []} for k in ("ours_credibility", "msp_T1", "msp_Tstar", "max_llr")}
    sweep_ours = {a: {"in": [], "nat": [], "unk": [], "size": []} for a in alpha_grid}
    sweep_norm = {a: {"in": [], "nat": [], "unk": [], "size": []} for a in alpha_grid}
    cicc_cal: Dict[str, np.ndarray] = {}
    for b in banks:
        K = b.K
        mond = Mondrian(scores.nonconf_true(variant, b.cal_true), b.cal_true["y"], K)
        sets3 = {k: f for k, f in (("in", b.test_in), ("nat", b.nat), ("unk", b.unk))}
        P = {k: mond.pvalues(analysis.nc_matrix(f, variant, K)) for k, f in sets3.items()}
        Sc, ycal = b.cal_full.S[:, :K], b.cal_full.y
        Ts = normalized.fit_temperature(Sc, ycal)
        for k, f in sets3.items():
            cont["ours_credibility"][k].append(-P[k].max(1))
            cont["msp_T1"][k].append(-normalized.posterior(f.S[:, :K], 1.0).max(1))
            cont["msp_Tstar"][k].append(-normalized.posterior(f.S[:, :K], Ts).max(1))
            cont["max_llr"][k].append(analysis.nc_matrix(f, variant, K).min(1))
        Pc = normalized.posterior(Sc, 1.0)
        nc_true = 1 - Pc[np.arange(len(ycal)), ycal]
        cicc_cal[b.name] = nc_true
        for a in alpha_grid:
            for k in ("in", "nat", "unk"):
                sweep_ours[a][k].append((P[k] > a).sum(1) == 0)
                s = normalized.marginal_set(normalized.posterior(sets3[k].S[:, :K], 1.0), nc_true, a)
                sweep_norm[a][k].append(s.sum(1) == 0)
            sweep_ours[a]["size"].append((P["in"] > a).sum(1))
            sweep_norm[a]["size"].append(normalized.marginal_set(normalized.posterior(b.test_in.S[:, :K], 1.0), nc_true, a).sum(1))
    cat = np.concatenate
    cont = {m: {k: cat(v) for k, v in d.items()} for m, d in cont.items()}

    def sw(d):
        return [{"alpha": a, "false_escalation": float(cat(d[a]["in"]).mean()), "recall_native": float(cat(d[a]["nat"]).mean()),
                 "recall_unknown": float(cat(d[a]["unk"]).mean()), "mean_set": float(cat(d[a]["size"]).mean())} for a in alpha_grid]

    res: dict = {"ours_sweep": sw(sweep_ours), "norm_sweep": sw(sweep_norm)}
    # CICC-OOS: (alpha, threshold) tuned for F1 on the dev slices of the dev banks (needs OOS-labelled data)
    dev = [b for b in banks if b.dev_in is not None and b.dev_oos is not None]
    best = None
    if dev:
        for a in (0.001, 0.002, 0.005, 0.01, 0.02, 0.05):
            si = cat([normalized.marginal_set(normalized.posterior(b.dev_in.S[:, :b.K], 1.0), cicc_cal[b.name], a).sum(1) for b in dev])
            so = cat([normalized.marginal_set(normalized.posterior(b.dev_oos.S[:, :b.K], 1.0), cicc_cal[b.name], a).sum(1) for b in dev])
            for th in range(2, banks[0].K + 1):
                tp, fp, fn = (so >= th).sum(), (si >= th).sum(), (so < th).sum()
                f1 = 2 * tp / max(2 * tp + fp + fn, 1)
                if best is None or f1 > best[0]:
                    best = (float(f1), a, th)
    if best is not None:
        _, a, th = best
        res["cicc_oos"] = {"alpha": a, "threshold": th, "dev_f1": best[0], "tuned_on": [b.name for b in dev]}
        sizes = {k: cat([normalized.marginal_set(normalized.posterior(getattr(b, {"in": "test_in", "nat": "nat", "unk": "unk"}[k]).S[:, :b.K], 1.0),
                                                 cicc_cal[b.name], a).sum(1) for b in banks]) for k in ("in", "nat", "unk")}
        for k in ("in", "nat", "unk"):
            res["cicc_oos"][f"flag_{k}"] = float((sizes[k] >= th).mean())
        cont["cicc_oos_size"] = {k: v.astype(float) for k, v in sizes.items()}
    summ = {}
    for name, d in cont.items():
        summ[name] = {"auroc_native": metrics.auroc(d["nat"], d["in"]), "auroc_unknown": metrics.auroc(d["unk"], d["in"]),
                      "recall_at_fpr05_native": metrics.recall_at_fpr(d["in"], d["nat"], 0.05),
                      "recall_at_fpr10_native": metrics.recall_at_fpr(d["in"], d["nat"], 0.10),
                      "recall_at_fpr05_unknown": metrics.recall_at_fpr(d["in"], d["unk"], 0.05),
                      "recall_at_fpr10_unknown": metrics.recall_at_fpr(d["in"], d["unk"], 0.10)}
    res["summary"] = summ
    res["_curves"] = cont
    return res


def _pool_by_class(b: Bank, variant: str) -> List[np.ndarray]:
    nc = scores.nonconf_true(variant, b.pool)
    return [nc[b.pool["y"] == c] for c in range(b.K)]


def attack_pooled(banks: List[Bank], variant: str, alpha: float, n_deploy: int = 20, resplit_ny=(20, 50, 120)) -> Tuple[dict, dict]:
    pb = [b for b in banks if b.pool is not None]
    atts, rs = [], {str(n): [] for n in resplit_ny}
    for b in pb:
        pool = _pool_by_class(b, variant)
        nc_in = analysis.nc_matrix(b.test_in, variant, b.K)
        test_true = nc_in[np.arange(len(b.test_in.y)), b.test_in.y]
        atts.append(analysis.selection_attack(pool, test_true, b.test_in.y, alpha, n_deploy))
        N = int(np.median([len(x) for x in pool]))
        for n in resplit_ny:
            rs[str(n)].append(analysis.resplit_validity(pool, test_true, b.test_in.y, nc_in, alpha, min(n, N), draws=200 if n < N else 1))
    mean = lambda xs: float(np.mean(xs))
    att = {"N": atts[0]["N"], "n": n_deploy, "alpha": alpha, "banks": [b.name for b in pb],
           "whole_pool": mean([a["whole_pool"] for a in atts]), "random_n_mean": mean([a["random_n_mean"] for a in atts]),
           "random_n_sd": mean([a["random_n_sd"] for a in atts]), "easiest_n": mean([a["easiest_n"] for a in atts]),
           "easiest_n_theory": atts[0]["easiest_n_theory"], "theory_random_n": atts[0]["theory_random_n"],
           "trim": [{"r": t["r"], "coverage": mean([a["trim"][i]["coverage"] for a in atts]), "theory": t["theory"]}
                    for i, t in enumerate(atts[0]["trim"])],
           "per_bank_easiest_n": {b.name: a["easiest_n"] for b, a in zip(pb, atts)}}
    res = {}
    for n, lst in rs.items():
        res[n] = {k: (mean([r[k] for r in lst]) if isinstance(lst[0][k], (int, float)) else lst[0][k]) for k in lst[0]}
        res[n]["n_banks"] = len(lst)
        for k in ("draws", "n_y"):
            res[n][k] = int(res[n][k])
    return att, res


def input_gates(banks: List[Bank], variant: str, alphas=(0.05, 0.1, 0.2)) -> dict:
    """EXPLORATORY (not pre-registered): one global conformal p-value on the best intent's score, calibrated on the in-scope
    calibration queries scored against all intents (6 per intent). Escalate iff p <= alpha. Valid marginally over in-scope queries
    (it tests input novelty only, no labels). Compared for the likelihood-ratio statistic and the normalised-posterior statistic.
    `combined`: the likelihood-ratio gate together with the per-intent set rule at the same alpha (escalate if either fires; answer
    only if the gate stays quiet AND the set is a singleton), with the share of requests escalated / answered per request type."""
    out: dict = {}
    for a in alphas:
        acc = {m: {"in": [], "nat": [], "unk": []} for m in ("llr", "msp")}
        comb_esc = {"in": [], "nat": [], "unk": []}
        comb_ans = {"in": [], "nat": [], "unk": []}
        comb_wrong = []                                                  # in-scope requests answered with a wrong intent
        for b in banks:
            K = b.K
            stats = {
                "llr": lambda f: analysis.nc_matrix(f, variant, K).min(1),
                "msp": lambda f: 1.0 - normalized.posterior(f.S[:, :K], 1.0).max(1),
            }
            nc_cal = scores.nonconf_true(variant, b.cal_true)
            for m, fn in stats.items():
                cal = np.sort(fn(b.cal_full))
                n = len(cal)
                for k, f in (("in", b.test_in), ("nat", b.nat), ("unk", b.unk)):
                    x = fn(f)
                    p = (1.0 + (n - np.searchsorted(cal, x, side="left"))) / (n + 1.0)
                    fired = p <= a
                    acc[m][k].append(fired)
                    if m == "llr":
                        sets = mondrian_sets(nc_cal, b.cal_true["y"], analysis.nc_matrix(f, variant, K), K, a)[1]
                        d = decisions(sets)
                        comb_esc[k].append(fired | (d == ESCALATE))
                        comb_ans[k].append(~fired & (d == ANSWER))
                        if k == "in":
                            comb_wrong.append(~fired & (d == ANSWER) & ~sets[np.arange(len(b.test_in.y)), b.test_in.y])
        out[str(a)] = {m: {k: float(np.concatenate(v).mean()) for k, v in d.items()} for m, d in acc.items()}
        out[str(a)]["combined"] = {"escalated": {k: float(np.concatenate(v).mean()) for k, v in comb_esc.items()},
                                   "answered": {k: float(np.concatenate(v).mean()) for k, v in comb_ans.items()},
                                   "wrong_answer_in": float(np.concatenate(comb_wrong).mean())}
    return out
