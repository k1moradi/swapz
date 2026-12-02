# Round146 — Agent 3 detached singleton owner-guard execution

**Disposition: REPORT_READY for narrowly scoped production-source fail-closed guard plus source-composed host qualification. Native/physical NO_GO and Phase A BLOCKED remain unchanged.** No active feature enablement, new wait, codec/engine/authority modification, device access, module load, pressure generation or privileged I/O.

## Exact source and candidate

ROUND_OPEN issue #264 comment 7344507711; corrective notice 7344584712. [STARTED](https://github.com/k1moradi/swapz/issues/264#issuecomment-7348483065). Source freeze 9402f9cf359bc52d85caf10be183abadb5bf148b, tree 8d47f22566686f83de186d39dca83cdcacd7a709, unchanged kernel tree c2d5e5ecde65ae73c75d8e1d55d17fe5961f939f; verified original full pack run 46790522710 (16/16, SHA256 962d51013abfed229b26132c6225ece943ede4e7971d563d6366a244e2f54de8, strict index/fsck). Independently assembled the documented ten-file overlay from 79c005b477963543eca8decf8378a729142a4282 using exact blobs/modes: composite Git tree e1267374a3a1cece11863bbf8e4c828e5655f128, no mismatch. Independently downloaded run 46875860605 complete main transport (manifest 15600103795), 16 verified chunks, pack SHA256 6df7d7e65198823c3f36f823ad37086405384c3264d57a9b63a0138029031476, strict index/fsck. Local main reset clean to immutable integration base 79c005b477963543eca8decf8378a729142a4282; only Agent3 authorized files changed.

