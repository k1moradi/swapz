# Round 143 — Agent 3: physical-block savings

## Disposition

**BLOCKED for a production M/N gate and full local target-tree qualification.** The executable-scope planner/allocator investigation and offline native tests passed. No production source was changed. The evidence is explicitly RAM-backed and is not physical-device evidence.

## Source identity and materialization

- Engineering source: commit e5c724e63b53c69ca877535eef9344edc0a0e4dd, tree d438708bd2bdba6a2a228baba00cd9a51c31800c.
- Current remote main: commit 7374d9fa968affcabbe9ac3266d73e1eb0645e94, tree 12a19551551170120e900895529eaab94d8b0f4a.
- The compare from engineering source to current main is three commits and exactly two additions: the Round 143 README and integrated-source manifest. No kernel or executable test source changed after the engineering baseline.
- Local checkout is branch main at restore base d2f4d994a306cd4190c8f3dd9be4f9a1e5f00f05 / tree 8092d3acd1e7c36c23ba2b4bb75da6a46f4f68d6. It is tracked-clean; git fsck --full --strict passed.
- The frozen source transport was verified: 16 ordered chunks, 254,101,159-byte concatenated pack, SHA-256 479d92da94e58e81affefdbfe743c483e7537a4af97d39805c5034b0968f6b11; manifest ZIP SHA-256 3fa1f2a502f62bda62496c08ff31dfb80f305ee1f3ae0b4b2c5d186ccf54082f; git index-pack --strict and full strict fsck passed.
- The 69 target postimages are not materialized in the local checkout. Full local target-tree status therefore remains BLOCKED; the remote target-tree identity and manifest metadata are known, but this report does not claim a full local restore or full-tree PASS.
- Eight executable-scope source/test blobs were checked individually: engine.c, dm-target.c, authority.c, codec.h, extent-geometry.c, online-packing.c, randomized-authority.c and tests/suites/Makefile. Every local blob SHA equals the immutable engineering-target blob SHA.

## Definition and source findings

For a group of compressed candidate pages, N is the number of pages in the RAW baseline (one 4 KiB block per page). M is the sum of actual 1/2/4-block extent classes selected and published for those compressed records. Already-RAW pages and zero-elided pages are excluded from this compressed-group N. Compression has physical extent-block benefit only when M < N.

- The production planner in src/kernel/engine.c (swapz_fit_count and swapz_engine_plan_bounded_policy, lines 116–390) minimizes physical extent blocks first, then cold-read blocks, then extent count. Its supported classes are 1, 2 and 4 blocks. Every valid compressed payload is bounded to fit a one-block extent, so a feasible N-block plan exists; M>N was not observed and is excluded by the planner's block-minimizing objective. The material gap is M=N: the planner does not compare its result with the RAW baseline or reject a neutral compressed plan.
- The production writer in src/kernel/engine.c (swapz_engine_prepare_batched_run and swapz_engine_write_window_batched_read_cap, lines 1550 and 1939) stages the chosen extent classes and counts physical lower-write blocks. It does not apply an M<N admission test.
- The DM-target compressor/accept path (src/kernel/dm-target.c, swapz_compress_page at line 8910 and swapz_accept_write at line 11773) accepts any positive compressed result. RAW fallback is selected for a failed/empty compression result or an explicitly selected RAW page; a positive compressed result with M=N remains compressed. Zero pages are elided before entering the extent batch.
- swapz_order_window (dm-target.c line 9668) orders compressed entries before RAW entries. swapz_flush_window (line 10469) then uses the engine writer; there is no group-level M/N comparison or neutral-group RAW fallback.
- GC survivor repacking uses the same compressed engine planner through swapz_gc_flush (dm-target.c line 9787); RAW survivors are moved separately. GC relocation retains compressed payload bytes, not the original uncompressed BIO page. No M/N gate exists in the GC survivor path either.

## Source-bound offline physical-block measurements

