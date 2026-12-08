# CCR certificate and proof format (for independent verifiers)

Everything below is implemented in `src/webapp/lib/ccr/` (`core.ts`, `verify.ts`, `canon.ts`) and re-implemented in
`analysis/ccr/` (Python) with cross-language test vectors (`src/webapp/lib/ccr/parity.json`).

## Canonical bytes
`canon(x)`: JSON with object keys sorted, no whitespace, **integers only** (no floats). Python: `json.dumps(x, sort_keys=True,
separators=(",", ":"), ensure_ascii=False)`. `H` = SHA-256 (hex).

## Scores and p-values (exact integer arithmetic)
For intent `y` the service computes `s(x,y) = (sum_lp_generic - sum_lp_y) / n_tokens` from vLLM's echoed prompt log-probabilities of the
query span (prompt `Intent: <label>\nQuery: <query>`, generic label `general request`, query after `ccr-text/1` normalisation), and stores
`floor(s * 10^6 + 1/2)` as an integer. For intent `y` with ascending calibration list `T_y` (`n_y` entries):

    p_y = (1 + #{t in T_y : t >= s}) / (n_y + 1)          in set  <=>  (1 + #{...}) * 10 > (n_y + 1) * 1        (alpha = 1/10)
    decision: set empty -> escalate; one intent -> answer; otherwise clarify

## Objects
* **table** `{v:"ccr-table/1", scale:1000000, score:"llr_mean", pool, intents:[{n, s:[ascending ints]}]}`; `R = H(canon(table))`.
* **config** `{v:"ccr-config/1", spec, model{id,revision,weights_sha256,served_name,dtype}, vllm, intents_sha256, pool{name,raw_sha256,tasks_sha256,n_per_intent}, code{git_tree}}`;
  `cfg = H(canon(config))`. `code.git_tree` = `git rev-parse <commit>:src/webapp`; `pool.raw_sha256` = SHA-256 of CLINC150 `data_full.json`.
* **binding** `b = H(canon({cfg, pk, root}))`, `pk` = uncompressed P-256 public key (hex). The 64-byte vTPM user-data is `b || 32 zero bytes`.
* **certificate** `{v:"ccr/1", nonce, qh, s:[ints], decision, set:[ints], intent, reply_h, cfg, root, bind, ts}` with `qh = H(nonce + "\n" + normalised query)`,
  `reply_h = H(reply text)`; signed as ECDSA P-256 / SHA-256 (raw `r||s`, 64 bytes hex) over `canon(certificate)`.
* **evidence** `{v:"ccr-evidence/1", binding_path, maa_endpoint, maa_jwt, pk, config, cfg, root, binding}`; **proof file** (what "Copy full proof JSON" exports):
  `{v:"ccr-proof/1", certificate, signature, query, reply, evidence, table}`.

## Checks (reference implementation: `verify.ts`; the CLI is `tools/verify`)
1. V1 JWT signature (RS256, keys from `<issuer>/certs`), issuer = pinned Azure Attestation endpoint, `iat <= certificate.ts <= exp`, claims
   `x-ms-isolation-tee`: `x-ms-attestation-type = sevsnpvm`, `x-ms-compliance-status = azure-compliant-cvm`, `x-ms-sevsnpvm-is-debuggable = false`.
2. V2 `x-ms-isolation-tee["x-ms-runtime"]["user-data"]` (hex, case-insensitive) equals `b || 00..00`.
3. V3 `H(canon({cfg, pk, root})) == binding == certificate.bind`, `certificate.cfg == cfg`, `certificate.root == root`; S1 ECDSA verify under `pk`.
4. V4 `H(canon(table)) == root`. 5. V5 recompute `p`, set and decision from `certificate.s` and `table`; compare. 6. V6 `cfg` in the pinned registry.
7. R1 `H(reply) == reply_h` and `H(nonce + "\n" + normalise(query)) == qh`.

The SEV-SNP REPORT_DATA is `SHA-256(HCL runtime JSON)` (first 32 bytes) and the runtime JSON contains `user-data`; Azure Attestation verified the
report and exposes the parsed runtime data and `x-ms-sevsnpvm-reportdata` in the token. `infra/ccr-spike-user-data.sh` reproduces that relation by hand.
