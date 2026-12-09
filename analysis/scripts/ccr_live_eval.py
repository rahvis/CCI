#!/usr/bin/env python3
"""E6: drive the LIVE service over HTTPS, verify every response with the standalone verifier, and compare it
with the offline pipeline. Run after infra/deploy-ccr.sh has finished the calibration ceremony.

    ccr_live_eval.py --base https://HOST --cert pinned.pem --scores SCORES_DIR --data DATA_DIR --out OUT_DIR
                     --verifier tools/verify/dist/ccr-verify.mjs --registry tools/verify/registry.json [--n-in 100 --n-nat 50 --n-unk 50]
The run takes about 25 minutes; responses are appended to OUT_DIR/raw.jsonl, and re-running the same command resumes an interrupted run.
"""
from __future__ import annotations

import argparse
import http.client
import json
import math
import secrets
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ccr import analysis, scores, spec  # noqa: E402
from ccr.io import read_jsonl, write_json  # noqa: E402

SPEC = spec.load()
CHAT_TIMEOUT_S = 60   # per socket operation; the slowest legitimate request (scoring + a 48-token reply) takes about 12 s
SCALE = SPEC["fixed_point_scale"]


def to_fixed(x):
    return math.floor(x * SCALE + 0.5)


def opener(cert):
    if cert in ("", "-", "none"):          # local dry run over plain http
        return urllib.request.build_opener()
    ctx = ssl.create_default_context(cafile=cert)
    ctx.check_hostname = False   # self-signed certificate for a bare IP: the chain is pinned to the given file instead
    return urllib.request.build_opener(urllib.request.HTTPSHandler(context=ctx))


def chat(op, base, q):
    nonce = secrets.token_hex(16)
    req = urllib.request.Request(base + "/api/chat", data=json.dumps({"message": q, "nonce": nonce}).encode(),
                                 headers={"Content-Type": "application/json"})
    t0 = time.monotonic()
    t_routed = None
    text, proof, err = "", None, None
    with op.open(req, timeout=CHAT_TIMEOUT_S) as r:
        buf = ""
        for chunk in iter(lambda: r.read(512), b""):
            buf += chunk.decode()
            while "\n\n" in buf:
                fr, buf = buf.split("\n\n", 1)
                ev = [l[7:] for l in fr.split("\n") if l.startswith("event: ")][0]
                data = json.loads([l[6:] for l in fr.split("\n") if l.startswith("data: ")][0])
                if ev == "status" and data.get("phase") == "routed":
                    t_routed = time.monotonic() - t0
                elif ev == "token":
                    text += data["t"]
                elif ev == "proof":
                    proof = data
                elif ev == "error":
                    err = data["error"]
    return {"query": q, "nonce": nonce, "reply": text, "proof": proof, "error": err, "t_routed": t_routed, "t_total": time.monotonic() - t0}


def chat_retry(op, base, q, tries=3):
    """One request with up to `tries` attempts (fresh nonce each time). Transient transport errors and service-side error events are
    retried and counted; the harness never aborts a long run because of a single failed request."""
    last = None
    for k in range(tries):
        try:
            r = chat(op, base, q)
            if r["proof"] is not None:
                r["retries"] = k
                return r
            last = f"service error event: {r['error']}"
        except (urllib.error.URLError, http.client.HTTPException, OSError) as e:
            body = ""
            if isinstance(e, urllib.error.HTTPError):
                body = " body=" + repr(e.read()[:200])
            last = f"{type(e).__name__}: {e}{body}"
        print(f"[live] attempt {k + 1}/{tries} failed: {last}", flush=True)
        time.sleep(2 * (k + 1))
    return {"query": q, "nonce": None, "reply": "", "proof": None, "error": last, "t_routed": None, "t_total": None, "retries": tries}


