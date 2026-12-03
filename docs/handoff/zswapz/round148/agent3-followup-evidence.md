# Round148 Agent3 — follow-up ordered completion/RAW terminal fences

**Disposition: scoped host regression PASS; full Round148 Agent3 qualification remains BLOCKED.** This is an independent completion pass supplementing the previously published [fuller A3 joint-DM report](https://github.com/k1moradi/swapz/blob/b3c6531f8bd58ffe8c96f01c3f172aa3693e8e2e/docs/handoff/zswapz/round148/agent3-evidence.md), not a new experimental gate. AUTH=0, Phase A BLOCKED, UNKNOWN/UNPROVEN, ORDINARY, experiments OFF, native/physical NO_GO, watchdog **90 seconds** unchanged.

## Tested immutable source and boundaries

Frozen integrated parent `8dab1b201e6ba281f8d4938b9fbffae3d1dc614c`; frozen source-only tree `d37550c3af3adeca4c6acb293c9f2c2d1bc7e65b`; current production `src/kernel/dm-target.c` blob `6c464c26fec0c10119d658a012de8dcce121051e`. New immutable candidate `6204fee3a82f843840ead8c6a0172cf4358991cd` (parent above), tree `90e34aca6e5c6c8a1c518a5f03059cf2388dacb2`, exactly **one added test file**, zero production changes, no remote ref movement.

Test blob `feadca3ce56166154e17c1a94af3c2e914318fdb` exactly matches the tested local source. Source excerpts were fetched from the integrated parent and independently compared with the local bytes using unsigned FNV-1a 64-bit: `swapz_wait_raw_selected_preparation` 462 bytes / `342158c949caf3c3`, `swapz_finalize_all_inflight` 451 bytes / `04722d6485309db9`; the supplemental source-composed test also included exact `swapz_copy_bio` 1404 bytes / `668c54d069fa1fc0`. These are **function-body** comparisons, not claims that a locally reconstructed 779 KB DM file was materialized.

## Execution

Both GCC 14.2.0 and Clang 17.0.0 compiled the test under C23 with `-O1 -g -Wall -Wextra -Wpedantic -Werror -Wconversion -Wshadow -fsanitize=address,undefined -fno-sanitize-recover=all -fno-omit-frame-pointer`. Both compiles and both ASan/UBSan/leak test runs exited **0**, printing `ROUND148_A3_FIFO_FENCE_HOST_PASS`. Every command was bounded by the unchanged 90-second watchdog.

Selected RAW preparation: absent and unselected references return without waiting; a selected producer synchronizes before inspecting length; `-EIO`, `-ENOSPC` and `-ECANCELED` propagate, while successful completion returns 0. Selected actual `swapz_finalize_all_inflight` body: younger already-completed callbacks cannot overtake a pending head on the nonwait path; wait mode processes head first and retains the **first** error; a second drain cannot re-ACK completed work. The host finalizer is intentionally a mock; two slots exercise generic helper ordering, **not** authorized production concurrency beyond currently configured K=1.

Supplemental source-composed Python/C host fixture (archived in raw evidence) passed with both GCC/Clang ASan/UBSan: contiguous and fragmented 4 KiB copies, offset segments, four oversized/undersized/malformed tail lengths with destinations unchanged in *both* directions, late RAW result, first-error and ordered-drain fencing. Per compiler, 5/5 deterministic semantic mutants were rejected through assertions: malformed-tail check, late negative producer result, nonwait ordering, first-error election, stop-on-error. The first failed mutant-wrapper compiler log is archived; a second wrapper error was reproduced locally but is not part of this archive. Both were test-only corrections, not production edits or counted pass runs.

The earlier actual-source joint fixture already showed that the fixed R147 16-page/cap2 LZ4 witness has `M=7`; engine split quote `C:10->7`, while actual single-window DM `C=9`. Separate 11+5 DM flush changes which upper BIOs receive success before a suffix failure. This follow-up does **not** make a same-window alternate placement executable or certify physical savings.

## Scope, resource accounting, refusal

This follow-up used a synthetic local `main` containing exact selected original function bodies plus bounded host mocks, because full integrated Git checkout could not be cloned over DNS; it is **not** a full local main restore. The immutable GitHub candidate itself is correctly based on the integrated parent. No module `->map` invocation, real original upper-BIO lifetime, actual lower transport, allocator ENOSPC after committed prefix, concurrent producer race, independent reordered callbacks under a legally compiled depth >1, full R145–R147 rerun, complete 17-path reconstitution, W=1 rebuild or physical-device savings is newly qualified. Prior A3 reports' broader pass counts remain historical evidence, not rerun here.

No new retained production pages or per-page allocations; test uses two fixed mock slots, original 4096-byte copy scratch where applicable, no device access or lower submission. No proof of unused production code or safe production optimization; retain existing code, terminal checks, fail-first ACK behavior and the **refusal** of separate-window split as equivalent placement.

## Evidence integrity

[Raw archive](agent3-followup-raw-evidence.tar.gz) contains six files: independently archived C and Python source, exact commands, the first compiler failures and final GCC/Clang sanitizer outputs; archive SHA256 `6fc28039b0b33c75503760baf82a49390d76aaa40e1992196948688b2ec608b0`; archive Git blob `a2a980ccad0bb4b3190e1c0a85764790579264fc`. [Results](agent3-followup-results.json) and [SHA256 manifest](agent3-followup-manifest.json) accompany this report. Source diff is exactly the one newly added executable C fixture, no deleted source or edited runtime. Agent 1 retains sole remote-main integration authority.
