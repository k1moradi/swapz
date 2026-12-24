# Benchmark Standard

**Immutable naming policy (read before every prompt):** The project is `swapz`; the kernel module is `dm-swapz.ko` (loaded as `dm_swapz`); the Device Mapper target is exactly `swapz`; and the module alias is `dm-swapz`. Never put implementation-generation numbers in product, module, target, source-path, report, workflow, helper or schema names. `SWAPSPACE2` is the only physical backing format.

**Three-tier test policy:** `make fast_test` is development-only and never qualifies or publishes `test_results.json`; `make test` runs the algorithm and RAM path and returns INCOMPLETE (nonzero) until physical admission is qualified; `make test_full` adds all rootless integration. Both privileged tiers report BLOCKED (nonzero) without noninteractive privilege.

## What a result must show

Compare swapz with raw access to the same lower device (`off`), using the same logical
work, and verify the final image byte for byte. Report useful throughput, p95 and p99,
lower READ and WRITE bytes **and** requests including GC and flush, CPU and RAM.

- A win is more useful I/O, lower latency or less device traffic for the same work. If
  one improves and another gets worse, call it a trade-off.
- Means are directional. A claim needs five matched pairs and a two-sided 95% Student-t
  interval that excludes zero.
- Swapz sync against async explains a mechanism; it is not a product win.
- Fewer host writes are a cost result, never a measurement of flash wear.
- Every emulated device uses delta64, `DELTA64_SHUF8` and LZ4.
- Each table ends with a legend, a reading of the values, and a line in the form
  **Evidence -> Goal implication -> Verdict**.

## Synthetic devices

All are RAM-backed `null_blk` devices that the run creates. They model latency and
bandwidth, not a real drive.

| Model | Cap | Latency | Queues x depth |
| --- | --- | --- | --- |
| serial (slow) | 10 MiB/s | 1 ms | 1 x 1 |
| fast | 80 MiB/s | 150 us | 1 x 64 |
| SD card | 100 MiB/s | 500 us | 1 x 4 |
| SATA SSD | 500 MiB/s | 100 us | 1 x 32 |
| NVMe Gen4 | 6500 MiB/s | 25 us | 4 x 64 |
| NVMe Gen5 | 12000 MiB/s | 14 us | 4 x 64 |

- Geometry is read back before use and recorded. A mismatch is INCOMPLETE.
- `null_blk` allocates memory on the first write to an address. Treat both arms alike.
- The mixed matrix uses QD32: four sessions on the serial model and ten on the fast
  model, as five counterbalanced pairs. Sustained writes run at QD1, 4, 8 and 32 with
  persistent workers.
- READ coalescing is confirmed with five pairs that change only `read_coalesce`.

## Timing

- Start workers and finish warm-up before the start gate. Measure from the gate to the
  end of the final flush. Take device and target counters at the same two points.
- Sustained lanes own separate pages and have no barrier. A trace with barriers must be
  labelled as a wave test.
- Both arms use the native C replay engine.
- Callback wall time includes sleep and preemption. It is not CPU time.
- The reported RAM read tests are not cold swap-in. They read at random, so they hid that
  ordered swap-in on a one-command-at-a-time device was twice as slow as ordinary swap.
  Judge swap-in with real swap: fill a small cgroup, then read back forward, backward, in
  groups and at random.

## Host noise

Other programs compete with the test. Each arm records CPU use, CPU pressure and steal
time at its boundaries. `make fast_test` marks a pair unusable when the quiet windows are
busy or raw repeats differ by more than 10%. Keep the data and exclude it from decisions.
Never compare a quiet run with a busy one, or two different computers.

## Real swap partition

The rules for using a real device are in
[AGENT_CONTEXT.md](AGENT_CONTEXT.md#authorized-storage). There are two kinds of run.

**Development trials** compare ordinary swap and swapz once, one after the other. They
are directional; background load can differ between the two halves. A comparison with real
programs behind zswap is in [context.md](context.md#5-zswap-in-front-of-swapz).

**The frozen policy** decides formal acceptance. It lives in
[`production-acceptance.json`](production-acceptance.json) and in the amendment
`tests/runtime/benchmark/physical-qualification-amendment-v2.json`, and
`tests/runtime/benchmark/qualification.py --protocol v2` enforces it. Never edit either
file in response to a result; publish a new protocol. In short:

| Cohort | Work | Main limits |
| --- | --- | --- |
| Service, five pairs each | Balanced and representative content at QD8, balanced at QD1 | Useful writes at least +5%, lower writes at least -10%, p95 and p99 at most +25%, CPU per byte at most +50% |
| Incompressible, five pairs | Entropy fill and churn at QD8 | Useful writes no worse than -10%, lower writes at most +10% |
| Sustained, one pair | 90% full, one hour of churn on 80% hot pages, then full verification | Useful writes at least 1.05x raw, GC at most 20% of the time, no stall above 10 s, no failure |
| Anonymous swap, three pairs | 1 GiB working set in 512 MiB, three verified read rounds | Swap-in p95 and p99 at most 1.25x raw, lower writes at most 0.90x raw |

- The real-swap part of the policy tests swapz alone, with zswap turned off.
- Metadata and target memory may peak at 1.25 GiB, the replay process at 128 MiB.
- Every attempt counts. A failed or noisy pair is kept with its reason and never
  replaced by a better one.
- All pairs use one commit, one boot and one device, proven by identity and time.
- The evaluator recomputes every result from raw counters and histograms.
- `physical-campaign-evidence.py` records the host before and after and seals the files.
- Swap-in evidence needs per-round `pswpin`, major faults and READ bytes on both the swap
  device and its disk.

## History plots

`make test_full` refreshes plots for the computer that ran it, in
`build/history/<architecture>-<host digest>/`. They use PASS reports of that computer
only and are descriptive. Missing Matplotlib shows `NOT UPDATED` and does not change the
test result.