def main() -> int:
    ap = argparse.ArgumentParser()
    for k in ("--base", "--cert", "--scores", "--data", "--out", "--verifier", "--registry"):
        ap.add_argument(k, required=True)
    ap.add_argument("--n-in", type=int, default=100); ap.add_argument("--n-nat", type=int, default=50); ap.add_argument("--n-unk", type=int, default=50)
    ap.add_argument("--deploy-json", default=None)
    a = ap.parse_args()
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    K = SPEC["k_known"]
    op = opener(a.cert)
    att = json.load(op.open(a.base + "/api/attestation", timeout=60))
    assert att["phase"] == "ready", att["phase"]
    tab_bytes = op.open(a.base + "/api/calibration", timeout=60).read()
    table = json.loads(tab_bytes)

    d = Path(a.scores)
    sets = {"in": analysis.load_full(d / "test_in.jsonl", K), "nat": analysis.load_full(d / "test_oos_native.jsonl", K),
            "unk": analysis.load_full(d / "test_oos_unknown.jsonl", K)}
    tasks = {k: {r["id"]: r for r in read_jsonl(Path(a.data) / "tasks" / f"test_{n}.jsonl")} for k, n in
             (("in", "in"), ("nat", "oos_native"), ("unk", "oos_unknown"))}
    picks = []
    for k, n in (("in", a.n_in), ("nat", a.n_nat), ("unk", a.n_unk)):
        f = sets[k]
        for i in range(min(n, len(f.y))):
            picks.append((k, i, tasks[k][str(f.ids[i])]["text"]))

    # every response is appended to raw.jsonl as soon as it arrives, so an interrupted run resumes where it stopped
    raw = out / "raw.jsonl"
    done = {}
    if raw.exists():
        for line in raw.read_text().splitlines():
            if line.strip():
                rr = json.loads(line)
                if rr.get("proof"):
                    done[(rr["set"], rr["idx"])] = rr
        print(f"[live] resuming: {len(done)} of {len(picks)} responses already recorded", flush=True)
    results = []
    for j, (k, i, text) in enumerate(picks):
        if (k, i) in done:
            results.append(done[(k, i)])
            continue
        r = chat_retry(op, a.base, text)
        r["set"], r["idx"] = k, i
        with raw.open("a") as fh:
            fh.write(json.dumps(r) + "\n")
        results.append(r)
        if j % 10 == 0:
            tot = f"{r['t_total']:.1f}s" if r["t_total"] is not None else "n/a"
            print(f"[live] {j+1}/{len(picks)} routed in {r['t_routed']}s total {tot} decision={r['proof']['certificate']['decision'] if r['proof'] else r['error']}", flush=True)

    # --- compare with the offline pipeline (same table, same scores?) -----------------------------------
    diffs, agree, n_cmp = [], 0, 0
    for r in results:
        if not r["proof"]:
            continue
        cert = r["proof"]["certificate"]
        f = sets[r["set"]]
        off = analysis.nc_matrix(f, SPEC["score"], K)[r["idx"]]
        off_fixed = np.array([to_fixed(x) for x in off])
        diffs.append(np.abs(off_fixed - np.array(cert["s"])).max())
        # offline decision with the service's own table
        inset = [y for y in range(K) if (1 + sum(1 for c in table["intents"][y]["s"] if c >= off_fixed[y])) * SPEC["alpha_den"] >
                 (table["intents"][y]["n"] + 1) * SPEC["alpha_num"]]
        dec = "escalate" if not inset else ("answer" if len(inset) == 1 else "clarify")
        agree += dec == cert["decision"]
        n_cmp += 1

    # --- the live calibration table versus the offline pipeline's table (same split, same scorer) ---------
    off_cal = scores.true_generic(read_jsonl(d / "cal_val.jsonl"), K)
    nc = scores.nonconf_true(SPEC["score"], off_cal)
    tdiff, tcount = [], 0
    for y in range(K):
        offv = np.sort(np.array([to_fixed(x) for x in nc[off_cal["y"] == y]]))
        livev = np.array(table["intents"][y]["s"])
        assert len(offv) == len(livev), "calibration sizes differ"
        tdiff.append(np.abs(np.sort(offv) - np.sort(livev)))
        tcount += len(livev)
    tdiff = np.concatenate(tdiff)

    # --- standalone verification of every response ------------------------------------------------------
    jwks_file = Path(tempfile.mkdtemp()) / "jwks.json"
    ev = att["evidence"]
    jwks = json.load(urllib.request.urlopen(ev["maa_endpoint"] + "/certs", timeout=60))
    jwks_file.write_text(json.dumps(jwks))
    verdicts, vms = [], []
    for j, r in enumerate(results):
        if not r["proof"]:
            continue
        pf = {"v": "ccr-proof/1", "certificate": r["proof"]["certificate"], "signature": r["proof"]["signature"], "query": r["query"],
              "reply": r["reply"], "evidence": ev, "table": table}
        p = out / "proofs" / f"{j:04d}.json"
        p.parent.mkdir(exist_ok=True)
        p.write_text(json.dumps(pf))
        t0 = time.monotonic()
        res = subprocess.run(["node", a.verifier, str(p), "--jwks", str(jwks_file), "--registry", a.registry], capture_output=True, text=True)
        vms.append(1000 * (time.monotonic() - t0))
        verdicts.append("GREEN" if "result: GREEN" in res.stdout else res.stdout.strip().splitlines()[-1] if res.stdout else "ERR")
    base_ms = []
    for _ in range(5):
        t0 = time.monotonic()
        subprocess.run(["node", "-e", "0"], capture_output=True)
        base_ms.append(1000 * (time.monotonic() - t0))

    ans = [r for r in results if r["proof"] and r["proof"]["certificate"]["decision"] == "answer"]
    nonans = [r for r in results if r["proof"] and r["proof"]["certificate"]["decision"] != "answer"]
    pct = lambda v, p: float(np.percentile(v, p)) if len(v) else float("nan")
    live = {
        "n_requests": len(results), "n_errors": sum(1 for r in results if r["proof"] is None), "n_retries": sum(r.get("retries", 0) for r in results), "n_consistency": n_cmp,
        "decision_agreement": agree / max(n_cmp, 1),
        "table_entries": int(tcount), "table_max_abs_diff": int(tdiff.max()), "table_median_abs_diff": float(np.median(tdiff)),
        "table_entries_diff_gt_1e4": int((tdiff > 100).sum()), "score_fixed_point_max_abs_diff": int(max(diffs)) if diffs else None,
        "score_fixed_point_median_abs_diff": float(np.median(diffs)) if diffs else None,
        "latency_score_p50_s": pct([r["t_routed"] for r in results if r["t_routed"]], 50),
        "latency_score_p95_s": pct([r["t_routed"] for r in results if r["t_routed"]], 95),
        "latency_answer_p50_s": pct([r["t_total"] for r in ans], 50), "latency_answer_p95_s": pct([r["t_total"] for r in ans], 95),
        "latency_nonanswer_p50_s": pct([r["t_total"] for r in nonans], 50),
        "certificate_bytes": int(np.median([len(json.dumps(r["proof"]["certificate"], separators=(",", ":"))) for r in results if r["proof"]])),
        "table_bytes": len(tab_bytes), "verify_ms_p50": pct(vms, 50) - float(np.median(base_ms)) if vms else None,
        "verify_ms_wall_p50": pct(vms, 50), "node_startup_ms": float(np.median(base_ms)),
        "verdicts": {v: verdicts.count(v) for v in set(verdicts)}, "binding_path": ev["binding_path"], "cfg": ev["cfg"], "root": ev["root"],
    }
    if a.deploy_json and Path(a.deploy_json).exists():
        live["calibration_minutes"] = json.loads(Path(a.deploy_json).read_text()).get("calibration_seconds", 0) / 60.0
    write_json(out / "live.json", live)
    (out / "responses.jsonl").write_text("\n".join(json.dumps({k: v for k, v in r.items() if k != "proof"} | {"decision": r["proof"]["certificate"]["decision"] if r["proof"] else None}) for r in results))
    print(json.dumps(live, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
