# Round 146 — Agent 5 combined continuation

**Status: BLOCKED (missing liblzo2-dev); combined allocator qualification PASS; seven owned current-source bindings implemented, four full verifiers PASS.**

## Exact source and scope

- Authoritative continuation: b961e41c17ab6beefd759bf5e4282cfe1c26936f; issue #264 opening 7349515537; STARTED 7353210836.
- Base ec33541235cb12acdfe48af6241fb227ba9e2ecc, tree b68b6981358c81d068853f35a33d70822f295efb. Run 46875860605 manifest 15600103795; ZIP SHA-256 0e0da824399f28a86f35f94fb30edb68d76718762f625124158b138000b15655; all 16 ordered members CRC/size/SHA verified; exact 259002939-byte pack SHA-256 6df7d7e65198823c3f36f823ad37086405384c3264d57a9b63a0138029031476. Strict index-pack and full strict fsck passed.
- Direct Git DNS failed; immutable connector patch postimages materialized, including three byte-identical owned postimages via the original published Agent 5 patch. All 20 modes/blob IDs matched and write-tree equalled d32c9e17eca6722a55a98fc4efbc0201cfa0d6de; fixed candidate b7b4b0ab0936a4008e5415720eb3574aa0afc00e. Local stage cc24f7e59e6b526829c5d892e2f254243cbf6330 has identical tree.
- Local verifier commit 86f82055fd8c21ab389ccb17f15ed3ea0643ed4b; remote immutable exact-tree counterpart 370fad45375f06fdea218caddbf31a1a4b018ce5; tree ce7c76eaf3958ee4e4c61095cfa0299c58638979. Kernel subtree aeb53c2df0e6d316215c991661a36bced52318a8 unchanged. Clean local main; final strict fsck exit 0. No remote ref movement.
- Original Round 146 report/candidate 1e382cbaf41f410ff2addbfc42aaddad2cdfcbe5 and all historical receipts are retained. This suffix report records new execution, not reused PASS.

## Executed canonical qualification on exact stage

Linux x86_64, GCC 14.2.0, Clang 17.0.0, liblz4 1.10.0. Canonical build path build/tests/native. With ASan/UBSan and leak detection, prebuild each compiler's 24 canonical prerequisites (`timeout 90 make -j4 -C tests/suites CC=<cc> SANITIZE=1 <targets>`), then separately execute `timeout 90 make -j4 -C tests/suites CC=<cc> SANITIZE=1 test-mapping`, `test-gc`, and `test-lower-io`. Exact commands and exits in run-suites.sh and individual logs.

| Suite | GCC seconds / exit | Clang seconds / exit |
|---|---:|---:|
| Mapping | 49.28 / 0 | 43.69 / 0 |
| GC | 12.76 / 0 | 11.08 / 0 |
| Lower I/O | 0.84 / 0 | 0.75 / 0 |

Each compiler: 3585 matched allocation pairs, 3060 strict capacity savings, 518 neutral, 7 tail-erased; zero mismatches; 14 directed proof/claim cases and stale-owner refusal passed. Both builds passed. Mapping includes 400 randomized windows across four caps and three 850-step mixed production-C profiles. GC/lower-I/O run their unchanged canonical fixtures. Unsanitized GCC diagnostic fixture: build/run exit 0, 17/17. `timeout 90 python3 -B tests/runtime/native/source-contract-test.py` with the three named methods (`test_dead_segment_probe_and_trim_lifecycle_are_fail_safe`, `test_gc_production_uses_exact_segment_mapping_counts`, `test_dead_segment_trim_is_post_deadness_and_advisory` in SwapzProductionSourceQualification): 3/3 PASS, exit 0. No source-contract edit. Exact matched actual allocated block counts in RAM are not physical I/O or native evidence.

## Claim/quote audit

Reviewed authority delta 7f70fb2467b6ed1f0ee684ecd29451af6cc01799 -> 50c12f856fa4c8f5028d4f0bdd42e804ceaac27c. The private read-only shared proof retains pin/sidecar/primary-map and physical/extent geometry checks; proof->scanned becomes true only after successful sidecar validation. Real claim increments alloc_probe_full_scans iff scanned, even on a failed scan; -EAGAIN remains direct refusal, other errors finalize probe accounting. The recycle hook follows successful proof, before descriptor clearing; failure returns without clearing or ownership transfer. Quotation does not count claim telemetry, invoke recycle, reserve or mint a lease. Existing serialized-owner requirement and rollback/callback directed controls passed. No evidenced reason to edit production source again. No public quote API or activation.

