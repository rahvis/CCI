#!/usr/bin/env python3
"""Teacher-forced candidate scorer for the CCR experiments. Runs ON the confidential VM (CPU only)
against the local vLLM server that also serves the live demo; Gemma-3-1B-it, no GPU, no sampling.

Standard library only (Python >= 3.10). For every task record it scores the candidate labels listed
in ``cands`` (default: all labels) with vLLM's echoed prompt log-probabilities
(``echo=True, max_tokens=0``) and appends one JSON line to --out:

    {"id", "kind", "y", "cands": [..], "s": [sum log-prob of the scored span per candidate],
     "n": [number of scored tokens per candidate], "tok": total prompt tokens}

Resumable (finished ids are skipped, a torn last line is trimmed), anytime (file order is class
balanced), stoppable (create --stop-file), and fails loudly on any alignment inconsistency.

Audit hooks (added 2026-12-10 for the audited re-run; see docs/AUDIT.md): with an ``AuditLog`` (``ccr.audit``) every HTTP attempt, every written
query record and the start and end of the job are appended to a hash-chained log (prompts, returned tokens and log-probabilities, timings,
the SHA-256 of the response and of the output line). The hooks only observe: what is sent, scored and written is identical with and without them.
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

try:
    from ccr.scoring import build_prompt, span_logprob
except ImportError:  # flat layout on the VM
    from scoring import build_prompt, span_logprob  # type: ignore


def post_raw(url: str, model: str, prompts: list, timeout: float):
    """One completions request; returns (HTTP status, raw response bytes)."""
    body = json.dumps({"model": model, "prompt": prompts, "max_tokens": 0, "echo": True, "logprobs": 1}).encode()
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.status, resp.read()


def post(url: str, model: str, prompts: list, timeout: float) -> dict:
    return json.loads(post_raw(url, model, prompts, timeout)[1])


def stamp():
    """(UTC time with microseconds, monotonic nanoseconds): wall clock for the reader, monotonic clock for durations."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ"), time.monotonic_ns()


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for blk in iter(lambda: fh.read(1 << 20), b""):
            h.update(blk)
    return h.hexdigest()


def score_chunk(args, qtext: str, idxs: list, labels: list, audit=None, job: str = "", qid=None, chunk: int = 0):
    prompts, spans = [], []
    for j in idxs:
        p, s = build_prompt(args.fmt, qtext, labels[j])
        prompts.append(p)
        spans.append(s)
    data = raw = None
    for attempt in range(4):
        t0, m0 = stamp()
        try:
            status, raw = post_raw(args.url, args.model, prompts, args.timeout)
            t1, m1 = stamp()
            data = json.loads(raw)
            break
        except (urllib.error.URLError, TimeoutError, ConnectionError, json.JSONDecodeError) as exc:
            if audit is not None:
                t1, m1 = stamp()
                audit.event("req_error", job=job, qid=qid, chunk=chunk, attempt=attempt + 1, t0=t0, m0=m0, t1=t1, m1=m1,
                            error=f"{type(exc).__name__}: {exc}"[:300])
            if attempt == 3:
                raise RuntimeError(f"vLLM request failed after retries: {exc}") from exc
            time.sleep(3 * (attempt + 1) ** 2)
    choices = sorted(data["choices"], key=lambda c: c["index"])
    if len(choices) != len(prompts):
        raise RuntimeError("vLLM returned a different number of choices than prompts")
    out, total, detail = [], 0, []
    try:
        for c, p, s in zip(choices, prompts, spans):
            lp = c["logprobs"]
            score, n = span_logprob(lp["tokens"], lp["token_logprobs"], p, s)
            out.append((score, n))
            total += len(lp["tokens"])
            if audit is not None:
                detail.append({"text": p, "span_start": s, "tokens": lp["tokens"], "logprobs": lp["token_logprobs"], "span_n": n, "span_sum": score})
    except ValueError as exc:
        if audit is not None:
            audit.event("req_error", job=job, qid=qid, chunk=chunk, attempt=attempt + 1, t0=t0, m0=m0, t1=t1, m1=m1,
                        resp_sha256=hashlib.sha256(raw).hexdigest(), error=f"{type(exc).__name__}: {exc}"[:300])
        raise
    if audit is not None:
        audit.event("req", job=job, qid=qid, chunk=chunk, cands=list(idxs), attempt=attempt + 1, status=status, t0=t0, m0=m0, t1=t1, m1=m1,
                    resp_bytes=len(raw), resp_sha256=hashlib.sha256(raw).hexdigest(), resp_id=data.get("id"), resp_created=data.get("created"),
                    resp_model=data.get("model"), usage=data.get("usage"), prompts=detail)
    return out, total


