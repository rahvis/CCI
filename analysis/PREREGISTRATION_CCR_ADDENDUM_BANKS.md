# Addendum to `PREREGISTRATION_CCR.md`: the domain-bank design (Plan B)

Status: FROZEN on 2026-12-08 after the two gates below (SHA-256 of the plan, code, spec and data manifests in `results/logs/ccr_plan_bundle.sha256`),
BEFORE any bank test query is scored. Anything changed later is listed under DEVIATIONS.

## 1. Why the design changes
`PREREGISTRATION_CCR.md` Sec. 4 fixed gate G1 for the first design (one router over K = 50 intents, five per domain):
top-1 accuracy >= 0.45 AND mean set size <= 8 at alpha = 0.1 on the development split, with the fallback
"Plan B of the project plan: ten domain banks of K = 15" (the plan is not part of this repository; the fallback was declared before any experiment). Evidence for the first design (development data only; `results/ccr/gate_k50.json`):

    K = 50, development data only (dev_eval = 140 train queries, dev_cal = 1000 train queries, alpha = 0.1)
    top-1 accuracy 0.557 (gate >= 0.45: met)
    llr_mean    coverage 0.929  mean |C| 16.09  median |C| 16.0  singleton 0.000  (n_eval 140, n_cal 1000)
    llr_sum     coverage 0.929  mean |C| 16.77  median |C| 16.5  singleton 0.000  (n_eval 140, n_cal 1000)
    plain_mean  coverage 0.943  mean |C| 32.59  median |C| 35.5  singleton 0.007  (n_eval 140, n_cal 1000)
    plain_sum   coverage 0.921  mean |C| 33.94  median |C| 39.0  singleton 0.014  (n_eval 140, n_cal 1000)
    gate on mean set size <= 8: FAILED for llr_mean and llr_sum -> fallback Plan B (ten domain banks).

The gate failed on set size, so the fallback is executed as declared. The first design is not hidden: its development gate, its
scores and the code are released (`data/clinc150/k50_gate/`, `results/scores/k50_gate/`).

## 2. Domain banks
One bank per CLINC150 domain (10 banks); the bank's 15 intents are its label set. Built by `ccr.data.build_banks` (seed 20261129):

| role | source | size per bank |
|---|---|---|
| calibration `cal_val` | the whole official `val` split of the bank's intents | 300 (20 per intent); 90 of them (6 per intent) are also scored against all intents for the normalised baselines |
| in-scope test `test_in` | seeded subset of the official `test` split | 225 (15 per intent) |
| native OOS `test_oos_native` | a disjoint seeded chunk of the official `oos_test` queries | 60 |
| unknown-intent OOS `test_oos_unknown` | seeded test queries of the other nine domains' intents | 60 |
| development (banks `banking`, `travel` only) | disjoint official-train slices (20 + 3 per intent) and `oos_val` chunks | 300 / 45 / 40 |
| selection-attack / re-split pool (banks `banking`, `credit_cards`, `travel`) | official `train` (100/intent) + `val` (20/intent) | 120 per intent |

## 3. Gate G1' (banks), development data only
Pooled over the two dev banks: top-1 accuracy >= 0.45 AND mean set size <= 8 at alpha = 0.1 for `llr_mean`; fallback `llr_sum`.
Evidence: `results/ccr/gate_banks.json` (`GATE_BANKS_EVIDENCE` below). If G1' also fails, the results are still reported and the
claim is limited to the guaranteed rates (no further design change).

    pooled over the dev banks banking + travel (dev_eval 45 + 45 queries, dev_cal 300 + 300, dev_oos 40 + 40; alpha = 0.1), development data only:
    llr_mean    top-1 acc 0.456  coverage 0.889  mean |C| 6.88  singleton 0.011  false esc. 0.000  OOS recall 0.050
    llr_sum     top-1 acc 0.456  coverage 0.889  mean |C| 6.86  singleton 0.011  false esc. 0.000  OOS recall 0.013
    plain_mean  top-1 acc 0.456  coverage 0.944  mean |C| 11.76  singleton 0.011  false esc. 0.011  OOS recall 0.087
    plain_sum   top-1 acc 0.456  coverage 0.922  mean |C| 12.21  singleton 0.000  false esc. 0.011  OOS recall 0.000
    per bank banking  llr_mean: top-1 acc 0.422  mean |C| 8.11  singleton 0.000  OOS recall 0.100
    per bank travel   llr_mean: top-1 acc 0.489  mean |C| 5.64  singleton 0.022  OOS recall 0.000
    G1' result: PASS for llr_mean (pooled top-1 accuracy 0.456 >= 0.45, mean set size 6.88 <= 8). Gate G2 (OOS recall of the guaranteed rule below 20%) is already
    indicated on dev (5%): per the plan it is reported as is and the claim is limited to the guaranteed rates plus the measured detection power.
    Demo bank by the rule of Sec. 5: travel (dev top-1 accuracy 0.489 vs 0.422).

