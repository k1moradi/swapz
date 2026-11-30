# Round130 Agent3 — packed authority integration and current pins

**BLOCKED — actual source candidate prepared; full current C qualification and integration remain HELD. AUTH=0; Phase A BLOCKED; UNKNOWN; ORDINARY; experiments OFF; native/physical NO_GO.**

[ROUND_OPEN](https://github.com/k1moradi/swapz/issues/248#issuecomment-7268188791) · [assignment](https://github.com/k1moradi/swapz/blob/97e3c55ef7b9d1754f4be9b8c5537281c64b21d4/docs/handoff/zswapz/round130/agent3-packed-integration-p0.md). Frozen source 1aca4c3f187f572ad67e6096032aeead9f20cee5 tree 96b47d13a526a2fd5272a5888319e98a0f03cdb0; task parent 97e3c55ef7b9d1754f4be9b8c5537281c64b21d4, tree b0e83cd980819b5ea4999e6770ee6b7c5d0f29f3. Immutable [implementation commit](https://github.com/k1moradi/swapz/commit/6e20e5734388f4f34caa4f8f37ca5b49ddbbd8f3), tree 53fe79e77516cb82537540800da6c2c32bf758e4, exactly one parent (task). Report-bearing candidate contains the same implementation tree delta plus these two reports; its SHA/tree are in the issue delivery comment to avoid self-reference. No branch or ref movement, PR, fork, force, secondary worktree, CI dispatch, same-round peer dependency, device operation or kernel build.

## Actual implementation

Reapplied the six exact selected R129 candidate eb6e86835cdbd1e0d486b6764732079bd23cf97a source/fixture/runner postimages, not the superseded candidate. Four C/H blobs replace frozen preimages; no dm-target or unrelated production changes. Reconciled current R088/R089/R092 authority/storage pins; the already-integrated extent C/H pins and R092 import-codec header pin were stale in those directly dependent preflights, so corrected them to exact task blobs without modifying those sources. Kept R088 historical map and legacy source identical. Reconciled only R090 CURRENT authority/storage headers and workflow bootstrap runner hash; historical map/receipt and A1's R129 binding helper preserved. Rebound R095/R096 MODEL and current staging-helper hashes, preserving their entire FROZEN maps and R096 exact 1,856,114-byte historical standards prefix check. Appended a substantive standards section to the exact task standards, readback equality to old complete connector text plus append PASS; old blob 11d33c31480e9f642c252d125bfeadc09e920254.

## Actual current checks and first error

First command: git ls-remote https://github.com/k1moradi/swapz.git refs/heads/main; exit 128, fatal: unable to access ... Could not resolve host: github.com. No Git checkout available. Connector object/tree reads and exact runner text transfer available. Local runner SHA1 Git blob 64ca5a1914562ad33e8025f7b27820089b1f936d and SHA256 c5462986c5f8d784a38f75679e8773d2fdd2f6a69bbfa54b821e63819a6e25a0 independently verified, 14,396 bytes. Reconstructed only this complete runner, not full C or complete checkout.

- Actual unprivileged UID1000 command `python3 -B tests/tools/round129-packed-authority-verify.py --self-test`, Python 3.13.5, exit 0: PASS verifier_self_test checks=24 (not C qualification).
- Actual unprivileged UID1000 command `python3 -B tests/tools/round129-packed-authority-verify.py`, exit 1: ROUND129_PACKED_FIRST_ERROR stage=input/authority.c reason=unreadable_source exit=1. Full C source transfer incomplete; no compiler invoked by this command. GCC 14.2.0 and Clang 17.0.0 installed. No full C/RAW/sizes/sanitizer or semantic-mutant execution this round; R090 binding regression and complete repository policy NOT_RUN.
- Connector static anchor audit on exact candidate sources: R088 legacy slice 9/9 unique; boundary exactly once and legacy bytes reconstructed with closing #endif match historical source at 22fbdd0090e302bd17b3811145395ceb0a814a6c. R089 19/19 and R092 13/13 unique. 41/41 anchors, **zero current semantic kills claimed**.
- Connector tree static current binding check: R088 13/13, R089 14/14, R092 17/17, R090 18/18, R096 6/6 pin matches. R090 bootstrap pins policy, binding helper and new runner; historical map/receipt unchanged; R095/R096 frozen maps unchanged. R095 4/6 current pins match; its preexisting source/header mismatch (R095 archived shared-decoder 05fa6a716dcd5b5fd6a531a63908b2e9bb53cb8f / b18f05a0d326dfe594e6695f13f757e313a1c3d8 vs current R096 c59cdf4d4e203a9a40d09e9048d3eba786d2e0cc / 6b1e3dc0230740be0d5f0e038b270d4984b5277d) is deliberately not blanket-refreshed. R080 standalone historical PRODUCT authority.h and import-codec pins were already stale before this round; no new trigger on authority, preserve its historical helper/receipt. R091 standalone workflow pins no authority/storage header, and its stale decoder source pin predates A3; no unrelated repair. No historical job rerun. This is targeted direct-consumer census, not full-tree proof.

## Historical context, bounds and limitations

R129 exact C inputs were reported with 8,549 assertions per compiler under original runner, guard-off RAW and host sizes PASS, not repeated or counted as R130 qualification. Historical host sizes map=20, authority=3496 guarded /3472 guard-off, owner=1888, storage=15696 bytes; GCC sanitizer frame reports reference set=160, records=432, finish=560, write=1520 dynamic bounded, not cumulative kernel stack bounds. Existing successful packed path has three logical-page map passes with at most nine target comparisons per live entry, dormant only; no new production hot-path scan. No current sizes/stack measurement, native ACK/allocator release, real lower receipt, production decode lease or physical performance claim. Full integrated CI remains A1's responsibility. No CI run/job created by A3. Candidate is not ready for publication or activation; do not interpret static pin checks or verifier self-test as full C pass.

## Exact implementation postimages

| Path | Git blob |
|---|---|
| src/kernel/authority.c | 9d69fd7b7982d487a95426a5efb4b9c91ad18213 |
| src/kernel/authority.h | a9d3250b40a41cfe1df895570d0dba146a9450b6 |
| src/kernel/zswap-original-storage.c | cea91dda9c7810858292bd82e11f87354c79872a |
| src/kernel/zswap-original-storage.h | b84f033abf2518399d025c8941302917018892d8 |
| tests/runtime/native/fixtures/round128-packed-authority.c | 6c0a10faeb21d18047ef734a8e36cdae32bdba2e |
| tests/tools/round129-packed-authority-verify.py | 64ca5a1914562ad33e8025f7b27820089b1f936d |
| tests/tools/round088-original-storage-verify.py | 1e710968c34f38f657567dc3d5e5e6d063dfc73c |
| tests/tools/round089-shared-original-storage-verify.py | ff216b0b7421f32415639614ead4aa66374f2743 |
| tests/tools/round092-shared-storage-value-verify.py | a489093678c870f8055c7e8ca05652c50ba443a2 |
| tests/tools/round090-original-decoder-bridge-verify.py | 34c7daeab92a6556f5a829d842ed287e878cdec6 |
| tests/tools/round095-shared-storage-shared-decoder-verify.py | 2e469994f5b63b6d7d62df813cc86a8c72533e08 |
| tests/tools/round096-shared-storage-gated-decoder-verify.py | 0c6824b15a78e30701bf797ca74fb6bb4596a136 |
| .github/workflows/phase-a-round090-original-decoder-lease-host-noauth.yml | f4be155b8f8b31b5917b981b4c8d4a70450be513 |
| docs/testing_standards.md | 5f618d35132116a5a6a2d00bbe434ae55220ac52 |

No tracked transport artifacts or binaries. No peer paths overwritten or deleted.