Local committed tree 80bf926896f644ed8f933cf367595c6dd26e45da and [connector-published immutable source candidate ed14571e2661e36b5f506fcfcffc61ca20e54b95](https://github.com/k1moradi/swapz/commit/ed14571e2661e36b5f506fcfcffc61ca20e54b95) have identical tree, same integrated parent 79c005b477963543eca8decf8378a729142a4282; local commit 0235abacfbdad1ca0c99ea05ac40bd1d109127ba differs only metadata. Source candidate read back with exact five Git blob IDs and compare confirms five changed paths, no peer or overlay diff. Full changed-path Git blobs and SHA256 hashes in [results](agent3-results.json).

## Production correction and error ownership

In src/kernel/dm-target.c `swapz_submitter_dispatch`, inside its existing queue lock while holding ordered-owner, explicitly refuse direct singleton dispatch when `gc_recovery.active`, `authority.gc_allocation`, or hard `REQ_PREFLUSH | REQ_FUA` is set. This prevents a contradictory retained-GC or hard ordering state from entering `swapz_process` in the `->map`-owned submitter, where worker GC recovery could otherwise wait for lower I/O. Open-segment placement capacity and existing readiness checks remain intact; no side effects on the quote. The failed admission returns the descriptor to FIFO head, retires submitter-active ownership, wakes ordinary ordered worker; no entry reference after worker may complete it. FUA remains with ordinary worker, no premature lower wait. The explicit GC allocation check is partly redundant with the real open-segment quote; we make **no claim of a frequent reachable runtime bug**, only narrow fail-closed guard for inconsistent/retained state. No gate changed.

The real finalizer was inspected. Existing earlier Round145 scenario 5 demonstrates late RAW_SELECTED speculative preparation error after an authority commit yields terminal upper error without pretending committed authority rolled back. It does **not** show failure-atomic rollback of previously committed prefix. No reorder of mapping publication or speculative retries was introduced; production finalization code remains unchanged. This distinction must be preserved by Agent1 review.

## Executed qualification

GCC 14.2.0, Clang 17.0.0, Python 3.13.5, x86_64; sanitizer new host fixture with -std=gnu11 -O1 -g -Wall -Wextra -Wconversion -Wshadow -Werror -fsanitize=address,undefined -fno-sanitize-recover=all -fno-omit-frame-pointer. Entire exact `swapz_submitter_dispatch` extracted with real `swapz_open_segment_fits` and `swapz_window_submitter_dispatch_ready`, otherwise synthetic BIO/lock/producer/lower notification. **9 baseline scenarios PASS per compiler, 5 targeted compiled semantic mutants per compiler all terminate at expected assertions** (18 passing cases + 10 negative kills), 3.60s replay, 97164 KiB max RSS. Positive RAW, compressed and negative lower response; GC recovery, allocator GC ownership, FUA, PREFLUSH, ZERO and follower FIFO refusal; exactly-once mocked completion, no mocked synchronous lower wait, original prepared bytes retained. This is a source-composed host witness, **not live Linux ->map or real native GC/FUA**.

The existing Round145 detached RAW source-composed regression initially failed compilation because its synthetic `bio` and `swapz_dm` lacked the newly read members/macros (first failure retained); updated only its host layout and flags, reran GCC/Clang ASan/UBSan 9 scenarios each PASS. Round038 async lower/write+read host test GCC/Clang sanitizer PASS; ID175 no-wait contract PASS; two existing terminal completion/ACK real-body contracts PASS. Both GCC and Clang `test-gc test-lower-io` SANITIZE=1 suites PASS (bulk 42, flush 13, window 39, slot 10, codec-result 6, publication-lifetime 6, lane-gap 59049 grids; GC forbidden 5, cost 9, recovery 14, rotation 9, engine rotation 15, occupancy 8 and scan scale). `make -C src/kernel KDIR=/usr/src/linux-headers-6.12.107+deb13-amd64 W=1 clean` and explicit `W=1 -j2 all` compile full kernel `.ko` warning-clean in 5.05s, **never loaded**. Exact local push-range repository policy PASS; canonical coding/testing standards co-changed meaningfully in same source commit.

Reproduce rootless from source candidate (all commands with outer 90-second watchdog):
```sh
timeout 90s python3 -B tests/runtime/native/round146-detached-dispatch-test.py
timeout 90s python3 -B tests/runtime/native/round145-detached-raw-test.py
timeout 90s python3 -B tests/tools/round038-dm-async-read-verify.py host-test
timeout 90s python3 -B tests/runtime/native/source-contract-test.py SwapzProductionSourceQualification.test_idle_lane_submitter_dispatch_never_waits_inside_map
timeout 90s python3 -B tests/runtime/native/source-contract-test.py SwapzProductionSourceQualification.test_completion_handoff_real_bodies_preserve_ownership_and_failure SwapzProductionSourceQualification.test_ack_batch_executes_actual_accounting_helpers
timeout 90s make -C tests/suites -j4 CC=gcc OUT=/mnt/data/round146-agent3/gcc SANITIZE=1 test-gc test-lower-io
timeout 90s make -C tests/suites -j4 CC=clang OUT=/mnt/data/round146-agent3/clang SANITIZE=1 test-gc test-lower-io
timeout 90s make -C src/kernel KDIR=/usr/src/linux-headers-6.12.107+deb13-amd64 W=1 clean
timeout 90s make -C src/kernel KDIR=/usr/src/linux-headers-6.12.107+deb13-amd64 W=1 -j2 all
GITHUB_SHA=$(git rev-parse HEAD) GITHUB_EVENT_NAME=push SWAPZ_PUSH_BEFORE_SHA=$(git rev-parse HEAD^) timeout 90s python3 -B tests/runtime/native/repository-policy-test.py --enforce
```

## Artifact manifest

[Exact results and all file digests](agent3-results.json). [Lossless raw stdout/stderr and exit files](agent3-raw-logs.tar.gz.base64.txt) are stored as the relative `agent3-raw-logs.tar.gz.base64.txt` (20 original members, member length/SHA256 in JSON) with immutable blob 80039ca8026f3f61353d0f95f776710fed547d79. Decode via `base64 -d agent3-raw-logs.tar.gz.base64.txt > logs.tar.gz`; decoded SHA256 db6a7f93c79785c622b263875ed42a7c619c5a9bd9465a80eff579ac494b56e6, 4773 bytes; encoded SHA256 fe898415e2cdd3ba811cb5a8e453d5b5a082ed9b5b805c3a6cc3854296b00737, 6365 bytes. Unpack into a private scratch directory and independently compare member hashes. There is no artifact expiration for Git blobs.

**Safety and scope:** AUTH=0, Phase A BLOCKED, UNKNOWN/UNPROVEN, ORDINARY, experiments OFF, native/physical NO_GO, 90s watchdog; no device I/O, no module load, no branch/PR/fork, no worker remote ref movement. Candidate hosted CI NOT_RUN. Agent1 alone reviews, merges source and appends current standards (preserve newer intervening main changes), and runs integration CI. The candidate's test gates do not establish native error-atomicity, live LKMM/lower callback ordering or allocated physical-block savings.
