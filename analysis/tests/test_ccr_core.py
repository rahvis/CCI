import math
import numpy as np
import pytest
from scipy.stats import mannwhitneyu

from ccr import attack, floor, metrics, normalized, router, scores
from ccr.pvalues import Global, Mondrian, threshold_index


def brute_p(cal, s):
    return (1 + sum(1 for c in cal if c >= s)) / (len(cal) + 1)


def test_mondrian_matches_bruteforce():
    rng = np.random.default_rng(1)
    K, n = 4, 17
    cal = rng.normal(size=(K * n,))
    lab = np.repeat(np.arange(K), n)
    m = Mondrian(cal, lab, K)
    M = rng.normal(size=(30, K))
    P = m.pvalues(M)
    for i in range(30):
        for c in range(K):
            assert P[i, c] == pytest.approx(brute_p(cal[lab == c], M[i, c]))
    assert (m.resolution() == 1 / (n + 1)).all()


def test_global_matches_bruteforce():
    rng = np.random.default_rng(2)
    cal = rng.normal(size=40)
    g = Global(cal)
    M = rng.normal(size=(5, 3))
    P = g.pvalues(M)
    assert P[2, 1] == pytest.approx(brute_p(cal, M[2, 1]))


def test_pvalue_is_superuniform_per_class():
    """P(p <= alpha | class) <= alpha for fresh exchangeable test points (Mondrian validity)."""
    rng = np.random.default_rng(3)
    n, alpha, reps = 20, 0.1, 40000
    cal = rng.normal(size=(reps, n))
    test = rng.normal(size=reps)
    cnt = (cal >= test[:, None]).sum(1)
    p = (1 + cnt) / (n + 1)
    assert (p <= alpha).mean() <= alpha + 0.01
    # exact mean coverage matches (n+1-l)/(n+1)
    assert (p > alpha).mean() == pytest.approx(attack.theory_exact(n, alpha), abs=0.01)


def test_threshold_index_matches_set_rule():
    for n in (9, 10, 19, 20, 99, 100):
        for alpha in (0.05, 0.1, 0.2):
            l = threshold_index(n, alpha)
            # y stays in set iff 1+cnt > alpha(n+1)  <=>  cnt >= l  (for non-integer alpha(n+1)); check by enumeration
            for cnt in range(n + 1):
                assert ((1 + cnt) / (n + 1) > alpha) == (cnt >= l) or abs(alpha * (n + 1) - round(alpha * (n + 1))) < 1e-9


def test_router_decisions_and_domain_projection():
    P = np.array([[0.05, 0.05, 0.05], [0.5, 0.05, 0.05], [0.5, 0.4, 0.05]])
    inset = router.prediction_sets(P, 0.1)
    d = router.decisions(inset)
    assert list(d) == [router.ESCALATE, router.ANSWER, router.CLARIFY]
    dom = np.array([0, 0, 1])
    ds = router.domain_sets(inset, dom, 2)
    assert ds.tolist() == [[False, False], [True, False], [True, False]]
    # domain coverage >= intent coverage for any true label
    for y in range(3):
        assert (ds[:, dom[y]] >= inset[:, y]).all()
    m = router.menu(np.array([True, True, True]), np.array([0.5, 0.4, 0.3]), dom, menu_max=2)
    assert m == {"level": "domain", "items": [0, 1]}
    assert router.menu(np.array([True, True, False]), np.array([0.5, 0.4, 0.3]), dom, menu_max=2)["level"] == "intent"


def test_floor_holds_for_every_query_and_blocks_escalation():
    rng = np.random.default_rng(4)
    K, n_per = 5, 40
    # a miscalibrated scorer: true-label probability often below 1/K
    P_cal_true = np.clip(rng.beta(0.6, 2.0, size=K * n_per), 1e-6, 1)
    y_cal = np.repeat(np.arange(K), n_per)
    s_cal = 1 - P_cal_true
    M, n, gamma, = floor.gamma_by_class(P_cal_true, y_cal, K)
    fl = floor.floor_pvalues(M, n)
    mond = Mondrian(s_cal, y_cal, K)
    # arbitrary queries, including the flat posterior (the OOS worst case) and random simplex points
    Ps = np.vstack([np.full((1, K), 1 / K), rng.dirichlet(np.ones(K) * 0.3, size=500), rng.dirichlet(np.ones(K), size=500)])
    P = mond.pvalues(1 - Ps)
    best = Ps.argmax(1)
    assert (P[np.arange(len(Ps)), best] >= fl[best] - 1e-12).all()
    # if every class floor exceeds alpha, no query can ever be escalated
    alpha = float(fl.min()) - 1e-9
    if alpha > 0:
        assert (router.decisions(router.prediction_sets(P, alpha)) != router.ESCALATE).all()
    # the flat posterior sits exactly at the bound for the class it picks
    g, _, _, gf = floor.global_floor(P_cal_true, K)
    assert gf == pytest.approx((1 + g) / (len(P_cal_true) + 1))


