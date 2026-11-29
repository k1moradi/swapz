# Round128 Agent11 — BLOCKED (implementation candidate ready; full qualification pending)

## Immutable delivery
- Task parent: `557bbf931365c5af29a55b87279b029754170ccb`; frozen R127: `ea486df6b04d12ba453e32a2ee68bc1842b9e164`.
- Source commit: `76efe3f20b714a1b15562d02adc8c1ee30017ad5`; source tree: `c26e37bf61346c323f9416f7e51e3c05e9810a40`.
- This evidence commit extends the source commit without moving any ref. A1 integrates; A10 retains sole temporary writer lease.

## Diagnosis
- Run 46280379693/job 141400966402 exit 1: current extent header pin mismatch.
- Run 46280379533/job 141400966146 exit 1: RuntimeError at preflight, location unavailable; no diagnostic artifact retained. Old import header pin is an independently identified likely cause, not a recovered historical exception.
- Run 46280379688/job 141400966304 exit 1: unmodified-real-product-blob:zswap-import-codec.h mismatch.
- Frozen reviewed postimages: extent C 533c7d29cafd34b8a1019a2ac2cc7805a081cf9d; extent H 5664e6078f7186a7791ea16764f770b8f67d6626; import H 6e1ad279d0384311a4092bdc9a13d5f1f16676e2. All 24 extent mutant anchors still occur once.

## Implementation
Separate historical and reviewed-current pins; require exact supplied committed SHA, clean checkout, actual and committed blobs, relevant testing standards and explicit postimages. Add rootless controls for positive binding, wrong historical/current/fixture/helper pins, stale/missing SHA, dirty source, missing standards and Git operation failure. Wire controls into all three workflows; expand dependency triggers; retain bounded decoder source-input first error and private preflight artifact, preserve historical pins and existing semantic controls. Extend extent verification to compile/run R127 pack with real codec.c and actual reclaim helper under GCC/Clang sanitizers. Update testing standards in source commit. No product source edits.

Changed blobs:
- `tests/tools/current_source_qualification.py`: `5f7c7fb19be35605d65b528401c80c591d194385`
- `tests/tools/round084-original-extent-verify.py`: `678fbd31eaaeb018574f0b998c2ff5136310c563`
- `tests/tools/round085-original-decode-verify.py`: `54d6dcc098f15ef4f1453c7786c15f8a3c6e668e`
- `tests/tools/round074-original-owned-copy-lifetime-verify.py`: `cf4d266f23ce22ef8db2b9a43f01b2d116d11be0`
- `.github/workflows/phase-a-round084-original-extent-host-noauth.yml`: `10d2ce5e60e76ffdecd60c69d43c93e86538b4c1`
- `.github/workflows/phase-a-round086-original-typed-decode-host-noauth.yml`: `cede3701aa3cf33b0b28963a27a3a55ff01bf0e3`
- `.github/workflows/phase-a-round074-original-owned-copy-lifetime-host-noauth.yml`: `200fb849e3e7d632efc66dfb0939e8a2f0b37909`
- `docs/testing_standards.md`: `bdf3d37332f04b6a2365ff75fa9e13e557fc5c9b`

## Executed evidence
Exact local source files verified with git hash-object against frozen blobs:
- `src/kernel/codec.c`: `d920dcaac6f2b7de1334d4133770bd649719c66d`
- `src/kernel/codec.h`: `e89d316b9cf49f82df0b77648c1be1731607987d`
- `src/kernel/zswap-original-extent.c`: `533c7d29cafd34b8a1019a2ac2cc7805a081cf9d`
- `src/kernel/zswap-original-extent.h`: `5664e6078f7186a7791ea16764f770b8f67d6626`
- `tests/runtime/native/fixtures/round127-original-pack.c`: `111cc76bf5592b9ba0f72cf11f7d2328ab285e4f`
- `src/kernel/zswap-reclaim-policy.h`: `e43e589508ec04e6c278ba17bc75df2690b22a7c`
- `tests/tools/zswap-reclaim-policy-test.c`: `87e35704f8b9f6a7c13e7cd281aa1470e4ab1ced`

Rootless binding: `python3 -B current_source_qualification.py -v`: one grouped unittest, OK, exit 0. Local file Git hash equals uploaded helper blob.

From extracted source root, for compiler/standard pairs GCC 14.2.0/c2x and Clang 17.0.0/c23:
```sh
"$cc" -std="$standard" -O1 -g -Wall -Wextra -Werror -fsanitize=address,undefined -fno-omit-frame-pointer -fno-pie -no-pie -DSWAPZ_ORIGINAL_EXTENT_TEST -I src/kernel src/kernel/zswap-original-extent.c tests/runtime/native/fixtures/round127-original-pack.c src/kernel/codec.c -o pack
ASAN_OPTIONS=detect_leaks=1:halt_on_error=1 UBSAN_OPTIONS=halt_on_error=1 ./pack
"$cc" -std="$standard" -O2 -Wall -Wextra -Wconversion -Wsign-conversion -Wshadow -Wpedantic -Werror -fsanitize=address,undefined -fno-pie -no-pie tests/tools/zswap-reclaim-policy-test.c -o reclaim
ASAN_OPTIONS=detect_leaks=1:halt_on_error=1 UBSAN_OPTIONS=halt_on_error=1 ./reclaim
```
All four compile/execute pairs exit 0, no sanitizer reports.
- Pack both compilers: PASS checks=217 descriptor_bytes=192 builder_bytes=48 image_bytes=4096
- Reclaim both compilers: PASS directed_assertions=249 credit_combinations=17280 assertions=52089 snapshot=320 advice=16 cost=72 feedback=40 budget=16
No codec/CRC replacement. These are current-source checks, not native runtime.

## Blockers and integration
Local Git transport fails exit 128 (Could not resolve host github.com); exact input blobs were instead retrieved via GitHub connector and verified independently. No complete local repository/upstream Linux history available; the three complete repaired workflows, legacy mutant executions and full repository policy were not run. Do not interpret this as green CI. A1 must reconcile current pins to final reviewed integrated postimages and execute the complete repaired workflows when permitted. No historical exception reconstructed from absent evidence. Initial local helper syntax issue and source transfer mismatch were corrected before qualification; no mismatched input was counted.

AUTH=0; Phase A BLOCKED; experimental routes OFF; native runtime/physical NO_GO. No ref update, branch, PR, fork, force-push, CI dispatch, native runtime or physical operation by A11.