The published harness source is `tests/runtime/native/round143-physical-blocks-test.c` (kept under `tests/` to satisfy repository source-placement policy). It links the exact production engine.c, authority.c and codec.c to a bounded RAM lower-write callback, inspects the published authority maps and compares actual lower-write block counts with RAW baselines. Payload lengths are synthetic inputs; the harness does not call LZ4/delta64 compression or claim compression-ratio evidence.

| Compressed candidate group | N RAW blocks | M planned/published extent blocks | Saved extent blocks |
|---|---:|---:|---:|
| 1 × 2,000 B | 1 | 1 | 0 |
| 2 × 1,800 B | 2 | 1 | 1 |
| 3 × 2,500 B | 3 | 2 | 1 |
| 3 × 3,500 B | 3 | 3 | 0 |
| 4 × (3,500, 3,500, 1,000, 1,000) B | 4 | 3 | 1 |
| 4 × (2,000, 2,000, 1,000, 1,000) B | 4 | 2 | 2 |

Six boundary cases passed. A deterministic xorshift32 corpus (seed 0x143c0ffe) of 128 batches, each 1–16 pages with payload lengths spanning 1–3,568 bytes, produced 110 strict-saving batches, 18 neutral batches and zero invalid/expanding extent plans. Every plan's extent blocks matched authority-published map classes and the RAM lower-write callback.

### Segment-boundary result

With 255 RAW pages occupying blocks 0–254 of a 256-block segment, the next compressed group is 3 × 2,500 B. The planner selects M=2 extent blocks and the RAM lower device receives 2 blocks. The allocator must skip the one remaining tail block, however: allocator cursor movement is 3 blocks (one tail hole + two extent blocks). The corresponding RAW baseline places one page at block 255 and two in the next segment: 3 extent blocks, cursor movement 3, no tail hole. Thus the compressed group saves one lower-write/extent block but saves **zero net allocator cursor capacity** at this boundary. Extent blocks and allocator tail waste must not be conflated.

## Allocator, metadata, reserves and GC

- authority.c swapz_stage_policy (line 1888) advances next_block by the chosen extent class. If a class crosses the 256-block segment boundary, it records the skipped tail in alignment_hole_blocks_foreground or the GC equivalent and claims a verified dead segment. The segment-edge harness measured this path directly.
- The authority capacity window (authority.c line 750) reserves at least two 256-block GC segments and computes foreground capacity in segment-rounded blocks; it also requires a 256-block foreground COW headroom beyond logical pages. Segment roles keep foreground allocation out of GC reserve segments. This reserve is not compression savings.
- The RAM extent builder packs payload bytes into 4/8/16 KiB extents with deterministic zero padding. The per-page descriptors, extent sequence and authority metadata remain in RAM; codec.h explicitly sets SWAPZ_CODEC_METADATA_ON_MEDIA to 0. Payload bytes or a favorable byte ratio are not a substitute for the published extent class.
- The allocator's committed/abandoned block counters, per-map extent classes, next_block and alignment/tail-waste counters describe different quantities. A report must show extent blocks, lower-write blocks and tail waste separately; abandoned reservations and incomplete GC destinations are not free capacity.
- GC victim scoring uses live payload bytes, estimated read-I/O cost and a conservative minimum-live-block lower bound (gc-cost.h, swapz_gc_min_live_blocks at line 112). That lower bound counts RAW or sufficiently large compressed records (>=3,277 B); smaller compressed records contribute zero to the lower bound. It is not the exact destination packing result.
- GC recovery retains victim/destination identity and monotonic destination progress when relocation or publication is uncertain. Reclaim credit is not earned until survivor relocation, authority rotation and full dead-victim proof complete. The offline GC suite passed, but it does not measure physical GC debt or NAND capacity.

## RAW fallback safety decision

