import numpy as np
import pytest

from ccr import analysis, scores, sim


def build(K=6):
    r = sim.make_records(K=K, per=40, n_oos=120, seed=3)
    tg = scores.true_generic(r["cal_true"], K)
    tin = scores.full_matrix(r["test_in"], K)
    oos = scores.full_matrix(r["oos"], K)
    f = lambda d: analysis.Full(d["S"], d["n"], d["y"], d["kind"], d["ids"])
    return K, tg, f(tin), f(oos)


def test_gate_and_validity_on_synthetic_scores():
    K, tg, tin, oos = build()
    g = analysis.gate(tin, oos, tg, K, 0.1)
    for v in scores.VARIANTS:
        assert 0.0 <= g[v]["coverage"] <= 1.0
    # LLR variant must be (weakly) better at flagging OOS than plain on this generative model
    assert g["llr_mean"]["oos_recall"] >= g["plain_mean"]["oos_recall"] - 0.05
    assert g["llr_mean"]["coverage"] >= 0.85


def test_table_rows_floor_and_attack_run_end_to_end():
    K, tg, tin, oos = build()
    # use the first 10 calibration points of each class as the all-K subset by re-scoring them as full records
    r = sim.make_records(K=K, per=40, n_oos=120, seed=4)
    calfull_rec = [x for x in r["test_in"]][: K * 12]
    calfull = scores.full_matrix(calfull_rec, K)
    cf = analysis.Full(calfull["S"], calfull["n"], calfull["y"], calfull["kind"], calfull["ids"])
    dom = np.array([0, 0, 0, 1, 1, 1])
    rows = analysis.table_rows(tg, cf, tin, oos, oos, dom, 2, K, "llr_mean", 0.1)
    assert rows["ours"]["false_escalation"] <= 0.12
    assert 0 <= rows["ours"]["oos_native_recall"] <= 1
    fl = analysis.floor_analysis(cf, tin, oos, oos, K, 0.1)
    assert fl["T1"]["floor_holds"] and fl["Tstar"]["floor_holds"]
    # the normalised baseline cannot escalate when the floor exceeds alpha
    if fl["T1"]["global_floor"] > 0.1:
        assert rows["norm_marginal_T1"]["oos_native_recall"] == 0.0
    curves = analysis.ood_curves(tg, cf, tin, oos, oos, tin, oos, K, "llr_mean")
    assert "ours_credibility" in curves["summary"]
    pool = [np.sort(scores.nonconf_true("llr_mean", {k: v[tg["y"] == c] for k, v in tg.items()})) for c in range(K)]
    y_test = tin.y
    test_true = analysis.nc_matrix(tin, "llr_mean", K)[np.arange(len(y_test)), y_test]
    att = analysis.selection_attack(pool, test_true, y_test, 0.1, n_deploy=15, draws=30)
    assert att["whole_pool"] >= 0.85
    assert att["easiest_n"] < att["whole_pool"] - 0.1
    rs = analysis.resplit_validity(pool, test_true, y_test, analysis.nc_matrix(tin, "llr_mean", K), 0.1, 15, draws=40)
    assert rs["coverage_mean"] >= 0.86


def test_bootstrap_ci_brackets_mean():
    rng = np.random.default_rng(0)
    x = rng.normal(size=400)
    lo, hi = analysis.bootstrap_ci(lambda a: a.mean(), [x], B=300)
    assert lo < x.mean() < hi