## Owned reconciliation

Seven exact-source verifier scripts updated: R069, R072, R074, R088, R089, R092, R129. Only reviewed current authority postimage and, where required, storage postimage e96523cec505a6d6e822e832f2dc5a5cea589c32 are accepted. Historical pins and semantic mutation definitions unchanged. R129 retains the previous reviewed pin map; R088 reconstructs exactly the two reviewed legacy LZO-profile additions from fixed literal insertion anchors and compares the entire legacy source against the historical bytes plus those additions. No assertion removed. Canonical testing standards appended; scoped appendix supplied for integration. Matching workflows already call updated verifiers by path and have no stale current authority/storage pins; no workflow edit needed. Diff 8 files, +35/-12, no production or source-contract edits.

| Verifier | Actual result | Checks per compiler | Semantic mutants per compiler |
|---|---|---:|---:|
| R069 | BLOCKED at GCC compile | not completed | not completed |
| R072 | BLOCKED in inherited R069; inherited source pass | 16 source scenarios | 10 source mutants |
| R074 | BLOCKED at GCC compile | not completed | not completed |
| R088 | GCC + Clang PASS (97.30 s) | 12990 | 9 |
| R089 | GCC + Clang PASS (286.12 s) | 3703 | 19 |
| R092 | GCC + Clang PASS (176.92 s) | 8972 | 13 |
| R129 | GCC + Clang PASS (105.46 s) | 8549 packed + 66 bounds + 132 transitions | 7 |

96 semantic mutant kills across four fully completed verifiers; R129 self-test 27 checks separately (not C qualification). R072 inherited source GCC/Clang each executed 16 scenarios and 10 semantic mutants before actual R069 dependency failure; do not report the joined verifier as passed. Each verifier used original invocation, exact source and its existing internal timeout semantics. Whole multi-mutant verifier elapsed time is not the 90-second canonical suite watchdog; no timeout was changed. R088/R089/R092 exact-source policy preflight passed in local push-shaped environment with GITHUB_SHA=86f82055..., SWAPZ_PUSH_BEFORE_SHA=cc24f7e5..., GITHUB_EVENT_NAME=push and GITHUB_REF=refs/heads/main. This is a local receipt, not a hosted push or hosted qualification. Raw results JSONs preserve semantic failure lines. R074 first attempt rejected dirty checkout because R069/R072 wrote private error logs; preserved logs moved outside repo, clean rerun reached actual compile dependency failure.

## Blockers / integration handoff

`dpkg-query -W liblzo2-dev` finds no package; direct `#include <lzo/lzo1x.h>` preprocessing fails (1); direct `-llzo2` link fails (1). Runtime liblzo2.so.2 is present but not development header/link interface. `apt download liblzo2-dev` fails (100, package unavailable); no source stub, substitute decoder, install, or bypass. R069/072/074 retain exit 1 and must be re-executed with authentic liblzo2-dev. R069 and R072 current/historical authority binding passed before dependency failure. R074 clean rerun reached baseline compile after preflight. Existing canonical workflow dependencies must be used; no claimed native completion.

Two transitive current-only MODEL hashes must be rebound by their owners: `tests/tools/round094-shared-storage-real-decoder-verify.py` (A4), and `tests/tools/round096-shared-storage-gated-decoder-verify.py` (A1 integration). In CURRENT_PINS replace `080e746d525701a7519d5ff90fe708f5a52fb0db` with `06f68fd69a64b1d895827f4919819f60f9ee15b3`. Historical `cf01a71d5a4798c694268fbf9625dcc8f54960fe` remains untouched. Not edited because exclusive ownership. A1 must reconcile transitive pins and requalify final merged tree. Full local verifier receipt and exact scoped patch supplied.

AUTH=0; Phase A BLOCKED; ORDINARY; observation UNKNOWN; persistence UNPROVEN; experiments OFF; native/physical NO_GO; 90-second watchdog unchanged. No branches, PRs, forks, force pushes or remote ref movement. Agent 1 alone integrates remote main.
