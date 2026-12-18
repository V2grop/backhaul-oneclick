# XWSMUX / XTCPMUX performance validation

A performance change is accepted only after comparing the same two VPS endpoints,
route, kernel, CPU/memory limits, tunnel config, iperf3 server, duration and test
parallelism on the baseline and optimized builds.

## Prepare the far endpoint

Run an iperf3 server on a service port reachable through the tunnel, for example:

```sh
iperf3 -s -p 5201
```

Expose/forward that service through the tunnel. On the testing endpoint, use the
forwarded address, not the public VPS address, so the data path traverses the
XWSMUX/XTCPMUX tunnel.

## Run the benchmark

```sh
scripts/benchmark-mux.sh --host 127.0.0.1 --port 5201 \
  --duration 30 --parallel 1 --runs 3 --output results/xwsmux-baseline
```

Repeat with `--parallel 16` and `--parallel 64`, then run the same commands with
the optimized build. Repeat for XTCPMUX. The script records forward and reverse
goodput, iperf3 retransmits and local CPU utilization, preserving each JSON run.

## Additional observations

- Capture idle and loaded RTT separately. ICMP ping is meaningful only when its
  route actually traverses the tunnel (for example, a TUN route); do not label a
  ping to the public VPS IP as tunnel RTT.
- Record peak RSS with `/usr/bin/time -v` or `/usr/bin/time -f '%M'` around the
  client process, and capture `ss -ti` retransmit/congestion details where useful.
- Force a short network interruption and record recovery time and lost streams.
- Run the test matrix in both directions and on both protocols.

No speedup is inferred from the source changes alone. Compare medians and p95/p99
latency over repeated runs, and retain raw outputs with the release candidate.
