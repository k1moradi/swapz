# R129 A3 follow-up — verifier hardening, exact C qualification preserved

**REPORT_READY — unchanged C host qualification; additional verifier-only checks PASS.** This candidate replaces [the original R129 candidate](https://github.com/k1moradi/swapz/commit/c996e1ad03d45eec69f66fb6a4ab14dfa83d9b55) as a single main-based commit, not a child of it. Its implementation tree before report files is `58d981fc7f123e9d148622d24d459577e9477c82`; same task parent `92ceed78a1b42f99992461cd865e25f4a768ca48`. A1 may select the prior candidate if choosing the original fully executed runner; do not integrate both. The compiled C/header/fixture blobs, compiler flags and generated RAW/size probes are byte-identical to the initial R129 candidate. The prior full C run (8,549 assertions per compiler plus guard-off RAW) is still evidence for those exact inputs and original runner, **not a claim the changed runner has executed the full C suite**.

## Follow-up actual implementation and tests

The prior new runner accepted any zero-exit child, even an absent or incorrect semantic marker; an unbounded child could hang; arbitrary child diagnostics were printed. The changed runner checks the exact pinned 8,549-check marker, the RAW/map and size probes' semantic formats, and silent stderr. It retains the first child failure, preserves original nonzero status (signal -> conventional 128+signal; timeout ->124), bounds each compiler/test to 120 seconds and kills only its private child session/process group. No shell or host/device activity. Only known file/line/column, safe stage and status appear in failure console; exact raw stdout/stderr are retained in a mode-0700 private directory, mode-0600 logs. Missing/mismatched inputs fail before any compiler. No new C behavior, no new dependency.

Exact revised runner `64ca5a1914562ad33e8025f7b27820089b1f936d`, SHA256 `c5462986c5f8d784a38f75679e8773d2fdd2f6a69bbfa54b821e63819a6e25a0`; Python 3.13.5. Actual rootless `python -B round129-packed-authority-verify.py --self-test` exit 0: `PASS verifier_self_test checks=24 (not C qualification)`. Real subprocess negative controls include empty/wrong/extra success marker, malformed RAW/map/size, nonzero semantic exit77, stderr on zero-exit, missing executable, signal, timeout and a timeout of a child spawning its own 5s child (0.2s timeout, assertion elapsed <3s). Log modes and exact bytes tested. Two separate CLI tests for absent and wrong authority.c: each exit1, no compiler invocation, correct first-cause label, no absolute path in stderr, private logs retained. Two actual GCC/Clang negative syntax-only compilations of a one-line `#error` in raw.c: both exit1, safe known source location and private diagnostic verified. These are verifier controls, not C-source mutation tests. Initial 22-check intermediate self-test is not counted again. Full changed-runner C execution NOT_RUN: local Git DNS remains blocked (git ls-remote exit128), prior reconstructed work directory not retained; avoid unchanged full-source rerun. The previous original runner's exact full C evidence is below.

## Integration dependency audit (read-only)

Scanned eight selected frozen verifier files and four workflow files. This is a targeted census, not a complete repository dependency audit. Exact C postimages are unchanged from the original candidate. **Three current-source verifiers have stale pins if A1 integrates the A3 source; two historical runners have frozen archive pins that must remain untouched.** No A11/A15/A16-owned files edited.

| Current verifier (tests/tools/) | Old current pin lines | Integration action |
|---|---|---|
| `round088-original-storage-verify.py` | 33, 34, 36, 37 | PINS = HISTORICAL_PINS | current inputs; update only four current pins |
| `round089-shared-original-storage-verify.py` | 16, 17, 19, 20 | current PINS; all 19 anchors unique |
| `round092-shared-storage-value-verify.py` | 19, 20, 30, 31 | current PINS; all 13 anchors unique; model verifier hash changes propagate |

All 19 R089 and 13 R092 exact literal mutation anchors occur once in candidate source (32/32); static uniqueness only, no historical rerun or claimed semantic kills. R095 and R096 stage `git archive FREEZE src/kernel`; leave their FROZEN maps intact. They also pin the current R092 model verifier and execute its preflight. Reconcile dependent MODEL hash after any reviewed current-pin changes, not historical hashes. R096 requires the exact 1,856,114-byte historical standards prefix. Documentation consolidation needs a deliberately reviewed immutable-history binding preserving this evidence; never simply weaken the check. Exact frozen verifier/workflow IDs and lines are in JSON. No peer input/wait.

Within lane removed no additional tracked paths; replace the prior runner/report rather than duplicate files. Testing standards append-only `ca5c0d24755e6875964225d9e29dfca667c11e7f` -> `d6ab251215cf45b1b74c29edcc47774eed0d11ff`. A10 lease untouched. No branch, PR, fork, force, CI dispatch or main write. AUTH=0, Phase A BLOCKED, experimental OFF, native/physical NO_GO.

---

## Original R129 full C qualification (unchanged inputs, historical exact runner)

# Round129 Agent 3 — full-source packed qualification

**REPORT_READY — dormant host scope only. AUTH=0; Phase A BLOCKED; experimental OFF; native/physical NO_GO.**

Authoritative [ROUND_OPEN](https://github.com/k1moradi/swapz/issues/247#issuecomment-7259504048); [assignment](https://github.com/k1moradi/swapz/blob/92ceed78a1b42f99992461cd865e25f4a768ca48/docs/handoff/zswapz/round129/agent3-packed-qualification-p1.md). Frozen source `3f09c7fc3a43e34461ea178b513168d1487dfdf6` (tree `f6c1b4cd5e26af6c175909c683745a6a687e9922`); exact immutable task parent `92ceed78a1b42f99992461cd865e25f4a768ca48` (tree `6f5c01910ce7d692b4e76cf3b2b4f90adc06bd68`). Tested implementation tree before these two evidence files: `628b426a99725631e7fdbc6aa32d5166d3cace62`. Final candidate and final tree are identified in the #247 delivery comment to avoid self-referential hashes. No main movement by A3; no branch, PR, fork or force. A10 retains sole lease; no same-round peer inputs.

## What changed

The initial held R128 candidate `ddc62074bd4a0d58b0912e8b55eb6b1d54a8a83b` and its own prior follow-up `185fd9dbb24b8008c7463c321f1a38a730812bda` were reviewed. I selected the latter's already reported A3-only fixes (not its report tree) as the starting source on the new task base; this is a deliberate selection, not a merge or same-round peer dependency. Frozen authority/storage preimages were unchanged. Full baseline actually compiled and ran against the complete four translation units, 4,192 assertions per compiler. R129 then modified the actual authority and shared storage, and expanded the integration fixture:

- Replace destination-plus-per-predecessor repeated whole-map traversals with one reference-set proof per phase, bounded by the destination plus eight predecessor counters. Validate typed ownership and geometry during the traversal; an ordinary overlapping map fails closed. Deduplicate shared predecessors; count each old extent exactly. No new persistent map or scan on ordinary guard-off route.
- Compare the exact canonical active packed transaction bytes before issue, cancellation or finish, including fields unused by ordinary matching. Canonical staged transaction is zero-initialized and copied into active snapshot.
- Fence packed shared-adapter callback reentry before decoder acquisition until all finish/error/cancel/release callbacks return. Reentry via shared ready APIs fails with EINVAL. This is not a lock or permission for direct authority/state mutation; the same ordered owner and nonmutating callback contract still applies.
- Extend full fixture for wrong/duplicate handles, lost/oversized/positive-error write receipts, failed/positive flush, lost/short/corrupt reads and untouched caller outputs, read pin and close debt, ordinary RAW verification, dedicated credit replay, and replacement of distinct dedicated predecessors including overlapping ordinary-map refusal. Existing packed 2–8, mixed labels, stale generation, duplicate identity/slot/page, no decoder, capacity, padding/CRC, cancellation, old pins and atomic-publication callback assertions remain.

## Transfer and exact executed tests

First actual obstacle: `git ls-remote https://github.com/k1moradi/swapz.git refs/heads/main` exit 128, DNS resolution failed for github.com. Direct raw transfer was unavailable. Connector reversible dictionary/LZ-Huffman transport recovered the complete six files, 282538 bytes, from 42929 compressed bytes (57240 base64 characters, 12 checked chunks). Unreferenced encoded object `d70986700245dc5b3bfaea53af0b857fcbfbbd4a`; seed 124073 bytes SHA256 `616119e92399ef9fd6c81c85749ca379ee6f4e45369c9632c425414fb138b6e9`. Previous extracted material was dictionary data only, **not compiled**. The six reconstructed full-file Git hashes matched the prior candidate/frozen header exactly. Complete frozen codec and extent C/H verified independently. No network checkout or extracted model claimed. No transport files are tracked in the candidate. Initial baseline plus changed-source tests executed locally; no kernel workflow rerun.

Exact tested runner `python round129-packed-authority-verify.py --source-dir . --fixture round128-packed-authority.c` in the reconstructed flat source directory, exit 0. Repository reproduction: `python3 tests/tools/round129-packed-authority-verify.py`. The runner validates Git blob hashes and prints SHA256 for all ten actual inputs, copies them to a temporary directory and invokes both compilers on complete authority.c, zswap-original-storage.c, zswap-original-extent.c and codec.c plus integration fixture. Flags: `-std=c2x -O1 -g -Wall -Wextra -Werror -fsanitize=address,undefined -fno-omit-frame-pointer -fno-pie -no-pie '-Dcurrent=get_current()' -fstack-usage`; five guards in JSON/runner; ASAN_OPTIONS=detect_leaks=1, UBSAN_OPTIONS=halt_on_error=1. Guard-off builds omit all five feature guards and execute a real RAW stage/finish/verify/discard test. Both compiler builds and runs exit 0. No sanitizer diagnostics. No hosted CI run/job ID exists for A3; not a hosted or kernel build.

| Actual test | GCC 14.2.0 | Clang 17.0.0 |
|---|---:|---:|
| First full integration (own R128 follow-up source) | 4192 / 0 | 4192 / 0 |
| Final full integration | 8549 / 0 | 8549 / 0 |
| Guard-off ordinary RAW | PASS / 0 | PASS / 0 |
| Host sizes probe | PASS / 0 | PASS / 0 |

Final 17,098 assertions (including byte-wise checks, not distinct scenarios); the baseline is reported separately, not added to final qualification. Exact stdout: `PASS packed_authority checks=8549`, `map=20 authority=3496 owner=1888 storage=15696`, `PASS guard_off_RAW map=20 authority=3472`, and terminal `PASS round129 full-source host qualification (not native or physical)`. All final source inputs:

| Path | Git blob | SHA256 |
|---|---|---|
| `src/kernel/authority.c` | `9d69fd7b7982d487a95426a5efb4b9c91ad18213` | `60414a6570ad9b73dff802a174f965e76eea224a3a6b756d7aa11145693947d5` |
| `src/kernel/authority.h` | `a9d3250b40a41cfe1df895570d0dba146a9450b6` | `7c2a436faf5451820e56421a0d54b39521906fd89f7edf9cad8e59f3a531641a` |
| `src/kernel/zswap-original-storage.c` | `cea91dda9c7810858292bd82e11f87354c79872a` | `1202be469f89ecc6f84715b1af8d691b37c50e7ce45d618ea237562c20374a7d` |
| `src/kernel/zswap-original-storage.h` | `b84f033abf2518399d025c8941302917018892d8` | `5dc54fb7ad0b1ced827bf5c8627fd6f10dbd590c488e6407cf5b25cbd8404607` |
| `src/kernel/zswap-original-extent.c` | `533c7d29cafd34b8a1019a2ac2cc7805a081cf9d` | `5cfd25f5cec0e9ebed5d6d1fe70fd0f4212e1d31d6a3d821dfc880203e64924e` |
| `src/kernel/zswap-original-extent.h` | `5664e6078f7186a7791ea16764f770b8f67d6626` | `4c6a5e4253bc141866a5a2d98fce27a6cc21876b6df8bbfa68b3e13b07d83dae` |
| `src/kernel/codec.c` | `d920dcaac6f2b7de1334d4133770bd649719c66d` | `9e13a5053459856c304191f702a6ce418b2e96a507ac6942ef26ab880b691b3a` |
| `src/kernel/codec.h` | `e89d316b9cf49f82df0b77648c1be1731607987d` | `123f8d5dfb496659c4e5dbac297e835ea2c9b06af5587877e4ba3c813be6710d` |
| `src/kernel/gc-cost.h` | `2d317f1274ef36bdde157ff72acc26a9f7ae1e0e` | `6dff471f91a4d27ee5b5f81c88758fbdcdf5c0e15241dd7b4c5ae57c237fdb7c` |
| `tests/runtime/native/fixtures/round128-packed-authority.c` | `6c0a10faeb21d18047ef734a8e36cdae32bdba2e` | `e1f3997f32bcee32c47ae6f41a8d9d01c69818d7084253f6fdaa019a1ed7d936` |

Runner Git blob `19b9be7d3fc789c8680efc1bfd64c8c9422d971b`, SHA256 `0119f9269b0ad8816aef68df93e50ecc3c6e6eada7caeb10f96395cbc47e8641`. Testing standards append-only from `b69d23cb563409b1509b06168c01d57487ba567e` to `ca5c0d24755e6875964225d9e29dfca667c11e7f`.

## Boundaries, costs and cleanup

Three primary-map passes for a successful packed storage write (preflight, stage preflight, finish), each at most logical_pages entries and nine target comparisons per valid entry; prior one pass per distinct predecessor plus destination per phase. Still O(logical_pages), explicitly dormant; no production reclaim/hot path. Actual host ABI map=20B, guarded authority=3496B versus 3472B guard-off, packed shared owner=1888B, shared storage including owner/buffers=15696B. GCC ASan/UBSan -fstack-usage reports per-frame reference-set=160B, packed-record proof=432B, finish=560B, write=1520B dynamic bounded. Clang did not emit selected stack lines in this link invocation. These are not cumulative kernel stack bounds; no benchmark or net RAM-release claim.

Issued failure quarantines a block without publishing; never-issued exact tail cancellation reuses only physical tail, not sequence. Decoder puts follow publication, retired pin debts persist until put. Lower callbacks are RAM fixtures, and an adapter that falsely reports a successful full write and durable flush cannot be detected by this interface; truthful completion is a required contract. No native source-debt release, real ACK, or native decode ownership verified. Packed profile refuses rotation, GC, optional accounting/sequence sidecars, ordinary predecessors, compound discard and external TRIM; no active target/Kbuild modifications. No actual kernel/device execution. Full repository CI and kernel stack/link qualification remain separate.

Within assigned ownership consolidated redundant reference-proof traversals and carried only the actual integration fixture and focused runner; prior extracted fixture/report duplicates stay in immutable history, not the candidate. No tracked file deletions claimed: no dependency-audited abandoned file established in assigned authority/storage scope. Preserve active/historical dependencies, broader cleanup owned by A15/A16; standards appended, not overwritten. A1 should integrate exact tested source and reconcile downstream current-source pins. This report is readiness for host-scope integration review, not runtime authorization.
