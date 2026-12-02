# Round 145 — Agent 3: detached foreground RAW execution evidence

**Disposition: REPORT_READY (test-only); native production integration remains BLOCKED/UNPROVEN.** No production edits, no new policy/authority/codec dependency, no branch, PR, fork, push, or remote ref update. Agent 1 alone integrates. AUTH=0, Phase A BLOCKED, UNKNOWN/UNPROVEN, ORDINARY, experiments OFF, native/physical NO_GO, 90s watchdog unchanged. No actual physical or privileged operations.

## Exact source and publication

- Frozen source: `9402f9cf359bc52d85caf10be183abadb5bf148b`, tree `8d47f22566686f83de186d39dca83cdcacd7a709`, engineering ancestor `e5c724e63b53c69ca877535eef9344edc0a0e4dd`. dm-target.c blob `b7f2d43b4eca2df61bc180d50f3b6080ead62d6d`.
- Transport run [46790522710](https://github.com/k1moradi/swapz/actions/runs/46790522710), job 143151502054, manifest artifact 15561468006. Downloaded all 16 chunks, checked ZIP read CRC and exact per-chunk length/SHA256, concatenated 254864321 bytes with pack SHA256 `962d51013abfed229b26132c6225ece943ede4e7971d563d6366a244e2f54de8`. Strict index-pack produced `a062efd820e35ad198ce7ecfead4aca600eab7a7`; strict full fsck, exact HEAD/tree, ancestor and empty kernel diff passed. Local main only, original checkout clean. Recheck commands and chunk hashes in raw archive.
- Local source candidate `c6978b55db567a772de794c8fa4075db21e97da2`; connector-published source candidate [175d7bc43ed4a272773e29fa7c38b74274ae38bd](https://github.com/k1moradi/swapz/commit/175d7bc43ed4a272773e29fa7c38b74274ae38bd) has the **same** parent and tree `16d7618fb61fc3eb8eff75689d6a5de162315997` (different commit metadata). Exactly one added path: [tests/runtime/native/round145-detached-raw-test.py](https://github.com/k1moradi/swapz/blob/175d7bc43ed4a272773e29fa7c38b74274ae38bd/tests/runtime/native/round145-detached-raw-test.py), blob `406a883f249019023a6842d4b9b4b6fda03d35ae`, SHA256 `0f47fb344f26ed5a9a170250fd9c43e5d0fdb6d48b3804ab0532c41660d98617`. No source subtree changes. Separate handoff commit adds only this report, results JSON and raw archive.
- Archived Agent5 fallback source `e01fb8e4a696433f8a500fbda293f41909462168`, SHA256 `0be635e13771f0e5db49a71dba3f5e7ede221e50cee529ef3392fa81f621d6d0`; admission supplement `012f3b06063abb6553db334391340a29294b53f0`, SHA256 `dc4283e8095030b7036dcdacabdf70b6c22a73e1aff3721fc14ea0cddc2900e2`. Historical files unmodified.

## Engineering decision and executable boundary

The exact submitter path ID175 excludes FUA/preflush and verification; it must not wait for I/O queued behind its own map return. There is no demonstrated safe disabled insertion boundary for a new certified capacity-admission conversion spanning all of process/flush/GC. Rather than add dead production code or cross Agent5 ownership, the candidate is a test-only regression over existing production C. No behavior change to document in canonical production coding standards; this report records the test-specific limitations.

Extracted actual functions: swapz_copy_bio, inflight slot helpers, swapz_async_lower_write_done, swapz_mark_segments_dirty, backing range/sector conversion, swapz_submit_inflight_write, swapz_finalize_inflight_write, swapz_submitter_dispatch. Real engine.c, authority.c, codec.c and window-policy.h are compiled, existing lower-write-aggregation fixture reused, synthetic original bytes. Fake BIO vectors, lower request sink, callback scheduler, lock primitives, workqueue and ACK sink are explicit host boundaries. The source-composed callback is not built with __KERNEL__; error election inside that conditional is untested. Test executes dispatcher **decline**, not native successful ->map and swapz_process. The submitter no-sync rule is additionally checked by the existing exact-source contract, not live kernel I/O. No actual bio_endio or native lock/memory-model proof. No physical savings claim. The new fixture deliberately fails if the modeled wait or the unexercised process/flush stub is invoked.

## Executed results

GCC 14.2.0, Clang 17.0.0, Python 3.13.5, liblz4 1.10.0, x86_64 allowed CPUs 0–4; no pinned affinity, no device or kernel loading. New test GCC and Clang -std=gnu11 -O1 -g -Wall -Wextra -Werror -fsanitize=address,undefined -fno-sanitize-recover=all -fno-omit-frame-pointer: 9/9 cases each, 18 executions total; both exit 0. No warnings suppressed. All final commands below exit 0.

| Case | Observation |
|---|---|
| 0 | Real run prepare performs no lower write; disjoint sealed 4096-byte snapshot survives scratch destruction. Actual submit queues fake request; nonwaiting finalize before callback leaves old authority intact and no ACK; callback, real finalizer, new RAW generation, CRC and exact bytes; one deferred mocked success ACK. |
| 1 | Exact BIO copy partially overwrites scratch then returns -EINVAL; fixture refuses staging, old generation unchanged; caller policy refusal modeled, not implemented in production. |
| 2/3 | Definitive lower error vs full bytes written then uncertain callback error, both -EIO, no new map, old bytes/CRC valid, reservations resolved and exactly one mocked error ACK. |
| 4 | Missing timestamp -EUCLEAN; old map retained. |
| 5 | Late speculative preparation failure -EINVAL after authority publication; no successful ACK; target failed. This is an existing behavior distinction, **not** proof that late preparation failure retains old generation. |
| 6 | Existing failed target -ENOSPC after submission; finalizer aborts, preserves old generation. |
| 7 | Unsupported-only callback -EOPNOTSUPP, preserves errno and old generation. |
| Requeue | Actual dispatcher decline with a younger queued follower restores untouched RAW descriptor to FIFO head, releases fake ordered owner/lane, wakes worker once, no ACK or staging. |

Repeated finalization and deferred delivery do not add a second mocked ACK. Successful run seals independently of source scratch. Native ACK delivery, requeue scheduling and submitter failure paths are still unqualified. Detached FUA remains excluded by exact source; worker FUA helper passes archived and existing flush-ordering tests, **not** actual native FUA or detach-with-FUA. No new production RAW fallback or capacity selection enabled.

Existing exact async read/GC source-composed host test Round038 (which reuses Round037 async write and older guarded regions) passed GCC/Clang ASan/UBSan, 10.418s. Existing GC and lower-I/O suites each passed under GCC and Clang ASan/UBSan: 42 bulk, 13 flush, 39 window, 10 preparation-slot, 6 codec-result, 6 publication-lifetime, 59049 lane-gap grids plus edge cases; GC forbidden 5, cost 9, recovery 14, rotation 9, engine rotation 15, high occupancy 8, scan scaling PASS. Existing ID175 source contract passed (1 test). Reexecuted archived Agent5 harness under GCC and Clang: quote, partial recopy model, detached RAW success/failed-fence model, 15 GC decode/relocate cases, worker RAW verify and real portable FUA helper, prefix ENOSPC/GC all PASS. No physical or native Linux qualification.

## Reproduction

From source candidate checkout, rootless:
```sh
timeout 90s python3 -B tests/runtime/native/round145-detached-raw-test.py
timeout 90s python3 -B tests/tools/round038-dm-async-read-verify.py host-test
timeout 90s make -C tests/suites -j4 CC=gcc OUT=/mnt/data/agent3/gcc SANITIZE=1 test-gc test-lower-io
timeout 90s make -C tests/suites -j4 CC=clang OUT=/mnt/data/agent3/clang SANITIZE=1 test-gc test-lower-io
timeout 90s python3 -B tests/runtime/native/source-contract-test.py SwapzProductionSourceQualification.test_idle_lane_submitter_dispatch_never_waits_inside_map
```

Archive replay: copy archived fallback and supplement to a scratch directory as round144-agent5-fallback.c and round144-agent5-admission.c (original bytes); compile predictor-sse2.c, predictor-avx2.c, predictor-avx512.c separately with -msse2/-mavx2/-mavx512f, same flags as original archive. Link fallback with src/kernel/{authority,codec,predictor}.c, corresponding predictor objects and -llz4; add -I src/kernel -I tests/runtime/native, -std=c11 -O1 -g -Wall -Wextra -Werror -fsanitize=address,undefined -fno-sanitize-recover=all -fno-omit-frame-pointer. ASAN_OPTIONS=halt_on_error=1:detect_leaks=1 timeout 90s binary. Full actual commands in raw logs.

First prerequisite attempt: direct git ls-remote failed DNS exit 128, recovered via exact pack. First new extended fixture compile error was duplicate definitions swapz_elapsed_ns and swapz_window_ewma_update (exit 1); removed host substitutes and use real header. First archive compile failed mapping/online-packing.c relative include (exit 1); corrected include path only, not archived source. Retained raw first-failure logs. All final executions PASS; candidate CI NOT_RUN, no Kbuild/native module/physical execution authorized. No claim of complete production integration, no claim of new allocated physical savings, no new original codec work.

## Artifacts

[Results and per-member artifact manifest](agent3-results.json), [losslessly encoded raw logs](agent3-raw-logs.tar.gz.base64.txt). Raw logs are stored as one base64 text archive (21 members, original bytes unchanged), decoded gzip tar SHA256 `10e9dcecf4626cffd69f0400b2b336e1b930c5a5e3cda32574a466ccfe55f27f`, 6354 bytes; encoded blob `5ff32551ffd210b4ecdb38c749e88fe0056be428`, SHA256 `8dde755019f3c470b94831324d32e115609b35824e91b77d40bcedb73e9804b2`, 8473 bytes. Decode in empty scratch directory:
```sh
base64 -d agent3-raw-logs.tar.gz.base64.txt > agent3-raw-logs.tar.gz
sha256sum agent3-raw-logs.tar.gz
tar -xzf agent3-raw-logs.tar.gz
```
Compare each member SHA256 to results JSON. No artifact expiry for committed blobs. Agent 1 should review source/test-only boundaries, independently execute and integrate candidate; native production acceptance stays blocked. No Round146.