def trim_torn_line(path: str) -> None:
    if not os.path.exists(path) or os.path.getsize(path) == 0:
        return
    with open(path, "rb+") as fh:
        data = fh.read()
        if data.endswith(b"\n"):
            return
        cut = data.rfind(b"\n")
        fh.truncate(cut + 1 if cut >= 0 else 0)


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--queries", required=True)
    ap.add_argument("--labels", required=True, help="JSON list: K intent labels followed by the generic label")
    ap.add_argument("--fmt", default="channel", choices=["direct", "channel", "channel_desc"])
    ap.add_argument("--out", required=True)
    ap.add_argument("--url", default="http://127.0.0.1:8000/v1/completions")
    ap.add_argument("--model", default="gemma-1b")
    ap.add_argument("--batch", type=int, default=8)
    ap.add_argument("--parallel", type=int, default=3)
    ap.add_argument("--window", type=int, default=2)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--stop-file", default="STOP")
    ap.add_argument("--timeout", type=float, default=900.0)
    ap.add_argument("--probe", action="store_true")
    ap.add_argument("--audit-dir", default=None, help="write the hash-chained audit log of this job to DIR (standalone use; the audited run passes its own log)")
    return ap.parse_args(argv)


def run(args, audit=None, job: str = "") -> int:
    """Score the pending queries of one task file. ``audit`` is an ``ccr.audit.AuditLog`` (or None); ``job`` names the job in its records."""
    labels = json.load(open(args.labels))
    queries = [json.loads(l) for l in open(args.queries) if l.strip()]
    if args.probe:
        q = queries[0]
        print("probe:", q["text"])
        for j in (0, 1, len(labels) - 1):
            p, s = build_prompt(args.fmt, q["text"], labels[j])
            d = post(args.url, args.model, [p], args.timeout)["choices"][0]["logprobs"]
            sc, n = span_logprob(d["tokens"], d["token_logprobs"], p, s)
            print(f"label={labels[j]!r} span_tokens={n} sum_lp={sc:.4f} tokens={d['tokens']}")
        return 0

    trim_torn_line(args.out)
    done = set()
    if os.path.exists(args.out):
        for line in open(args.out):
            try:
                done.add(json.loads(line)["id"])
            except (json.JSONDecodeError, KeyError):
                pass
    pending = [q for q in queries if q["id"] not in done]
    if args.limit:
        pending = pending[: args.limit]
    K = len(labels)
    B = args.batch
    print(f"[scorer] queries={len(queries)} done={len(done)} to_do={len(pending)} labels={K}", flush=True)
    if audit is not None:
        audit.event("job_start", job=job, queries_file=os.path.basename(args.queries), queries_sha256=sha256_file(args.queries), n_queries=len(queries),
                    labels_file=os.path.basename(args.labels), labels_sha256=sha256_file(args.labels), n_labels=K, fmt=args.fmt, batch=B,
                    parallel=args.parallel, window=args.window, limit=args.limit, url=args.url, model=args.model, out_file=os.path.basename(args.out),
                    resumed_done=len(done), pending=len(pending), stop_file_present=os.path.exists(args.stop_file))

    t0, n_written, tok_total, pass_total = time.time(), 0, 0, 0
    it = iter(pending)
    inflight: dict = {}
    accs: dict = {}
    exhausted = False

    def may_start() -> bool:
        return not os.path.exists(args.stop_file)

    try:
        with cf.ThreadPoolExecutor(max_workers=args.parallel) as ex, open(args.out, "a") as out:
            def start_query() -> bool:
                nonlocal exhausted
                if exhausted or not may_start():
                    return False
                q = next(it, None)
                if q is None:
                    exhausted = True
                    return False
                cands = q.get("cands") or list(range(K))
                chunks = [cands[i:i + B] for i in range(0, len(cands), B)]
                accs[q["id"]] = {"q": q, "cands": cands, "left": len(chunks), "s": {}, "n": {}, "tok": 0}
                for ci, ch in enumerate(chunks):
                    inflight[ex.submit(score_chunk, args, q["text"], ch, labels, audit, job, q["id"], ci)] = (q["id"], ch)
                return True

            while len(accs) < args.window and start_query():
                pass
            while inflight:
                finished, _ = cf.wait(list(inflight), return_when=cf.FIRST_COMPLETED)
                for fut in finished:
                    qid, ch = inflight.pop(fut)
                    res, ntok = fut.result()
                    acc = accs[qid]
                    for j, (s, n) in zip(ch, res):
                        acc["s"][j], acc["n"][j] = round(s, 6), n
                    acc["tok"] += ntok
                    acc["left"] -= 1
                    if acc["left"] == 0:
                        q = acc["q"]
                        c = acc["cands"]
                        rec = {"id": q["id"], "kind": q.get("kind"), "y": q.get("y"), "cands": c,
                               "s": [acc["s"][j] for j in c], "n": [acc["n"][j] for j in c], "tok": acc["tok"]}
                        line = json.dumps(rec, separators=(",", ":")) + "\n"
                        out.write(line)
                        out.flush()
                        os.fsync(out.fileno())
                        if audit is not None:
                            audit.event("qdone", job=job, line_sha256=hashlib.sha256(line.encode()).hexdigest(), rec=rec)
                        tok_total += acc["tok"]
                        pass_total += len(c)
                        n_written += 1
                        del accs[qid]
                        if n_written % 10 == 0:
                            el = time.time() - t0
                            eta = (len(pending) - n_written) * el / n_written
                            print(f"[scorer] {n_written}/{len(pending)} q  {pass_total} passes  {tok_total/el:5.1f} tok/s  "
                                  f"elapsed {el/60:6.1f} min  eta {eta/3600:5.2f} h", flush=True)
                while len(accs) < args.window and start_query():
                    pass
    except BaseException as exc:
        if audit is not None:
            audit.event("job_error", job=job, error=f"{type(exc).__name__}: {exc}"[:300], n_written=n_written)
        raise
    el = time.time() - t0
    print(f"[scorer] finished: wrote {n_written} q, {pass_total} passes, {tok_total} tok, "
          f"{tok_total/max(el,1e-9):.1f} tok/s in {el/60:.1f} min", flush=True)
    if audit is not None:
        n_lines = sum(1 for _ in open(args.out)) if os.path.exists(args.out) else 0
        audit.event("job_end", job=job, n_written=n_written, passes=pass_total, tokens=tok_total, seconds=round(el, 3),
                    out_file=os.path.basename(args.out), out_lines=n_lines, out_sha256=sha256_file(args.out) if os.path.exists(args.out) else None,
                    stop_requested=os.path.exists(args.stop_file), complete=(n_lines == len(queries)))
    return 0


def main() -> int:
    args = parse_args()
    audit = None
    if args.audit_dir:
        import uuid
        try:
            from ccr.audit import AuditLog
        except ImportError:
            from audit import AuditLog  # type: ignore
        audit = AuditLog(args.audit_dir, "standalone-" + uuid.uuid4().hex[:8])
        if audit.segment_name is None:
            audit.segment("scorer")
    try:
        return run(args, audit, job=os.path.basename(args.out))
    finally:
        if audit is not None:
            audit.close()


if __name__ == "__main__":
    sys.exit(main())
