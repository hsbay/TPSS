#!/usr/bin/env bash
# TES/PyPSA stress-test launcher with arbitrary runner-flag passthrough.
#
# Run it directly (recommended, especially for concurrent runs):
#   ./make_run_pypsa.bash 2038
#
# Any arguments after YEAR are passed directly to the Python runner.
# User-supplied argparse options are appended after the baseline values, so
# ordinary argparse "store" options supplied later normally override them.
#
# Examples:
#   ./make_run_pypsa.bash 2038 --envelope 70
#   ./make_run_pypsa.bash 2038 \
#       --solar-envelope 75 \
#       --onshore-wind-envelope 71 \
##      --offshore-wind-envelope 60
#   ./make_run_pypsa.bash 2038 \
##      --offshore-wind-share 0.15 \     #disabled see --offshore-wind-share-from-tes  \
#       --psh-duration-hours 48
#
# Two concurrent runs:
#   ./make_run_pypsa.bash 2038 --solar-envelope 60 --onshore-wind-envelope 80 --offshore-wind-envelope 65 &
#   ./make_run_pypsa.bash 2038 --solar-envelope 65 --onshore-wind-envelope 80 --offshore-wind-envelope 65 &
#   wait
#
# The wrapper owns --output-dir so every run gets its own directory and log.

set -o pipefail

# Resolve repository root independently of the caller.
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)" || exit 2
cd "$ROOT" || exit 2

YEAR=${1:-}
if [[ -n "$YEAR" ]]; then
    shift
fi

# Change this in one place when the canonical runner changes.
RUNNER="bin/run_pypsa_TES_canonical.py"

# Baseline diagnostic settings. User-supplied flags are appended AFTER these,
# so ordinary argparse store options supplied by the user override them.
BASE_ARGS=(
    --load-case managed
    --bess-allocation vre-share
    --global-copperplate-diagnostic
    --resource-tilt 0.0
    --solar-resource-tilt 0.0
    --onshore-wind-resource-tilt 0.0
    --offshore-wind-resource-tilt 1
    --solar-envelope 50
    --onshore-wind-envelope 20
    --offshore-wind-envelope 50
    --hydro-cagr-width-pp 1.0
    --nuclear-cagr-width-pp 1.0
    --other-clean-cagr-width-pp 1.0
    --psh-power-from-tes
    --psh-duration-from-tes
    --offshore-wind-share-from-tes
)
#    --offshore-wind-share 0.15


abort_run() {
    local code=$1
    shift
    printf '%s\n' "$*" >&2
    return "$code" 2>/dev/null || exit "$code"
}

usage() {
    local script_name
    script_name=$(basename "${BASH_SOURCE[0]}")
    printf '%s\n' "Usage: ${script_name} YEAR [ANY RUNNER FLAGS ...]" >&2
    printf '%s\n' "Example: ${script_name} 2038 --solar-envelope 75 --onshore-wind-envelope 71 --offshore-wind-envelope 60" >&2
}

if [[ -z "$YEAR" ]]; then
    usage
    abort_run 2 "YEAR is required."
fi

if [[ "$YEAR" == "-h" || "$YEAR" == "--help" ]]; then
    usage
    exit 0
fi

# Create the parent once. Do NOT use `mkdir -p` for the leaf run directory:
# `mkdir -p` succeeds when the directory already exists, so two processes that
# start in the same second could silently share one output directory.
PARENT_DIR="processed"
mkdir -p "$PARENT_DIR" || abort_run 2 "Could not create parent directory: $PARENT_DIR"

STAMP=$(date +%Y%m%d%H%M%S)
BASE_RUNDIR="${PARENT_DIR}/TES${YEAR}pypsa${STAMP}"
RUNDIR="$BASE_RUNDIR"

# Atomic leaf-directory creation. The first process to claim the timestamp gets
# the clean name. If it already exists, mktemp atomically creates a tagged
# sibling. This is safer than hand-rolling a /dev/urandom suffix and avoids the
# race between "does it exist?" and "create it".
if ! mkdir "$RUNDIR" 2>/dev/null; then
    RUNDIR=$(mktemp -d "${BASE_RUNDIR}.XXXXXX") \
        || abort_run 2 "Could not create a unique run directory based on: $BASE_RUNDIR"
fi

LOG="${RUNDIR}/console_log.txt"
COMMAND_FILE="${RUNDIR}/command.txt"

CMD=(
    python3 -B -u "$RUNNER"
    --year "$YEAR"
    "${BASE_ARGS[@]}"
    "$@"
    --output-dir "$RUNDIR"
)

printf 'TES %s | passthrough runner\n' "$YEAR"
printf 'Output: %s\n' "$RUNDIR"
printf 'Log:    %s\n\n' "$LOG"

# Save an exact shell-escaped invocation before starting the run.
printf '%q ' "${CMD[@]}" > "$COMMAND_FILE"
printf '\n' >> "$COMMAND_FILE"

# Capture the command line plus combined stdout/stderr while displaying live.
{
    printf '%s\n' "COMMAND:"
    printf '%q ' "${CMD[@]}"
    printf '\n\n'
    "${CMD[@]}"
} 2>&1 | tee "$LOG"

RUN_STATUS=${PIPESTATUS[0]}

printf '\n' | tee -a "$LOG"
printf 'RUN EXIT STATUS: %s\n' "$RUN_STATUS" | tee -a "$LOG"
printf 'RUN DIRECTORY: %s\n' "$RUNDIR" | tee -a "$LOG"

exit "$RUN_STATUS"
