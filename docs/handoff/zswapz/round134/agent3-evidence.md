# Round 134 — Agent 3 production cleanup (BLOCKED)

AUTH=0; Phase A BLOCKED; ORDINARY; experiments OFF; native/physical NO_GO. No peer/CI wait, hosted dispatch, remote ref movement or device activity. A1 alone integrates.

## Identity and transport

Fresh run 46449118348, job 141954466032, manifest 15393936088 plus 16 chunks independently downloaded. UID 1000 verified manifest/export/restore equality, ZIP CRC, chunk lengths/hashes, 255516744-byte pack SHA256 f8f9381eeaa0445ecb936025be713dbec41cd61f416b5445b233254e56c529cd, strict index-pack/fsck and 58295 objects. Restored 0f3ac38b7abee875c7c968ec709a5beba7607f4e; both engineering deltas and task reproduced with exact commit/tree identities. Task parent 6f8c259d65e1b79469279df0c877aa955a02b788, tree 0af57a9f110918ffb711170b53084e3af165e723. Local main source e839b4daf8d733b509c531f72cd1631828713c70; immutable remote source 3eede96de2ee329aa45beacfe7c6f34ef90c06db has the same tested tree 030114035b42f053bec2cfcce8773cdafb4a2eaa and exact task parent; commit metadata differs. Six blob postimages verified. No remote refs moved.

## Actual changes and census

Removed the permanently #if 0 Round023 swapz_compressed_import_disabled() definition and its redundant guarded include from dm-target.c, retaining the no-authenticated-carrier invariant. Net seven production lines/269 bytes removed (777515 to 777246). Remaining production bytes unchanged. Before removal tracked search found only definition/marker and two test marker assertions, no callable consumer, export, callback or build reference; #if 0 excludes it in every configuration. Replaced marker assertions with shared current-source refusal, positive guard, include uniqueness, absence and probe checks, ten negative mutations, and immutable historical witness in Round057 (engineering 80a141cc591f66392bdb674a2cec48991259f581, dm-target blob 94ee1133771ffa225f14912ba260df46d258874b). Historical pins untouched. Standards appended with original prefixes unchanged. Shallow admission test checks current boundary; full-history transaction verifies historical witness.

Lexical census of 512 detected swapz_/shared_ definitions: dm-target.c 318, authority.c 142, authority.h 3, engine.c 47, engine.h 2. Reviewed low-reference entries against tracked source, test, packaging and build paths; no second deletion justified. Retained worker calls, fail-hits getter callback, shared-original attach consumers, Round024 Kbuild probe, Round031 source-extracted discard/overwrite/GC fixtures and authority import lifetime fixtures. Lexical census is not a formal whole-program proof. No edits to authority or engine. Frozen R122 exact postimage verifier remains historical; not rebound or qualified as a current standalone test. Frozen composition chains not rerun.

## Rootless qualification

Executed UID 1000 on actual local source; GCC 14.2 and Clang 17 strict host C/ASan/UBSan where supported. Admission 6 tests PASS (10 new source negatives); consumer 6 PASS; R057 actual linked production and five actual semantic mutants per compiler PASS (RAW authority 7, map 20 bytes, import record 96 bytes, descriptor limit 8, staging limit 2). R059 hostile first-error preservation PASS, R061 isolated workspace reporter PASS (stubbed subprocess, separate from real C), origin consumer 61 negatives PASS, origin ABI 4 tests/56 negatives PASS, repository policy 18 PASS and enforcement PASS, diff check PASS.

Extracted actual old/new contiguous R023/R024 region: GCC and Clang guard-off and guard-on preprocessed output and object bytes identical; nm confirms removed symbol absent and retained probe present only guard-on. This is host-region comparison, not full kernel compilation. Exact commands, exits and hashes in agent3-results.json.

BLOCKED: broader source-contract suite 182/183 passed, exit 1 (113.972 s); only error test_identical_off_swapz_replay_contract, source-contract-test.py:2188, subprocess tests/runtime/benchmark/io-replay-test.py timeout after 90 seconds. Isolated exact test retry exit 1 (90.013 s), same watchdog. No watchdog change, waiver, baseline attribution or claimed replay success. Cause not established. No native/kernel/physical qualification. Original Linux transport not needed for this lane.

## A1 handoff

Review candidate separately from evidence commit; keep BLOCKED until replay is qualified. A1 owns shared workflow changes: add tests/tools/zswap_import_boundary.py to relevant path-filtered workflow triggers (zswap-compressed-cross-abi, phase-a-round057-transaction-product-noauth, phase-a-round059-cross-suite-codec-host-noauth, and other relevant R057 consumers as applicable). Current patch changes existing trigger inputs; future helper-only edits need coverage. No shared workflow or Makefile edits by A3.
