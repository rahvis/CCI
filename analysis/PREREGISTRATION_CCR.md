# Pre-registration of the CCR analysis (frozen before any test query is scored)

Status: DRAFT until the development gate (G1) has been evaluated; it is then frozen and its SHA-256 recorded in
`results/logs/ccr_plan_bundle.sha256`. Any later deviation is listed in `DEVIATIONS` at the end of this file.

## 1. Question
Can a small language model (Gemma-3-1B-it, CPU only, inside an Azure SEV-SNP confidential VM) route CLINC150 requests
with per-intent finite-sample guarantees and calibrated out-of-scope (OOS) escalation, where softmax-normalised
conformal routers provably cannot escalate (simplex floor)?

## 2. Data (all from the official CLINC150 `data_full.json`, sha256 in `data/ccr/meta.json`)
| role | source | size |
|---|---|---|
| calibration (`cal_val`) | the whole official `val` split of the 50 known intents | 1,000 (20 per intent) |
| selection-attack / re-split pool | official `train` (100/intent) + `val` (20/intent) of the known intents | 6,000 |
| development (`dev_cal`, `dev_eval`, `dev_oos`) | disjoint slices of official `train` (20 + 4 per intent) and `oos_val` (100) | 1,000 / 200 / 100 |
| test, in scope (`test_in`) | seeded 20/intent subset of the official `test` split | 1,000 |
| test, native OOS (`test_oos_native`) | seeded subset of `oos_test` | 200 |
| test, unknown-intent OOS (`test_oos_unknown`) | seeded 2/intent test queries of the 100 intents outside the label set | 200 |

Known intents: 5 per domain, seeded draw identical to the pilot pipeline (`ccr.data.pick_known`). Seed 20261129.
Text processing is only `ccr.text.normalize` (typographic punctuation, whitespace); no query is ever dropped.
No test or OOS-test item is used for any tuning.

## 3. Scorer and method (fixed)
* Prompt `Intent: {label}\nQuery:` + ` {query}`; scored span = the query tokens; generic label `general request`;
  prefill only (`echo=True, max_tokens=0`), float32 vLLM on CPU, no sampling.
* Nonconformity `s(x,y) = mean_lp(generic) - mean_lp(y)` (variant `llr_mean`), p-values per intent
  (`p = (1 + #{cal_y >= s}) / (n_y + 1)`), `C(x) = {p > alpha}`, `alpha = 0.1`; empty -> escalate, one -> answer, several -> clarify.
* Ablations (reported, not selected on test): `llr_sum`, `plain_mean`, `plain_sum`; one global threshold instead of per intent.

## 4. Design gate G1 (development data only)
Pass iff, for the primary variant on `dev_eval` calibrated with `dev_cal` at alpha = 0.1: top-1 accuracy >= 0.45 AND
mean set size <= 8. Fallback order if it fails: `llr_sum`, then Plan B declared in the project plan before any experiment (ten domain banks of K = 15; see the addendum). The variant that passes first is used.

## 5. Baselines (same Gemma scores, same calibration split)
CICC-style marginal split conformal on the normalised posterior (T = 1 and fitted temperature; the normalised baselines are
calibrated on the all-K subset of the validation split, 6 per intent), the same with per-intent calibration, plain-score per-intent,
CCR with one global threshold. OOS: max-softmax (T = 1 and fitted), minimum likelihood-ratio nonconformity, and CICC-OOS with
(alpha, threshold) tuned for F1 on `dev_eval` + `dev_oos`.

## 6. Endpoints (alpha = 0.1; 95% bootstrap CIs over test queries)
Primary: coverage, worst-intent coverage, mean set size, false escalation, wrong-answer rate, OOS escalation (native, unknown intent).
Secondary: AUROC and recall at 5% / 10% false escalation; floor statistics (`gamma`, global floor, whether the floor holds for every query);
selection attack (easiest-20-of-120, trim-hardest r in {5,10,20,30}%, random 20-of-120 x 200 draws, whole pool) with the closed-form predictions;
re-split validity (200 random calibration draws for n_y in {20, 50}; whole pool for 120).
Deployment (E6, live service): decision agreement with the offline pipeline, fixed-point score differences, p50/p95 latency, certificate/table size, verification time.

## 7. Honesty rules
* If CCR's OOS escalation is low (gate G2: below 20%), the result is reported as is and the claim is limited to the guaranteed false-escalation rate.
* Contamination of Gemma's pretraining by CLINC150 cannot be excluded; it is disclosed.
* Everything in the paper's tables and text is produced by `scripts/ccr_analyze.py`; nothing is typed by hand.

## DEVIATIONS
(none yet)
