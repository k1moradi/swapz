# Round 136 — Agent 2 P0 held-ledger alias validation: BLOCKED (completed scoped qualification)

**Scope and gate:** AUTH=0; Phase A BLOCKED; UNKNOWN; persistence UNPROVEN; ORDINARY; experiments OFF; native/physical NO_GO. No owner test, hosted CI dispatch, privileged/native/physical operations, branch/PR/fork/worktree, or remote ref movement. Agent 1 exclusively reconciles/integrates on main. This is a candidate for review, **not** acceptance.

## Frozen identity and immutable deliverables

[ROUND_OPEN](https://github.com/k1moradi/swapz/issues/254#issuecomment-7290745696); frozen task parent `f1ea21807605ba8016d68ce98bb113b38717e9a4`, tree `3c215a90e1b384047f623e5bc83e5233721d0387`. New [detached source candidate](https://github.com/k1moradi/swapz/commit/835ddeb98673a5ccd63b6109f76fae7b8d845c1a), tree `2173332a3ccd16030ad0c5d7cdc2fa83c2fd73d8`, sole parent frozen task, verified with GitHub commit and four file readbacks. Remote main independently verified unchanged at frozen task immediately before reporting. Candidate modifies only:

- `src/kernel/zswap-reclaim-credits.h` blob `385b1c3fb2154079582061d80e4b0e9357fd6beb` (same exact tested byte postimage as earlier object-only [partial candidate](https://github.com/k1moradi/swapz/commit/9b7e7bbad76fdafbaa98aa65293dbe6205698c2a)).
- `tests/tools/zswap-reclaim-credits-test.c` blob `d4a0014710c6ee84573ad25e7d371dbeea247917` (same tested postimage, expanded state/boundary matrix).
- Append-only `docs/coding_standards.md` blob `5b279d76f382b6d3cc9dd548cf4eef3fa5884517`; original frozen prefix blob `48015dfd4b37bbad7982cf9cea7b25dbec8c3413`.
- Append-only `docs/testing_standards.md` blob `8f55a36ba90a42b4094b008a8ad45aadfc209edc`; original frozen prefix blob `507bff795e5d68a7c0f42bfcfc987d749d8f7e94`, complete 2,053,099-byte prefix checked byte-for-byte.

The source candidate is a detached Git commit object, **not** a local tested frozen-parent checkout and not an update to any remote ref. Local checkout remains on sole branch `main` at historical `aab4d623f9c0be47e834ed8166183e369cf46468`, with only the two scoped C files modified. The historical source pack was strictly verified, but complete frozen ancestry was not reconstructed.

## Defect and implementation

A1's three real defects: a losing identity+pin, identity-only, or pin-only candidate aliased occupied (1,1), yet distinct higher-net-gain (2,2) won; original source admitted all three, with an authority inspection. A scratch host probe using the genuine frozen fixture (not mocks) reproduced each under both GCC/Clang: **before `accepted=1 winner=1 inspections=1`; after `accepted=0 winner=99 inspections=0`**. Winner sentinel and owner/caller arrays remained unchanged on refusal.

The candidate shares transient sorted-byte identity/pin index searches across capture and reserve; checks **every** candidate against all non-FREE ledger slots in one traversal *before* selected authority inspection; accumulates occupied slot/global/group debt once and applies it against the selected coherent live snapshot. No heap allocation, second ledger traversal, persistent owner state, new authority callback or scalar path reordering. Tested cases include 3 alias forms x 3 candidate roles (winner, losing, excluded) x RESERVED/ISSUED/QUARANTINED, valid unrelated-lease control in each state, transition/terminal release, empty and full-32/occupied-31 boundaries, exact owner/reservation/source/snapshot immutability, duplicate inputs, independent snapshot coherence, and native tie selection. Selection still makes one authority inspection on successful reserve.

## Source reconstruction and exact test bytes

Initial direct `git ls-remote https://github.com/k1moradi/swapz.git HEAD` failed exit 128, DNS resolution. Recovered historical run `46472725232`, manifest artifact `15402504532` plus sixteen ordered chunk artifacts. Verified all sixteen length/SHA-256 checks, concatenated **255,667,585 bytes**, pack SHA-256 `be895883dd25ebe581d392500d7719849fb8158eedd8b154fd6eb7ac88e1a228`; `git index-pack --strict --stdin` exit 0 and `git fsck --strict --no-dangling` exit 0. Historical main `aab4d623...` restored clean. Independently recreated exact frozen C scoped blobs from reviewed integrated diff, verified `git hash-object`:
header `6a81d025c4c69775b3aff7704c255e7dfc62cf0b`, fixture `0a6d3f7764f7297c2a88e992b7ecd3d68e15e821`, policy header `e93e8839b52658dc2372908ecd5507645bc0a2b0`, policy fixture `298a86e02cb368a3e2473f0ba8148684ffd6748e`, codec header `da2bd466b5fdc30cf280e3426c754ca43e8dadda`. The tested candidate uses the exact two candidate blobs + three unchanged frozen support blobs in standalone scoped C build inputs. Neither a complete exact frozen `main` checkout nor full original Git ancestry has been established locally.

GCC `14.2.0 (Debian 14.2.0-19)`, Clang `17.0.0 (10999b6d034fe318f3d56c83bddb6572593a8bb0)`, Git `2.47.3`. For **each compiler**, exact candidate credit and current frozen policy C fixture compile/run:

```sh
"$compiler" -std=c2x -O2 -g -Wall -Wextra -Werror -Wpedantic -Wconversion -Wsign-conversion -Wshadow -Wstrict-prototypes -fsanitize=address,undefined -fno-sanitize-recover=all -fno-omit-frame-pointer -fno-pie -no-pie "$source" -o "$target"
ASAN_OPTIONS=detect_leaks=1 UBSAN_OPTIONS=halt_on_error=1 "$target"
```

All eight exact candidate fixture compilation/execution commands exit 0 (2 compilers x 2 fixtures x compile/run), sanitizer failure/leak report none. Both compilers retain historical credit markers `checks=860`, `batch_credit_checks=662 total_checks=1522`, `capture_checks=1628 total_checks=3150`, `batch_shared_checks=186 total_checks=3336`, `direct_source_checks=209 total_checks=3545`; **new distinct `PASS held_lease_checks=596 total_checks=4141`**. Both unchanged policy fixtures `PASS directed_assertions=249 credit_combinations=17280 assertions=52089` and `PASS batch_assertions=446`. Both genuine frozen credit baseline builds independently returned 3545 checks, exit 0. Full per-compiler candidate assertions: 4141+52089+446=56676. Prior partial Agent2 scratch compilation had an initial exit 1 at pre-fix callback expectation line 419; corrected the four expectations to zero inspection without dropping or weakening historical checks.

## Cost, ancillary checks and remaining blocker

Stack-use `-fstack-usage` for `swapz_credit_reserve_batch`: GCC **11,424 -> 11,664 B (+240 B)**; Clang **12,072 -> 12,088 B (+16 B)**, frozen -> candidate. Full fixture object text increases because of new host regressions; not a kernel binary metric. Unprivileged-operation host microbenchmark (32 candidates, one held slot, 21 repeated 20k-op runs): GCC median **1006 -> 935 ns**, p95 **1153 -> 1027 ns**; Clang median **1034 -> 1296 ns**, p95 **1126 -> 1837 ns**. CPU sharing/timing noise possible; these are **not** evidence of a performance win; Clang slowdown must be revisited on stable hardware. The callback and ledger semantics have no production activation. UID=0 container: rootless *type* source tests without privileged actions; a distinct nonroot-UID proof is not claimed.

`git diff --check` exit 0 for scoped local C changes. Historical-base repository policy `python3 -B tests/runtime/native/repository-policy-test.py` exit 0, **18 tests**, but not on exact frozen checkout. Broader `python3 -B tests/runtime/native/source-contract-test.py` on historical source reached multiple passing tests before an outer execution timeout (~120s); **no final PASS or result claimed**. No exact candidate-on-frozen-tree repository policy, full source-contract, integrated make interface, full strict fsck, owner tests, hosted CI or native/physical qualification. Full frozen/source-history restore and exact candidate integration/standards reconciliation are the actionable **BLOCKED** gate for Agent 1. Previous historical hosted Round135 failures remain open; this candidate does not resolve them. No background work or further reporting after handoff.
