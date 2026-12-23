# Roadmap

What to do next, and what has already been decided. Rules for the code are in
[coding_standards.md](coding_standards.md); the state of the hosts is in
[AGENT_CONTEXT.md](AGENT_CONTEXT.md#current-state).

## Next work

1. **Observe a shutdown with swapz active** on the Lubuntu host. Boot is proven since
   2026-12-23.
2. **Run sustained load** on the real partition: high occupancy with incompressible
   pages, GC and overwrites, with byte-exact checks and bounded memory.
3. **Endurance:** days of normal use with the health monitor's evidence.
4. **Frozen acceptance policy:** service, sustained and anonymous-swap cohorts, if the
   owner wants formal production sign-off.
5. **Performance**, only after the above: SATA and NVMe mixed loads and fast QD4 still
   trail raw.

Each kernel update or new swapz commit needs a new full test, install and arming; see
[Make swapz the primary swap](compile.md#make-swapz-the-primary-swap).

## Open ideas

| Idea | What would justify it |
| --- | --- |
| Install that survives kernel updates | Owner decision: today a new kernel boots without swap until swapz is qualified for it |
| Fall back to ordinary swap when swapz cannot start | Owner decision; the current rule is no swap |
| Asynchronous segment DISCARD | Measured stalls. Needs a queued, reserved, submitted, completed and reaped state per segment, exclusion from every allocator path, and a rule for reusing the last free segment |
| Cheaper proof that a freed segment is dead | Each 1 MiB segment freed scans the whole 74 MB map, about 10 ms of CPU, and the kernel logs `swapz_worker hogged CPU`. The proof must stay independent of the counters it checks |
| Background GC | Measured foreground GC stalls. It must stay below the single authority and never use the last reserve |
| Same-filled nonzero pages (58) | Real swap content that shows them; the synthetic trace has none |
| Exact-content deduplication (59) | Measured overlap in real content. Needs full byte comparison, reference counts and copy-on-write |
| Folio locality as a packing tie-break (113) | A bounded cohort measurement that beats swap-offset adjacency; see [context.md](context.md#7-folio-locality) |
| Larger logical records | Cold-read and GC evidence; it changes extents, CRC scope and random swap-in cost |
| Per-NUMA preparation (26, 27) | NUMA hardware with proven multi-worker scaling |
| Compression by real content (177) | An owner-supplied private page sample |

## Settled decisions

Search this list before proposing an optimization. IDs are stable. A closed idea
reopens only with a new workload, device or mechanism, not a repeat of the same test.
The full rows, numbers and evidence are in `docs/ROADMAP.md` at commit `3c176525`.

### In the product

| ID | Decision |
| --- | --- |
| 1, 5 | Compress directly from an owned single-segment BIO page; copy RAW once |
| 3, 25, 37 | One authority; prepare around it; one detached immutable lower WRITE (K=1) |
| 4, 7, 104 | Unbound preparation queue; CPU-bound ordered queue |
| 9, 10 | Payload CRC during preparation; immutable metadata validated once |
| 28, 44, 71 | Exact mapped-page count per segment; O(1) dead-segment rejection |
| 29, 70 | Whole-segment DISCARD with duplicate suppression |
| 33 | The kernel's CRC32C |
| 36, 93 | ID36 pressure gate with a preallocated native replay |
| 39, 65, 129 | Independent READ fan-out over eight slots, RAW included; no helper workqueue |
| 43 | Compound and huge pages as input, in 4 KiB slices |
| 45, 49, 79 | Partial-extent and 16-entry extent caches; exact range invalidation |
| 47 | Fences reset learned singleton state |
| 50 | A sampled single tail waits for the ordinary deadline |
| 61 | Per-segment page lists for GC relocation |
| 63, 75 | Coalesce 2 to 8 exactly adjacent missing READ ranges |
| 66 | Multi-page DISCARD validation without allocation |
| 67, 115, 117 | delta64, `DELTA64_SHUF8` byte shuffle and LZ4 rescue, on by default |
| 69, 73 | Extents of 1, 2 and 4 blocks, packed back to back |
| 77, 78 | The worker owns PACK_READY and re-evaluates after K=1 completion |
| 80, 163 | Detach above four records or with queued preparation |
| 96 | Drain in `->postsuspend` |
| 101 | Idle bound of half a lower-WRITE service time |
| 102 | Pure-WRITE half bursts wait for the learned width |
| 103, 172 | RAW for speed only by measured LZ4 cost, including asynchronous owners |
| 107 | READs stay independent of a run in flight |
| 108, 143 | Batched acknowledgement after the next window; one hand-off batch of 4 to 64 |
| 116 | NEON inverse with ZIP columns |
| 123 | Finite 64-BIO worker quantum |
| 148 | Lower completion and owner wake-up share the drain gate |
| 150, 169 | Submitter preparation, bypassed while a lower WRITE is active |
| 173 | Reacquire READY after losing the RAW race |
| 174 | Goals per device class |
| 175 | Idle-lane submitter dispatch |
| 178 | Passive lower-lane gap attribution |
| 182 | Btrfs identity by FSID in the private lifecycle test |
| 183 | ARM64 partition support |
| 184 | Automatic cleanup of proven abandoned RAM resources |
| 185 | Shared-extent release bounded by the segment |

### Rejected or retired

| ID | Idea and why it is closed |
| --- | --- |
| 6, 24, 131 | Callback CPU time from scheduler counters: unreliable for short callbacks |
| 8 | Maximizing LZ4 and I/O overlap: no useful gain |
| 14, 16, 31, 32 | More preparation credits or workers, pinned workers: no backlog to work on |
| 17, 18, 21, 22 | Removing copies, rewriting the planner, decoding into the BIO, DMA copies: not the bottleneck |
| 19, 20 | Dropping the final payload CRC or the transaction CRC: integrity boundary |
| 23, 41 | Several authorities or accumulators on one device: breaks packing and order |
| 30, 53, 82, 83, 106 | Grace timers, short singleton cutoff, 500 us wake: fragment writes |
| 38, 110, 176 | Two lower WRITEs in flight: depth reached, no service gain |
| 40 | Starting compression only after the window closes |
| 57, 64 | Special handling of a zero tail while K=1 is busy |
| 60 | Grouping READs within one extent: the caches already do it |
| 72 | Least-opened segment first: no better spread, worse p99 |
| 81, 84, 97 to 100 | Cache-hit-neutral learning, four-record dispatch, short-tail and READ-continuity variants |
| 109, 118 to 122 | First-window wait, ACK batching on the synchronous path, wake suppression, IRQ grouping, READ scan variants |
| 125 to 128 | Never hold a tail, close at four, full idle bound, unbound ordered queue |
| 130, 132, 134, 135 | Preparing during READ joins, private kernel thread, coalesced or suppressed wakes |
| 137, 138, 145 | Spin waits, wake after unlock, padded completion counters |
| 147, 149, 152, 153, 156 | READ hand-off, direct lower BIO, LZ4 state reuse, targeted completion CPU, notify outside the lock |
| 159, 161 | Depth-one control on both arms, RAW for isolated singles |
| 162 | Wider early hand: kept only as a development parameter |
| 164 | Early acknowledgement: removes the kernel's recovery from failed swap writes |
| 165 to 168, 171 | Ready-prefix dispatch, wake suppression, submitter placement, early snapshot release |
| 179 to 181 | Seal-ahead, append to an active window, successor-first dispatch |
| none | Joint compression of several pages and bounded page retry: measured cost too high |
| none | Direct compressed handoff from zswap: needs a patched kernel; the stock route works |

### Measurement and tools

| ID | Conclusion |
| --- | --- |
| 2, 11 to 13, 42, 46, 48, 51, 52, 54 to 56 | Phase, tail and close-reason attribution: questions answered |
| 15 | Five matched pairs for a performance claim |
| 34, 35 | Special instructions or offload need proof that CRC or LZ4 is the limit |
| 62 | Physical work follows [AGENT_CONTEXT](AGENT_CONTEXT.md#authorized-storage) |
| 68 | Placement and reclaim counters stay as invariants |
| 74, 76 | Modern device envelopes with a native replay engine |
| 85 to 87, 94, 95 | READ-transparent tail sampling and head and tail rules: part of the current policy, never separately qualified |
| 88 to 92 | Injected write errors are proven by a direct system call on the authenticated mapper |
| 105, 111, 112, 170 | `make fast_test`, host-noise screen, history plots, longer traces |
| 114, 124, 133, 136, 140 to 142, 144, 146, 151, 154, 155, 157 | Critical-path, wake-up and lock profiling: passive evidence |
| 139, 158 | `null_blk` allocates memory on first write; treat both arms alike |
| 160 | Independent striped targets: a development experiment |
