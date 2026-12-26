# Testing Standards

**Immutable naming policy (read before every prompt):** The project is `swapz`; the kernel module is `dm-swapz.ko` (loaded as `dm_swapz`); the Device Mapper target is exactly `swapz`; and the module alias is `dm-swapz`. Never put implementation-generation numbers in product, module, target, source-path, report, workflow, helper or schema names. `SWAPSPACE2` is the only physical backing format.

**Three-tier test policy:** `make fast_test` is development-only and never qualifies or publishes a report; `make test` runs the algorithm and RAM path and stays INCOMPLETE (nonzero) until physical admission is qualified; `make test_full` adds all rootless package and systemd integration. Privileged tiers report BLOCKED (nonzero) without noninteractive privilege.

This file states what current tests must prove. The tests are the detailed
contract. Edit a rule here when it changes; do not append dated entries. Removed
history is in Git at `3c176525`.

## Contents

- [Commands](#commands)
- [Evidence levels](#evidence-levels)
- [What a full run contains](#what-a-full-run-contains)
- [Source, report and publication rules](#source-report-and-publication-rules)
- [Failure reports](#failure-reports)
- [Writing tests](#writing-tests)
- [Native production-C tests](#native-production-c-tests)
- [Loaded tests on owned RAM](#loaded-tests-on-owned-ram)
- [Resource pressure (ID36)](#resource-pressure-id36)
- [Benchmarks](#benchmarks)
- [Packaging tests](#packaging-tests)
- [systemd and boot tests](#systemd-and-boot-tests)
- [Primary lifecycle tests](#primary-lifecycle-tests)
- [Real swap partition](#real-swap-partition)
- [Known gaps](#known-gaps)

## Commands

~~~sh
make fast_test
make test
make test_full
~~~

These are the only test commands for operators. Everything else under `tests/` is
an implementation detail.

`make fast_test` accepts a dirty tree. It builds, runs native and replay checks and
the loaded preflight, then runs paired raw and swapz benchmarks on owned RAM.
Options:

| Option | Meaning |
| --- | --- |
| `SCENARIOS=a,b` | Choose scenarios (default: SATA, NVMe4, NVMe5 and fast mixed, fast QD4, fast QD8) |
| `REPEAT=n` | Paired repeats (default 3) |
| `RESUME=1` | Reuse a native/replay PASS whose inputs, host, compiler and artifacts match exactly. Build, preflight and benchmarks always rerun |
| `MIXED_OPS=65536` | Longer mixed traces |
| `SUBMITTER_PREPARE=0` | Turn off submitter preparation |
| `CONTENT=medium\|balanced\|entropy` | Compressibility of the synthetic pages |
| `CALIBRATION=linear` | Measure a plain Device Mapper target instead of swapz |
| `HOST_LOAD_PROFILE=<label>` | Label the host load; changes no gate |

`make test RESUME=1` is also development-only and always ends INCOMPLETE.

`make test_full SCOPE=install` is the test before an install. It publishes a PASS that
`make install` accepts, and its report says `INSTALL_SAFETY_RAM_ONLY`.

| Range | `SCOPE=install` | Default |
| --- | --- | --- |
| Build, native production-C tests, W=1, W=2 | yes | yes |
| Loaded correctness, recovery, primary lifecycle, READ fan-out, pressure (ID36) | yes | yes |
| Speed comparisons | no | yes |
| Installer and systemd suites, suites that test only the test tools | CI | yes |

- Use the default when speed-related code changed, and for a release.
- A missing safety marker fails both. Speed that was not measured is `NOT_RUN`, never a win.
- A narrower run never replaces the report of a wider one for the same commit.
- A suite may leave the install scope only while CI runs it for every push.

## Evidence levels

Each level proves only itself.

| Evidence | Proves | Does not prove |
| --- | --- | --- |
| Source contract | The code has a structure | Behaviour |
| Native C | Portable production logic | Device Mapper behaviour |
| W=1 and W=2 builds | It compiles without swapz warnings | Correctness |
| Loaded test on owned `null_blk` | Real kernel BIO behaviour in RAM | Any physical device |
| Rootless package and systemd tests | Contracts against mocks | A real install or boot |
| Development trial on the real partition | Byte-exact swap for that run | Production acceptance |
| Boot verifier PASS after an owner reboot | That boot | Endurance, crash recovery |

Never present a mock, a queued CI job, an older source or a partial run as PASS.
A missing value is UNAVAILABLE, not zero. BLOCKED means a prerequisite is missing.
INCOMPLETE means evidence is missing. FAIL means something was wrong.

## What a full run contains

`make test_full` has five stages, in order: build, native and rootless contracts,
W=1, W=2, and loaded RAM qualification. It takes about 31 minutes on the Lubuntu
host: 14 for speed comparisons, 12 for installer, systemd and test-tool suites, and 5 for
everything else. It needs clean `main` equal to `origin/main`, passwordless `sudo` and no
loaded `dm_swapz` module. Only the speed comparisons need a quiet host. `SCOPE=install` has
none and passes beside other work, in 7 minutes with a load of 13 on eight cores.

- Loaded and performance stages are strictly sequential. Compilation and a reviewed
  set of independent rootless suites run in parallel.
  `tests/tools/rootless-resource-policy.py` lists every phase and its resources;
  an unlisted phase fails the run.
- VM coverage is not required. Dangerous failure modes are covered by production-C
  tests, by deterministic fault injection on an owned RAM-backed `null_blk`, and by
  safely bounded physical-host recovery and swap checks.
- A background build on the host invalidates timing evidence, but not counts. On a busy host
  judge an optimization by device commands and bytes per page, and by kernel instructions
  with the target on the stack (`perf record -e instructions:k`). Three runs each agreed
  within 1% at a load of 22. Fix the order of the requests: with parallel readers the
  scheduler decides how far they drift apart, and the same module needed 29 or 112 commands
  per 1,000 pages.
- A `null_blk` disk with a bandwidth limit never completes a DISCARD larger than one 20 ms
  slice of that limit, and turning it off then hangs too. Set `discard=0` on such a disk.
- A copy of the module under another module and target name can run on an owned `null_blk`
  while swapz stays the active swap. Such a run is a measurement, never a qualification.
- Hang limits must allow for slow flash: this host has shown syncs of 27 seconds and file
  system checkpoints of 37. Limits of 5 seconds, on writing a log, on a `make` that only has
  to fail and on the last lines of a child's log, stopped correct builds. So did 2 to 15
  seconds for a helper program or thread on a busy computer. Use `HANG_GUARD_SECONDS`, 180.
- A test that needs a huge page asks for up to 20 seconds: a busy host can lack contiguous
  memory for a moment. It must not go on with small pages.
- A CI job that runs into its time limit is only "cancelled". The native job therefore names
  the running tests after 8 minutes and fails by itself.
  Never raise a limit that measures the product.

## Source, report and publication rules

- Tracked source must be clean before the expensive stages and unchanged after
  them. Only `test_results.json` is exempt. Name the changed paths, report BLOCKED,
  and leave the owner's edits alone.
- `make test` uses the local commit and does no network work. `make test_full`
  synchronizes `main` first, by fast-forward only.
- The report binds the tested commit, the host, the kernel and the hashes of the
  module, `swapzctl` and the oracle. It is written atomically, mode 0644, before any
  publication.
- Publication is a normal push of a `[skip ci]` commit that contains only the
  report. Older evidence never replaces newer evidence. A push failure does not
  change the verdict.
- Privileged helpers never run Git. The unprivileged parent passes them the source.
- Git runs without prompts in its own session, and a timeout ends only that session.

## Failure reports

The console must show the first real failure without another command: the stage, the
test, the source location, the expected and observed values, the exit code and the
next safe step.

- If the owner has to run something else to find the cause, that is a reporting bug.
  Fix it with the original defect and add a rootless regression.
- Keep the first failure and its exit code. Teardown errors never replace them.
- A loaded stage's reason includes the first failure line of its test program
  (`DEVICE_TEST_FAILURE` in `run-tests.py`). A new failure line must fit that grammar.
- Attribute a cause only from a validated, bounded grammar. Otherwise say that the
  cause is unavailable and print the private log's path.
- Private logs are mode 0600 under `build/tests/`; print only repository-relative
  paths. Never print child stderr, credentials, absolute paths, device identities or
  machine identifiers.
- Long phases print start markers and have hard time limits. A parent's limit must
  exceed the sum of its children's limits.
- Never rerun until one attempt passes and hide the others.

## Writing tests

- A regression must fail before the fix and pass after it. Show both sides of every
  rule: the accepted case and each refused neighbour.
- Test production code. Include the `.c` file or extract the exact function body; do
  not copy logic into the test.
- A mock must reject what the real tool rejects. Check used options against the
  installed tool's `--help`. A mock that ignores its arguments proves nothing about
  the command line.
- A mock that delegates must resolve the real tool from the same fixed path that the
  code under test uses, not from the caller's `PATH`.
- Read every supported output format of a tool. systemd 255 and 259 report an
  ordering cycle differently.
- When a shared rule changes, run the whole native target, not one fixture. When
  `test-rootless.sh` changes, run all of it before the push: several suites extract parts.
- Checks inside a CI workflow that read only the tree also run in a local suite. Otherwise
  a stale one turns red only after the push. Try a suite that CI runs in a fresh shallow
  clone first: build output and history that exist here can be missing there.
- Exercise real capacity. Small fixtures hid a cost proportional to the whole map
  that made a 16 GiB target 100 times slower.
- Race tests must not add synchronization that hides the race.
- Rootless tests never touch real swap, devices, cgroups or services.
- Fixtures sync only inside their own filesystem and clean up only what they made.
- Test names, code and tools are product-neutral: no round, agent or issue numbers
  in new ones.

## Native production-C tests

These run in the native target (`tests/suites/Makefile`).

- **Codec:** round trips for every encoding; an independent little-endian extent
  oracle; corrupted metadata and payload; capacity of 64 records; aligned and
  misaligned CRC32C against a bitwise oracle.
- **Predictor:** scalar and every compiled SIMD backend byte-identical on aligned
  and misaligned pages. Run a backend only on hardware that has it; check the others
  by disassembly.
- **RAM extents and reads:** malformed geometry returns `-ESTALE` without lower I/O;
  a wrong CRC returns `-EBADMSG`; the caller's buffer never changes on failure.
- **Mapping:** randomized authority against a model; transaction publication;
  dead segments, with and without shared proofs in every random
  sequence; the map in chunks against the flat one after every step of a random sequence,
  including refused memory; zero and RAW writes; multi-page DISCARD that
  is all or nothing, including pages that cross a segment or exceed capacity.
- **GC:** cost accounting, rotation, the size and repayment of the GC reserve, high
  occupancy, forbidden victims and recovery policy. Failed and short relocations must leave
  every counter unchanged.
- **READ order:** the real predicate against every staged count, a run in flight, unclear run
  states, barriers, failure and shutdown. It must fail when either scan is left out.
- **I/O:** window policy, preparation slots and their lifetime,
  flush ordering, lower-write aggregation and codec errors that race a RAW selection.
- **Userspace:** `swapzctl` status parsing and views, primary policy, the mount
  namespace scanner and the late-race start transition. The start transition must
  include an active partition with nonzero `Used`.

`source-contract-test.py` guards structure that cannot be executed. Keep such checks
few and prefer an executable test.

## Loaded tests on owned RAM

Use only `null_blk` devices that the run created and can prove it owns: configfs
name and index, device number, size, holders, mounts, swap entries and mapper UUID,
before and after.

- The preflight admits or refuses. It never cleans up unknown resources. Abandoned
  resources from an earlier run are removed only with that run's complete, root-only
  creation proof and a dead creator.
- **Constructor failures:** force `-ENOMEM` at each of eight stages and require
  exactly one injected hit, no mapper, no holder, no lower I/O and a clean unload.
- **Data path:** byte-exact readback with RAW fallback, zero elision, flush, DISCARD,
  all delta64 encodings, compound pages and RAW fan-out reads.
- **Faults:** injected READ, WRITE, FLUSH and codec errors must reach the caller as
  the exact errno from a direct system call. Counters alone are not proof.
- **Lifecycle:** eight times suspend and resume while a parallel writer runs, then every page
  must be right. Teardown with work in every stage.
- **GC:** repeated eviction under pressure with at least two rotations, real lower
  I/O and full verification. Also overwrite and discard shared extents at the real
  16 GiB geometry. A failed GC write must continue in a second reserve segment, and later
  dead segments must repay the reserve.
- **Full device:** the largest admitted size with every page in use and incompressible,
  then five overwrites per page from 64 writers, compressible ones only in the second
  half. No WRITE may be refused, every page must read back exactly, and GC may move at
  most 6 pages per overwrite, at least 16 per command, with at least two passes per scan
  of the map. Smaller logical sizes on the same device cannot replace this: they never run
  out of free segments.
- **TRIM:** nothing before the first WRITE, the free segments once after it, then exactly
  one command for a segment that upper DISCARD empties, and never more TRIMs than segment
  openings. The policy itself runs
  natively against a device model with several unit sizes, offsets and bad-page gaps,
  which checks that every command covers only dead data and only whole units, and that a
  pass of many steps scans the map once.
- **Read-ahead:** reading 4096 pages back in order needs at most one device command per 16
  pages. Natively, the real cache runs against a device whose content keeps changing, with
  WRITEs in flight, failures and a moving write cursor, and must never return an old block.
  Its copies are single heap pages under AddressSanitizer: let allocations fail at any page,
  let time pass and keep the owner busy, and require that idle copies go back, copies in use
  stay, and the release work waits exactly as long as there is something to release.
  The READ fan-out check and the coalescing comparison turn it off, because their volume
  fits into its copies and no read would reach the device.
- **Map scans:** at the 16 GiB geometry each scan must serve at least eight opened
  segments.
- Loaded tests use the settings of production. Only fault numbers and, in one comparison at a
  time, one module parameter may differ.
- A new field in the target's status changes the count in `quiet-lower-io.sh` and its
  test. The count is exact on purpose: a truncated or reordered status must not pass.
- Counters are read only when the target is idle. The sampler requires the complete
  INFO schema twice and names the field that shows activity.

## Resource pressure (ID36)

This is a gate, not a benchmark. One fast-model QD32 pair runs in its own cgroup
with `memory.max=896MiB`, `memory.high` set 64 MiB above the measured ready state, a
576 MiB anonymous working set, and twice the online CPUs in burners (at most 32).

- It needs 1 GiB `MemAvailable` in two samples, a positive `memory.high` event count,
  CPU pressure, zero OOM events and byte-exact readback.
- Each replay is bounded at 280 seconds, the pair at 840 and the helper at 960.
- The replay in the cgroup preallocates everything and uses the native C workers.
- Signals go only to its own children, through pidfds. An unexpected process or file
  in its cgroup or scratch directory stops the cleanup and keeps the evidence.

## Benchmarks

Method, models and thresholds are in [benchmark.md](benchmark.md). In qualification:

- Both arms use the same commit, trace, fixture and queue geometry. A mismatch is
  INCONCLUSIVE.
- Every emulated device uses delta64, `DELTA64_SHUF8` and LZ4.
- Counters are sampled at the timed boundaries only.
- Host-noise screening can exclude a result from decisions but never deletes it.
- The goal scorecard in `tests/tools/product_goals.py` is descriptive and does not
  change the exit code.

## Packaging tests

- Cover install, upgrade, uninstall, recovery and every rollback checkpoint against a
  private root with fake DKMS and systemd. Fakes must reproduce real behaviour:
  DKMS injects `KERNELRELEASE` into commands that start with `make`, and reports
  `(Differences between built and installed modules)` after the image is promoted.
- An empty `KERNELRELEASE` that reaches Kbuild must fail the test.
- A failed build must leave the transaction directory empty; its log lives in
  `/var/lib/swapz-package-diagnostics`.
- `make uninstall` must work for a package of the previous kernel.
- A package from before a file was added must still upgrade, roll back, recover and
  uninstall. A partial set of the added files is damage, not an old package.
- Ambiguous state, foreign files or a changed snapshot stop the operation.
- A refusal names every file with a wrong owner, mode or link count, by base name only.
  Test each with unchanged content, so that no digest can explain the refusal.

## systemd and boot tests

- Load the stock boot target together with all packaged units enabled and require no
  ordering cycle. Units that are valid alone can still break the boot together.
- Rehearse boot checks in the state of the next boot: units enabled, the
  `/etc/fstab` line disabled, `daemon-reload` done. A rehearsal without them once
  passed and the first real boot then refused.
- The `systemctl` mock must list what systemd really lists: alias units of an active
  swap device, and a `not-found` placeholder for the raw swap unit that the drop-in
  names.
- The alias check needs both sides: a `not-found`, inactive unit without `What=`
  passes; any other empty, active, masked or unreadable unit blocks.
- The mapper must not gain `Conflicts=` on the raw swap unit.
- The mapper unit must contain no directive that creates a private mount namespace.
  Test swap state after the command that ran `swapon` has exited, and from outside its
  sandbox; inside, the path still looks right.
- Run a changed observer once inside its own service sandbox against a live mapper on
  owned RAM, and explain every reason it reports.
- The boot verifier can pass only in a later boot than the one that armed it. The
  report is durable before it returns. `start-now` permits one start in the armed boot: test
  that the permission is private, bound to the boot and used once, that every other check
  still refuses, and that this boot never reports PASS.
- `swapz-primary-boot-verify` contains no swap command, not even in a message. The test
  matches the whole script, so describe such a step in words.
- `swapz-primary-kernel` runs against mocks of every privileged tool. Fail each
  self-test step in turn, stop it with a signal, and require that nothing it created
  remains. Shell `errexit` is off inside conditions and `&&` lists, so only a failed step
  proves that a step can fail.
- The writer and both readers of the admission record are tested against the same text.
  Alter each of its fields.
- A probe that can refuse activation needs a test with a slow answer, not only with a
  missing one.
- Health states: definite contradictions are FAIL, missing evidence is DEGRADED,
  pressure is WARN. Let each identity probe run out of time: that is DEGRADED too. Kernel
  errors from before the target started are none of its own. Diagnostics never change the state.
- Stop the monitor as systemd does, with one signal to every process, while it sleeps and
  in the middle of a probe. Each stop logs the totals once and no health problem.

## Primary lifecycle tests

- Extract the real coordinator and inject every interruption: 18 durable boundaries,
  wrong mapper identity, foreign module, late mount, late swap entry and failed
  cleanup. Each refusal must happen before the next mutation, with the first errno.
- Run the full lifecycle, interruptions and recovery on an owned `null_blk` as root.
  This seam is private and can never select physical storage.
- Mount admission follows
  [primary-mount-namespace-security.md](primary-mount-namespace-security.md).
- No test calls `mkswap` or writes to a raw partition.

## Real swap partition

Only the partition authorized for that host in
[AGENT_CONTEXT.md](AGENT_CONTEXT.md#authorized-storage) may be used.

- **Development trial:** `tests/tools/algorithm-physical.py`, with `--compare-raw`
  for an ordinary-swap baseline. Two processes use 384 MiB each in a 128 MiB cgroup
  and verify every byte. Each round is bounded at 1200 seconds. It ends by asking the
  owner to keep swapz or return to ordinary swap.
- **zswap cooperation:** `tests/tools/zswap-cooperation.py`. It must show zswap
  writeback, matching swapz writes and byte-exact pages. `--expect swapz` checks the
  active default swap.
- **Production qualification:** `tests/tools/qualify-primary-real-swap-parent.py`
  runs the frozen policy in `production-acceptance.json` with a 240-second bound. It
  requires the owner's `docs/handoff/production-readiness.json` authorization, which
  is deliberately absent. Tests use synthetic snapshots; never create the real file.
- Stop at 85% full memory pressure for 5 seconds, at 1 GiB `MemAvailable`, or on any
  OOM event. Only the development trial may continue under pressure, and only while
  completed device I/O proves progress.
- Check the first 4096 bytes before and after. Traffic from other processes is never
  counted as the test's own.
- A failed `swapoff` is a stop condition.

## Known gaps

- A complete shutdown has no automatic test. It worked on 2026-12-26. A rehearsal must stop
  systemd's own `dev-dm\x2dN.swap` unit too, with pages in swap; without it the first
  rehearsals passed although the real shutdown failed.
- Endurance. The nearly full run on the real partition was done once, by hand, for
  `d68971f7`; no Make test repeats it. The full-device test on a RAM device does run in Make.
- More than 2^32 extents in one start; see [ROADMAP](ROADMAP.md#open-ideas).
- The frozen physical acceptance policy: not met.
- Production qualification on ARM64 hardware.
- A supported kernel range: none is defined. Another kernel gets the RAM self-test at its
  first boot, not a full run.
