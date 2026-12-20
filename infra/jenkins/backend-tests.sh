#!/usr/bin/env bash
# Backend suite as CI runs it: the same tests as a plain `uv run pytest`, in two phases.
#   1. Everything except the `serie` marker, spread over parallel workers (pytest-xdist). --dist loadfile hands each test
#      file to one worker, so a file's tests keep their order and share their module fixtures.
#   2. The `serie` tests, alone in one process: they depend on which thread wins a race (LangGraph's background checkpoint
#      writes), and a loaded machine flips it. `serie` and `not serie` are complementary, so no test falls between phases.
#
# PYTEST_WORKERS: unset or "auto" = min(CPUs, 4); a number = that many workers; 0 = no xdist, one serial run of everything.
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

rm -f test-results.xml test-results-serial.xml
rc=0
if [ "$workers" -eq 0 ]; then
    echo "== Backend tests: one serial run"
    uv run --locked --extra ocr pytest --junitxml=test-results.xml || rc=$?
else
    echo "== Backend tests, phase 1: $workers parallel workers"
    uv run --locked --extra ocr pytest -n "$workers" --dist loadfile -m 'not aceptacion and not serie' --junitxml=test-results.xml || rc=$?
    echo "== Backend tests, phase 2: tests marked serie, serial"
    status=0
    uv run --locked --extra ocr pytest -m 'serie and not aceptacion' --junitxml=test-results-serial.xml || status=$?
    if [ "$status" -eq 5 ]; then
        echo "No tests are marked serie."
        status=0
    fi
    if [ "$status" -ne 0 ]; then rc=$status; fi
fi

if [ -r /sys/fs/cgroup/memory.peak ]; then
    echo "Peak memory of the container: $(( $(cat /sys/fs/cgroup/memory.peak) / 1048576 )) MiB"
fi
exit "$rc"
