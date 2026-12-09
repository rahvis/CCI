"""Turns analysis results into the paper artefacts: LaTeX macros, Table I and Fig. 2."""
from __future__ import annotations

from pathlib import Path
from typing import Dict

import numpy as np


def pct(x: float, nd: int = 1) -> str:
    return f"{100.0 * x:.{nd}f}"


def dec(x: float, nd: int = 2) -> str:
    return f"{x:.{nd}f}"


ROWS = [
    ("norm_marginal_T1", r"CICC-style: normalised $P$, marginal"),
    ("norm_marginal_Tstar", r"\quad with fitted temperature"),
    ("plain_mondrian", r"Plain score, per-intent"),
    ("ours_global", r"CCR score, one global threshold"),
    ("ours", r"\textbf{CCR} (LR score, per-intent)"),
]


def table1(rows: Dict[str, dict]) -> str:
    out = [r"\small", r"\begin{tabular}{@{}lcccccccc@{}}", r"\toprule",
           r"Router & Cov. & Under & $|C|$ & Single & Wrong & Esc. & OOS nat. & OOS unk. \\",
           r" & (\%) & (\%) & & (\%) & (\%) & (\%) & (\%) & (\%) \\", r"\midrule"]
    for k, name in ROWS:
        m = rows[k]
        cells = [pct(m["coverage"]), pct(m["frac_intents_undercovered"], 0), dec(m["mean_set_size"], 1), pct(m["singleton_rate"], 0),
                 pct(m["wrong_answer_rate"]), pct(m["false_escalation"]), pct(m["oos_native_recall"], 0), pct(m["oos_unknown_recall"], 0)]
        if k == "ours":
            cells = [r"\textbf{" + c + "}" for c in cells]
            out.append(r"\midrule")
        out.append(name + " & " + " & ".join(cells) + r" \\")
    out += [r"\bottomrule", r"\end{tabular}"]
    return "\n".join(out) + "\n"


