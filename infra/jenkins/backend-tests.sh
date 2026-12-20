#!/usr/bin/env bash
# Backend suite as CI runs it: the same tests as a plain `uv run pytest`, spread over parallel workers (pytest-xdist).
# --dist loadfile hands each test file to one worker, so a file's tests keep their order and share their module fixtures.
#
# PYTEST_WORKERS: unset or "auto" = min(CPUs, 4); a number = that many workers; 0 = no xdist, one serial run.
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

echo "Backend tests: $workers worker(s)"
rc=0
uv run --locked --extra ocr pytest -n "$workers" --dist loadfile --junitxml=test-results.xml || rc=$?

if [ -r /sys/fs/cgroup/memory.peak ]; then
    echo "Peak memory of the container: $(( $(cat /sys/fs/cgroup/memory.peak) / 1048576 )) MiB"
fi
exit "$rc"
