# Round134 A5 — coherent reclaim advice (AUTH0)

**REPORT_READY — rootless lane PASS; integration pending A1.** Authority: [ROUND_OPEN](https://github.com/k1moradi/swapz/issues/252#issuecomment-7283171546), frozen task `6f8c259d65e1b79469279df0c877aa955a02b788` / tree `0af57a9f110918ffb711170b53084e3af165e723`. Engineering `80a141cc591f66392bdb674a2cec48991259f581` / tree `17cfb4b987e0c8850ff808c8d6f08cc74b70b253`. Immutable source candidate [1c3bf20876d8a4f55192af83ab77c5c115620664](https://github.com/k1moradi/swapz/commit/1c3bf20876d8a4f55192af83ab77c5c115620664), direct task parent, tree `6ed3d97f997d5c23e7cd516e117158bae2ed0cbe`. Local tested commit `0dbf159396f5749c660c633c7b4a0510aa4b5e95` has identical tree and parent; connector commit metadata differs. Sole local main; no remote refs, branches, PRs, forks, worktrees, hosted dispatch or peer/CI waits.

## Independent transport and reproduction

Downloaded manifest 15393936088 and all 16 ordered chunks from run46449118348. Manifest ZIP SHA256 `c9e07a40cfc7f5287f422d8742e3c66c4e48ff86b3fd53438b2c8068e2bac5e4`; manifest/export/restore bytes identical, all ZIP CRCs, chunk names/lengths/SHA256 verified. Reassembled 255516744-byte pack SHA256 `f8f9381eeaa0445ecb936025be713dbec41cd61f416b5445b233254e56c529cd`. Actual UID1000 `git index-pack --strict --stdin`, `git fsck --full --strict`, clean main and 58295 packed objects PASS at `0f3ac38b7abee875c7c968ec709a5beba7607f4e` / `2810ddfe520cee516a5eb356f562a61bf9c6e772`. Recreated the exact immutable watch/README/task deltas and verified each resulting commit hash and tree: `76394bc458cabd5b99349ec6564b239c32165dc3` / `79605633726cc139c37d7266fed5a7b8d3f54fcd`, then engineering, then task as above. No partial source qualification.

Added the policy regression before editing either helper. GCC C11 strict ASan/UBSan actual fixture: scalar 52089 PASS, then `FAIL line=77: advice.status == status`, exit 1 at the first new contradictory staging-used case. Prior advice incorrectly accepted a positive nonwinner despite inconsistent shared capacity. Preserved first failure; no native execution.

## Changes and invariants

Moved shared fieldwise comparison and checked retained-cost sum into policy header; removed duplicate credit-header implementations and redundant shared/cost revalidation in the reserve-batch alias walk. Policy checks global/read/ordinary credits, staging/workspace/pin/GC-debt usage and limits, storage, pressure and congestion across every candidate including exclusions. Scalar precedence unchanged; batch invokes the checked sum on early scalar refusals only, so cost arithmetic is not repeated for candidates already evaluated for gain. Capture retains its existing pre-ledger cost preflight (and later scalar re-evaluation) for early failure behavior without adding a retained-cost array. Reserve still performs selected source/pin alias checks and live selected revalidation; capture and reserve each retain one ledger walk. No memcg identities inferred by policy; group comparison still requires capture source identities. Native ties, ranking opt-in, 32-candidate cap, ordinary/read reserves, per-candidate refault/cost/eligibility and competing-group fairness remain. No allocator, native caller, new ABI or persistent fields. Duplicate helper removal only; no unrelated production cleanup (A3 lane).

Six source-commit paths, 161 insertions / 90 deletions; coding/testing standards append only. Exact postimages in agent5-results.json. Updated tests replace obsolete per-candidate shared-gate assumptions with coherent shared refusals, distinct per-candidate refusals, and whole-batch invalidation. Existing scalar oracle and all 3320 credit checks preserved; new cases cover late shared contradictions on positive nonwinners and hot/excluded entries, early memcg/staging/read refusal hiding overflow, coherent capacity exhaustion, shmem/anon and fair-share behavior. Policy verifies index/gain/visited count and byte immutability; credit tests retain no-inspect rejection and live revalidation.

## Actual rootless qualification

GCC 14.2.0 and Clang 17.0.0, UID1000, exact clean committed source, each policy and credits fixture compiled and executed (exit 0, no sanitizer diagnostics):

```sh
for cc in gcc clang; do
  for fixture in policy credits; do
    "$cc" -std=c2x -O2 -g -Wall -Wextra -Werror -Wpedantic -Wconversion -Wsign-conversion -Wshadow -Wstrict-prototypes -fsanitize=address,undefined -fno-sanitize-recover=all -fno-omit-frame-pointer -fno-pie -no-pie tests/tools/zswap-reclaim-$fixture-test.c -o "$scratch/$fixture-$cc"
    ASAN_OPTIONS=detect_leaks=1 UBSAN_OPTIONS=halt_on_error=1 "$scratch/$fixture-$cc"
  done
done
```

Both compilers: `PASS directed_assertions=249 credit_combinations=17280 assertions=52089 snapshot=320 advice=16 cost=72 feedback=40 budget=16`; `PASS batch_assertions=446 max_examined=32 batch_advice=24 caller_batch=10240`; `PASS checks=860 owner=3192 slot=96 peer=8 token=24 snapshot=320`; `PASS batch_credit_checks=662 total_checks=1522 batch_limit=32 ledger_slots=32 peers=8 reservation=32`; `PASS capture_checks=1628 total_checks=3150 max_capture=32 ledger_slots=32`; `PASS batch_shared_checks=186 total_checks=3336`. `git diff --check HEAD^ HEAD`, clean main, exact-SHA `SWAPZ_PUSH_BEFORE_SHA=$(git rev-parse HEAD^) GITHUB_SHA=$(git rev-parse HEAD) GITHUB_REF=refs/heads/main python3 -B tests/runtime/native/repository-policy-test.py --enforce` and default policy suite (18 tests) PASS, all exit 0.

## Bounds / stack receipts

Standalone wrappers forward scalar, choose, capture and reserve to actual before/after headers, compiled with `-std=c11 -O2 -Wall -Wextra -Wpedantic -Werror -fstack-usage -I<before-or-after> -c wrapper.c`; `nm -u` GCC no undefined symbols, Clang only memset, both before/after. Individual compiler frame bytes, not summed call-chain or native-stack measurement: GCC scalar implementation 56->96, choose wrapper 80->96, capture implementation/wrapper 384->400 (new separate wrapper 8), reserve wrapper 480->496; Clang scalar implementation 48->72, choose implementation 72->72, capture wrapper 360->376, reserve wrapper 504->472. Additional GCC retained-cost helper 8, Clang 0. No heap allocation symbols or batch stack copy; caller batch remains 10240 bytes, owner 3192, snapshot 320, slot 96, token 24, advice 24, reservation 32. Small compiler-dependent stack increases are disclosed, not a native performance claim; no timing benchmark. Capture retains its preflight sum and later scalar sum rather than introducing a 32-entry stack cache.

## A1 integration actions / limitations

Rebind only current policy and fixture postimages in `tests/tools/round084-original-extent-verify.py` CURRENT_EXTENT_PINS and update batch marker/report/print 256->446, keeping 52089 scalar and historical pins. In `.github/workflows/phase-a-round131-integrated-fixtures-noauth.yml`, update final credit marker 170/3320->186/3336; prior three markers unchanged. A1 owns shared CI and pin reconciliation; combined CI not run here. No claim of native kernel build, allocator release, loaded/physical qualification or throughput. AUTH0, Phase A BLOCKED, observation UNKNOWN, ORDINARY, experiments OFF, native/physical NO_GO. Advice != reserve != actual release.