def macros(res: dict) -> str:
    """Every number quoted in the text. Names are alphabetic because LaTeX control sequences cannot hold digits."""
    M: Dict[str, str] = {}
    n = res["counts"]
    M.update(ResK=str(n["K"]), ResNBanks=str(n.get("banks", 1)), ResNCal=f"{n['cal_per_bank']:,}".replace(",", "{,}"),
             ResNCalTotal=f"{n['cal']:,}".replace(",", "{,}"), ResNIn=f"{n['test_in']:,}".replace(",", "{,}"),
             ResNNat=f"{n['oos_native']:,}".replace(",", "{,}"), ResNUnk=f"{n['oos_unknown']:,}".replace(",", "{,}"))
    g = res.get("gate")
    if g:
        v = g.get("chosen_variant") or "llr_mean"
        M.update(ResDevAcc=dec(g["variants"][v]["top1_accuracy"], 2), ResDevSet=dec(g["variants"][v]["mean_set_size"], 1))
    g50 = res.get("gate_k50")
    if g50:
        v = "llr_mean"
        M.update(ResGateKfiftyAcc=dec(g50["variants"][v]["top1_accuracy"], 2), ResGateKfiftySet=dec(g50["variants"][v]["mean_set_size"], 0))
    t = res["table"]
    o, og = t["ours"], t["ours_global"]
    M.update(
        ResCovOurs=pct(o["coverage"]), ResUnderOurs=pct(o["frac_intents_undercovered"], 0), ResUnderGlobal=pct(og["frac_intents_undercovered"], 0),
        ResUnderNormT=pct(t["norm_marginal_T1"]["frac_intents_undercovered"], 0), ResCovNormT=pct(t["norm_marginal_T1"]["coverage"], 0),
        ResSetNormT=dec(t["norm_marginal_T1"]["mean_set_size"], 1), ResSetGlobal=dec(og["mean_set_size"], 1),
        ResSetOurs=dec(o["mean_set_size"], 1), ResSingleOurs=pct(o["singleton_rate"], 0), ResFalseEscOurs=pct(o["false_escalation"]),
        ResWrongAnsOurs=pct(o["wrong_answer_rate"]), ResRecNatOurs=pct(o["oos_native_recall"], 0),
        ResRecUnkOurs=pct(o["oos_unknown_recall"], 0), ResRecNatNormT=pct(t["norm_marginal_T1"]["oos_native_recall"], 0),
    )
    nm = t["norm_marginal_T1"]
    if "oos_native_answered" in o:       # what the set rule does with out-of-scope requests besides escalating them (descriptive)
        M.update(ResOosSetNat=dec(o["oos_native_mean_set"], 1), ResOosSetUnk=dec(o["oos_unknown_mean_set"], 1),
                 ResOosAnsNat=pct(o["oos_native_answered"], 0), ResOosAnsUnk=pct(o["oos_unknown_answered"], 0),
                 ResNormOosSetNat=dec(nm["oos_native_mean_set"], 1), ResNormOosSetUnk=dec(nm["oos_unknown_mean_set"], 1),
                 ResNormOosAnsNat=pct(nm["oos_native_answered"], 1), ResNormOosAnsUnk=pct(nm["oos_unknown_answered"], 1))
    ab = res.get("across_banks")
    if ab:
        M.update(ResBankCovMin=pct(ab["coverage"]["min"], 0), ResBankCovMax=pct(ab["coverage"]["max"], 0),
                 ResBankSetMin=dec(ab["mean_set_size"]["min"], 1), ResBankSetMax=dec(ab["mean_set_size"]["max"], 1),
                 ResBankRecMax=pct(ab["oos_native_recall"]["max"], 0))
    ci = res.get("ci95", {}).get("coverage")
    if ci:
        M.update(ResCiCovLo=pct(ci[0], 1), ResCiCovHi=pct(ci[1], 1))
    ba = res.get("table_by_alpha", {})
    if "0.2" in ba:
        o2 = ba["0.2"]["ours"]
        M.update(ResSetAlphaTwo=dec(o2["mean_set_size"], 1), ResSingleAlphaTwo=pct(o2["singleton_rate"], 0),
                 ResFalseEscAlphaTwo=pct(o2["false_escalation"], 1), ResRecNatAlphaTwo=pct(o2["oos_native_recall"], 0))
    f = res["floor"]
    fb = f["T1"].get("escalated_native_in_floor_banks")
    M.update(ResRecNormFloorNat=pct(fb, 0) if fb is not None else "n/a",
             ResNAllQ=f"{n['test_in'] + n['oos_native'] + n['oos_unknown']:,}".replace(",", "{,}"))
    M.update(ResGammaMin=dec(f["T1"].get("gamma_min", f["T1"]["gamma"]), 2), ResGammaMax=dec(f["T1"].get("gamma_max", f["T1"]["gamma"]), 2),
             ResBanksFloor=str(f["T1"].get("banks_floor_gt_alpha", 1)), ResBanksTotal=str(f["T1"].get("n_banks", 1)),
             ResGammaT=dec(f["T1"]["gamma"], 2), ResGammaTstar=dec(f["Tstar"]["gamma"], 2), ResFloorT=dec(f["T1"]["global_floor"], 2),
             ResMinTopP=dec(min(f["T1"]["min_top_p_in"], f["T1"]["min_top_p_native"], f["T1"]["min_top_p_unknown"]), 2))
    eg = res.get("exploratory_gate", {}).get("0.1")
    if eg:
        M.update(ResGateFalseEsc=pct(eg["llr"]["in"], 1), ResGateRecNat=pct(eg["llr"]["nat"], 0), ResGateRecUnk=pct(eg["llr"]["unk"], 0),
                 ResGateMspRecNat=pct(eg["msp"]["nat"], 0), ResGateMspRecUnk=pct(eg["msp"]["unk"], 0), ResGateMspFalseEsc=pct(eg["msp"]["in"], 1))
        cb = eg.get("combined")
        if cb:
            M.update(ResCombAnsNat=pct(cb["answered"]["nat"], 1), ResCombAnsUnk=pct(cb["answered"]["unk"], 1), ResCombAnsIn=pct(cb["answered"]["in"], 1),
                     ResCombFalseEsc=pct(cb["escalated"]["in"], 1))
    oc = res["ood"]
    s = oc["summary"]
    fpr = 0.10
    M.update(ResRocFpr=pct(fpr, 0), ResRecAtFprOurs=pct(s["ours_credibility"]["recall_at_fpr10_native"], 0),
             ResRecAtFprMsp=pct(s["msp_Tstar"]["recall_at_fpr10_native"], 0), ResAurocOurs=dec(s["ours_credibility"]["auroc_native"], 2),
             ResAurocMsp=dec(s["msp_Tstar"]["auroc_native"], 2))
    if "cicc_oos" in oc:
        M.update(ResCiccFlagNat=pct(oc["cicc_oos"]["flag_nat"], 0), ResCiccFlagIn=pct(oc["cicc_oos"]["flag_in"], 0))
    a = res["attack"]
    trim = {round(x["r"], 2): x for x in a["trim"]}
    M.update(ResAttEasy=pct(a["easiest_n"]), ResAttEasyTheory=pct(a["easiest_n_theory"]), ResAttTrimA=pct(trim[0.1]["coverage"]),
             ResAttRandom=pct(a["random_n_mean"]), ResAttWhole=pct(a["whole_pool"]))
    r = res["resplit"][str(res["n_deploy"])]
    M.update(ResAttBanks=str(len(a.get("banks", [1]))), ResReDraws=str(r["draws"]), ResReCov=pct(r["coverage_mean"]), ResReSd=pct(r["coverage_sd"]), ResReTheory=pct(r["theory_mean_coverage"]))
    live = res.get("live")
    if live:
        M.update(ResCalibMin=dec(live["calibration_minutes"], 1), ResLatScore=dec(live["latency_score_p50_s"], 1),
                 ResLatAnswer=dec(live["latency_answer_p50_s"], 1), ResCertBytes=f"{live['certificate_bytes']:,}".replace(",", "{,}"),
                 ResTableBytes=dec(live["table_bytes"] / 1000.0, 1), ResVerifyMs=dec(live["verify_ms_p50"], 0),
                 ResConsist=pct(live["decision_agreement"], 1), ResConsistN=str(live["n_consistency"]),
                 ResGreen=str(live.get("verdicts", {}).get("GREEN", 0)), ResTableDiff=str(live.get("table_max_abs_diff", 0)))
    rt = res.get("runtime")
    if rt:
        M.update(ResRunTotalH=dec(rt["total_hours"], 1), ResRunScoreH=dec(rt["scoring_minutes"] / 60.0, 1), ResRunKfiftyH=dec(rt["k50_gate"]["minutes"] / 60.0, 1),
                 ResRunBanksH=dec(rt["banks"]["minutes"] / 60.0, 1), ResRunPrompts=f"{rt['scoring_prompts']:,}".replace(",", "{,}"),
                 ResRunQueries=f"{rt['scoring_queries']:,}".replace(",", "{,}"))
        if "live_minutes" in rt:
            M.update(ResRunLiveMin=dec(rt["live_minutes"], 0))
    return "% GENERATED by scripts/ccr_analyze.py; do not edit by hand.\n" + "".join(f"\\newcommand{{\\{k}}}{{{v}}}\n" for k, v in M.items())


