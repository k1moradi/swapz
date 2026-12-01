# Round 143 — Agent 4 preliminary source finding (not final report)

**Status: IN_PROGRESS.** This note archives only the preliminary source finding supplied by Agent 4 and independently checked by Agent 1. It is not a substitute for the required final `agent4-evidence.md` / `agent4-results.json`, and does not close Agent 4's assignment.

## Pinned source identity

Linux commit `c339f4010dea8b0d754f84ace70cd1b089878ef8`.

- [`mm/zswap.c`, `zswap_writeback_entry()`](https://github.com/torvalds/linux/blob/c339f4010dea8b0d754f84ace70cd1b089878ef8/mm/zswap.c#L1005-L1094)
- [`mm/zswap.c`, `zswap_entry_free()`](https://github.com/torvalds/linux/blob/c339f4010dea8b0d754f84ace70cd1b089878ef8/mm/zswap.c#L766-L793)
- [`mm/page_io.c`, write completion and BIO submit](https://github.com/torvalds/linux/blob/c339f4010dea8b0d754f84ace70cd1b089878ef8/mm/page_io.c#L501-L620)
- [`mm/page_io.c`, `swap_write_submit()`](https://github.com/torvalds/linux/blob/c339f4010dea8b0d754f84ace70cd1b089878ef8/mm/page_io.c#L699-L712)

## Independently verified sequence

1. `zswap_writeback_entry()` obtains the swap device and allocates a locked swap-cache folio.
2. It validates that the current xarray slot still contains the exact entry pointer before dereferencing it. A stale/recycled slot is rejected.
3. It decompresses the zswap entry into the folio. A decompression failure follows the error path before xarray erase and entry free.
4. After successful decompression it erases the xarray entry, accounts `ZSWPWB`, and calls `zswap_entry_free(entry)`.
5. Only after freeing the original entry does it mark the folio up-to-date, drop the caller reference, call `__swap_writeout()`, and `swap_write_submit()`.
6. For block-backed swap, the asynchronous BIO completion callback calls `swap_write_end()`; on lower-write failure this marks the folio dirty and clears reclaim before ending writeback. It does not reconstruct the original compressed zswap entry.

`zswap_entry_free()` removes the entry from the zswap LRU, calls `zs_free()` for its handle, drops the pool reference, uncharges/puts the objcg and updates stored-page counters. These actions prove object/handle retirement and accounting changes, **not** attributable physical allocator-page release. No reclaim credit may be inferred from them.

## Architectural consequence

A direct transfer of the original compressed bytes cannot simply be inserted after ordinary `zswap_writeback_entry()` has retired the entry. The transfer must acquire an independent immutable payload/codec/decoder lifetime before retirement, and must define what remains authoritative if lower swapz write fails. A design that publishes the destination only after lower success still needs a recoverable source on failure; the current ordinary writeback path does not retain the old zswap entry for that purpose.

## Still unqualified

This preliminary note does not establish:
- the complete native LRU/shrinker selection and second-chance/refault/memcg behavior;
- pool-independent decoder lifetime and every zsmalloc deferred-release detail;
- swap-slot incarnation, swapoff, concurrent swapin/invalidation and exact completion races;
- shmem/tmpfs eligibility and fairness boundaries;
- the production versus test-only status of every swapz typed-original handoff seam;
- a complete state machine, ownership table, or lower-write failure matrix.

Agent 4 has been asked on [issue #261](https://github.com/k1moradi/swapz/issues/261) to publish the complete source-referenced report. Until then, status remains IN_PROGRESS.

AUTH=0; Phase A BLOCKED; observation UNKNOWN; persistence UNPROVEN; ORDINARY; production experiments OFF; native/physical NO_GO.
