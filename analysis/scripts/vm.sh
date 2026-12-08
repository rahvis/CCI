#!/usr/bin/env bash
# Thin wrapper around ssh/scp for the project's confidential VM. Contains no secrets (key path only).
#   vm.sh ssh 'remote command'      vm.sh put LOCAL REMOTE      vm.sh get REMOTE LOCAL
set -euo pipefail
HOST="${CIL_VM_HOST:-azureuser@20.127.95.200}"
KEY="${CIL_VM_KEY:-$HOME/.ssh/cci_confidential_vm}"
OPTS=(-i "$KEY" -o IdentitiesOnly=yes -o BatchMode=yes -o ConnectTimeout=20 -o ServerAliveInterval=15 -o ServerAliveCountMax=8)
cmd="${1:?usage: vm.sh ssh|put|get ...}"; shift
case "$cmd" in
  ssh) exec ssh "${OPTS[@]}" "$HOST" "$@" ;;
  put) exec scp -q "${OPTS[@]}" -r "$1" "$HOST:$2" ;;
  get) exec scp -q "${OPTS[@]}" -r "$HOST:$1" "$2" ;;
  *)   echo "unknown command: $cmd" >&2; exit 2 ;;
esac
