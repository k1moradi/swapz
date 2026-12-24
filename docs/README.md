# swapz

**Three-tier test policy:** `make fast_test` is development-only; `make test` qualifies the algorithm on RAM and stays INCOMPLETE (nonzero) pending physical admission; `make test_full` adds rootless integration. Privileged tiers report BLOCKED (nonzero) without noninteractive privilege. See the [root Make API](compile.md#root-make-api).

swapz is a Linux Device Mapper target that compresses swap. It packs independent
4 KiB pages into 4, 8 or 16 KiB extents on an ordinary swap partition, so the same
work writes and reads less on the device. zswap keeps cold pages in RAM in front of
it; pages that zswap evicts go to swapz.

- The partition stays a normal `SWAPSPACE2` swap partition. Its header, UUID and
  partition table never change, so ordinary swap works again at any time.
- All mapping data is in RAM. Swap contents do not survive a reboot, and hibernation
  is not supported.
- Pages are compressed with LZ4, or with delta64, the `DELTA64_SHUF8` byte shuffle
  and LZ4 when that is smaller. Pages that do not compress are stored as they are.

[`src/kernel/VERSION`](../src/kernel/VERSION) is the single source of truth for the
release number.

## Commands

| Command | Purpose |
| --- | --- |
| `make` | Build without loading anything |
| `make fast_test` | Development checks and quick benchmarks |
| `make test` | Source, native, warning and RAM tests |
| `make test_full` | The above plus package and systemd integration |
| `make test_full SCOPE=install` | Only the safety checks, about five minutes. Enough for `make install` |
| `make install` | Install the exact artifacts that passed `make test_full`, in either scope |
| `make uninstall` | Remove the installed package |

Installing does not activate swap. To use swapz as the default swap, or to go back,
follow [Make swapz the primary swap](compile.md#make-swapz-the-primary-swap).

`swapzctl status` shows health, compression ratios and written bytes of active
targets without changing them. `swapzctl list`, `inspect`, `stats`, `health` and
`diagnose` give more detail; `--json` prints exact values. The numbers are totals
since the mapper was created, not current usage.

## Status

The state of the host, what is proven and what is not is in
[AGENT_CONTEXT.md](AGENT_CONTEXT.md#current-state). The latest test report is
[`test_results.json`](../test_results.json). A PASS there covers only that commit and the
scope that the report names.

## Repository layout

- `src/kernel/`: the kernel module.
- `src/userspace/`: `swapzctl` and the primary swap manager.
- `packaging/`: DKMS install, systemd units and boot helpers.
- `tests/runtime/native/`: tests of production C, tools, packaging and units.
- `tests/runtime/benchmark/`: replay engine and evaluators.
- `tests/tools/`: test runners and trial tools.
- `docs/`: this documentation.

## Documentation

| Document | Content |
| --- | --- |
| [AGENTS.md](../AGENTS.md) | Rules for coding agents: main only, safety, reporting |
| [AGENT_CONTEXT.md](AGENT_CONTEXT.md) | Current state, authorized storage, readiness criteria |
| [VISION.md](VISION.md) | Goal, product identity and limits |
| [ROADMAP.md](ROADMAP.md) | Next work and settled decisions |
| [coding_standards.md](coding_standards.md) | Invariants of the code |
| [testing_standards.md](testing_standards.md) | What tests must prove |
| [compile.md](compile.md) | Build, signing, install, activation and CI rules |
| [benchmark.md](benchmark.md) | Benchmark method and thresholds |
| [context.md](context.md) | How Linux reclaim, swap, zswap and folios work |
| [primary-mount-namespace-security.md](primary-mount-namespace-security.md) | Mount checks before a partition is used |

[`production-acceptance.json`](production-acceptance.json) is the frozen physical
acceptance policy that the evaluators read.

## Diagnose the first record

Start with the earliest failure; later errors are usually consequences.

1. In `test_results.json`, read `overall`, then the first stage that is not `PASS`:
   its name, `failed_phase`, `diagnostic` and `exit_code`. If every stage passed, read
   `benchmarks.verdicts` and `qualified_artifacts`.
2. Check that `tested_commit_sha` is the source you are looking at.
3. The console prints the private log's path for more detail.

| Symptom | What to do |
| --- | --- |
| `BLOCKED` | A prerequisite is missing: privilege, signing key, clean source, or an already loaded `dm_swapz` |
| `INCOMPLETE` from `make test` | Expected. Physical admission is not part of it |
| Install refuses | Compare the report's commit, kernel and hashes with the build. Never rebuild after the test |
| Kernel update | Nothing. If it warns about swapz, or the new kernel has no swap, see [Kernel updates](compile.md#kernel-updates) |
| `make install` after a kernel update | Run `make uninstall` first, then test again |
| No swap after boot | See [If swapz does not start](compile.md#if-swapz-does-not-start) |
| `PRIMARY_*=FAILED phase=… errno=…` | Inspect `/proc/swaps`, the mapper and `/run/swapz` read-only. Never force-remove |

Device checks always include byte comparisons and header preservation. No separate
recovery storage or recovery device is required.