## 4. Analysis (unchanged method, pooled over banks)
Every router of the main pre-registration is built per bank (own calibration, own label set) and the test queries are pooled over the
ten banks; per-bank results and the spread over banks are reported. CICC-OOS `(alpha, threshold)` is tuned for F1 on the pooled dev
slices of the two dev banks and applied to all banks. Floor statistics are computed per bank and summarised (mean, range, number of banks
whose floor exceeds alpha). Selection attack and re-splits use the three pool banks (averaged). The live service (E6) serves the
`travel` bank (Sec. 5).

## 5. Which bank the live demo serves (declared before the travel dev results were seen)
The demo (and experiment E6) serves the dev bank with the higher development top-1 accuracy (tie: `banking`). This is a product choice made on
development data only; it does not enter any pooled statistic. The banking dev slice alone (45 queries) was seen before this rule was written
(top-1 accuracy 0.42, mean set size 8.1, no singleton set at alpha = 0.1).

## DEVIATIONS
1. K = 50 `dev_eval` was stopped at 140 of the 200 planned queries (a class-balanced prefix of the shuffled file) and the K = 50 `dev_oos`
   (100 queries) was not scored: the gate result was unambiguous (mean set size about 16 against a limit of 8, no singleton set), and VM time was
   given to the domain banks. CICC-OOS tuning therefore uses the dev slices of the two dev banks (Sec. 4).
2. The test-set sizes of the domain banks (15 per intent; 60 + 60 OOS per bank) are smaller than those of the first design to fit the same compute budget (about 9 VM-hours).
3. After the freeze, `spec.json` gained a cosmetic field `example` (the UI input placeholder). No value used by the analysis or the scorer changed
   (alpha, score, prompt, generic label, fixed-point scale, menu size, K, bank); the frozen bundle hash therefore refers to the earlier file.
4. POST HOC, after the travel-bank test scores had been inspected: an exploratory global input gate (one conformal p-value on the best intent's score,
   calibrated on the all-intent calibration subset; `ccr.banks.input_gates`) is reported next to the pre-registered routers, for the likelihood-ratio
   statistic and for the normalised posterior. It is labelled exploratory everywhere and does not replace any pre-registered result.
5. POST HOC, after the live evaluation: two further descriptive statistics were added to the analysis output. (a) The share of out-of-scope requests that
   each router *answers* (a single-intent set; necessarily a wrong answer) and the mean set size on out-of-scope requests; this describes the
   pre-registered routers and changes none of their numbers. (b) The combination of the exploratory global gate (deviation 4) with the set rule
   (escalate if either fires; answer only if the gate stays quiet and the set is a singleton). (b) is exploratory like deviation 4.
6. The live evaluation (E6) was driven by a client process on the confidential VM itself (HTTPS on the loopback address, standalone verifier from a
   fresh clone of the repository), not from a remote laptop: the laptop was suspended during the run. Reported latencies therefore exclude the WAN
   round-trip time. Before that, a first attempt from the laptop exposed a defect of the TLS reverse proxy (see the repository history), which was fixed
   (the proxy is now installed from the repository by `infra/deploy-ccr.sh`; `src/webapp`, and with it the attested code digest, is unchanged).
7. (2026-12-10) AUDITED RE-EXECUTION. The complete pipeline (K = 50 development gate, development gate of the banks, freeze, ten banks, live evaluation E6,
   analysis) was executed a second time on the same confidential VM under an execution log that an independent party can verify (`docs/AUDIT.md`): a
   hash-chained record of every request sent to the model and of every query record, of resource use and of the analysis steps, anchored to Microsoft-signed
   attestation tokens. Code changes are limited to this logging (`ccr_scorer.py` gained optional hooks that only observe; new: `ccr/audit.py`, `ccr/anchor.py`,
   `ccr/sysinfo.py`, `ccr_audited_run.py`, `ccr_decision_trace.py`, `tools/audit/`); the scored text, batching, retries and output of the scorer, the analysis,
   the pre-registered routers, `spec.json` and the data are unchanged. Because all test queries had already been scored in the first execution, the second one is
   a replication of a frozen design under audit, not a new pre-registered test; the freeze record of the second execution precedes its test queries and is anchored.
   The manuscript reports the second execution; the results of the first are kept in `results/run1/` and compared with the second in `results/audit/<run>/COMPARISON.md`.
   `dev_eval` of the K = 50 design is again limited to its first 140 queries (Deviation 1).
