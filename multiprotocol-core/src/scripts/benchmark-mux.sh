#!/usr/bin/env bash
set -Eeuo pipefail

usage() {
  cat <<'USAGE'
Usage: benchmark-mux.sh --host HOST --port PORT [--duration SEC] [--parallel N] [--runs N] [--output DIR]

The host:port must be a forwarded TCP service that reaches an iperf3 server
on the far endpoint THROUGH the tunnel under test. This script does not
configure the tunnel and does not benchmark the public route unless you
explicitly point it there.
USAGE
}

HOST="" PORT="" DURATION=20 PARALLEL=1 RUNS=3 OUT=""
while (($#)); do
  case "$1" in
    --host) HOST="${2:?}"; shift 2 ;;
    --port) PORT="${2:?}"; shift 2 ;;
    --duration) DURATION="${2:?}"; shift 2 ;;
    --parallel) PARALLEL="${2:?}"; shift 2 ;;
    --runs) RUNS="${2:?}"; shift 2 ;;
    --output) OUT="${2:?}"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) usage >&2; exit 2 ;;
  esac
done
[[ -n "$HOST" && "$PORT" =~ ^[0-9]+$ && "$PORT" -ge 1 && "$PORT" -le 65535 ]] || { usage >&2; exit 2; }
[[ "$DURATION" =~ ^[0-9]+$ && "$DURATION" -ge 5 && "$DURATION" -le 600 ]] || { echo "duration must be 5..600 seconds" >&2; exit 2; }
[[ "$PARALLEL" =~ ^[0-9]+$ && "$PARALLEL" -ge 1 && "$PARALLEL" -le 64 ]] || { echo "parallel must be 1..64" >&2; exit 2; }
[[ "$RUNS" =~ ^[0-9]+$ && "$RUNS" -ge 1 && "$RUNS" -le 10 ]] || { echo "runs must be 1..10" >&2; exit 2; }
command -v iperf3 >/dev/null 2>&1 || { echo "iperf3 is required" >&2; exit 1; }
command -v python3 >/dev/null 2>&1 || { echo "python3 is required" >&2; exit 1; }

if [[ -z "$OUT" ]]; then OUT="mux-benchmark-$(date -u +%Y%m%dT%H%M%SZ)"; fi
mkdir -p "$OUT"
OUT="$(cd "$OUT" && pwd)"
{
  echo "utc=$(date -u +%FT%TZ)"
  echo "host=$HOST port=$PORT duration=$DURATION parallel=$PARALLEL runs=$RUNS"
  echo "kernel=$(uname -sr)"
  echo "cpu_threads=$(getconf _NPROCESSORS_ONLN 2>/dev/null || echo unknown)"
  iperf3 --version | head -n 1
} > "$OUT/environment.txt"

for direction in forward reverse; do
  for run in $(seq 1 "$RUNS"); do
    args=(-c "$HOST" -p "$PORT" -t "$DURATION" -P "$PARALLEL" -O 2 -J --get-server-output)
    [[ "$direction" == reverse ]] && args+=(-R)
    echo "Running $direction test $run/$RUNS..."
    iperf3 "${args[@]}" > "$OUT/${direction}-${run}.json"
  done
done

python3 - "$OUT" <<'PY'
import json, pathlib, statistics, sys
root = pathlib.Path(sys.argv[1])
for direction in ("forward", "reverse"):
    rates, retransmits, cpu = [], [], []
    for path in sorted(root.glob(f"{direction}-*.json")):
        data = json.loads(path.read_text())
        end = data.get("end", {})
        summary = end.get("sum_received") or end.get("sum_sent") or {}
        rate = summary.get("bits_per_second")
        if rate is not None: rates.append(rate / 1e6)
        sent = end.get("sum_sent", {})
        if sent.get("retransmits") is not None: retransmits.append(sent["retransmits"])
        cpu_data = end.get("cpu_utilization_percent", {})
        if cpu_data.get("host_total") is not None: cpu.append(cpu_data["host_total"])
    if not rates:
        print(f"{direction}: no valid throughput data")
        continue
    print(f"{direction}: median={statistics.median(rates):.2f} Mbit/s; runs={len(rates)}")
    if retransmits: print(f"  median retransmits={statistics.median(retransmits):.1f}")
    if cpu: print(f"  median local CPU={statistics.median(cpu):.1f}%")
print(f"Raw JSON and environment: {root}")
PY
