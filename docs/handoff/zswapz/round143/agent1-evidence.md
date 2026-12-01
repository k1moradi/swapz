# Round 143 — Agent 1 integration review

## Disposition

**Evidence-only integration completed.** Agent 2 and Agent 3 reports are now part of main. Agent 4's preliminary source finding is archived separately and remains IN_PROGRESS; its full report is outstanding. No production kernel, codec, allocator, on-media format, swap writer, or activation code was changed. The first harness publication under `docs/handoff/` was rejected by the repository source-placement policy; the file is now under `tests/runtime/native/`, and `docs/testing_standards.md` records its offline-only scope in the same commit. Corrected-head repository-policy job 142922431381 on run 46725561619 passed.

- Engineering baseline: `e5c724e63b53c69ca877535eef9344edc0a0e4dd`, tree `d438708bd2bdba6a2a228baba00cd9a51c31800c`.
- Previous main: `7374d9fa968affcabbe9ac3266d73e1eb0645e94`, tree `12a19551551170120e900895529eaab94d8b0f4a`.
- Round 143 CI on previous main completed successfully; see exact run/job evidence below.
- Worker evidence candidates were immutable commit objects only. Agent 1 copied their verified final blobs into the single main branch; no worker branch or PR was created.

## Exact-main hosted qualification — PASS

All four workflow runs on `7374d9fa968affcabbe9ac3266d73e1eb0645e94` completed successfully:

