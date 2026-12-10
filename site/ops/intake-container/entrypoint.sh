#!/bin/sh
# One validation pass (README.md): intake_worker.py --once in a loop, the Actions
# workflow's loop made shorter. It stops when the queue is idle or when about
# WIKILEAN_PASS_SECONDS (45) have passed, and exits 0; a failed --once is logged and
# its exit status is this pass's. Everything goes to stdout; the token is never echoed.
set -u
exec 2>&1
cd /opt/validator || exit 3

if [ -z "${PIPELINE_TOKEN:-}" ]; then echo "intake-pass: PIPELINE_TOKEN is missing"; exit 3; fi
if [ -z "${WIKILEAN_BASE_URL:-}" ]; then echo "intake-pass: WIKILEAN_BASE_URL is missing"; exit 3; fi
budget=${WIKILEAN_PASS_SECONDS:-45}
case "$budget" in ''|*[!0-9]*) echo "intake-pass: WIKILEAN_PASS_SECONDS must be a whole number"; exit 3;; esac

echo "intake-pass: validator $(cat VALIDATOR_COMMIT), $(python -I -S -c 'import sys; print(sys.version.split()[0])'), base $WIKILEAN_BASE_URL"
started=$(date +%s)
while :; do
  if out=$(python -B -E -s scripts/articles/intake_worker.py --once --base-url "$WIKILEAN_BASE_URL"); then
    echo "$out"
    case "$out" in *'"idle": true'*) exit 0 ;; esac
  else
    status=$?
    echo "intake-pass: intake_worker.py exited $status (its reason is above)"
    exit "$status"
  fi
  if [ $(( $(date +%s) - started )) -ge "$budget" ]; then
    echo "intake-pass: ${budget}s budget spent; the next pass continues"
    exit 0
  fi
done
