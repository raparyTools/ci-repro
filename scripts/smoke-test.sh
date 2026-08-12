#!/usr/bin/env bash
# End-to-end check against a real, public GitHub Actions run: pulls the
# bundle and makes sure what comes out is actually usable, not just that the
# CLI exits 0. Used both by CI and for manual sanity checks while developing.
#
# Requires GITHUB_TOKEN to be set (the job-logs endpoint 403s without auth
# even for public repos).
set -euo pipefail

RUN_URL="${1:-https://github.com/pytest-dev/pytest/actions/runs/31612461834/job/94167131257}"

if [ -z "${GITHUB_TOKEN:-}" ]; then
  echo "GITHUB_TOKEN is not set -- export it (e.g. \$(gh auth token)) before running this." >&2
  exit 1
fi

WORKDIR="$(mktemp -d)"
trap 'rm -rf "$WORKDIR"' EXIT
cd "$WORKDIR"

echo ">>> ci-repro pull $RUN_URL"
ci-repro pull "$RUN_URL"

for f in Dockerfile environment.json README.md run_steps.sh repro.sh; do
  if [ ! -f ".ci-repro/$f" ]; then
    echo "FAIL: .ci-repro/$f was not generated" >&2
    exit 1
  fi
done

echo ">>> checking generated scripts are valid bash"
bash -n .ci-repro/run_steps.sh
bash -n .ci-repro/repro.sh

echo ">>> ci-repro diagnose $RUN_URL"
ci-repro diagnose "$RUN_URL"

echo "OK: smoke test passed against $RUN_URL"
