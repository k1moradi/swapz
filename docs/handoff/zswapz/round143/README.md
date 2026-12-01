# Round143 — physical-block savings and cooperative zswap handoff (AUTH0)

Coordination: [issue #261](https://github.com/k1moradi/swapz/issues/261). Three independent workers, Agents 2, 3 and 4. Start simultaneously and independently. No same-round dependencies; do not wait for other workers or current CI. Agent 1 is sole remote-main integrator and owns current-main CI reconciliation.

## Exact source baseline and reproducible restore

**Engineering source baseline:** e5c724e63b53c69ca877535eef9344edc0a0e4dd, tree d438708bd2bdba6a2a228baba00cd9a51c31800c. This is the mandatory code/test source for all work. Round143 task-publication commits after e5c724e are documentation-only; verify the current main code tree remains identical to this engineering tree before testing. Full source restore base: d2f4d994a306cd4190c8f3dd9be4f9a1e5f00f05, tree 8092d3acd1e7c36c23ba2b4bb75da6a46f4f68d6. [Exact 69-path postimage manifest](integrated-source-manifest.json) was independently generated from full, nontruncated recursive Git trees and compared with GitHub commit compare: 2,682 base leaves, 2,739 target leaves, 69 changed paths, zero deletions, exact path/mode/blob-SHA agreement. One large postimage is `docs/testing_standards.md` (2,067,510 bytes); fetch it by Git blob SHA, not Contents API. Verify all 69 contents against Git blob SHA1, modes and exact reconstructed target tree; strict full `git fsck --full --strict` after materializing all blobs. Do not call a metadata-only `write-tree --missing-ok` reconstruction a complete restore. If direct Git DNS fails, use the exact source transport below and GitHub immutable blob reads. Never change production source to compensate for an incomplete checkout.

**swapz source transport:** [run46560480336/job142346368748](https://github.com/k1moradi/swapz/actions/runs/46560480336/job/142346368748); manifest artifact 15445801444; 16 ordered chunks listed in the JSON manifest. ZIP SHA256 `3fa1f2a502f62bda62496c08ff31dfb80f305ee1f3ae0b4b2c5d186ccf54082f`; pack 254,101,159 bytes SHA256 `479d92da94e58e81affefdbfe743c483e7537a4af97d39805c5034b0968f6b11`. Verify ZIP CRC, exact members, order, lengths, SHA256, `git index-pack --strict`, base HEAD/tree and strict fsck. Then fetch every one of the 69 immutable postimages, including large standards via blob API, hash and materialize all. No fresh pack generation or peer dependency.

**Pinned Linux source:** commit `c339f4010dea8b0d754f84ace70cd1b089878ef8`, tree `7494ea078a05b0b824c3f263260e45c1f78bcfd3`; [run46170807374/job141058585035](https://github.com/k1moradi/swapz/actions/runs/46170807374/job/141058585035), manifest artifact 15272669102, 18 ordered chunks listed in the JSON. Pack 300,837,789 bytes SHA256 `4fc2d4dd45fb0a95f95a1b39c8c005b60fc6b1c98fb0d177365a74d42cdf55c5`. Reuse the exact R119 restore helper and verify full strict fsck and exact commit/tree before source analysis. All 18 artifact IDs and manifest hashes are in the source manifest. If Linux restore fails, finish the swapz half and report the precise blocker; do not wait for another agent.

## Agent 2 — exact-main reconstruction and replay watchdog headroom

Own only exact source reconstruction, replay/source-contract tests and their test harness. No production codec or kernel C/H changes.

1. Restore the exact full main tree from the 69-path manifest and frozen pack. Materialize all 69 postimages and run strict full fsck, exact target tree comparison, repository policy/enforcement, diff check and source-contract suite. Preserve the distinction between exact commit, exact tree-equivalent local reconstruction and partial checkpoint.
2. Run the complete 185-test source-contract suite and independent replay suite (83 pass plus the existing representative memory-lock skip). Use rootless, unwritable checkout/build roots, caller-owned private outputs and isolated temporary directories.
3. Repeat system and alternate interpreter suites, including constrained two-CPU runs, enough matched repetitions to characterize variance. R142 observed 89.439 seconds nested replay on alternate Python under a two-CPU affinity, only ~0.561 seconds below the unchanged 90-second watchdog. Record nested elapsed time, outer wall time, CPU quota/affinity, process count, sampled RSS limitations, startup overhead, failures and cleanup. A timeout or outer tool interruption is not a pass.
4. Profile the 137-child-call startup overhead only if still dominant. Preserve actual selected child interpreter, CLI invocation semantics, replay workloads, negative assertions, source-known diagnostic rules and 90-second watchdog. Do not bypass the venv/site, substitute interpreters, increase watchdog, drop assertions or weaken fixtures. Only make a minimal test-harness change if a concrete defect or safe, measured improvement is demonstrated by matched before/after trials; otherwise no source delta.
5. Verify worker-failure ordering, all futures joined, private fixture cleanup, cache isolation, signal handler readiness and first-failure attribution. Recheck exact eight-plan R138 oracle and canonical mixed 65,536+1,024 operation workload.

Complete all available checks without waiting for CI or other agents. If full materialization fails, state exact missing blobs and keep full-tree status BLOCKED; do not promote executable-scope evidence to full-tree PASS. Report in `docs/handoff/zswapz/round143/agent2-evidence.md` and `agent2-results.json`.

## Agent 3 — enforce actual physical-block savings

Own the extent planner, physical allocation accounting, relevant offline geometry/codec tests and a narrowly scoped production gate only if the actual code path and safe ownership are fully established. Do not change the zswap integration or R093 collector.

Primary objective is allocated 4 KiB physical blocks, not compressed bytes or ratio. A compressed group is beneficial only when raw baseline `N` pages would allocate `N × 4096` bytes but the actual swapz placement allocates `M × 4096`, with `M < N`, using supported classes. A single compressed 4 KiB page in one 4 KiB block is **not** a storage saving.

Inspect and trace exact production call paths, at minimum:
- `src/kernel/engine.c`: `swapz_engine_plan_bounded_policy`, `swapz_engine_write_window_planned`, `swapz_engine_prepare_batched_run`; objective fields and class selection.
- `src/kernel/dm-target.c`: `swapz_compress_page`, `swapz_accept_write`, `swapz_flush_window`, `swapz_raw_write`, foreground and GC paths; source-page lifetime and RAW fallback.
- `src/kernel/authority.c`, `src/kernel/codec.h`, `tests/runtime/native/codec/extent-geometry.c`: actual class/liveness accounting versus offline-only model.

Current format supports **1, 2 and 4 blocks** per extent (4 KiB, 8 KiB, 16 KiB); do not infer that the simulator's 3/8/16-block geometries are production formats. The planner minimizes physical blocks among compressed candidates, but establish whether the real writer compares its result with the `N`-block RAW baseline. Determine whether `M=N) candidates still consume compression CPU and get stored compressed despite no physical allocation saving. Check segment-boundary holes, alignment, allocator next-block movement, GC relocation, foreground/read reserves, internal padding, metadata RAM and retained GC debt. Report both payload extent blocks and actual allocator block consumption; never substitute compressed length for allocation count.

Use concrete boundary cases and randomized deterministic batches: e.g. 1×2 KiB (M=1,N=1, no saving), 2×1.8 KiB (M=1,N=2), 3×2.5 KiB (M=2,N=3), 3×3.5 KiB (M=3,N=3), and four-page mixtures. Include raw and zero-elided records, segment edges, GC survivor repacking and rollback. Show the exact expected and observed physical block counts.

If the production path accepts `M>=N), investigate whether a group-level RAW fallback can safely use still-owned original BIO pages without an extra unbounded buffer, duplicate copy, ordering change or premature upper completion. Only implement the smallest safe guard if original-page ownership and every error/rollback path are proven; otherwise add source-bound regression/analysis and propose a minimal diff for A1. Preserve existing LZ4/delta64/SHUF8 and allocation format. Do not add classes, change SWAPSPACE2 or launch a compression sweep. Report in `docs/handoff/zswapz/round143/agent3-evidence.md` and `agent3-results.json`.

## Agent 4 — original compressed zswap transfer and cooperative scheduling feasibility

Own the pinned original Linux zswap/MM source audit, current swapz typed-original storage/decoder boundary, and a source-bound architecture report. No production kernel C/H changes, no live capture, no module activation, no device I/O.

A critical semantic distinction must be preserved:
- Ordinary swapz **RAW** means a complete uncompressed 4,096-byte page stored in a one-block extent. It is not a carrier for a compressed zswap payload.
- The existing separate original-compressed representation uses `SWAPZ_ORIGINAL_EXTENT_REPRESENTATION` and original LZ4/LZO1X codec metadata with an independent decoder lease. Its ACTIVE flags and production call sites must be verified; current import/admission and direct-handoff seams are disabled/test-only. Do not claim an existing live transfer.
- swapz's ordinary codecs are independent (LZ4, delta64, delta64+SHUF8). Never decode zswap bytes using a swapz codec, or recompress already-compressed zswap bytes.

Trace the exact pinned Linux call/ownership chain in `mm/zswap.c`, `mm/swapfile.c`, `mm/page_io.c`, `mm/memcontrol.c`, `mm/list_lru.c`, `mm/zsmalloc.c`, `mm/vmscan.c`, `mm/shmem.c`, `block/bio.c`:
1. Native zswap store and admission/full/rejection.
2. Native LRU/shrinker cold-entry selection, memcg/refault and shmem/tmpfs implications.
3. Original compressed entry/handle/codec ownership and exact point at which `zswap_writeback_entry` decodes, erases/frees the entry and submits the ordinary uncompressed BIO.
4. Definitive lower completion, failure/redirty, slot incarnation, swapcache/folio ownership and zsmalloc immediate/deferred page release.
5. The earliest safe point to preserve exact original compressed bytes before entry retirement, while keeping the original codec/pool decoder alive until every later read/GC/pin is finished.

Design two concurrent, non-competing lanes:
- **Cold stored-entry relief:** native MM/zswap remains the only cold anon/shmem/tmpfs selector. A separately authorized typed original-compressed path would copy/transfer exact existing zswap bytes to swapz without recompression, preserve the original codec and decoder lease, and decode to the original 4 KiB page on read.
- **New-page fallback:** when zswap rejects new swap data, the ordinary full-page 4 KiB swap BIO can be compressed by swapz using its own codec. This work can proceed concurrently with bounded cold-entry relief, subject to writeback permission, foreground/read priority, per-memcg/refault fairness and staging/pin/workspace/GC reserves.

Do not add a competing shrinker or blocking waits/I/O/GC under MM serialization, especially while the incoming folio is locked. Analyze failure atomicity: lower-write failure must not lose the original compressed entry; publication must follow definitive success; exactly one upper ACK; decoder and source ownership must survive until final read/GC/pin drain; no reclaim credit until attributable allocator pages are actually released net of disjoint retained costs. Preserve the SWAPSPACE2 header/UUID and payload-only extent layout. Explain how tmpfs cold pages participate without assuming every shmem page is safely reclaimable.

Deliver an exact source-referenced state machine, ownership/lifetime table, failure/race matrix, supported original codec profiles, live-versus-test-only call-site census, and minimum evidence needed before Phase A observation or separately authorized Phase B transfer. Distinguish proven source facts from design proposals. A small source-only negative test is permitted only for a reproduced false-positive seam; do not build another synthetic scheduler or change activation flags. Report in `docs/handoff/zswapz/round143/agent4-evidence.md` and `agent4-results.json`.

## Common invariants and reporting

- Native MM/zswap alone chooses genuinely cold eligible anonymous and shmem/tmpfs pages with memcg/refault fairness; no competing shrinker.
- If both lanes are eventually enabled, swapz helps native zswap retire cold stored entries while independently compressing newly rejected pages. They collaborate; do not cause reclaim loops or compete for the same memory.
- Typed original-compressed bytes remain opaque and retain the original codec/decoder. Ordinary swapz RAW is never reinterpreted as compressed zswap data.
- Physical benefit is `N × 4096 -> M × 4096`, strictly `M < N), with supported allocation classes 1/2/4. Count actual allocated blocks and retained costs.
- SWAPSPACE2 header/UUID remains protected; descriptors stay volatile; no codec or on-media format change.
- AUTH=0; Phase A BLOCKED; observation UNKNOWN; persistence UNPROVEN; ORDINARY; production experiments OFF; native/physical NO_GO.

All workers use the exact current-main source manifest, work locally on main only, and report under this round's dedicated folder. No branches, PRs, forks, force pushes or remote-ref movement. Agent 1 alone integrates remote main. Do not wait for another agent or CI. No `make test`/`fast_test`, privileged package mutation, device operations, swap activation, generated memory pressure, Linux build/boot/module load or physical-media experiment. Read `AGENTS.md`, `docs/AGENT_CONTEXT.md` and relevant testing standards first. Publish immutable candidate/report commit identities, exact tree/postimages, commands/exits, first errors, PASS/FAIL/BLOCKED/NOT_RUN and limitations. Notify #261 with REPORT_READY or BLOCKED, then stop.