| Workflow | Run | Result |
|---|---:|---|
| Experimental swapz production C qualification | [46699194087](https://github.com/k1moradi/swapz/actions/runs/46699194087) | x86_64 and ARM64 exact-C, x86_64/ARM64 compile-only all PASS |
| Existing R048 pinned original-DM source audit | [46699194009](https://github.com/k1moradi/swapz/actions/runs/46699194009) | PASS |
| Native kernel-C project-goal regressions | [46699193989](https://github.com/k1moradi/swapz/actions/runs/46699193989) | Make interface, 185-test rootless source-contract, lifecycle, policy, readiness, native-rootless and exact-SHA aggregate all PASS |
| Systemd/package rootless | [46699193973](https://github.com/k1moradi/swapz/actions/runs/46699193973) | PASS |

The R048 job log contains the exact required marker:
`PASS original_accounting_boundaries=16 hostile_source_mutants=73 SOURCE_ONLY AUTH=0 PHASE_A=BLOCKED actual_allocator_release=UNMEASURED`.

The rootless source-contract job reports `Ran 185 tests in 29.215s`. The x86_64 and ARM64 exact-C jobs also passed 185/185 in the earlier exact-engineering-source run 46697658856 (23.179s and 22.653s). These hosted runs do not replace Agent 2's requested local full-tree reconstruction and repeated replay timing.

## Agent 2 — accepted evidence; qualification remains BLOCKED

The frozen 16-chunk source pack passed ZIP CRC/size/SHA checks, strict index-pack and strict fsck at the exact restore base. Remote non-truncated GitHub trees and the 69-path manifest agree exactly, with no deletions or mismatches. Direct Git transport failed DNS resolution, so none of the 69 target postimages was materialized locally.

Consequently R143 local 185-test suite, independent replay, alternate-interpreter and constrained two-CPU repeats were NOT RUN. Do not count hosted 185-test results as local replay timing. The historical R142 89.439s alternate/two-CPU replay is a comparator only, not R143 evidence. No watchdog or assertions were changed.

- [Agent 2 evidence](agent2-evidence.md)
- [Agent 2 results](agent2-results.json)
- Immutable candidate: [8fc339ec](https://github.com/k1moradi/swapz/commit/8fc339ec072b4e689767efc3010544174031894b), parent `7374d9fa968affcabbe9ac3266d73e1eb0645e94`.

## Agent 3 — offline physical-block evidence accepted; production gate BLOCKED

The exact production planner chooses supported 1/2/4-block extents and minimizes extent blocks, but it does not compare the compressed plan with the RAW baseline. It accepts neutral `M=N` compressed plans.

The source-bound engine/authority harness used the actual production C planner and allocator with a bounded RAM lower-write callback. Six boundary cases passed. A deterministic 128-batch corpus produced 110 strict-saving groups, 18 neutral groups, and no invalid/expanding plans. At the segment boundary, a group writing two extent blocks also consumed one tail-hole block: allocator cursor movement was three blocks, equal to the three-block RAW baseline. Thus extent writes and net allocator-capacity savings differ.

No universal production fallback was safe to land: foreground recopy/metadata rewrite, non-bulk/verify writer support, GC decode-to-slot, partial runs, ENOSPC/GC retry, FUA, and uncertain-write rollback all require a single proven representation-selection contract. GC has no original BIO. Agent 3 correctly withheld the production gate.

Offline test disposition:
- GCC codec suite and GC suite PASS.
- Clang complete mapping suite PASS (400 deterministic windows / 13,279 records and mixed churn/fault profiles).
- GCC mapping suite BLOCKED by the existing `-Werror=format-overflow` at `write-verification.c:623:33`; no warning suppression.
- ASan/UBSan production-engine/authority RAM harness PASS.
- No physical device, loaded module, swap activation or physical-media evidence.

- [Agent 3 evidence](agent3-evidence.md)
- [Agent 3 results](agent3-results.json)
- [Reproducible RAM harness](../../../../tests/runtime/native/round143-physical-blocks-test.c)
- Immutable evidence chain: [34cbbba](https://github.com/k1moradi/swapz/commit/34cbbba056acb7a061a908369852d175f5b27df2) then [aedcd54](https://github.com/k1moradi/swapz/commit/aedcd54e241ac6157562c70027cbdb7fc6498b30); both are based on `7374d9fa968affcabbe9ac3266d73e1eb0645e94`.

## Agent 4 — preliminary source finding only; final report requested

At pinned Linux commit `c339f4010dea8b0d754f84ace70cd1b089878ef8`, `zswap_writeback_entry()` validates the current xarray entry, decompresses it into the locked swap-cache folio, then erases the entry and calls `zswap_entry_free()` **before** `__swap_writeout()` and `swap_write_submit()`. The later block BIO completion can mark the folio dirty on failure; it does not restore the original compressed zswap entry. `zswap_entry_free()` calls `zs_free()`, drops pool/objcg references and changes counters, but this is not proof of physical allocator-page release.

This makes independent source/codec/decoder ownership before entry retirement and recoverable failure semantics central to any typed compressed handoff. The native selector, memcg/refault policy, tmpfs, deferred zsmalloc release, slot-incarnation races, live-vs-test-only seams and complete failure matrix are not yet qualified. Agent 4 was explicitly asked to complete the final source-referenced report on issue #261.

- [Preliminary evidence (Agent 1 archive)](agent4-preliminary-evidence.md)
- [Preliminary machine-readable status](agent4-preliminary-results.json)
- [Pinned Linux zswap source](https://github.com/torvalds/linux/blob/c339f4010dea8b0d754f84ace70cd1b089878ef8/mm/zswap.c#L1005-L1094)
- [Pinned Linux swap BIO completion source](https://github.com/torvalds/linux/blob/c339f4010dea8b0d754f84ace70cd1b089878ef8/mm/page_io.c#L501-L620)

## Integration and next decision

Only evidence/report files and the canonical context summary were integrated. Worker implementation candidates were not merged because no production source change was proposed or proven safe. Main remains the sole branch; no pull requests.

The next engineering priorities are:
1. establish the M/N plus allocator-tail-aware gate across foreground and GC before production enforcement;
2. measure SIMD byte-plane shuffle performance (the current source already has scalar, SSE2, AVX2, AVX512 and NEON byte-shuffle backends; qualification tests exactness but does not separately time each shuffle backend);
3. measure page/record ordering and cross-page/extent shuffling without changing on-media semantics;
4. complete the original compressed zswap ownership and non-competing scheduling design, including shmem/tmpfs;
5. finish exact local target-tree reconstruction and repeated replay qualification.

AUTH=0; Phase A BLOCKED; observation UNKNOWN; persistence UNPROVEN; ORDINARY; production experiments OFF; native/physical NO_GO.