def test_attack_theory_matches_simulation():
    rng = np.random.default_rng(5)
    K, N, n, alpha = 30, 120, 20, 0.1
    pool = [rng.normal(size=N) for _ in range(K)]
    test_true = rng.normal(size=K * 4000)
    y_test = np.repeat(np.arange(K), 4000)
    easiest = attack.coverage(attack.easiest_n(pool, n), test_true, y_test, alpha)["marginal"]
    assert easiest == pytest.approx(attack.theory_easiest(n, N, alpha), abs=0.06)
    for r in (0.1, 0.2):
        got = attack.coverage(attack.trim_hardest(pool, r), test_true, y_test, alpha)["marginal"]
        assert got == pytest.approx(attack.theory_trim(r, alpha), abs=0.05)
    whole = attack.coverage(pool, test_true, y_test, alpha)["marginal"]
    assert whole >= 1 - alpha - 0.03
    rnd = attack.coverage(attack.random_n(pool, n, rng), test_true, y_test, alpha)["marginal"]
    assert rnd == pytest.approx(attack.theory_exact(n, alpha), abs=0.04)
    assert attack.theory_easiest(20, 120, 0.1) == pytest.approx(19 / 121)


def test_scores_variants_and_invariants():
    s_y, s_g, n = np.array([-40.0]), np.array([-46.0]), np.array([9])
    assert scores.nonconf("llr_sum", s_y, s_g, n)[0] == pytest.approx(-6.0)
    assert scores.nonconf("llr_mean", s_y, s_g, n)[0] == pytest.approx(-6.0 / 9)
    assert scores.nonconf("plain_mean", s_y, s_g, n)[0] == pytest.approx(40.0 / 9)
    K = 3
    recs = [{"id": "a", "kind": "in", "y": 1, "cands": [0, 1, 2, 3], "s": [-5.0, -4.0, -6.0, -5.5], "n": [4, 4, 4, 4]}]
    f = scores.full_matrix(recs, K)
    M = scores.nonconf_matrix("llr_sum", f, K)
    assert M.tolist() == [[-0.5, -1.5, 0.5]]
    tg = scores.true_generic([{"id": "a", "kind": "in", "y": 1, "cands": [1, 3], "s": [-4.0, -5.5], "n": [4, 4]}], K)
    assert scores.nonconf_true("llr_sum", tg)[0] == pytest.approx(-1.5)
    bad = [{"id": "b", "kind": "in", "y": 0, "cands": [0, 1, 2, 3], "s": [0] * 4, "n": [4, 5, 4, 4]}]
    with pytest.raises(ValueError):
        scores.full_matrix(bad, K)


def test_auroc_and_recall_at_fpr():
    rng = np.random.default_rng(6)
    a, b = rng.normal(1, 1, 300), rng.normal(0, 1, 400)
    u = mannwhitneyu(a, b).statistic / (len(a) * len(b))
    assert metrics.auroc(a, b) == pytest.approx(u)
    tie = metrics.auroc(np.array([1.0, 1.0]), np.array([1.0, 1.0]))
    assert tie == pytest.approx(0.5)
    r = metrics.recall_at_fpr(b, a, 0.05)
    assert 0 <= r <= 1
    assert metrics.recall_at_fpr(b, a, 1.0) == 1.0


def test_normalized_posterior_and_temperature():
    rng = np.random.default_rng(7)
    K, N = 6, 4000
    true_T = 3.0
    logits = rng.normal(size=(N, K)) * 4
    P = normalized.posterior(logits, true_T)
    y = np.array([rng.choice(K, p=p) for p in P])
    assert np.allclose(normalized.posterior(logits).sum(1), 1)
    T = normalized.fit_temperature(logits, y)
    assert T == pytest.approx(true_T, rel=0.15)
    Pc = normalized.posterior(logits[:200], 1.0)
    cal_nc = 1 - Pc[np.arange(200), y[:200]]
    s = normalized.marginal_set(normalized.posterior(logits[200:], 1.0), cal_nc, 0.1)
    assert s.shape == (N - 200, K)


def test_route_metrics_shapes():
    K = 4
    rng = np.random.default_rng(8)
    inset = rng.random((50, K)) > 0.5
    y = rng.integers(0, K, 50)
    dom = np.array([0, 0, 1, 1])
    m = metrics.route_metrics(inset, y, inset[:10], inset[10:20], dom, 2, K)
    assert 0 <= m["coverage"] <= 1 and m["domain_coverage"] >= m["coverage"] - 1e-12
    assert m["mean_set_size"] == pytest.approx(inset.sum(1).mean())
