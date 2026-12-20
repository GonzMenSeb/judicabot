#!/usr/bin/env bash
# Backend suite as CI runs it: the same tests as a plain `uv run pytest`, in two phases.
#   1. The tests marked `serie`, alone in one process. They depend on which thread wins a race (LangGraph's background
#      checkpoint writes), and a loaded machine flips it. They go first so that they overlap the Frontend stage (low priority,
#      2 workers) and not the parallel phase, and so that a race failure shows up in the first half minute.
#   2. Everything else, spread over parallel workers (pytest-xdist). --dist loadfile hands each test file to one worker, so a
#      file's tests keep their order and share their module fixtures.
# `serie` and `not serie` are complementary, so no test falls between the phases.
#
# PYTEST_WORKERS: unset or "auto" = min(CPUs, 4); a number = that many workers; 0 = no xdist, one serial run of everything.
# SERIAL_BUDGET_S: the serial phase prints a warning when it takes longer (default 45 s); it does not fail the build.
set -uo pipefail
cd "$(dirname "$0")/../../backend"

workers="${PYTEST_WORKERS:-auto}"
if [ "$workers" = auto ]; then
    workers=$(nproc)
    [ "$workers" -gt 4 ] && workers=4
fi
case "$workers" in
    ''|*[!0-9]*) echo "PYTEST_WORKERS must be 'auto' or a number, got '$workers'"; exit 2 ;;
esac
budget="${SERIAL_BUDGET_S:-45}"

run_pytest() { uv run --locked --extra ocr pytest "$@"; }

rm -f test-results.xml test-results-serial.xml
rc=0
if [ "$workers" -eq 0 ]; then
    echo "== Backend tests: one serial run"
    run_pytest --junitxml=test-results.xml || rc=$?
else
    echo "== Backend tests, phase 1: tests marked serie, serial"
    status=0
    SECONDS=0
    run_pytest -m 'serie and not aceptacion' --junitxml=test-results-serial.xml || status=$?
    if [ "$status" -eq 5 ]; then
        echo "No tests are marked serie."
        status=0
    fi
    if [ "$status" -ne 0 ]; then rc=$status; fi
    if [ "$SECONDS" -gt "$budget" ]; then
        echo "WARNING: the serial phase took ${SECONDS} s (budget ${budget} s). Check the tests marked serie: each one added here is paid in full by every build."
    fi

    echo "== Backend tests, phase 2: $workers parallel workers"
    run_pytest -n "$workers" --dist loadfile --maxfail=20 --durations=25 -m 'not aceptacion and not serie' --junitxml=test-results.xml || rc=$?
fi

if [ -r /sys/fs/cgroup/memory.peak ]; then
    echo "Peak memory of the container: $(( $(cat /sys/fs/cgroup/memory.peak) / 1048576 )) MiB"
fi
exit "$rc"