No production gate was implemented. Foreground BIO ownership is retained in the batch until completion, and the original BIO can in principle be recopied into its existing fixed 4 KiB batch slot; the asynchronous preparation slot is released after compressed bytes are copied, but that does not itself complete the upper BIO. This is not enough to justify a universal fallback:

1. A foreground fallback would need to decide for the entire compressed group before staging, recopy each original BIO into the existing batch slot, rewrite RAW metadata and preserve the planned-to-BIO mapping. That is an additional source pass/copy and must remain fail-closed if any BIO copy fails.
2. The batched RAW writer is conditional on bulk mode and verification state. The non-bulk planned writer does not accept RAW pages, so a flush-only gate would not cover every foreground path without changing writer behavior and ordering.
3. GC has no original BIO. It retains compressed payload bytes and would need an exact decoder-to-existing-slot path before it can select RAW. A foreground-only gate would leave neutral GC survivor extents untouched.
4. The decision must be made before any extent is staged and must preserve partial-run completion, ENOSPC/GC retry, uncertain lower-WRITE rollback, FUA and retained recovery state. This report does not establish every such path for a new cross-path representation change.

Minimal direction for Agent 1: first add a shared, side-effect-free plan result that reports exact compressed extent blocks for the current alignment cursor and read cap. Then design one representation-selection contract used by both foreground and GC: if M>=N, construct RAW pages in existing bounded per-page slots (foreground from still-owned BIOs; GC only after a verified decode path), and make both batched and non-bulk writers support that representation without changing completion order. Add source-bound tests for mixed RAW/zero records, segment edges, GC survivor decode/repack, FUA, partial lower runs, ENOSPC retries and uncertain-write rollback before enabling the gate. Do not land a foreground-only check or count compressed bytes as allocated blocks.

## Offline test results

- GCC 14.2.0: make -C tests/suites CC=gcc test-codec — PASS, exit 0. Production codec mutation corpus: 1,536 cases; exact production-C codec tests: 28; RAM-only 4/8/16 KiB extent packing and protected SWAPSPACE2 checks passed. The included extent-geometry evidence is explicitly OFFLINE_NATIVE_GEOMETRY_ONLY_NOT_FORMAT_POLICY and is not used for the production M/N table.
- GCC 14.2.0: make -C tests/suites CC=gcc test-mapping — BLOCKED at compile time, exit 2, by write-verification.c:623:33 (-Werror=format-overflow: '%s' directive argument is null). No warning suppression was applied.
- Clang 17.0.0: make -C tests/suites CC=clang test-mapping — PASS, exit 0. Includes zero-page elision (3), exact authority (28), transaction snapshot (13), verify-after-write (17), dead-segment reuse (25), RAW discard authority (10), exact engine (22), 400 deterministic randomized windows / 13,279 generated records, and three 850-step mixed production-C churn/fault profiles.
- GCC 14.2.0: make -C tests/suites CC=gcc test-gc — PASS, exit 0. GC forbidden-segment (5), cost (9), recovery policy (14), rotating GC (9), GC engine rotation (15), high-occupancy (8) and scan-scaling fixtures passed.
- Direct GCC native online-packing (22 exact engine tests), randomized-authority (400 windows / 13,279 generated records), and zero-write-elision (3 tests) passed.
- The published physical-block harness passed under GCC ASan+UBSan with -Wall -Wextra -Werror, leak detection and non-recovering sanitizers.

All these are rootless/offline native C or RAM-lower evidence. No module was built/loaded, no swap was activated, no zswap experiment was run, no physical device was opened, and no CI or official make test/fast_test qualification was claimed.

## Readiness

AUTH=0; Phase A=BLOCKED; observation=UNKNOWN; persistence=UNPROVEN; route=ORDINARY; production experiments=OFF; native/physical=NO_GO. No production source changes, branch, PR, fork, force push or remote-ref update were made. This candidate is an immutable evidence object for Agent 1; Agent 1 retains sole remote-main integration authority.