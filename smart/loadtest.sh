#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
mkdir -p data results
step=${STEP_SECONDS:-15}
project=${BENCH_PROJECT:-mmss-load-$(date +%s)}
plan="data/$project.plan"
scratch="data/$project.csv"
compose=(docker compose -f smart/docker-compose.yml -p "$project")
export OUTBOX_CAPACITY=${OUTBOX_CAPACITY:-10000}

if [[ -e "$plan" ]]; then
    printf 'Choose a fresh BENCH_PROJECT to keep runs independent.\n' >&2
    exit 1
fi
: > "$plan"
trap '"${compose[@]}" down >/dev/null' EXIT
"${compose[@]}" up -d --build --wait edge-broker cloud-broker collector gateway

for hz in 10 100 200 250 300 350 400 450 500; do
    echo "Stage: $hz Hz per sensor ($((3 * hz)) messages/s)"
    "${compose[@]}" run --rm -T --no-deps -e "HZ=$hz" -e "DURATION=$step" sensors | tee -a "$plan"
    sleep 2
    drained=0
    for attempt in {1..75}; do
        status=$("${compose[@]}" logs --no-log-prefix --tail 1 gateway)
        if [[ "$status" == *"buffer=0 "* && "$status" == *"pending=0 "* ]]; then
            printf 'HZ=%s %s\n' "$hz" "$status" | tee -a "data/$project.gateway.log"
            drained=1
            break
        fi
        sleep 2
    done
    if [[ "$drained" != 1 ]]; then
        printf 'Outbox failed to drain after the %s Hz stage.\n' "$hz" >&2
        exit 1
    fi
done
"${compose[@]}" exec -T collector sh -c 'cat > /tmp/load-plan; python stats.py --csv --plan /tmp/load-plan' < "$plan" > "$scratch"
cp -- "$scratch" results/load.csv
"${PYTHON:-python}" smart/plot.py --title 'Docker Compose · Mosquitto 2'
