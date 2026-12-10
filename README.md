# CCI: certified conformal routing on an Azure confidential VM

An assistant that routes requests to the 15 travel intents of CLINC150 with **per-intent conformal guarantees**, says
*"I don't know"* for out-of-scope requests, and lets the **client recompute and verify every decision**. Gemma-3 1B runs
under vLLM on a CPU-only Azure confidential VM (AMD SEV-SNP).

Live demo: **https://20.127.95.200** (self-signed certificate; accept the one-time browser warning). It sits behind an access password that the TLS front end
checks (`src/tls-proxy/`, outside the attested service); the password is not in this repository, the VM keeps only its SHA-256. The chat interface is
the one of the first release (same layout, components and styling); its copy and the three result cards now show the router's decision.

## What it does

> Design history: a first design with one router over 50 intents failed its pre-registered development gate (mean set size about 16 against a limit of 8,
> no singleton set), so the system uses one router per CLINC150 domain (15 intents each); see `analysis/PREREGISTRATION_CCR_ADDENDUM_BANKS.md`.

* A request is scored by Gemma with K+1 prompts (K = 15 intents + a generic one). The nonconformity is a **likelihood ratio**
  `s(x,y) = mean log P(x | generic) - mean log P(x | intent y)`.
* **Per-intent conformal p-values** (rank of `s` among that intent's calibration scores) give one set `C(x) = {y : p_y > alpha}`
  (`alpha = 0.1`): empty -> *escalate*, one intent -> *answer*, several -> *clarify* (the menu is `C(x)`; the domains if it is large).
  For every intent: menu coverage `>= 1-alpha`, escalation of supported requests `<= alpha`, wrong answers `<= alpha`.
* **Calibration is the whole official CLINC150 validation split** of the bank (20 queries x 15 intents), scored by the service itself inside
  the confidential VM at start-up; nothing is selected and there is no provider-supplied score file.
* The table's root, the signing key and the configuration are written into the **vTPM user-data**; Azure folds it into the
  SEV-SNP `REPORT_DATA`, so the Microsoft-signed attestation token commits to them (`infra/ccr-spike-user-data.sh` reproduces this).
* Every response carries a **signed certificate** (scores, decision, hashes). The browser, or the standalone verifier in
  `tools/verify`, **recomputes the p-values and the decision** instead of trusting a server flag.

## Results (CLINC150: ten domain banks of 15 intents, official splits; Gemma-3 1B-it, CPU; pooled over banks)

| router | coverage % | worst intent % | mean set size | false escalation % | wrong answers % | OOS native escalated % | OOS unknown-intent escalated % |
|---|---|---|---|---|---|---|---|
| CICC-style: normalised posterior, marginal | 91.6 | 33 | 6.4 | 0.0 | 0.6 | 0 | 0 |
| normalised posterior, per intent | 100.0 | 100 | 15.0 | 0.0 | 0.0 | 0 | 0 |
| plain score, per intent | 87.6 | 47 | 10.4 | 2.7 | 1.5 | 6 | 8 |
| CCR score, one global threshold | 90.4 | 20 | 7.7 | 0.5 | 1.1 | 11 | 10 |
| **CCR (likelihood ratio, per intent)** | 89.4 | 40 | 6.6 | 0.3 | 1.1 | 8 | 9 |

*Reading the table.* "Worst intent" is over only 15 test queries per intent, so it is noisy. The normalised per-intent row is vacuous: 6 calibration points per intent are fewer than the 9 needed at alpha = 0.1, every p-value exceeds alpha and every set is the whole bank. The set rule escalates only when all 15 per-intent tests reject, so its out-of-scope power is modest with a 1B scorer.

**What the set rule does with out-of-scope requests:** it escalates 8% / 9% of native / unknown-intent ones, but it also *answers* them (a single intent, necessarily wrong) in 14% / 12% of the cases (the CICC-style router: 0.5% / 1.0%, because its sets stay large). The guarantees G1-G3 cover supported requests only.

**Exploratory, post hoc (not pre-registered):** one global gate on the best intent's likelihood ratio escalates 58% / 50% of native / unknown-intent out-of-scope requests at 8.9% false escalation (a marginal guarantee); the same gate on the normalised posterior escalates 20% / 19% at 9.2%.

**Exploratory, post hoc:** the gate together with the set rule (escalate if either fires) answers only 0.8% / 1.8% of the out-of-scope requests (1.2% of supported ones) at 8.9% false escalation, escalating 58% / 51% of them. New data should confirm this before it is relied on.

**Floor:** the normalised posterior's tail mass is 0.33 on average (range 0.21 to 0.48), above alpha in 10 of 10 banks, where it provably cannot escalate any request.

Full numbers with bootstrap CIs: `results/ccr/results.json`. Pre-registration: `analysis/PREREGISTRATION_CCR.md`.

## Repository layout

| path | content |
|---|---|
| `src/webapp/` | Next.js 15 service and UI (`lib/ccr/` = router, certificate, verifier; `lib/ccr/server/` = scorer, calibration ceremony, attestation) |
| `src/tls-proxy/` | dependency-free TLS-terminating reverse proxy: self-signed certificate for the bare IP, optional Let's Encrypt certificate for a public name (SNI), optional access-password gate (only a SHA-256 is configured), `test-proxy.sh` (its test suite) |
| `tools/verify/` | **standalone verifier** (Node CLI + single-file offline HTML), hash-pinned, with the release registry |
| `analysis/` | Python package `ccr`: data builder, scorer client, p-values, baselines, floor, selection attack, experiments, tests |
| `data/clinc150/` | official CLINC150 files (CC BY 3.0), the derived task files of the ten domain banks (`banks/`) and of the first K = 50 design's development gate (`k50_gate/`), with SHA-256 sums |
| `results/` | raw log-probabilities from the confidential VM, analysis outputs, logs; `results/vm_logs/` = sanitised logs and evidence of everything that ran on the VM (its `README.md` and `REDACTIONS.md`), with `results/vm_logs/audited_run_<run>/` = the VM's own system logs around the audited run |
| `results/audit/<run>/` | **audit bundle of the reported execution** (2026-12-10): hash-chained log of every request to Gemma, anchored to Microsoft-signed attestation tokens, environment, code and data hashes, resource samples, gates, analysis, live evaluation; verify it with `tools/audit/verify_run.py` (see `docs/AUDIT.md`) |
| `results/run1/` | the first execution (2026-12-08, not audited) kept for comparison (`results/audit/<run>.COMPARISON.md`) |
| `results/audit_smoke/` | the rehearsal of the audit framework on the VM that preceded the audited run (verdict `CONSISTENT`: a test of the logging, not an experiment) |
| `results/deploy/<date>/` | record of a deployment of the service to the VM: deploy output, the commit, tree and proxy hashes compared with GitHub, a black-box check of the access gate from outside, a short live evaluation verified with the standalone verifier |
| `tools/audit/` | independent verifier of an audited run (`verify_run.py`) and spot-check on your own Gemma server (`spotcheck.py`) |
| `docs/AUDIT.md` | what is logged, what it proves and does not prove, how to check it |
| `docs/CERTIFICATE.md` | exact certificate/proof format, so anyone can write an independent verifier |
| `infra/` | VM bootstrap, **deploy from this repository** (`deploy-ccr.sh`), access password and public domain (`ccr-gate-domain.sh`), model manifest, Azure hardware-binding spike |

## Reproduce

See `REPRODUCE.md`. Short version, no VM needed (re-analysis of the released scores):

```bash
cd analysis && python -m venv .venv && . .venv/bin/activate && pip install -e ".[dev]" && pytest -q
python scripts/ccr_analyze_banks.py --scores ../results/scores/banks --meta ../data/clinc150/banks/meta.json \
       --gate ../results/ccr/gate_banks.json --gate-k50 ../results/ccr/gate_k50.json --live ../results/ccr/live/live.json --logs ../results/logs \
       --out /tmp/ccr --paper /tmp/ccr_paper --boot 1000
python scripts/ccr_compare_results.py /tmp/ccr/results.json ../results/ccr/results.json   # exit 0 = reproduced (equal up to floating-point noise)
cd ../src/webapp && npm ci && npm test            # service tests incl. Python<->TypeScript parity vectors
```

## Deploy the service (by hand, no CI/CD)

On the VM: `sudo infra/deploy-ccr.sh main`. The VM clones this repository, builds the service, restarts vLLM, the service and the proxy, runs the in-enclave calibration ceremony
(about 5.5 minutes) and prints the attested configuration digest. **No pipeline deploys anything**: GitHub Actions only runs the tests and verifies the committed audit bundle, and what runs on
the VM is whatever `main` held when someone ran the script. `results/deploy/<date>/` records each deployment and shows that the VM and `main` are the same: commit, `src/webapp` tree
(it is part of the attested configuration, which `tools/verify/registry.json` pins), the proxy's SHA-256, the gate checked from outside, and a short live evaluation whose responses were verified
with the standalone verifier. The access password is set once on the VM (`sudo infra/ccr-gate-domain.sh gate`; only its SHA-256 is stored, in `/etc/cci/tls-proxy.env`, which a redeploy keeps).

## Check that the experiments really ran

The reported numbers come from one execution that logged everything it did (`docs/AUDIT.md`):

```bash
python tools/audit/verify_run.py results/audit/<run>             # hash chain, attestation anchors, every request, score files, router recomputed from the scores (verdict: VERIFIED)
python tools/audit/verify_run.py results/audit/<run> --rederive  # also runs the released analysis again and compares results.json and the paper's numbers
```

## Verify a response yourself

In the demo open the badge on a message, **Copy full proof JSON**, then:

```bash
node tools/verify/dist/ccr-verify.mjs proof.json                       # fetches Microsoft's attestation keys, pins tools/verify/registry.json
node tools/verify/dist/ccr-verify.mjs proof.json --dataset data/clinc150/raw/data_full.json   # also audits the pool: whole official split of the bank?
sha256sum -c tools/verify/dist/SHA256SUMS                              # the verifier is hash-pinned
```

Three real responses of the final deployment (one `clarify`, one `answer`, one `escalate`) are in `results/ccr/live/examples/`:

```bash
node tools/verify/dist/ccr-verify.mjs results/ccr/live/examples/answer.json --registry tools/verify/registry.json   # ... result: GREEN
```

## What is and is not proven

Proven (given the stated assumptions): the decision follows from the signed scores and a table whose root is bound into a
hardware-signed report; the calibration set is the whole public split; guarantees are per intent and marginal over requests.
**Not** proven: that the running service binary equals this source (Azure confidential VMs measure firmware, not the
service; the code digest is self-reported, see `CCR_CODE_TREE`), that future traffic is exchangeable with the calibration data,
or that out-of-scope detection power is high (it is measured, not guaranteed). The in-page badge is checked by a script served
by the service itself, so only the standalone verifier is an independent check.

## Data and licences

CLINC150 (Larson et al., EMNLP-IJCNLP 2019), CC BY 3.0, `data/clinc150/raw/LICENSE`; source https://github.com/clinc/oos-eval.
Gemma-3 1B-it weights are used under the Gemma terms (not redistributed here).
