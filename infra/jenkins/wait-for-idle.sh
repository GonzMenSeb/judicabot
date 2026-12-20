#!/usr/bin/env bash
# Runs on the VPS (ssh $VPS_HOST 'bash -s' < this file) right before `docker compose up -d` recreates the container.
# Waits up to WAIT_MAX_S for the jobs that are running (a judge's draft in progress) to finish, then lets the deploy go on
# whatever happens: the owner accepted cutting them after 3 minutes. 0 s when nothing runs, when the container is not there
# yet, or when it cannot answer (an image from before /healthz?trabajos=1 simply leaves the field out).
# The count comes from inside the container (docker exec, loopback): /healthz only reports it to the local loop and never
# through Traefik, and it is a number, not case data.
set -u
container="${CONTAINER:-judicabot}"
max="${WAIT_MAX_S:-180}"
step="${WAIT_STEP_S:-5}"
waited=0
while :; do
    n=$(docker exec "$container" python -c 'import json, urllib.request as u; print(json.load(u.urlopen("http://127.0.0.1:8000/healthz?trabajos=1", timeout=4)).get("trabajos_activos", ""))' 2>/dev/null) || n=""
    case "$n" in
        '' | 0)
            if [ "$waited" -gt 0 ]; then echo "No jobs running after ${waited} s: recreating the container."; fi
            exit 0
            ;;
        *[!0-9]*)
            exit 0
            ;;
    esac
    if [ "$waited" -ge "$max" ]; then
        echo "WARNING: $n job(s) still running after ${waited} s: recreating the container anyway, they will be cut."
        exit 0
    fi
    echo "Waiting for $n running job(s) to finish (${waited}/${max} s)..."
    sleep "$step"
    waited=$((waited + step))
done
