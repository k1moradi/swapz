# Round 131 Agent 5 — exact dormant MM batch credit admission (AUTH0)

**message: REPORT_READY — actual source and full-restored-product rootless fixture PASS; integration/native/physical qualification NOT_RUN/NO_GO.** A1 sole remote integrator.

## Source transport and immutable candidate

[ROUND_OPEN](https://github.com/k1moradi/swapz/issues/249#issuecomment-7269247816) · [binding](frozen-contract.md) · [assignment](agent5-mm-credit-admission-p1.md). Independently downloaded actual [R130 product transport](https://github.com/k1moradi/swapz/actions/runs/46355532884) job 141638621855 manifest 15348117381 and all 16 exact ordered chunk artifacts. Manifest ZIP SHA256 d38baaf25c48b4e5e4576b1bacdbd132f46df8ef53b71d078b3b0f2946bea1b9; three manifest JSON files byte-identical. Single ZIP member per chunk, CRC read, 16/16 length and SHA256 match; concatenated 255058327 bytes SHA256 b27f224d74b24551b89e113f812c821a7dc5b117de220ff65d3eabca7415e37f. Local Git 2.47.3 init sole main, index-pack --stdin --strict exit0, checkout exact 171d3e43323eed716ad79707681ef1edf1ab21f4 tree 72861f2cc60d3e76bad3d9673de1da68f6add4e5, fsck --full --strict exit0, 58044 reachable objects, all 3 historical commit pins verified. Applied exact two-file R130 repair delta, independently checked both blobs and git write-tree 3cdd6054500fb312df3c03a4bee106035a100994, reproduced original unsigned commit object 5ef43669e80d6fbd5b388519f351e3bbced8720e (metadata/epoch/timezone/no trailing newline, hash-object verified before local ref update). Clean full product main, no incomplete source reconstruction.

Local actual tested [engineering base](https://github.com/k1moradi/swapz/commit/5ef43669e80d6fbd5b388519f351e3bbced8720e) 5ef43669e80d6fbd5b388519f351e3bbced8720e, local committed source 924c02f46e8af9b93983bd6394d065a64e1dc604, sole parent 5ef43669e80d6fbd5b388519f351e3bbced8720e, tree c10236fb70960046539201bdcf4f60c3af3dc79c. GitHub immutable [source candidate](https://github.com/k1moradi/swapz/commit/c60716cf6f3f6f21ed402e01007f7c5cb1909734) c60716cf6f3f6f21ed402e01007f7c5cb1909734, sole parent task 94a33836c98be7a539bf159a662d2d4c0009f359, tree cb40d0636c7f764091f2e908af3aa6cda018addd. Connector comparison confirms task's ten changed paths are docs-only after engineering freeze; local tests used exact frozen full tree plus owned source changes, remote candidate retains task docs. Remote comparison one ahead/zero behind, exactly three owned paths +415/-2; all candidate file blobs and unchanged transitive headers match local bytes.

| Path | Preimage | Postimage |
|---|---|---|
| `src/kernel/zswap-reclaim-credits.h` | `91ab3243c0877ff492d84887d673aaa239f14326` | `3aab7152f746d5b64f3af51086ff9225348116b5` |
| `tests/tools/zswap-reclaim-credits-test.c` | `d3823390e4d8a6bdf9841922acb786e50a7e823e` | `fa1b28ed8f8b2051f0237ed71f865b2d65d16172` |
| `docs/testing_standards.md` | `0e8b1f5cdbafe7bd00ce49bf0880baf4a591c60a` | `99ee0f3d792340392c62cd1c4c78c93bd585b7b6` |
| `src/kernel/zswap-reclaim-policy.h` | `3174947161a448c175d98496b047b14d2be4f5c2` | `3174947161a448c175d98496b047b14d2be4f5c2` |
| `src/kernel/codec.h` | `e89d316b9cf49f82df0b77648c1be1731607987d` | `e89d316b9cf49f82df0b77648c1be1731607987d` |

Standards original full prefix preserved byte-for-byte, only exact same-commit append; readback verified. No policy header, credit authority callback layout, target, R084 verifier, workflow, peer file or historical pin change. A1 owns any reviewed current-pin rebind; R129 build verifier's historical credits pin retained.

## Implementation

New opt-in swapz_credit_reserve_batch takes paired immutable contiguous snapshots and exact source incarnations in native order. MM must establish the pairing at capture (the policy snapshot has no source identity), array bounds/lifetime/nonaliasing and serialization; explicit same-epoch ranking permission. Rank once with the unchanged R130 helper; inspect only the exact selected identity/generation/memcg/pin, expected epoch; existing single bounded ledger scan adds all outstanding charges including quarantine to external-only authoritative usage. Compare effective capacity/reserves/read/memcg/peer demand/all resource budgets and requests/geometry to selected snapshot; recompute existing scalar eligibility and net gain; require unchanged positive gain. Reject changed but still sufficient capacity or changed positive gain conservatively, abandon rather than retry another candidate. Return one index/token only on successful single slot publication. All other pins remain MM-owned. Legacy scalar API delegates to common reserve with no expected snapshot, original accounting and settlement semantics unchanged. No allocation, I/O, reclaim, GC or active caller. Reservation != release.

## Actual rootless tests

Executed as UID1000 from full restored checkout, baseline both compilers 860 checks; final from clean committed local main (all owned blobs exact remote match). GCC 14.2.0 (Debian 14.2.0-19), Clang 17.0.0 (10999b6d034fe318f3d56c83bddb6572593a8bb0). Commands for each:
```sh
$compiler -std=c2x -O2 -g -Wall -Wextra -Werror -Wpedantic -Wconversion -Wsign-conversion -Wshadow -Wstrict-prototypes -fsanitize=address,undefined -fno-sanitize-recover=all -fno-omit-frame-pointer -fno-pie -no-pie tests/tools/zswap-reclaim-credits-test.c -o ../final-$compiler
ASAN_OPTIONS=detect_leaks=1 UBSAN_OPTIONS=halt_on_error=1 ../final-$compiler
```
Actual output both:
```
PASS checks=860 owner=3192 slot=96 peer=8 token=24 snapshot=320
PASS batch_credit_checks=662 total_checks=1522 batch_limit=32 ledger_slots=32 peers=8 reservation=32
```
Compile/run exits 0/0 each; 860 original + 662 new = 1522/compiler, 3044 total; no compiler or sanitizer error. Cases include malformed bounds/opt-in, mixed epoch/shared global facts, stale selected epoch, identity/generation/memcg/pin mismatch, unavailable/noncanonical inspect, fresh eligibility/hot/exclusion and pressure/refault/congestion, changed read/ordinary and other budgets even when still sufficient, zero/negative/changed positive gain, overflow, stable ties, no retry, exact winner inspected once, unchanged refusal ledger/output and callback ownership, duplicate source/pin, maximum batch late winner with 31 existing debt slots, full/quarantined debt, fair peer and stale memcg charges, generation exhaustion, teardown, exact cancellation, exactly-once committed settlement with invalid optional telemetry. Fixture-only authority and allocator observations.

Optimized standalone wrapper probe calling actual helper:
```sh
$compiler -std=c2x -O2 -Wall -Wextra -Werror -Wpedantic -Wconversion -Wsign-conversion -Wshadow -Wstrict-prototypes -fstack-usage -I src/kernel -c ../probe.c -o ../probe-$compiler.o
cat ../probe-$compiler.su
nm -u ../probe-$compiler.o
nm --defined-only ../probe-$compiler.o
```
Both compile exit0. GCC wrapper frame 480 B and out-of-line scalar frame 56 B; Clang wrapper 472 B, scalar 48 B, admission comparison 0 B. GCC undefined symbols none; Clang only memset; no allocator reference. Not aggregate native stack or dynamic allocation tracing; indirect authority callbacks not included. Max 32 batch entries, 8 peer slots, 32 ledger slots; last batch index wins and last free ledger slot used with one inspect, structural bounds not native runtime instrumentation. Owner remains 3192 B, slot 96, peer 8, token 24, snapshot 320, result 32. Caller-owned arrays not kernel-stack allocation.

Actual local full-tree policy `GITHUB_SHA=$(git rev-parse HEAD) python3 -B tests/runtime/native/repository-policy-test.py --enforce` exit0, git diff HEAD^ HEAD --check exit0, clean final tree. First operational error: initial exec unsupported yield_time_ms, session retry streaming not enabled (no commands executed); synchronous retry restoration PASS. First shell error sed exit2 R130 A1 closeout absent from frozen tree (task-only docs fetched). Post-edit Git diff as root after chown exit129; reran as UID1000 PASS. First policy invocation without GITHUB_SHA exit1 exact checkout SHA mismatch; correct exact local SHA rerun exit0. No first compiler/test error. No actual native/hosted test for this candidate, no job IDs for new qualification.

## Limits and disposition

Trusted caller pairing/array lifetime/coherence/serialization and real MM exclusion/lease facts remain native obligations. The opt-in equality gate is deliberately conservative; no claim of optimal selection or starvation freedom, real allocator accounting, locking, release or native performance. No duplicate kernel builds or historical reruns. Owner make test/fast_test/test_full, Kbuild, KUnit, hosted CI and runtime/physical NOT_RUN. A1 integrates after review; no worker remote refs moved. AUTH=0, Phase A BLOCKED, observation UNKNOWN, persistence UNPROVEN, ORDINARY, experiments OFF, native/physical NO_GO. No branch/PR/fork/secondary worktree/force, boot/load, pressure generation or actual device I/O. [Machine results](agent5-results.json).
