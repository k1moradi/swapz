# Round 144 — SIMD byte shuffle, extent ordering, physical-block admission and zswap cooperation

## Coordination

- Issue: [#262](https://github.com/k1moradi/swapz/issues/262)
- Current main before this task publication: `d5df2f9d2d5276f23ba6e47548dc59742abd4b27`
- Engineering code baseline: `e5c724e63b53c69ca877535eef9344edc0a0e4dd`, tree `d438708bd2bdba6a2a228baba00cd9a51c31800c`
- Agent 1 is the sole remote-main integrator. Six independent workers: Agents 2–7.
- Begin simultaneously. Do not wait for other agents, Round143 Agent4's final report, or current-main CI.

## Important source correction: byte-plane shuffle already exists

The current production `DELTA64_SHUF8` transform is **delta64 followed by an 8-byte byte-plane transpose**, not a bit-plane shuffle. A 4 KiB page of 512 64-bit words becomes eight 512-byte planes.

The exact source already contains:
- scalar byte-plane shuffle/inverse in `src/kernel/predictor.c`;
- one 16-byte GNU vector-extension implementation in `src/kernel/predictor-shuffle.h`;
- per-ISA translation units `predictor-sse2.c`, `predictor-avx2.c`, `predictor-avx512.c`, and `predictor-neon.c`;
- runtime feature/FPU-safe dispatch in `predictor.c`;
- byte-exact, inverse and deliberately unaligned shuffle tests in `tests/runtime/native/codec/predictor-qualification.c`.

The existing qualification tests the shuffle backends for correctness, but its `collect_backend_benchmarks()` measures the delta64 predictor/inverse functions, not isolated shuffle8 forward/inverse costs. This is the measurement gap. For the **same byte-exact permutation**, compression output length must be identical across scalar/SIMD backends; SIMD changes execution cost, not the transformed bytes. Any alternative permutation is a distinct experimental transform and must not silently reuse the existing wire encoding.

## Exact source restore

The canonical exact 69-postimage manifest and frozen transport are in [Round143 integrated source manifest](../round143/integrated-source-manifest.json) and [Round143 instructions](../round143/README.md). Engineering target is commit `e5c724e63b53c69ca877535eef9344edc0a0e4dd` / tree `d438708bd2bdba6a2a228baba00cd9a51c31800c`. Main commits after that engineering commit are documentation/evidence only; verify the source tree rather than assuming.

Frozen swapz pack:
- run `46560480336`, job `142346368748`, manifest artifact `15445801444`, 16 ordered chunks;
- pack 254,101,159 bytes, SHA-256 `479d92da94e58e81affefdbfe743c483e7537a4af97d39805c5034b0968f6b11`;
- manifest ZIP SHA-256 `3fa1f2a502f62bda62496c08ff31dfb80f305ee1f3ae0b4b2c5d186ccf54082f`.

Pinned Linux source for zswap:
- commit `c339f4010dea8b0d754f84ace70cd1b089878ef8`, tree `7494ea078a05b0b824c3f263260e45c1f78bcfd3`;
- run `46170807374`, job `141058585035`, manifest artifact `15272669102`, 18 ordered chunks;
- pack 300,837,789 bytes, SHA-256 `4fc2d4dd45fb0a95f95a1b39c8c005b60fc6b1c98fb0d177365a74d42cdf55c5`;
- manifest ZIP SHA-256 `cdd57dc7e55312c00f0b06859dde464e0227d8b457744a3c3f7baedefd3ff4e9`.

Verify chunk order, ZIP CRC, exact member names, sizes and SHA-256; `git index-pack --strict`, full `git fsck --full --strict`, exact target tree and all 69 blob hashes. Do not call a metadata-only `write-tree --missing-ok` reconstruction a full checkout. If direct Git DNS fails, use an authorized exact blob/artifact transfer; do not weaken qualification. No task depends on another agent's local checkout.

## Round143 facts to carry forward

- Agent 2: pack/base strict fsck and all 69 remote tree metadata entries verified; local target bytes could not be materialized, so R143 local 185-test/replay/repeated timing qualification was NOT RUN. Hosted exact-source 185/185 is not local replay timing.
- Agent 3: production planner selects 1/2/4-block extents but accepts neutral `M=N`; a 128-batch production-C/RAM harness yielded 110 strict-saving and 18 neutral groups. Segment-tail waste can erase net allocator-capacity savings. A universal foreground/non-bulk/GC RAW fallback is not yet safe.
- Agent 4 preliminary source finding: Linux zswap erases/frees the original compressed entry before lower swap BIO completion. Full source ownership/failure report is pending; see [preliminary evidence](../round143/agent4-preliminary-evidence.md).
- Current main hosted CI passed all exact-main runs recorded in [Round143 Agent 1 evidence](../round143/agent1-evidence.md). This does not authorize physical/native experiments.

## Agent 2 — exact local source reconstruction and replay reliability

Own exact source materialization and replay qualification only. No production codec/kernel source changes.

1. Materialize all 69 target postimages from the Round143 manifest; verify every Git blob SHA, mode, full exact target tree and strict full fsck. Keep the exact engineering source tree separate from later documentation-only commits.
2. Run the complete 185-test source-contract suite and standalone replay suite; record commands, exit codes and exact interpreter paths.
3. Repeat system and alternate interpreter runs, including constrained two-CPU affinity. Use enough matched trials to estimate variance. R142's 89.439s constrained alternate replay left only ~0.561s below the unchanged 90s watchdog; that is historical context, not R143 evidence.
4. Preserve interpreter selection, nested CLI semantics, 90s watchdog, all assertions, negative tests, private fixtures, source-known diagnostics and cleanup. Do not raise the timeout, skip tests, alter the interpreter, or suppress failures.
5. Record nested replay wall time separately from outer suite time, CPU affinity/quota, process count, sampled RSS caveats, first failures and cleanup. A tool interruption is not a test pass.
6. If network DNS is still blocked, document an exact authorized blob/artifact materialization path and enumerate any missing SHA; do not claim full restore.

Publish `docs/handoff/zswapz/round144/agent2-evidence.md` and `agent2-results.json`.

## Agent 3 — SIMD byte-plane shuffle performance

Own the existing byte-plane shuffle backend benchmark and correctness qualification. No on-media format changes and no production dispatch changes without measured evidence.

1. Audit `predictor-shuffle.h`, `predictor.c`, and all scalar/SSE2/AVX2/AVX512/NEON units. Confirm what is actually compiled and selected on each supported architecture.
2. Add or extend an offline native benchmark that separately times:
   - forward shuffle8;
   - inverse unshuffle8;
   - delta64 + shuffle8 and inverse;
   - LZ4 encode/decode after the transformed bytes;
   - full per-page encode/decode path including FPU entry/exit and dispatch.
3. Compare scalar against every supported ISA backend on x86_64 and ARM64 where hardware is available. Include warm/cold buffers, aligned and unaligned addresses, representative anonymized page corpora and deterministic synthetic patterns. Use matched alternating order, repeated trials, CPU affinity/frequency notes and variance.
4. Retain byte-exact scalar-oracle checks, inverse roundtrip, guard bytes, misalignment, non-overlap, and kernel FPU/context restrictions. Verify fallback behavior when SIMD/FPU use is unavailable.
5. For the exact same byte-plane permutation, compressed lengths and allocation decisions must be identical across backends. Any difference is a correctness failure, not a compression improvement.
6. Optionally compare alternate byte/bit-plane permutation layouts as explicitly offline experimental encodings. Record that each needs distinct codec metadata and cannot be selected under the existing `DELTA64_SHUF8` ID.
7. Report transform ns/page, inverse ns/page, cycles/byte where reliable, full encode/decode throughput, compressed-length distribution, M/N physical block classes, and end-to-end CPU cost. Do not promote based on isolated ns/page alone.

No physical media, module load, swap activation or memory-pressure experiment. Publish `agent3-evidence.md` and `agent3-results.json`; include reproducible harness source if created.

## Agent 4 — original compressed zswap transfer ownership and failure atomicity

Own the typed original-compressed transfer boundary. Use the pinned Linux source and the archived Round143 preliminary finding; independently finish the source audit without waiting for the outstanding Round143 closeout artifact. No production kernel C/H changes, no module activation, no device I/O.

1. Complete the source chain from zswap store/admission and pool/codec ownership through LRU selection, `zswap_writeback_entry`, xarray retirement, `zs_free`, lower swap BIO completion, swap slot reuse, swapin and decoder destruction.
2. Identify the earliest safe point to retain exact original compressed bytes and a decoder/pool-independent lease before zswap retires the entry.
3. Distinguish ordinary swapz RAW (uncompressed 4096-byte page) from the separately typed original-compressed representation. Never decode zswap bytes with swapz LZ4/delta64/SHUF8, and never recompress already-compressed zswap payloads.
4. Specify source and destination authority through write, read, GC, overwrite, swapoff and recovery. Lower failure must leave a recoverable source; destination publication follows definitive lower success; exactly one upper completion; decoder/source references survive until all reads/GC/pins drain.
5. Determine whether the existing typed-original import/admission/direct-handoff paths are live, disabled, test-only or unreachable from production. Do not infer activation from fixtures.
6. Include every original codec profile that can actually occur (including exact metadata/codec profile and version compatibility) and cross-ABI constraints.
7. Build a state machine, lifetime/ownership table, and race/failure matrix. Identify which invariants need real native evidence and which can be tested offline.

Preserve SWAPSPACE2 header/UUID and payload-only extent layout. No actual allocator-release credit from object counters or `zs_free()`. Publish `agent4-evidence.md` and `agent4-results.json`.

## Agent 5 — safe physical M/N admission and allocator-capacity gate

Own the minimal source-bound design for avoiding physically neutral compression. Start from Round143 Agent3 evidence and harness. No production gate is to be enabled in this round.

1. Define `N` as the raw 4KiB baseline blocks for the compressed candidate group and `M` as exact selected compressed extent blocks using supported 1/2/4 classes. Keep already-RAW and zero-elided pages outside the compressed-group comparison.
2. Distinguish payload extent blocks, actual lower-write blocks, allocator cursor movement, alignment/tail holes, abandoned reservations, GC debt and disjoint retained RAM costs. A 2-block write plus a one-block segment-tail hole is not a net capacity saving over a 3-block RAW placement.
3. Produce a side-effect-free planner result for the actual allocator cursor, read cap, segment boundary and destination role. Do not use a simulator-only 3/8/16-block geometry as production policy.
4. Prove a single representation-selection contract for foreground batched, non-bulk, verify, partial-run, FUA, ENOSPC/GC retry, uncertain lower-write rollback and GC survivor relocation.
5. Foreground may still own original BIO pages; GC has compressed bytes but no original BIO and may need a verified decode-to-existing-slot route. Do not assume one foreground-only fallback covers GC.
6. Add source-bound adversarial tests for M<N, M=N, mixed RAW/zero, alignment holes, segment edges, failed source recopy, lower partial completion, ENOSPC, FUA, recovery and GC repacking.
7. Deliver a minimal diff proposal and explicit ownership/error-path proof. If any path is unproven, keep the production change BLOCKED and explain the first unresolved path. No speculative universal gate.

Publish `agent5-evidence.md` and `agent5-results.json`.

## Agent 6 — swap extent/page-order shuffling study

Own offline investigation of what “swap extent shuffling” can and cannot improve. No production writer changes and no on-media format changes.

Evaluate two clearly separated hypotheses:

**A. Record/page-order permutation within a bounded write window**
- Compare original order with deterministic permutations: logical-page order, compressed-length buckets, locality/heat-aware grouping and seeded random permutations.
- Preserve logical-page identity and generation mapping exactly.
- Because compression is currently per-page, a pure record permutation must not change each page's compressed byte length. Any change in aggregate compressed bytes is a bug or a different transform.
- Measure whether grouping/order changes 1/2/4-block extent packing, extent count, actual lower-write blocks, allocator cursor movement, segment-tail holes, read coalescing/locality, metadata and CPU cost.
- Include mixed RAW/zero-elided pages, segment edges, overwrites, GC survivors and deterministic randomized windows.

**B. Cross-page byte/word interleave before compression**
- As a separate offline-only hypothesis, prototype a reversible transform that interleaves corresponding byte/word lanes from multiple pages before compression.
- Measure whether shared patterns across pages improve compression enough to reduce supported physical allocation classes.
- Account for group-level metadata, page-to-group mapping, partial group admission, independent readback, overwrite/GC, and failure atomicity.
- This is a new group codec, not a mere page permutation. Do not assign it the existing per-page codec ID and do not write it to production media.

For both, compare payload bytes with actual 4KiB block allocations and RAW baseline. Report `N`, `M`, extent classes, segment-tail waste, allocator cursor consumption, lower WRITE bytes/requests, read amplification/locality, encode/decode CPU and peak scratch RAM. A better ratio with unchanged physical block count is not a storage win. Publish `agent6-evidence.md`, `agent6-results.json` and any offline harness.

## Agent 7 — non-competing zswap↔swapz scheduling policy, including tmpfs

Own the cooperative scheduling and fairness policy. This lane is independent of Agent 6's byte-transfer proof; treat compressed handoff availability as a prerequisite, not as an assumption.

Design two concurrent lanes:

- **Cold stored-entry relief:** native MM/zswap remains the sole selector of eligible cold anonymous and shmem/tmpfs entries. A separately authorized typed original-compressed transfer may move those existing compressed bytes to swapz without recompression.
- **New-page fallback:** when zswap rejects a new page, the normal swap BIO reaches swapz, which may compress that full page using swapz's own codec. This path must not be mistaken for original-compressed handoff.

1. Trace native zswap shrinker second-chance/LRU, memcg and refault behavior; identify where native writeback can be paced without creating a competing shrinker.
2. Design bounded scheduling/backpressure for both lanes: per-memcg fairness, refault protection, coldness, foreground/read priority, queue depth, writeback permission, staging/pin/workspace caps, GC/read reserves and bounded completion.
3. Treat shmem/tmpfs carefully: identify which pages can actually be swapped, and exclude pinned/locked/unevictable/noswap or otherwise ineligible pages. Do not assume all tmpfs is reclaimable or that swapz should independently scan tmpfs.
4. Prevent reclaim loops and duplicate work: a page already selected/in-flight/read-hot must not be scheduled again; preserve native swap slot incarnation and ownership.
5. Provide deterministic event-driven scheduler simulation for pressure ramps, zswap full/rejection, cold anon/shmem mix, refault storms, one hot memcg vs many cold memcgs, swapz GC pressure, lower-I/O failure and read bursts.
6. Show fairness, progress, bounded memory, queue occupancy, read latency and net physical block savings. Simulated scheduling results are not native reclaim or physical evidence.
7. Define safe degradation: if typed handoff is unavailable or fails preflight, native zswap ordinary writeback continues; swapz only handles normal new-page BIOs. No wait/I/O/GC under MM serialization.

Publish `agent7-evidence.md` and `agent7-results.json`.

## Common rules and report contract

- All workers use the exact source baseline and the linked frozen manifests/packs. Local main only; no branches, PRs, forks, force pushes or worker remote-ref updates.
- Agent 1 is the only remote-main integrator. Worker immutable candidate commits are evidence references; report first, then stop.
- Do not run `make test`/`fast_test` as a qualification shortcut; follow `docs/testing_standards.md`. No privileged package mutation, device operations, swap activation, generated memory pressure, Linux build/boot/module load or physical-media experiment.
- No production code or on-media format changes in Round144. Test harnesses, offline models and minimal diff proposals only.
- Keep the objective on actual physical storage: `N × 4096 -> M × 4096`, strictly `M < N`, with supported classes and allocator tail costs. Compression ratio alone is not success.
- zswap and swapz are distinct codecs/algorithms; native MM selects cold pages; no competing shrinker.
- Consolidate and summarize results. Remove obsolete experimental code only after proving it is unreferenced and preserving required history/evidence; do not delete active code or historical audit records.
- Report under `docs/handoff/zswapz/round144/`: `agentN-evidence.md` and `agentN-results.json`. Include exact commit/tree, commands/exits, first failure, PASS/FAIL/BLOCKED/NOT_RUN, corpus seed, raw data hashes, compiler/ISA, CPU/affinity, allocation accounting, and limitations.
- Notify issue #262 with REPORT_READY or BLOCKED. No worker waits for another agent.

AUTH=0; Phase A BLOCKED; observation UNKNOWN; persistence UNPROVEN; ORDINARY; production experiments OFF; native/physical NO_GO.
