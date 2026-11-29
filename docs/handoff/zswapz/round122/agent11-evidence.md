# R122 A11 — genuine native unflagged READ and original BIO ownership

**BLOCKED_KERNEL_OBJECT_PREREQUISITES; immutable source candidate ready for A1 integration.** AUTH=0; Phase A BLOCKED; experimental routing OFF; native/physical execution NO_GO.

## Identity and scope

- Issue #240, ROUND_OPEN comment 7251311130. Frozen source `e1a7c019128415bfab8371b5eddac5033c342b84`, tree `31102903b577bd2a47da6027e24b3fdb090d3c66`; task `ff1d998ae36a630e2ab7f5b94e3d25ae8b5a0a58`, tree `f800d4fd2fc8755c311d3c0c64fe49c18cba1911`.
- Source [74f99fafe5d346ea1d9ed49c02c1920198836002](https://github.com/k1moradi/swapz/commit/74f99fafe5d346ea1d9ed49c02c1920198836002), sole parent task, tree `7464ff7dda2ffc6edc00c195324eb2a80a7c4275`; four exact repository blobs read back. No main/ref movement, branches, PRs, forks or force updates. No same-round peer dependency. A10 retains sole writer lease; A1 integrates.
- Read frozen contracts, A11 assignment, AGENTS/AGENT_CONTEXT/VISION, coding/testing standards, R120/R121 interfaces and R121 A1 closeout. A3 target/canonical header and A10 workflow remain independent.

## Actual restoration

R119 manifest 15272669102 (run 46170807374/job 141058585035) and all 18 already materialized chunks: ZIP CRC, each length/hash, manifest SHA256 `9648dd50e1966ec1f8a2afe9282638e404b0b44f4bba0d4888f8aa714ec6d336`, pack 300837789 bytes SHA256 `4fc2d4dd45fb0a95f95a1b39c8c005b60fc6b1c98fb0d177365a74d42cdf55c5` checked. Manual equivalent restoration (not original transport utility), strict `git index-pack --strict --stdin`, detached shallow exact Linux `c339f4010dea8b0d754f84ace70cd1b089878ef8`, tree `7494ea078a05b0b824c3f263260e45c1f78bcfd3`, 97310 tracked files, clean initial tree, 12 manifest source hashes and `git fsck --connectivity-only --no-dangling` PASS. R121 artifact 15295656831 (run 46225067519), ZIP CRC/hash verified `10fdc8df4520e1b7e761d44929773ed50956336aa963d7329b40b211fa7f800c`; actual R120 connected source diff `53abfa00564919e4bb8271a10f594902112c3aeb0b6db456955dcc9e5166ebf1`, results manifest `7b0a8be51855e5e9678f065c0a5129c6ce91801995afbb5af13b85bc7261bfce`. R111 inherited in actual connected composition, not separately replayed. Strict indexed zero-context composition applied. Exact R121 overlay blob `e43f70e1a08c90805af80aa3d6ffdc537cc5489d`, SHA256 `db44de6682c3626f6627a2d05c6fbfcf18eea3a73b3df8615d9965ec3e648cac`, 20930 bytes, all eight existing preimages/nine postimages checked; indexed reverse/reapply passed.

## Source delta and behavior

[Patch](https://github.com/k1moradi/swapz/blob/74f99fafe5d346ea1d9ed49c02c1920198836002/tests/tools/round122-original-bio-native-read.patch) 9862 bytes, 99 insertions/31 deletions, SHA256 `b79278647f44e204f57b9020476e819817ed9c817a5283a74cb650ba1e5aa7c4`.

| Native path | Preimage | Postimage |
|---|---|---|
| drivers/md/dm.c | `fb6a55b8f8b9394670253fd204343d25abb74fe4` | `8f7e48c079a0de859af95b137a9f6cb1c4558f60` |
| include/linux/swapz_ordinary_origin.h | `2db4abcfe0c95b9acb4e632863c5ff13ee3bb0c3` | `eda762be64efadc4fde1114f0cb3b62522572c1e` |
| mm/page_io.c | `eb2f16f6e71ec9c743b41435660366cf94fcc646` | `4ae32889c3597556e44c980f0e60d74f147ed1ee` |
| mm/swapz-trial-terminal.inc | `8d8940d30ae5db8a684e0f69463b7b5e5e88daea` | `abbeb9e6bb436cf0767dfb1e8665f9170f59c6e4` |

Use actual native bio_op; READ does not require REQ_SWAP, WRITE still does; reject incompatible flags. Real MM SIO prepare with direction at native submit requires direct SWP_BLKDEV, matching swap info/bdev, exact one-page SIO bvec, folio slot/type, swapcache, lock/not-uptodate READ or writeback WRITE, exact submit iterator and no carrier/clone/remap/chain. No mint on arbitrary unflagged READ. DM preclone requires genuine key; clone owner checks exact original embedded io/key, both directions, target/device/sector, original and clone bvec ownership and extent, no split/requeue/chains. Pinned iterator uses bi_offset; SIO bi_vcnt not used as proof. DM final records aggregate success and authoritative map note only, not completion fact. Actual original SIO completion before bio_uninit/folio unlock (including synchronous callback) checks live single-page SIO and saved validated geometry, original direction, successful final and exact generation, overflow-checked saved-slot scope; consumed iterator not used. READ maps actual original page locally and unmaps even append refusal. Non-swapcache synchronous cases deliberately fail closed. No new flags/ref/alloc/I/O/export, no positive scope, both EACCES paths unchanged. Frozen shared declarations/struct unchanged; private helpers added. Canonical target header and guarded GPL linkage/layout must be reconciled by A3/A10/A1; no peer source consumed.

## Executed verification

- `runuser -u oai -- python ../round122-original-bio-native-read-test.py . --check-guard-off-index`: exit 0, 42/42 unique focused cases; repeated after strict reverse/reapply, not counted twice. GCC 14.2.0, `-std=gnu2x -Wall -Wextra -Werror -fsanitize=undefined -fno-sanitize-recover=all`. Actual 13 extracted C functions, actual frozen header and explicit host models. Cases include genuine modeled SIO READ versus arbitrary and flagged unowned READ; WRITE flag; wrong submit/original/clone direction; foreign bvec/device; changed identity; partial clone/offset; clone/chain; consumed original iterator and byte-exact fixture copy; short original bvec, stale folio, non-swapcache, non-direct, uptodate/unlocked; duplicate/stale/zero notes; aggregate/original errors, split/requeue, chained original, late retirement, withdrawn scope, reissue, zero mint, merged/typed/unsupported flags, nonlive/inactive, append refusal, no core final/no note. Submit/callback anchor checks PASS; four exact guard-off files PASS. [Test](https://github.com/k1moradi/swapz/blob/74f99fafe5d346ea1d9ed49c02c1920198836002/tests/runtime/native/round122-original-bio-native-read-test.py) SHA256 `812f38a869f21734c29fb8d8c65422303b7b13f022608516a679230c69bd202c`.
- `git diff --check` exit 0; exact zero-context full-index diff; `git apply --check --index --unidiff-zero --whitespace=error`, strict indexed apply, reverse check/reverse/reapply, worktree/index comparison exit 0. Standards exact append-only verified; new blobs `e529c6e5e16d72f4ffa8176ae731853c7beabe59` and `6c318c8dfdc0161743b2fb86c91ebfc92d123170`.

## Blocker and recovered errors

First actual local error: direct container curl exit 6 DNS; pinned connector transfer used, initial transcription assertion corrected, exact frozen SHA256 checked before application. First indexed check following unstaged reverse failed exit 1 (does not match index); all preimage hashes exact; `git update-index --refresh` and full strict indexed check/apply/reverse/reapply passed. No errors hidden as new qualification.

Actual R122 local prerequisites: `command -v flex`, `command -v bison`, `command -v bc`, `test -f /usr/include/libelf.h`: each exit 1. Historical R121 flex permission denied recipe127/defconfig2 is not a new R122 test. Do not repeat known futile build. No R122 A11 native object/link, worker CI, workflow or full build. No native/physical execution. Host C regression does not establish native concurrency, actual lower/user/dtr/persistence/auth join or physical correctness. Source candidate ready; native qualification remains BLOCKED.