def figure(res: dict, out: Path) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    plt.rcParams.update({"font.size": 7, "axes.labelsize": 7.5, "legend.fontsize": 6.2, "axes.linewidth": 0.6,
                         "xtick.labelsize": 6.5, "ytick.labelsize": 6.5, "pdf.fonttype": 42})
    fig, (ax, bx) = plt.subplots(1, 2, figsize=(7.1, 2.35), gridspec_kw={"width_ratios": [1.0, 1.15]})
    c = {"ours": "#1b6ca8", "norm": "#c0392b", "msp": "#7f7f7f", "cicc": "#e08e0b", "gate": "#7b3fa0"}
    oc = res["ood"]
    sw = oc["ours_sweep"]
    ax.plot([100 * x["false_escalation"] for x in sw], [100 * x["recall_native"] for x in sw], "-o", ms=3, lw=1.1, color=c["ours"], label="CCR, native OOS")
    ax.plot([100 * x["false_escalation"] for x in sw], [100 * x["recall_unknown"] for x in sw], "--s", ms=2.6, lw=0.9, color=c["ours"], label="CCR, unknown intent")
    nw = oc["norm_sweep"]
    ax.plot([100 * x["false_escalation"] for x in nw], [100 * x["recall_native"] for x in nw], "-^", ms=3, lw=1.1, color=c["norm"], label="CICC-style (normalised)")
    cur = oc["_curves"]["msp_Tstar"]
    from ccr import metrics as mt
    fpr, tpr = mt.roc_points(cur["in"], cur["nat"])
    ax.plot(100 * fpr, 100 * tpr, ":", lw=1.1, color=c["msp"], label="max-softmax (ROC)")
    for x in sw:
        if abs(x["alpha"] - 0.1) < 1e-9:
            ax.plot(100 * x["false_escalation"], 100 * x["recall_native"], "o", ms=7, mfc="none", mec="k", lw=0.8)
    eg = res.get("exploratory_gate")
    if eg:  # post hoc global gate on the best intent's likelihood ratio, one point per alpha
        pts = sorted((100 * v["llr"]["in"], 100 * v["llr"]["nat"]) for v in eg.values())
        ax.plot([q[0] for q in pts], [q[1] for q in pts], "-D", ms=2.8, lw=1.1, color=c["gate"], label="global LR gate (post hoc)")
    if "cicc_oos" in oc and 100 * oc["cicc_oos"]["flag_in"] <= 32:  # otherwise outside the plotted range: stated in the caption
        ax.plot(100 * oc["cicc_oos"]["flag_in"], 100 * oc["cicc_oos"]["flag_nat"], "*", ms=7, color=c["cicc"], label="CICC-OOS (tuned on OOS labels)")
    ax.set_xlim(0, 32)
    ax.set_ylim(0, 100)
    ax.set_xlabel("supported requests escalated (%)")
    ax.set_ylabel("OOS requests escalated (%)")
    ax.set_title("(a) OOS escalation vs false escalation", fontsize=7.5)
    ax.legend(loc="lower right", frameon=False)
    ax.grid(alpha=0.25, lw=0.4)

    a = res["attack"]
    labels = ["whole\npool", f"random\n{a['n']}/{a['N']}"] + [f"trim\n{int(round(100*t['r']))}%" for t in a["trim"]] + [f"easiest\n{a['n']}/{a['N']}"]
    vals = [a["whole_pool"], a["random_n_mean"]] + [t["coverage"] for t in a["trim"]] + [a["easiest_n"]]
    theo = [None, a["theory_random_n"]] + [t["theory"] for t in a["trim"]] + [a["easiest_n_theory"]]
    xs = np.arange(len(vals))
    cols = ["#2e8b57", "#2e8b57"] + ["#c0392b"] * len(a["trim"]) + ["#c0392b"]
    bx.bar(xs, [100 * v for v in vals], color=cols, width=0.62, alpha=0.9)
    bx.errorbar([1], [100 * a["random_n_mean"]], yerr=[100 * a["random_n_sd"]], color="k", lw=0.8, capsize=2)
    for i, t in enumerate(theo):
        if t is not None:
            bx.plot([i - 0.33, i + 0.33], [100 * t, 100 * t], color="k", lw=1.2)
    bx.axhline(100 * (1 - a["alpha"]), color="k", ls="--", lw=0.8)
    bx.text(len(vals) - 0.5, 100 * (1 - a["alpha"]) + 1.5, "claimed 90%", ha="right", fontsize=6.2)
    bx.set_xticks(xs)
    bx.set_xticklabels(labels, fontsize=6)
    bx.set_ylim(0, 105)
    bx.set_ylabel("realised coverage (%)")
    bx.set_title("(b) what selecting calibration points buys a provider", fontsize=7.5)
    bx.grid(axis="y", alpha=0.25, lw=0.4)
    fig.tight_layout(pad=0.4)
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out)
    plt.close(fig)
