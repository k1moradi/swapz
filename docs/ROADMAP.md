# Roadmap

What to do next, and what has already been decided. Rules for the code are in
[coding_standards.md](coding_standards.md); the state of the hosts is in
[AGENT_CONTEXT.md](AGENT_CONTEXT.md#current-state).

## Next work

1. **Endurance:** days of normal use. The evidence is the health monitor's
   `SWAPZ_RUNTIME_TOTALS` lines; see [compile.md](compile.md#make-swapz-the-primary-swap).
1. **Frozen acceptance policy:** service, sustained and anonymous-swap cohorts, if the
   owner wants formal production sign-off.
1. **Performance**, only after the above: SATA and NVMe mixed loads, and four parallel writers
   on a fast device, still trail raw. The one lower WRITE at a time (K=1) is the limit there.

Each new swapz version needs `make test_full SCOPE=install`, install and arming; see
[Make swapz the primary swap](compile.md#make-swapz-the-primary-swap). Kernel updates do
not; see [Kernel updates](compile.md#kernel-updates).

## Open ideas

| Idea | What would justify it |
| --- | --- |
| Replace a package whose kernel was purged | Needed before the second kernel update removes the packaged kernel. `make uninstall` then refuses, because DKMS removed the module that it checks. Swap is not affected |
| Larger device writes on flash that is slow to write | A quiet comparison of 64 KiB to 1 MiB writes, interleaved, on the USB stick. The first attempt drowned in the noise of other programs |
| Asynchronous segment DISCARD | Measured stalls although TRIM waits for quiet moments. Needs a queued, reserved, submitted, completed and reaped state per segment, exclusion from every allocator path, and a rule for reusing the last free segment |
| zswap's share of RAM (`max_pool_percent`, now the kernel's 20) | `pool_limit_hit` above 0. With 1.8 GB in swap the pool took 2.5% of RAM, because its shrinker follows the pressure |
| The other fixed memory: 17 MB of tables per physical block | Real pressure where 17 MB matter. The tables could follow the segments in use |
| Extent sequence numbers that can wrap | A device that writes 16 TiB or more between two starts of swapz. The number has 32 bits and never wraps: after 2^32 extents swapz refuses every WRITE until it is started again. At 10,000 extents per second that takes five days; the USB stick is far slower |
| Learning about freed swap pages sooner | `gc_victims` that grow in the `SWAPZ_RUNTIME_TOTALS` lines of normal use. Linux reports freed pages only as whole free clusters of 2 MiB, so GC moves dead pages until then; see [context.md](context.md#8-a-nearly-full-swap). Needs an idea that works on the stock kernel |
| Choose GC victims by cost per freed block | A mix where the cheapest victim frees little. Today the choice counts only the cost of the move |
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
The full rows, numbers and evidence are in `docs/ROADMAP.md` at commit `3c176525`. The 165
zswap rounds in `docs/handoff/zswapz` there nearly all served the closed handoff route. Their
conclusions were reviewed on 2026-12-24; what still applies is in this file.

### In the product

| ID | Decision |
| --- | --- |
| 1, 5 | Compress directly from an owned single-segment BIO page; copy RAW once |
| 3, 25, 37 | One authority; prepare around it; one detached immutable lower WRITE (K=1) |
| 4, 7, 104 | Unbound preparation queue; CPU-bound ordered queue |
| 9, 10 | Payload CRC during preparation; immutable metadata validated once |
| 28, 44, 71 | Exact mapped-page count per segment; O(1) dead-segment rejection; one map scan proves all dead segments |
| 29, 70 | DISCARD only when it helps the device: whole device units, in quiet moments, once per write, never before a reuse |
| 33 | The kernel's CRC32C |
| 36, 93 | ID36 pressure gate with a preallocated native replay |
| 39, 65, 129 | Independent READ fan-out over eight slots, RAW included; no helper workqueue |
| 43 | Compound and huge pages as input, in 4 KiB slices |
| 45, 49, 79 | Partial-extent and 16-entry extent caches; exact range invalidation |
| 61 | Per-segment page lists for GC relocation |
| none | The foreground uses the admission margin; GC keeps 2 to 32 segments and writes in windows |
| none | One map scan proves the whole GC reserve before reuse, instead of one scan per GC pass |
| none | The logical map in chunks that exist only for pages in use: 18 MB of tables instead of 122 MB at the 16 GiB geometry, and 1% more when completely full |
| 63, 75 | Coalesce 2 to 8 exactly adjacent missing READ ranges |
| none | Read-ahead of 128 KiB chunks while measurements show a gain: ordered swap-in with USB-stick timing 18.8 s to 1.7 s (ordinary swap 9.3 s), six programs 20 s to 3.2 s (11 s) |
| none | 64 read-ahead copies instead of 16: 10% to 22% fewer read commands for 8 to 32 programs taking turns, up to 70% for parallel readers. Dropping used-up copies first changed nothing, and remembering more than 16 misses gave no consistent gain |
| none | 1 MiB of read-ahead copies always, 8 MiB while they are used: the same commands and instructions per page. A shrinker was never asked for them, and a high-priority worker did not read faster beside eight busy programs |
| 66 | Multi-page DISCARD validation without allocation |
| 67, 115, 117 | delta64, `DELTA64_SHUF8` byte shuffle and LZ4 rescue, on by default |
| 69, 73 | Extents of 1, 2 and 4 blocks, packed back to back |
| 80, 163 | Detach above four records or with queued preparation |
| none | No waiting for later WRITEs. The run in flight fills the next window: on the real partition 57 of at most 64 pages on average over 15 hours |
| 96 | Drain in `->postsuspend` |
| 103, 172 | RAW for speed only by measured LZ4 cost, including asynchronous owners |
| 107 | READs are independent of the staged window and of the run in flight. Mixed load, 3 writes per read, 32 threads, old and new module: SD-card timing 17 and 37 MiB/s, SATA 81 and 159, fast model 53 and 89, always 60% fewer write commands; no loss with 1 or 4 threads |
| 108, 143 | Batched acknowledgement after the next window; one hand-off batch of 4 to 64 |
| 116 | NEON inverse with ZIP columns |
| 123 | Finite 64-BIO worker quantum |
| 148 | Lower completion and owner wake-up share the drain gate |
| 150, 169 | Submitter preparation, bypassed while a lower WRITE is active |
| 173 | Reacquire READY after losing the RAW race |
| 174 | Goals per device class |
| 182 | Btrfs identity by FSID in the private lifecycle test |
| 183 | ARM64 partition support |
| none | Tests run with the settings of production. Until 2026-12-26 most loaded safety and speed tests used a retention time that the installed swapz never had |
| 184 | Automatic cleanup of proven abandoned RAM resources |
| 185 | Shared-extent release bounded by the segment |

### Rejected or retired

| ID | Idea and why it is closed |
| --- | --- |
| 6, 24, 131 | Callback CPU time from scheduler counters: unreliable for short callbacks |
| 8 | Maximizing LZ4 and I/O overlap: no useful gain |
| 14, 16, 31, 32 | More preparation credits or workers, pinned workers: no backlog to work on |
| 47, 50, 77, 78, 85 to 87, 94, 95, 101, 102 | Holding a window open for later WRITEs, up to 4 ms, with learned burst widths. Never used in production, which had it at 0. On a RAM device with 20 us per command it needed fewer commands per 1,000 pages: 1,023 and 1,023 with one writer, 616 and 401 with four, 675 and 281 with eight, 310 and 223 with 32 (without and with). A real partition is slow enough to fill windows by itself, and the code was the most complex part of the write path. Its large gain in the mixed tests came from READs that passed the open window; that needs no timer and is kept (107). Reopen only for a fast NVMe with 4 to 8 writers |
| 175 | A submitter that sends its own WRITE from `->map` on an idle device: worked only together with retention |
| none | Verifying each WRITE by reading it back, larger write commands with padding, other GC policies, other LZ4 accelerations: options that production never turned on |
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
| 162 | Wider early hand than eight records: no gain |
| 164 | Early acknowledgement: removes the kernel's recovery from failed swap writes |
| 165 to 168, 171 | Ready-prefix dispatch, wake suppression, submitter placement, early snapshot release |
| 179 to 181 | Seal-ahead, append to an active window, successor-first dispatch |
| none | Ordinary swap as a fallback when swapz cannot start: owner decision |
| none | Storing a page uncompressed when compression saves no block: the device traffic is the same, and GC can still pack the compressed form with others |
| none | Joint compression of several pages and bounded page retry: measured cost too high |
| none | Direct compressed handoff from zswap: needs a patched kernel; the stock route works |
| none | zstd inside swapz: extents are whole 4 KiB blocks, so a better ratio seldom saves one. Synthetic pages, rounds 136 to 140 at `3c176525`: page by page 5% fewer blocks for four times the encoding time (p95); one frame per extent 0.7%; regrouped extents 6.6%, but a 4 KiB read decodes 116 KiB and takes 24 us instead of 0.9 us. In zswap zstd does help; see [context.md](context.md#5-zswap-in-front-of-swapz) |

### Measurement and tools

| ID | Conclusion |
| --- | --- |
| 2, 11 to 13, 42, 46, 48, 51, 52, 54 to 56 | Phase, tail and close-reason attribution: questions answered |
| 15 | Five matched pairs for a performance claim |
| 34, 35 | Special instructions or offload need proof that CRC or LZ4 is the limit |
| 62 | Physical work follows [AGENT_CONTEXT](AGENT_CONTEXT.md#authorized-storage) |
| 68 | Placement and reclaim counters stay as invariants |
| 74, 76 | Modern device envelopes with a native replay engine |
| 88 to 92 | Injected write errors are proven by a direct system call on the authenticated mapper |
| 105, 111, 170 | `make fast_test`, host-noise screen, longer traces |
| 112, 160 | History plots and independent striped targets: removed, nothing used them |
| 114, 124, 133, 136, 140 to 142, 144, 146, 151, 154, 155, 157, 178 | Critical-path, wake-up, lock and lane-gap profiling: questions answered. The probes cost clock reads and locks for each page and were removed |
| 139, 158 | `null_blk` allocates memory on first write; treat both arms alike |
