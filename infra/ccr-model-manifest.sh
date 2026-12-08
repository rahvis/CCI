#!/usr/bin/env bash
# Writes /opt/cci/model/ccr-model.json: the identity of the weights the service runs.
# weights_sha256 = sha256 over the sorted "<sha256>  <file>" lines of every weight file, so it can be
# recomputed by anyone who downloads the same model snapshot.
set -euo pipefail
MODEL_DIR="${MODEL_DIR:-/opt/cci/model}"
MODEL_ID="${MODEL_ID:-unsloth/gemma-3-1b-it}"
cd "$MODEL_DIR"
LIST=$(find . -maxdepth 1 -type f \( -name '*.safetensors' -o -name '*.bin' \) -printf '%f\n' | sort | while read -r f; do sha256sum "$f"; done)
[ -n "$LIST" ] || { echo "no weight files in $MODEL_DIR" >&2; exit 1; }
WSHA=$(printf '%s\n' "$LIST" | sha256sum | cut -d' ' -f1)
REV=unknown
META=$(ls -1 .cache/huggingface/download/*.metadata 2>/dev/null | head -1 || true)
[ -n "$META" ] && REV=$(head -1 "$META")
printf '{"id":"%s","revision":"%s","weights_sha256":"%s"}\n' "$MODEL_ID" "$REV" "$WSHA" > "$MODEL_DIR/ccr-model.json"
cat "$MODEL_DIR/ccr-model.json"
