# Environment of all experiments (Azure confidential VM, CPU only, no GPU)

| item | value |
|---|---|
| VM | Azure DC4as_v5 confidential VM (AMD SEV-SNP), 4 vCPU, 15 GB RAM, Ubuntu, kernel 6.8.0-1064-azure-fde |
| CPU features used | AVX, AVX2 (no AVX-512), so vLLM runs Gemma in float32 |
| model | `unsloth/gemma-3-1b-it` (ungated mirror of Gemma 3 1B instruct), revision `5b11413a10db4e486ef16a20101fd028f8f2499c`, weights digest `094af102c798b6f76b4e0b5e46e23498d441dcae34e79165be0ae36edcbfd13f` (`infra/ccr-model-manifest.sh`) |
| inference server | vLLM `0.1.dev1+g3918f3c5a.d20260921.cpu` (CPU backend), Python 3.11; `vllm serve /opt/cci/model --served-model-name gemma-1b --dtype float32 --max-model-len 4096 --block-size 32 --enforce-eager`, `OMP_NUM_THREADS=3` |
| scoring client | `analysis/scripts/ccr_scorer.py` (Python 3.10.12, standard library only) + `analysis/ccr/scoring.py`; `/v1/completions` with `echo=true, max_tokens=0, logprobs=1`, 8 prompts per request, 3 requests in parallel, 2 queries in flight |
| service runtime | Node 20.20.2, Next.js 15 standalone build |
| throughput | about 50 prompt tokens/s end to end (about 0.38 s per scored candidate of about 20 tokens) |
| attestation | `AttestationClient` (azguestattestation1 1.1.2) against the shared Azure Attestation endpoint `sharedeus2.eus2.attest.azure.net`; see `azure_spike.md` |

No GPU is used anywhere. The live demo and the experiments share the same vLLM server, so the demo is slow while a scoring job runs.
