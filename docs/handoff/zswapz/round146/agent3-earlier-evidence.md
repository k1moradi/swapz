# Round146 Agent3 — ordered DM terminal completion correction

**REPORT_READY** — actual production-source correction, deterministic host verification and kernel-object compile only. No activation or native execution. [STARTED](https://github.com/k1moradi/swapz/issues/264#issuecomment-7345720506).

## Verified baseline and overlay

Frozen source `9402f9cf359bc52d85caf10be183abadb5bf148b` / tree `8d47f22566686f83de186d39dca83cdcacd7a709`, kernel subtree `c2d5e5ecde65ae73c75d8e1d55d17fe5961f939f`. Independently validated all 16 chunks and full 254864321-byte SHA256 from transport 46790522710, manifest 15561468006; strict index and fsck pass. Direct Git DNS failed (128); used the already-completed corrected transport 46875860605 solely as exact-blob transport, independently verified its 16 chunks, strict index and fsck, not as the execution baseline. A tool call timed out during that second fsck; resumed and verified completion. Ten overlay file identities and modes matched immutable 79c005b477963543eca8decf8378a729142a4282 and staged tree e1267374a3a1cece11863bbf8e4c828e5655f128. Local main overlay commit cdf08234613cd22c7e9c04ffbc68c12c4523a60f. GCC 14.2, Clang 17, Python 3.13.5, liblz4 1.10.0.

## Defect and correction

In the actual asynchronous finalizer, terminal failure can be elected by another preparation producer during authority replay or the selected-RAW result wait while the selected producer itself returns success. Frozen source reproduced a zero finalizer return despite elected -EINVAL after the generation had been published. Delivery-time gating already prevented a false successful upper ACK, but the ordered result and successful-run accounting could misreport the run. The synchronous terminal region also failed to propagate a terminal errno observed after committed publication.

Two narrow acquire/read rechecks (21 production lines including comments) in [dm-target.c](https://github.com/k1moradi/swapz/blob/430ff54bbab6380c2427e73ee87ccbfa6783e7af/src/kernel/dm-target.c) before success classification. Preserve a nonzero existing error; otherwise propagate the elected terminal errno, falling back to -EIO only when absent. No publication move, rollback, retry of published generation, new lower wait, engine/authority/codec change, detached ownership transfer change, FUA fence change, or gate change. Synchronous recheck excludes detached windows. Independent delivery-time recheck retained.

Extended the existing [RAW regression](https://github.com/k1moradi/swapz/blob/430ff54bbab6380c2427e73ee87ccbfa6783e7af/tests/runtime/native/round145-detached-raw-test.py), using actual dispatcher, RAW-ready staging and RAW-only ordering tail, detach admission/submit/abort, callback kernel-conditional error election, preparation reference, finalizer and terminal ACK bodies with real engine/authority. Host BIO/locks/clock/lower/scheduler are adapters; unrelated full worker/telemetry and compressed greedy sorting are not exercised. The test aborts on synchronous lower call in admitted dispatch and per-BIO access after ACK. It checks retained mappings/bytes/CRC and one ACK, first-error precedence, actual FIFO decline, deferred and inline lower completion, submit failure, and synchronous/async post-publication errors. No claim that every future concurrent failure election is captured at the exact same point; delivery-time check remains necessary.

## Executed results

| Command / receipt | Exit | Result |
|---|---:|---|
| Initial expanded regression against frozen source | 1 | Expected failure of async finalizer assertion |
| Remove only new async recheck in host projection | 1 | Expected assertion failure |
| Remove only new sync recheck in host projection | 1 | Expected assertion failure after earlier scenarios pass |
| `timeout 90s python3 -B tests/runtime/native/round145-detached-raw-test.py` | 0 | 17 cases each GCC and Clang, 34 passes; 10.93s |
| `timeout 90s python3 -B tests/tools/round038-dm-async-read-verify.py host-test` | 0 | GCC/Clang strict ASan/UBSan; 10.82s |
| `timeout 90s make -C tests/suites -j4 CC=gcc OUT=/mnt/data/r146-a3/gcc SANITIZE=1 test-gc test-lower-io` | 0 | 20.98s; all markers pass |
| Same suite with CC=clang and separate OUT=/mnt/data/r146-a3/clang | 0 | 19.11s; all markers pass |
| Six focused production source contracts (exact invocation in source-contract.log) | 0 | 6/6, including RAW-selected failure, FUA fence, ACK batch, completion handoff, ordered lower owner and ID175 no-wait |
| Kernel dm-target.o compile, W=1 KCFLAGS=-Werror | 0 | 4.40s, 186112 KiB max RSS |
| git diff --check / repository-policy-test.py --enforce | 0 | Both pass |

Initial extended dispatch harness compile failed on unrelated compressed sorting signedness and missing host unlikely macro. Kept production sorting unchanged; composed the exact RAW-only tail under explicit singleton guard and added the host macro. Subsequent GCC and Clang execution passed. Raw logs preserve these failures. The negative-control script in the verification archive can be run from repository root after extracting as negative.py (arguments async or sync); each intentionally returns nonzero, without changing the production file. The full final regression uses -Wall -Wextra -Werror, ASan/UBSan, leak detection and 90s watchdog.

Compile-only: available Debian headers 6.12.107+deb13-amd64, header compiler GCC 14.2.0; actual running kernel 6.18.64. Staged exact kernel source/headers/Makefile plus canonical VERSION-generated swapz-version.h to scratch; `timeout 90s make -C /usr/src/linux-headers-6.12.107+deb13-amd64 M=/mnt/data/r146-a3/kbuild W=1 KCFLAGS=-Werror CC=x86_64-linux-gnu-gcc-14 dm-target.o`. Source compare exit 0; object digest in manifest. No matching running-kernel ABI qualification, full module link, modpost, load, privileged runtime, pressure or device I/O.

## Candidate and raw evidence

Local main execution commit `6aa01e750c0f0f61a1c9599546ec9e50af931de6` / tree `778b52540a8d9c7e636749d013765d0a42f535f4`. Publication [source candidate](https://github.com/k1moradi/swapz/commit/430ff54bbab6380c2427e73ee87ccbfa6783e7af) parent 79c005b477963543eca8decf8378a729142a4282, tree a53586cf0d4c7bdcb462427c4d93a802b7a4bf23 independently computed using a scratch index and matched connector tree; only four authorized files changed. Canonical coding/testing standards append in same source commit. Local repository-policy enforcement against local overlay parent passed. No branches, PRs, forks or remote-ref changes. Agent1 integrates.

[Machine results and SHA256 manifest](agent3-results.json). [Verification logs](agent3-verification.tar.gz.base64.txt), [suite logs](agent3-suites.tar.gz.base64.txt). Decode with `base64 -d agent3-verification.tar.gz.base64.txt > verification.tar.gz` (analogous for suites), verify decoded SHA256 and extract into a scratch directory. All 21 archived member hashes and sizes recorded; scripts archived with .txt suffix. Source diff is available directly from immutable source commit, rather than a whitespace-sensitive pasted patch.

AUTH=0; Phase A BLOCKED; ORDINARY; experiments OFF; native/physical NO_GO; 90-second watchdog retained. No actual allocated physical-block savings claimed; original-zswap decoding and integrated-current-main qualification outside this lane. Host/source results do not establish LKMM/native concurrency or physical qualification.
