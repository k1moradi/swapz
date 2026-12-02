# Round144 Agent3 continuation reproduction

Initial evidence is archived in `bundle/`; consolidated evidence lives in `docs/handoff/zswapz/round144/`. Requires x86-64 with SSE2/AVX2/AVX512F/AVX512BW and CLFLUSH for all seven backends, GCC and liblz4. Run unprivileged on an allowed CPU; replace 0 in taskset if needed. No device or kernel activation.

```sh
cd continuation
./build.sh
# Benchmark accepts offset 0 or 3 as its first argument; optional second argument check.
timeout 90 taskset -c 0 ./shuffle-bench-wide 0
timeout 90 taskset -c 0 ./shuffle-bench-wide 3
python3 make-proxy-corpus.py
# ROOT is verified checkout of canonical base or exact engineering source; no production edits.
ROOT=/path/to/verified/swapz ./build-exact.sh
timeout 90 taskset -c 0 ./exact-shuffle-bench 0 check
timeout 90 taskset -c 0 ./exact-shuffle-bench 3 check
timeout 90 taskset -c 0 ./exact-proxy-check
timeout 90 taskset -c 0 ./exact-dispatch-bench
```

For exact restore use `restore/verify-pack.py` with the canonical manifest ZIP and 16 ordered chunks; see script paths and frozen manifest. Full pack and repository not redistributed. Standalone predictor qualification command is in consolidated report. Raw file-proxy bytes can differ if installed executables differ; verify generator manifest and SHA-256. No real anonymous-memory capture. Raw log data is authoritative; do not treat modeled blocks as physical savings.
