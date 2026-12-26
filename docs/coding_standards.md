# Coding Standards

**Immutable naming policy (read before every prompt):** The project is `swapz`; the kernel module is `dm-swapz.ko` (loaded as `dm_swapz`); the Device Mapper target is exactly `swapz`; and the module alias is `dm-swapz`. Never put implementation-generation numbers in product, module, target, source-path, report, workflow, helper or schema names. `SWAPSPACE2` is the only physical backing format. `SWZ` names the internal extent packing, not a partition format.

**Three-tier test policy:** `make fast_test` is development-only; `make test` qualifies the algorithm on RAM and stays INCOMPLETE (nonzero) pending physical admission; `make test_full` adds rootless integration. Privileged tiers report BLOCKED (nonzero) without noninteractive privilege. See the [root Make API](compile.md#root-make-api).

This file holds the invariants of the current code. Settled experiments are in the [ROADMAP decision table](ROADMAP.md#settled-decisions); older text is in Git history.

## Contents

- [Backing partition and metadata](#backing-partition-and-metadata)
- [Source layout and naming](#source-layout-and-naming)
- [Change discipline](#change-discipline)
- [Kernel: ownership and ordering](#kernel-ownership-and-ordering)
- [Kernel: write path](#kernel-write-path)
- [Kernel: read path](#kernel-read-path)
- [Kernel: mapping authority, GC and DISCARD](#kernel-mapping-authority-gc-and-discard)
- [Kernel: codec and delta64](#kernel-codec-and-delta64)
- [Counters and timing](#counters-and-timing)
- [swapzctl observation](#swapzctl-observation)
- [Primary lifecycle](#primary-lifecycle)
- [Kernels other than the qualified one](#kernels-other-than-the-qualified-one)
- [systemd units, generator and observers](#systemd-units-generator-and-observers)
- [Host safety](#host-safety)

## Backing partition and metadata

Real backing must be an existing, valid SWAPSPACE2 Linux swap partition.
Never repartition, run mkswap on, or rewrite its header, UUID or partition
table. After a safe swapoff and exact-exclusive admission, only the data area
after the protected 4096-byte first page may be used. The newly created
virtual Device Mapper mapper alone may receive mkswap.

- `iterate_devices`, READ, WRITE, DISCARD and GC use the same lower range: from
  the reserved-page offset for the aligned physical-block count. It excludes the
  header and the unused device tail. A header-free `null_blk` starts at zero.
- For a header that lists bad pages, report each run of clean segments
  separately and never advertise the gaps. Reject a bad-page count above the
  declared data-page count before walking the list.
- `BLKGETSIZE64` keeps the exact byte size. Do not require 4096-byte
  divisibility; round down only when deriving usable geometry. Match
  `/proc/swaps` Size against complete pages minus the header page.
- An active partition may have nonzero `Used`. PREPARE records that; START lets
  the kernel's `swapoff` migrate live pages before any mapper mutation.
- Treat a disk as synthetic only when its complete name is `nullb<decimal>`.

All record and extent descriptors, offsets, lengths, generations, CRCs, mapping,
segment and GC state are bounded volatile RAM. Lower extents hold payload bytes
and deterministic zero padding only. The serialized SWZ codec exists only under
`#ifndef __KERNEL__` for test fixtures and is never a format, an I/O authority or
a source of recovered metadata.

- RAM descriptor storage must not overlap the lower-write image or the builder.
  Builders and appends reject overlap before reading or writing either.
- The builder revalidates 4/8/16 KiB geometry and record capacity at seal,
  before zeroing padding. An invalid builder leaves the image unchanged.
- A compressed READ proves that the extent starts inside the allocation, fits the
  remaining blocks and stays in one 256-block segment, before touching payload
  bytes. Use subtraction-based bounds. Clear the output pointer on every error.

## Source layout and naming

- `src/kernel/`: the module. `src/userspace/`: `swapzctl` and the primary manager.
- `tests/`: test-only code. `packaging/`: install, units and boot helpers.
  `docs/`: documentation. `AGENTS.md` is the only Markdown file outside `docs/`.
- Use `swapz_` and `SWAPZ_` identifiers. Do not add alternate modules, parallel
  source trees or historical models.
- Compile test-only helpers only in the test configuration. Never suppress
  `-Wunused-function` in production.
- Build provenance exposes one source SHA and one clean flag to the module and to
  userspace. The fallback header must guard against duplicate definitions.

## Change discipline

- Work on `main` only; no branches, worktrees, forks or pull requests. The full
  protocol is in [AGENTS.md](../AGENTS.md).
- Every commit that changes `src/`, `tests/`, `packaging/`, workflows, `Makefile`
  or `dkms.conf` updates the governing standard in the same commit. See
  [CI rules](compile.md#ci-rules).
- Before pushing, `git diff --check HEAD^ HEAD` must print nothing. CI checks every
  commit for whitespace errors, and a published commit cannot be repaired.
- **Documents state what is true now.** Edit or delete a statement when it stops
  being true. Do not append dated sections; record a settled decision as one row
  in ROADMAP and leave the story to Git history.
- Keep the whole document set within 64K tokens.
- Delete code, tests, counters and tools once nothing ships or qualifies with
  them. Find all callers first, and never restore dead code to satisfy a stale
  test.
- Spend most effort on production kernel C. Python and shell only qualify it.

## Kernel: ownership and ordering

- Each accepted upper BIO has one completion owner and completes exactly once.
  Never touch a BIO, its per-BIO data or its pages after `bio_endio()`.
- The ordered domain has one owner at a time, `ctx->ordered_owner`: FIFO
  consumption, staging, planning, allocation, lower submission, publication and
  upper completion. The worker takes it with `mutex_lock()`. A submitter may take
  it only with `mutex_trylock()`. Lock order is `ordered_owner`, then
  `queue_lock`; never take the mutex under the spinlock.
- Acknowledge a WRITE only after its lower I/O succeeded and its mapping was
  published. Early acknowledgement would remove Linux's own recovery path for a
  failed swap write; it needs explicit owner approval.
- Terminal errors can arrive from several workers. Elect the first under
  `queue_lock`, store its errno, count it once, then release-publish the failed
  flag. Later errors, including cleanup errors, never replace the first.
- `-ENOSPC` fails one write and never poisons the target. Published mappings stay
  readable.
- After `->map` submits a BIO it must not wait for lower I/O, a completion or the
  worker: the block layer only queues nested BIOs until `->map` returns.
- PREFLUSH, FUA, DISCARD, suspend and shutdown are hard fences. They reset learned
  singleton state. Ordinary idle, deadline and quantum closes do not.
- Suspend relies on the Device Mapper core. Do not close admission in
  `->presuspend`; drain in `->postsuspend` and reopen in `->resume`. No sleeps or
  polling. Drain cancels the retention timer, drains the ordered queue and the
  preparation queue, finalizes the lower run, checks that every owner is idle and
  flushes. Teardown uses the same drain.
- The ordered queue is single-active, CPU-bound and `WQ_MEM_RECLAIM`. The preparation
  queue is unbound with one producer.
- All queues, slots, scans and retries are bounded. No allocation in the hot path, with
  one exception: the chunks of the logical map, see below.

## Kernel: write path

**Admission and windows**

- Never add a sleep, spin or grace wait for a future arrival. A retained window
  consumes only BIOs that are already accepted, within the 64-BIO quantum.
  Rejected READ probes own no BIOs and must restore the ordinary one-BIO charge.
- One retention timer bounds each window: first-record time plus `retain_ms`. The
  only thing that may shorten it is the device-relative idle bound. Once both
  FIFOs are dry with staged work and no lower WRITE in flight, close after at most
  half of the lower-WRITE service EWMA (floor 20 us, cap `retain_ms`).
- A pure-WRITE stream below its learned width waits for the writers released by the
  previous run, within that bound. One-record windows keep the original deadline,
  and no path may create a one-record PACK_READY close.
- The early work-conserving hand is eight records. The read-only development
  parameter may select 16 or 64 on `null_blk` only.
- Only geometry that saves a block arms a deferred pack: two compressed records in
  4 KiB or three in 8 KiB. `single_pack_deferred` is monotonic within a window, and
  a first pack must not close at a total of four records.
- The worker closes PACK_READY windows; `swapz_accept_write()` only records
  geometry.
- Sample the tail only after the detached run is finalized. A sample of zero while
  a run is in flight is not evidence. Only the staged prefix may raise the learned
  burst width.

**Lower runs**

- There is one lower-WRITE slot (K=1). A second slot was tried twice and gave no
  repeatable gain.
- A run detaches asynchronously when it holds more than four records or another
  unclaimed preparation is queued, and its window recorded no read bypass. FUA and
  control windows stay synchronous.
- A submitted run is immutable until definitive lower completion and ordered
  publication: packed bytes, transaction snapshots, offsets, representation and
  geometry. The lower callback records the result and wakes the worker under the
  drain gate. It never publishes, completes an upper BIO or touches the target
  after that gate.
- Before replaying a run, authenticate every paused transaction (CRC, sequence,
  representation) and validate all offsets. A mismatch leaves reservations
  pending, denies success and fails the target.
- Count lower-completed work once, only after every transaction in the run is
  authenticated. A failed run is quarantined; physical bytes on media never earn
  publication credit.

**Completion**

- Hold successful acknowledgements until the next staged window reaches the lane,
  or nothing is staged. Deliver them before any wait and before the work item
  returns.
- While a new lower WRITE is pending, one published batch of 4 to 64 BIOs may move
  to the single completion work item. Publish that work under `queue_lock` behind
  the admission gate. Release the slot after the last BIO access.

**Preparation**

- Each entry moves one way: queued, PREPARING, then READY_COMPRESSED, READY_RAW,
  RAW_SELECTED or ERROR. Publish payload, length, encoding and CRC before READY.
  Observe READY with acquire ordering, also after losing the RAW compare-exchange.
- `swapz_compress_page()` returns a positive size, zero for "does not fit", or a
  negative errno. Only zero means RAW. An error must fail the BIO even when RAW was
  already selected; the owner waits for the result before acknowledging.
- A producer publishes a stable 4 KiB snapshot before compressing and never touches
  the entry or BIO after `complete_all()`. Producer and consumer each hold one
  reference; the last drop returns the slot.
- Reserve a slot before claiming a BIO, without blocking. The 64-slot mask is
  claimed with a full barrier and returned exactly once.
- While a detached run is in flight, the producer leaves a lone FIFO head to the
  worker and takes only a real tail. Only synchronous lower I/O lets it take the
  head. Idle wakes need at least four unclaimed entries, and READs never grant
  preparation credit.
- Choose RAW for speed only when measured LZ4 time per page exceeds half the
  per-block lower-WRITE service time. Never wait only to improve compression.

**Submitter paths**

- A task-context plain WRITE may prepare its own page using one of eight
  preallocated scratch lanes. It returns before touching any lane while a lower
  WRITE is active, and falls back immediately when none is free.
- An isolated idle WRITE may be dispatched from `swapz_map()` only after proving,
  under the owner mutex and `queue_lock`, that nothing on the path can wait: no
  staged window, no run in flight, no other accepted work, no GC, no recycle
  DISCARD and room in the open segment. A dispatch that fails to detach is
  `-EUCLEAN`. Any failed proof puts the descriptor back at the FIFO head.

**Packing**

- Minimize lower bytes, then cold-read cost, then extent count. Break exact ties
  by physical placement only. Never add padding for alignment.
- Extents are 1, 2 or 4 blocks, placed back to back within a segment. The only
  permitted waste is the segment tail.
- Keep planner frames below 1 KiB. Do not clear buffers that will be overwritten;
  zero only the gap that reaches the device.
- An owned single-bvec page may be mapped and compressed directly. Unmap before the
  BIO can complete.

## Kernel: read path

- A READ validates range, generation, sequence, offset, length, encoding and
  payload CRC against RAM authority, before and after lower I/O. Failed reads leave
  the caller's buffer unchanged and report length zero.
- READs may pass uncommitted plain WRITEs only when the page is absent from the
  staged window, the run in flight and every earlier queued WRITE, and no fence
  applies. Malformed run metadata forces ordered finalization.
- Up to eight private slots fan out independent misses, compressed or RAW. Submit
  all ranges before joining any. Callbacks record completion only; the worker
  validates, copies and completes.
- Adjacent coalescing joins 2 to 8 exact missing ranges in one segment, at most 8
  blocks, with no gap and no padding. It never waits for another BIO.
- Coalesced bytes are provisional until validated. Shared caches absorb a slot only
  after validation and upper completion.
- The caches (512 first blocks, 16 extents) hold payload bytes, never authority.
  Invalidate the exact range before a lower WRITE and everything on DISCARD, segment
  reuse, flush, FUA and verify-after-write. A CRC may be reused only from the last
  successful read.
- RAW pages bypass the compressed caches and coalescing, and verify their CRC in
  authority.

- Read-ahead (`readahead-policy.h`) keeps up to 64 copies of 128 KiB of lower blocks. A USB
  stick needs the same time for 4 KiB and 128 KiB, and pages that left together usually
  return together.
  - Decide from measurements, never from the device type: read a whole chunk only when
    recent misses were close, and only while the commands that chunks saved cost more time
    than the chunks.
  - The copies are no authority. Each record taken from one passes its CRC check. Drop
    them in `swapz_invalidate_read_caches_range()`, before every lower WRITE and when a
    segment is retired.
  - Never fill a chunk that overlaps a WRITE in flight or the write cursor.
  - A failed chunk is a missed chance. The exact READ decides about the request.
  - Eight copies always have memory. More get it only while memory is free, never by
    waiting and never from the kernel's emergency pages. Without it, reuse the oldest copy.
  - Give a copy back 30 seconds after its last use, from a timer that never waits for the
    ordered domain. Do not rely on a shrinker: with the multi-generational LRU, Linux 7.0
    asked the system-wide shrinkers in 2 of 8586 passes.
  - Verification after a WRITE bypasses the copies.

## Kernel: mapping authority, GC and DISCARD

- One serialized authority owns allocation, mapping, generations and publication.
  Do not split it for parallelism.
- The logical map and the page lists live in chunks of 128 pages, 3.6 KB each, that exist
  only while a page in them is mapped. Read a map with `swapz_map_at()`, scan with
  `swapz_map_first_present()`, change it with `swapz_map_replace()`. The flat array is for
  native tests only.
  - Memory is requested in `swapz_reserve_map()`, before a WRITE is accepted: 128 chunks are
    set aside, `GFP_NOWAIT` never enters reclaim, and the last resort is `__GFP_MEMALLOC`,
    because a WRITE frees more than its chunk takes. Later a failure would stop the target.
    Here it waits up to 2 seconds and then refuses this WRITE alone. Inside `->map` it never
    waits; the ordered worker takes over.
  - A chunk is dropped only in `swapz_discard_page()`, when nothing is staged. Its highest
    generation stays behind, because a restarted generation would make a stale snapshot
    look current.
- `struct swapz_map` is 20 bytes. Its first word is the CRC of a RAW mapping or the
  payload offset of a compressed one; check the kind before reading it. Sequence is
  an 8-bit offset per block from a per-segment base; reject overflow and clear it
  when the segment is recycled.
- `swapz_finish()` validates every aggregate delta before the first mutation. No
  fallible step may follow. The final payload CRC over the immutable image is
  mandatory.
- Keep an exact mapped-page count per segment and cross-check it with live records.
  A nonzero count rejects reuse in O(1). A zero count is not permission: prove
  against the logical map that nothing refers to the segment before reusing or
  trimming it.
- One scan of the map proves every dead segment at once and records it in
  `segment_proven_dead`. It also authenticates the descriptor and liveness of every
  mapped extent. A claimed segment loses its proof, so a proof covers one
  reuse. Open segments and GC destinations never hold one, and publication into a
  proven segment is `-EUCLEAN`. Never derive a proof from the counters it checks.
- A GC role exchange only sets the victim aside, so it needs no scan. It checks the
  victim's own counters and every map in the destination. The victim stays unproven,
  and proven segments are reused first, so one scan serves a whole GC reserve. The
  recovery paths, roll-forward and destination advance, still scan every time.
- Freeing or overwriting pages must not scan the map. Check the touched segments
  through their page lists.
- TRIM (`trim-policy.h`) is sent only when it can help the device:
  - never without DISCARD support, and never again after three failures in a row;
  - never in front of a reuse, because the overwrite tells the device the same;
  - only whole device units (`discard_granularity`, often 4 MiB on SD cards), and only
    once until the next write;
  - only while no accepted I/O waits, one command of about 64 MiB at a time, and for at
    most 1/20 of the time;
  - for all proven dead segments. After its first WRITE, a new mapping makes one pass over
    everything that an earlier boot left behind; before that it must not touch the device.

  One map scan proves a whole batch, however many steps the pass needs: the proofs last
  until a segment is opened. Everything goes through `swapz_trim_when_quiet()`.
- Releasing a shared extent must be bounded by the segment, never by
  `logical_pages`.
- GC selects victims by scanning segments and relocates through the per-segment
  page list. It moves only live records, keeps payload and encoding, and never
  reuses an uncertain extent. A failed or short relocation leaves the previous
  mapping and all counters unchanged.
- Capacity keeps a margin of `max(ceil(logical_pages / 8), 512)` blocks plus one
  256-block segment for foreground copy-on-write. Kernel and userspace share
  `swapz_authority_capacity_window()`.
- The foreground uses that margin too. GC alone may claim only half of it, 2 to 32
  segments (`swapz_gc_reserve_segments()`). An idle margin leaves a full device with
  victims that are almost entirely live, and WRITEs are then refused.
- A destination advance consumes one of those segments; the next dead foreground
  segment repays it. Until then GC takes only victims with fewer than 256 records,
  which fit one destination for certain.
- GC writes its survivors in windows like the foreground, compressed ones first. The
  limit of four attempts counts only attempts without a committed page.
- Multi-page DISCARD validates the whole range before changing anything and
  restores its temporary counts on every path.
- DISCARD failure is advisory; an ownership mismatch is fatal.
- Segment-open counts are allocator telemetry. Never describe them as wear.

## Kernel: codec and delta64

- Each page is independent. Delta64 never carries state across pages or extents.
- Ordinary LZ4 uses acceleration 1; the rescue pass uses 4. The emulated-device
  stack is always delta64, `DELTA64_SHUF8` byte planes and LZ4. The off switch is
  for debugging only.
- The scalar sampled classifier runs first. A score of 24 or more tries the rescue
  first and accepts up to 2024 bytes directly. Lower scores run ordinary LZ4 and may
  try the rescue at an exact packing boundary. A rescue must be strictly smaller.
- Scalar C is the oracle. SSE2, AVX2, AVX-512 and NEON must match it byte for byte.
  Each lives in its own file with its own flags, is chosen once at module load
  through `static_call`, and enters the FPU once per page, in process context only.
- Delta64 treats words as little-endian. Support unaligned pages; input, output and
  scratch must not overlap.
- Append functions reject null, zero or oversized payloads before hashing or
  copying. A supplied CRC never bypasses the length, encoding or generation checks.
- Test for a zero page only after LZ4 returned a tiny result, over all 4096 bytes.
- An unknown or inconsistent encoding fails closed. Readers must still decode plain
  delta64.

## Counters and timing

- Counters explain; they never drive policy, waiting or ordering.
- Remove a counter when its question is answered. Several fixed-zero names remain
  only because reports parse them (`parallel_reads_enabled`,
  `read_worker_cpu_ns`, `guard_inflight_zero_shrink`, `prep_lower_read_overlap_*`).
- Wall time in a worker is not CPU time. `sum_exec_runtime` samples are incomplete
  diagnostics. Never add overlapping timers together.
- The lower-lane gap splits into six phases that sum exactly to the gap. Samples
  from different profile epochs, failed runs or foreign WRITEs do not pair.
- INFO output is a stable `key=value` stream. Build large snapshots in bounded
  `GFP_NOIO` memory and report allocation failure instead of inventing values.
- A Device Mapper message handler returns 1 after filling its reply.

## swapzctl observation

`status`, `list`, `inspect`, `stats`, `health` and `diagnose` are read-only. They
never change a mapper, a device or swap, and they never prove ownership.

- Read two complete `DM_TABLE_STATUS` snapshots and a final `DM_LIST_DEVICES`.
  Names, device numbers, UUIDs, event numbers, geometry and counters must agree
  before any number is printed. This detects drift; it is not an atomic snapshot.
- Validate every wire record: 8-byte alignment, offsets, counts and NUL
  termination. Copy headers instead of dereferencing unaligned structures.
- Parse exact tokens with checked arithmetic and require
  `logical_write == (compressed + raw + zero_elided) * 4096`.
- Keep the first errno. Distinguish BLOCKED, FAILED and UNAVAILABLE. Print nothing
  partial and never echo raw INFO text.
- The overall ratio is `logical_write / (physical_write - gc_write)`. The
  compressed-only ratio subtracts one block per RAW page and is unavailable when
  `bulk_padding` is nonzero. GC writes are shown separately. Ratios are cumulative
  since mapper creation, not current occupancy or wear.
- JSON stays at `schema_version=1`: exact integers, explicit nulls, names
  percent-encoded byte by byte, `ownership="unverified"`, `io_liveness=unknown`.
- `--bytes` prints exact integers. `list --no-headers` drops the heading. Neither
  combines with `--json`.
- Parse `/proc/swaps` strictly: exact header, five columns, canonical priorities.
  A path that no longer resolves is unknown, not inactive.
- `help` has no side effects.

## Primary lifecycle

`swapzctl primary` owns activation. It selects the partition from the protected
`/etc/swapz/primary-target` file (`PARTUUID=<value>`); no path, number, size or
UUID is compiled in.

- State lives in `/run/swapz`, root-owned, for one boot. The consumed run ID and
  `READY` are durable before the active marker. Every device change needs the
  matching claim and a durable `STARTING`.
- The run ID is 32 lowercase hex digits from the system random source, never all
  zero.
- The manifest binds PARTUUID, device number, size, source, artifact hashes and the
  SHA-256 of the unchanged header. The digest is a witness, not a backup. Nothing
  authorizes a raw header write.
- `prepare` changes metadata only. `start` revalidates everything, records
  `STARTING`, then runs `swapoff`, module load, mapper creation, `mkswap` on the
  mapper and `swapon`.
- Reconcile only `READY` (with or without a matching marker) and `COMPLETE`.
  Anything else stays blocked for inspection.
- Open the packaged module through descriptor-relative steps that refuse symlinks,
  foreign owners and writable directories. Hash that descriptor and pass the same
  one to `finit_module()`. Load `lz4_compress` first, by a fixed path. Refuse a
  preloaded module that the manager did not record.
- Non-`null_blk` backing requires `allow_physical_backing=1`, a valid header and
  the loader-set `physical_ram_metadata_qualified` token. Fault injection is
  forbidden on it. Supported architectures are little-endian x86_64 and ARM64 with
  4096-byte pages.
- Issue Device Mapper ioctls in process. Verify the returned version, name, UUID,
  table, dependency and size. Only a missing `/dev/mapper` node may be retried, for
  at most five seconds.
- Remove only the exact run-owned mapper: inactive as swap, no openers, matching
  UUID. Never force.
- On stop or recovery, use the raw partition again only when its first page still
  matches the witness.
- Before mutation, scan every visible mount namespace and swap entry for the
  partition and its parent. See
  [mount admission](primary-mount-namespace-security.md).
- A partition that shares its disk with the root filesystem needs the exact
  root-owned scope record described in
  [AGENT_CONTEXT](AGENT_CONTEXT.md#lubuntu-host-devsda4).
- Report one failure line with the phase and the original errno, before any repair,
  without paths, run IDs or secrets.

## Kernels other than the qualified one

`packaging/swapz-primary-kernel` is the only way to run on another kernel.

- It builds the installed, hash-checked source and nothing else, and signs the module
  with the owner's key when Secure Boot is on.
- It tests that module only on a RAM disk that it creates, and removes everything it
  created on every exit path.
- The admission record names kernel, source, report, `swapzctl`, module and checker.
  `swapzctl` and the boot check rebuild its exact text from the installed package and
  compare bytes, so a new package or a changed module invalidates it.
- Admission replaces the kernel and the module of the qualification, never its
  evidence. The packaged kernel never uses a record.
- A test that never finished may have crashed the machine. Do not repeat it at the next
  boot.
- The hook in `/etc/kernel` always exits 0 and says loudly when a kernel has no module.

## systemd units, generator and observers

- `swapz-primary-boot-verify` never changes swap itself. It holds no swap command, not even
  in a message; `start-now` asks systemd to start the service that owns swap.
- The mapper service is the only owner of `swapon` and `swapoff`. The `.swap` unit
  is a passive, static view with `DefaultDependencies=no`; never enable or start it.
- systemd makes a second swap unit under the mapper's kernel name, `dev-dm\x2dN.swap`, and
  stops it at shutdown. The mapper service is `After=` those names, so it stops first. If
  both turn swap off at once, `primary stop` fails with `EINVAL` and leaves the mapper. A
  rehearsal must therefore stop that unit too.
- The mapper service runs in the host's mount namespace. `swapon` pins the device path
  of its namespace, and once a private one ends, `/proc/swaps` shows `/dm-0`, which
  nothing can resolve. So no `ProtectSystem=`, `ProtectHome=`, `PrivateTmp=` or similar
  there; the capability and system-call limits stay. Observers keep their full sandbox.
- The generator gets unit names from the manager. It masks the mapper in
  `generator.early`, publishes verified drop-ins without clobbering, and unmasks
  last. Any failure leaves the mapper masked. Invocations serialize on a lock.
- The drop-in has `Requires=` and `After=` on the partition's device unit and
  `Before=` on its raw swap unit. It must not have `Conflicts=` on that swap unit:
  while the mapper is enabled but inactive, any service start would make systemd
  turn ordinary swap off. It must not use `BindsTo=`.
- systemd keeps an empty placeholder for every unit name that is mentioned. The
  alias check ignores a swap unit only when `What=` is empty, `LoadState` is
  `not-found` and `ActiveState` is `inactive`. Everything else that cannot be proven
  different blocks activation.
- The health monitor and the boot verifier are wanted by `multi-user.target`.
  Hooking them to `swap.target` creates an ordering cycle that removes swap from the
  boot.
- Observers never activate, deactivate or remove anything. Missing evidence is
  DEGRADED or INCOMPLETE; a proven contradiction is FAIL; only complete evidence is
  HEALTHY or PASS. A probe that exits nonzero has no usable output.
- Give every external probe a deadline that a slow boot disk can meet. The boot
  verifier and the health monitor allow 60 seconds for the kernel journal, and the
  activation guard 15 seconds per systemd query. A refusal there costs the boot its swap.
- A probe that ran out of time is missing evidence, never a contradiction: the boot disk
  can stall for 45 seconds. Never store its empty answer as an identity. The hibernation
  guard still refuses.
- Judge the active target only by kernel messages since its service started. A
  qualification run on the same boot leaves injected errors in the log.
- Never log raw journal text, device identities or paths. Log state changes, not
  every poll. The health monitor also logs `SWAPZ_RUNTIME_TOTALS` every six hours and when
  it is stopped: polls per state and the target's counters. Without it, days of healthy
  use would leave one line and no amounts. A trap can run while stderr is redirected, so
  that line goes to a copy of stderr that was made at the start.
- Hibernation is unsupported because the mapping is lost at power-off. The mapper
  and the sleep units each refuse to run while the other is active.

## Host safety

- Never intentionally reboot, crash or panic a host, force-remove a mapper, unload
  a module with users, or touch another disk or partition.
- Loaded tests use only `null_blk` devices they created and can prove they own.
  Check configfs, sysfs, `/proc/devices` and the mapper UUID with bounded, strict
  parsers. Ambiguity is a refusal.
- A path is never an identity. Reprove the opened partition and its parent before
  every destructive step. A failed `swapoff` stops teardown.
- Signal a process only through a pidfd after checking its start time. Delete only
  files named in advance, through a pinned directory.
