# Round135 A2 — coherent direct MM batch source reservation (AUTH0)

**REPORT_READY** for [Round135 #253](https://github.com/k1moradi/swapz/issues/253#issuecomment-7287777340). Immutable [source candidate](https://github.com/k1moradi/swapz/commit/328403f7fc8b7f2747f24da31dea02e869ffad12), tree `baf4c3ffda0fb8b472f70f61c689fa85790b9675`, sole parent immutable task `4b9d6cad4d205e1df1f97500ff629fd7054f1ca3`. Unreferenced Git objects only; remote refs, main, branches, PRs and workflows were not moved or dispatched. Agent1 retains sole integration authority.

## Input and reproduction

Downloaded manifest artifact 15402504532 and all sixteen ordered parts from [transport run46472725232](https://github.com/k1moradi/swapz/actions/runs/46472725232), verified all ZIP CRCs/chunk names, sizes and SHA256, matching export/restore manifests and final 255667585-byte pack SHA256 `be895883dd25ebe581d392500d7719849fb8158eedd8b154fd6eb7ac88e1a228`. UID1000 strict index-pack/fsck PASS, 58375 reachable objects, clean sole local main restored at `aab4d623f9c0be47e834ed8166183e369cf46468` tree `e3183aef9563e8b603c9f8ae11b4a3f7cd56d8eb`. GitHub readback proved original frozen task blobs of credits header `e43a08b0f89264c88d86500b7b75a9c1da55a7bb`, existing C fixture `6d29b39c66c9969fa4248e64027d6c2429e2fcb8` and policy header `e93e8839b52658dc2372908ecd5507645bc0a2b0` byte-identical to independently restored local baseline.

Baseline rootless GCC14.2 and Clang17 strict `-std=c2x` ASan/UBSan each PASS existing 860 + 662 + 1628 + 186 = 3336 credit checks. Added just the two directed pre-fix reproductions first: on either compiler, `refuse_batch` fails at original `FAIL line 415: !swapz_credit_reserve_batch(...)` (exit 1) because a conflicting losing `memcg_limit=31` versus winning `32` still reserves. With this fixed temporarily, losing `generation=0` previously also reserves and fails the same negative expectation. Neither failure proves native misuse; the gap is dormant direct-reservation caller-boundary hardening.

## Source changes

`src/kernel/zswap-reclaim-credits.h` (+46/-12): one shared `swapz_credit_validate_batch_sources` reused by capture and direct reservation. Validate every entry's nonzero source identity/generation/memcg/pin, globally unique identities/pins (including nonwinner-nonwinner and excluded aliases), and fieldwise same-memcg group `used/limit/fair_limit/peer_memcg_waiting` on all entries before batch policy selection/inspection. Capture calls the helper before its existing inspect loop with a null not-yet-populated snapshots argument, so it gains **no** MM callback. The direct entry validates count 1–32 before array access and no longer redundantly loops aliases of just the selected winner. Existing sorted 3 × 32 byte-index buffers, binary group lookup, one existing selected live inspect and one existing ledger walk, no heap or persistent fields. Arrays remain immutable under the same serialized owner; no concurrent mutation/reentry, I/O, allocation, GC or reclaim permitted. Policy selection, scalar precedence, native order, cancellation, completion, settlement and shutdown unchanged.

`tests/tools/zswap-reclaim-credits-test.c` (+183/-0): 209 new directed checks per compiler after the unchanged 3336. Covers both original positive-reservation bugs, each nonzero field of losing and winning source, excluded invalid identities, winner/nonwinner and nonwinner/nonwinner aliases, same-memcg contradictory usage, limit, fair limit and peer demand, distinct valid memcg limits/fair shares and costs/refault/eligibility, protected ordinary/read reserves, foreground read pending, competing memcg fairness, and count32 success/count33 fail. Every malformed input checks **zero** inspection, unchanged owner/output and no proof/settle/pin transfer; successful reserve asserts only one winner inspection and cancels. No fixture deletion or witness rewrite.

`docs/testing_standards.md` (+4/-0) meaningful Round135 A2 append on exact task parent `3ff8b7d36274edf8ff9983233a8faa7628cdfcbb`, postimage `873af8b07b7e223a76359f1c2e01719139935716`; complete prior text preserved.

Published postimage SHA checks against actual compiled local files: header `6a81d025c4c69775b3aff7704c255e7dfc62cf0b`; fixture `0a6d3f7764f7297c2a88e992b7ecd3d68e15e821`. Github-created immutable source commit directly uses the **exact task tree** as base; no remote refs changed.

## Actual rootless receipts

Under UID1000, on sole clean local `main` with local source test commit `f8e6a57f61e7756d63d5ddd7eb5e4d38267ae8a1` (parent `aab4d623f9c0be47e834ed8166183e369cf46468`), GCC14.2 and Clang17 compiled each actual test with `-std=c2x -O2 -g -Wall -Wextra -Werror -Wpedantic -Wconversion -Wsign-conversion -Wshadow -Wstrict-prototypes -fsanitize=address,undefined -fno-sanitize-recover=all -fno-omit-frame-pointer -fno-pie -no-pie`; ran with `ASAN_OPTIONS=detect_leaks=1 UBSAN_OPTIONS=halt_on_error=1`. Every command exited 0 after final source commit.

| Executed gate | GCC14.2 | Clang17 |
|---|---:|---:|
| Original credit checks | 3336 PASS | 3336 PASS |
| New direct source checks | 209 PASS | 209 PASS |
| Credit total | **3545 PASS** | **3545 PASS** |
| Scalar policy assertions | 52089 PASS | 52089 PASS |
| Batch-policy assertions | 446 PASS | 446 PASS |
| Strict compiler + ASan/UBSan/LSan | PASS | PASS |

Existing exact outputs preserved: `PASS checks=860 owner=3192 slot=96 peer=8 token=24 snapshot=320`; `PASS batch_credit_checks=662 total_checks=1522 batch_limit=32 ledger_slots=32 peers=8 reservation=32`; `PASS capture_checks=1628 total_checks=3150 max_capture=32 ledger_slots=32`; `PASS batch_shared_checks=186 total_checks=3336`. New exact output `PASS direct_source_checks=209 total_checks=3545`. Policy exact outputs `assertions=52089`, `batch_assertions=446`, `max_examined=32`. **Total actual assertions 112160** across both compiler suites, no first runtime/sanitizer error.

Ran `python3 -B tests/runtime/native/repository-policy-test.py --enforce` (exit 0) and `python3 -B tests/runtime/native/repository-policy-test.py` (18/18 PASS, exit 0) with local exact `GITHUB_SHA`, `SWAPZ_PUSH_BEFORE_SHA`, `GITHUB_REF=refs/heads/main`, `GITHUB_EVENT_NAME=push`; `git diff --check HEAD^ HEAD` PASS; clean tracked and untracked git status PASS. Initial policy invocation without `GITHUB_SHA` failed checkout matching and was corrected, not a source regression.

Compiler `-O2 -fstack-usage` standalone non-inline direct-reserve wrapper: GCC 528B before / **624B** after (+96B), Clang 488B before / **568B** after (+80B). Undefined symbols census from both original/current wrappers: no `malloc/calloc/realloc/free/aligned_alloc/operator new`; owner/slot/token and snapshot sizes unchanged. No second ledger walk, batch buffer or persistent allocation.

## Frozen-tree and execution distinction

The task's modified C inputs and policy header are exact baseline blobs, so the tested local postimages are **byte-identical** to all source and fixture objects in the immutable task-parent candidate. The local physical checkout stayed on its verified restored baseline ancestry and was committed on sole local main; its older active documentation tree is **not** the exact full Round135 task tree. Local repository-policy PASS therefore qualifies the local source commit, not a full materialized checkout or hosted CI of the published task-parent commit. The published GitHub candidate itself is exactly parented to the immutable task; its standards prefix is fetched from the task blob, not reconstituted from the older local standards. Agent1 must perform exact integrated checkout/policy/CI verification. No unchecked full-tree claim.

AUTH=0, Phase A BLOCKED, observation UNKNOWN, persistence UNPROVEN, ORDINARY, experiments OFF, native/physical NO_GO. No kernel compilation, module load, VM, swap I/O, pressure, actual MM source/lease authority, allocator release, hosted dispatch, native or physical test. Publication is not execution.
