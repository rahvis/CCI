# Rehearsal of the audit framework on the confidential VM

Before the reported execution (`results/audit/2026-12-10-e4f016ca/`) the audit framework was rehearsed on the real VM with a reduced workload (`--smoke`:
one query per job, 7 live requests). A rehearsal exercises everything the real run does: the hash chain, real attestation tokens, the sampler,
the canaries, the replay, the live ceremony and the analysis. **It is a test of the logging, not an experiment**, and its results mean nothing.

| run | when (UTC) | status |
|---|---|---|
| `2026-12-10-79b94080` | 2026-12-10 07:11 to 07:27, just before the real run (07:33) | published here, byte for byte as sealed on the VM |
| `2026-12-10-c7cd2e81` | 2026-12-10 05:48 to 06:04, the first rehearsal | **not published**: it ran an earlier version of the framework, it does not pass today's verifier, and its chain holds machine identifiers that were not yet sanitised at source (they are hashed into the chain, so they cannot be removed afterwards) |

```bash
python tools/audit/verify_run.py results/audit_smoke/2026-12-10-79b94080
# 31 passed, 0 failed, 3 warnings, 1 skipped
# CONSISTENT (smoke or dry run: the log is internally consistent; it is not evidence of an experiment)
```

The three warnings are expected: it is a smoke run; two files differ from the commit it ran (`analysis/ccr/sysinfo.py` and `analysis/scripts/ccr_compare_runs.py`
were changed by the last commit before the real run, `19b0b4c`, which the rehearsal therefore predates: it ran commit `2f67646`, a local commit of a staged copy of the code); and its
analysis read the score files of the rehearsal from the staging directory, not from this repository. The verifier exits 0 for a consistent smoke run and
never reports `VERIFIED` for one: only a full run can be evidence of an experiment.

The rehearsal is kept because it shows what was tested before the real run and that the framework ran end to end on this machine with real Microsoft-signed attestation tokens,
a live ceremony (311 s) and the same attested configuration digest as the reported run.
