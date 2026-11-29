# R125 A11 — independent exact composed MM/DM lifetime replay

**REPORT_READY — exact composed source and host replay completed. Native qualification remains BLOCKED.** AUTH=0; Phase A BLOCKED; observation UNKNOWN; persistence UNPROVEN; actual ORDINARY; experimental switches OFF; native/physical NO_GO. No new native or physical execution, I/O or exports.

## Immutable identity and candidate

[Issue #243 ROUND_OPEN](https://github.com/k1moradi/swapz/issues/243#issuecomment-7254306579), freeze `1e2430a6ef73846239bf92bf560415645d421f81` tree `57c2b217f53a12811c5a52c78c2e1a0e134b6b12`, immutable task `fe29d529002fae1f3e6bcc62ec2d3676d92e45f3` tree `0754b50857466cb22a153bc148ca4eb1478e88d7`, sole parent freeze. A11 [assignment](https://github.com/k1moradi/swapz/blob/fe29d529002fae1f3e6bcc62ec2d3676d92e45f3/docs/handoff/zswapz/round125/agent11-exact-replay-p0.md), binding contract, R124 closeout and both R123 reports reviewed. No same-round peer input.

[Probe/standards source candidate 374ff3799a5e6935f36803324746c8d10bbb4fc9](https://github.com/k1moradi/swapz/commit/374ff3799a5e6935f36803324746c8d10bbb4fc9), sole parent task, tree `8faa71460124732d095c4a2a795624c5d6c11bc4`, exact three changed paths and Git blob readbacks verified. It publishes the **actual two R124 probe files, rerun now**, and a meaningful append to canonical testing standards in the same commit. Standards full preimage `b8eaa0ef165eb80a92554485bf4abebca271d877` preserved, append 1366 chars, new blob `286d88037a6d289796eaf8ca5cc0863319982d7a`, exact full readback, 4 insertions/0 deletions. No direct-main write, policy execution or workflow triggered. A1 reconciles the append when integrating other candidates.

The existing archived [R123 guarded overlay](https://github.com/k1moradi/swapz/blob/fe29d529002fae1f3e6bcc62ec2d3676d92e45f3/tests/archive/round123-agent11/round123-original-bio-lifetime.patch) is now independently reproducible and recommended for A1 **source review and subsequent directed qualification**, not automatically accepted. No duplicate product patch: the candidate already exists under the exact archive path, 55 additions/2 deletions, four native files. Earlier source ef65a5e38869ae95b95efb5cef2ce956ca8f9767 remains archived and unaccepted until A1 decision.

## Actual restoration and transfer

Reused mounted R119 manifest 15272669102 and 18 chunks; ZIP CRC and manifest SHA256 `9648dd50e1966ec1f8a2afe9282638e404b0b44f4bba0d4888f8aa714ec6d336`, every chunk length/hash, 300837789-byte pack SHA256 `4fc2d4dd45fb0a95f95a1b39c8c005b60fc6b1c98fb0d177365a74d42cdf55c5` verified. Installed exact manifest shallow boundary. File-based `git index-pack --strict` exit 0, pack name hash `e8cfed29deaaa3841707c40c1313a44288f769ec`; detached exact Linux `c339f4010dea8b0d754f84ace70cd1b089878ef8` tree `7494ea078a05b0b824c3f263260e45c1f78bcfd3`, 97310 tracked, 12 manifest source lengths/hashes, `git fsck --connectivity-only --no-dangling` exit 0. R121 artifact 15295656831 ZIP CRC/SHA256 `10fdc8df4520e1b7e761d44929773ed50956336aa963d7329b40b211fa7f800c`, actual R120 connected diff 389212 bytes SHA256 `53abfa00564919e4bb8271a10f594902112c3aeb0b6db456955dcc9e5166ebf1`; also verified R111 connected diff and results manifest hashes `eb83b239cee6e378a7d00f2998f9a7e4bb78371cdaf70f637611b6481ddfe50d` / `7b0a8be51855e5e9678f065c0a5129c6ce91801995afbb5af13b85bc7261bfce`. R111 inherited in exact connected R120, not separately replayed. No historical binary credit.

R120 `git apply --check --index --whitespace=error`, indexed apply, diff check, indexed reverse check/reverse, clean index, check/reapply, worktree/index comparison all exit 0.

**First transport error**: raw GitHub curl exit 6, could not resolve raw.githubusercontent.com. An initial tool invocation with unsupported yield argument and streaming session also failed before restoration; normal synchronous container execution recovered. This time no failed base64 transport was repeated. Copied exact UTF-8 connector text in newline-bounded chunks, checked `wc -lc` and full Git `hash-object` plus SHA256 *before* apply or running tests. R121 chunks 95/120/91/104/98 lines (4186/4196/4181/4183/4184 bytes), R122 62/72/36 lines (4167/4170/1525 bytes), R122 verifier 109/73/34/53 lines (4837/4842/4797/4237 bytes). Small archived patch and test transferred as complete exact text. Every assembled blob matched, no unresolved transfer error.

| Input | Bytes | Git blob | SHA256 |
|---|---:|---|---|
| R121 overlay | 20930 | `e43f70e1a08c90805af80aa3d6ffdc537cc5489d` | `db44de6682c3626f6627a2d05c6fbfcf18eea3a73b3df8615d9965ec3e648cac` |
| R122 overlay | 9862 | `65a7e1c7f2497093cb1d38ec184fb3f01d3cad26` | `b79278647f44e204f57b9020476e819817ed9c817a5283a74cb650ba1e5aa7c4` |
| R123 overlay | 3913 | `00c6b7c91f24461243383c6f1c5a339aa3d50428` | `68fdecfc8bfd468dd87369a2dfb58f02219aac8a17767b9cbf705adad259a7f0` |
| R122 verifier | 18713 | `e2710d4c202257a01dcdb9195577918605dca534` | `812f38a869f21734c29fb8d8c65422303b7b13f022608516a679230c69bd202c` |
| R123 verifier | 9515 | `6b3ffe0bfbbb4a894684df867c5fb5edef618b3a` | `ea9009f7e8b23a53b3ae5273307839515d4159c1ca4276f453b5233f00a86d2f` |

All R121/R122/R123 `git apply --check --index --unidiff-zero --whitespace=error`, indexed apply, reverse check/reverse, recheck/reapply and final worktree/index/diff checks passed. Exact nine R122 postimages:

- block/bio.c: `a627659522c54a9abd7a2e46fe2499b2303547ef`
- drivers/md/dm-core.h: `a7c397db076caef219f4789cae02a35ee5fea7e5`
- drivers/md/dm.c: `8f7e48c079a0de859af95b137a9f6cb1c4558f60`
- include/linux/blk_types.h: `9ab7f315c1a3ad69e09c8d93b91eee9821fdec0d`
- include/linux/swapz_mm_carrier.h: `85a382cb0097acab258fdbe961ed326bafbf2f6e`
- include/linux/swapz_ordinary_origin.h: `eda762be64efadc4fde1114f0cb3b62522572c1e`
- mm/page_io.c: `4ae32889c3597556e44c980f0e60d74f147ed1ee`
- mm/round098-swapz/native-observation-controller.c: `f17fe3fbf9f0d1c3c5bda502ca0a170fc3203df8`
- mm/swapz-trial-terminal.inc: `abbeb9e6bb436cf0767dfb1e8665f9170f59c6e4`

Candidate exact postimages:

- drivers/md/dm.c: `25a0534d818a11c492ca5a077149c9fcec79048e`
- include/linux/swapz_ordinary_origin.h: `a5ad7a54889ad37cfe244b7933c9a23cca380604`
- mm/page_io.c: `a66bd7dc4a05df19ba0eeeeca3607f75ee695824`
- mm/swapz-trial-terminal.inc: `d602dc8b606819ece6cf2939b28d89bea2651d5b`

## Executed source regression and reproduced conflict

GCC 14.2.0 (Debian 14.2.0-19), the exact archived scripts invoke `-std=gnu2x -Wall -Wextra -Werror -fsanitize=undefined -fno-sanitize-recover=all`; baseline additionally `-DBASELINE -Wno-unused-variable` for the unused fixture gate. Offline local container uid 0; only ordinary host processes and file operations, no native, privileged device or kernel execution. Exact R122/R123 scripts staged next to each other because R123 pins R122 fixture SHA and AST extracts its literals. From the staged Linux directory:

- R122 composed stage: `python ../round122-original-bio-native-read-test.py .` exit 0, **42/42** actual extracted-C cases, actual submit/callback placement PASS. Reversed R122 into index then reapplied to worktree, ran with `--check-guard-off-index`: 42/42 again, 4/4 exact guard-off; not double-counted.
- R122 composed stage: `python ../round123-original-bio-lifetime-test.py . --baseline` **45/45**, exit 0, including the three deliberately exposed frozen defects: same-geometry remapped clone accepted, SIO without retained MM ticket accepted, DM original without retained callback ticket accepted.
- Candidate worktree, R122 index: `git apply --unidiff-zero --whitespace=error ../r123.patch`; `python ../round123-original-bio-lifetime-test.py . --check-guard-off-index` **51/51**, exit 0, actual original callback anchors and 4/4 exact guard-off. 42 inherited + 9 new; refuses all three gaps, unwrapped original, closed/faulted terminal debt, detached MM ticket, and terminal WRITE fault. Positive synchronous original READ after DM ticket detach/put with live MM ticket passes; READ flags remain native.
- Strict candidate roundtrip followed by full reverse R123/R122/R121 to R120, compared guard-off candidate text against the R120 originals for eight pre-existing native files, all **8/8 PASS**; new canonical header absent in R120 and included only under guard. Final strict reapply of all three and `git diff --cached --check` and `git diff --exit-code`: exit 0. Both EACCES source guards intact (mm/zswap.c:1077, mm/round098-swapz/native-observation-controller.c:238); zswap.c unchanged from R120 postimage `942161e3ddfc0214162835952126224c443c6a35`.

The earlier #241 [7252952296](https://github.com/k1moradi/swapz/issues/241#issuecomment-7252952296) 45/51 claims are now independently reproduced on exact inputs, not inherited. Later #241 [7253486809](https://github.com/k1moradi/swapz/issues/241#issuecomment-7253486809) source-only result did not execute these controls. This resolves the test-scope conflict; it is not proof that a missing ticket or remapped clone is reachable in a live kernel under the current negative admission gate.

## Exact reproducible probes

Both R124 isolated sources recovered from the supplied probe ZIP, local SHA256 and Git hashes checked, exact published blobs match. GCC 14.2.0 and Clang 17.0.0, each 26+34=60 assertions, **4/4 compile and execute exits 0**. Actual pinned debt header blob `d1d2fc65084936380c211094ce6f073273596338` SHA256 `9ee6692694e7e1c05481a6c801a4f6652cb54c4ad4969e70c46f5ceb4a5a3ecc`. These do not add 60 to the directed case counts.

| Source | Git blob | SHA256 | Checks per compiler |
|---|---|---|---:|
| [a11-debt-probe.c](https://github.com/k1moradi/swapz/blob/374ff3799a5e6935f36803324746c8d10bbb4fc9/tests/archive/round125-agent11/a11-debt-probe.c) | `c38e4706f1b8477b96fb0a267cd367f07cc0ae0c` | `83bcd1cb3d7f844f6db2c43eb87c61a248a7f8fd1b55332fb45b411f60bdf4b4` | 26 |
| [a11-candidate-owner-probe.c](https://github.com/k1moradi/swapz/blob/374ff3799a5e6935f36803324746c8d10bbb4fc9/tests/archive/round125-agent11/a11-candidate-owner-probe.c) | `d95b14b47879a5ace53f84e713aa6e8d2622fde7` | `44b749113d2f306b86c8941b518c8364127e11f44411d7fe86367f47955faa92` | 34 |

From the published archive directory, set LINUX to the R119/R120-or-later exact staged Linux root (the pinned debt header is unchanged):

```sh
for compiler in gcc clang; do
  for probe in a11-debt-probe a11-candidate-owner-probe; do
    "$compiler" -std=gnu2x -Wall -Wextra -Werror -fsanitize=undefined \
      -fno-sanitize-recover=all -fno-omit-frame-pointer \
      -I "$LINUX/include" "$probe.c" -o "/tmp/$probe-$compiler" || exit 1
    "/tmp/$probe-$compiler" || exit 1
  done
done
```

Expected 26 debt-helper assertions (including 192-slot saturation, wrong/missing owner, duplicate/attached ticket refusal, detach/put) and 34 isolated candidate-owner assertions (scope tuple, gate, stale epoch, original endio and synchronous retirement). Kernel RCU, gate, callbacks, folios and I/O services explicitly modeled; not native concurrency.

## Native source review and remaining qualification

- Actual MM `swap_add_folio` (page_io.c:377) retains SIO ticket before submission; READ submit (812–827) initializes REQ_OP_READ alone; WRITE retains REQ_SWAP. Actual `bio_await` (block/bio.c:1591–1604) sets native wait endio and REQ_SYNC before submit. DM `dm_submit_bio` (2643) enters callback/entry debt before live table; selected preclone (2552) requires wrapper and existing DM ticket. Clone uses actual shared bvec and original key, not local target token. `blk_partition_remap` sets BIO_REMAPPED; `bio_set_dev` clears it. Candidate rejects remapped clone even with equal geometry; no native flag changes.
- MM wrapper (mm/swapz-trial-terminal.inc:274–313) takes DM debt and restores original endio under terminal gate, invokes callback outside gate, puts ticket afterward without dereferencing original BIO after callback. Synchronous wait may return after DM ticket detaches; terminal SIO proof must rely on existing MM debt, not still-attached DM debt. Native original fact hooks (page_io.c:685/747) precede bio_uninit and native MM take/put/free paths (537–554,708–728). New helper uses same RCU->IRQ-safe terminal spin gate, atomic area epoch, bounded 192-slot existing debt find; no new lock held across callback, no new allocation/ref, no I/O. Source ordering inspected, actual concurrent scheduling not established.
- Canonical target forwarding header and target unchanged from R124. Both core target functions `dm_swapz_ordinary_origin_snapshot` and `dm_swapz_ordinary_map_note` have actual definitions but no guarded EXPORT_SYMBOL in composed core. Candidate MM helper declarations are built-in only; no invented exports. Object/linkage and module import/export ownership remain unqualified. Local flex, bison, bc, libelf.h absent; no A11 kernel build or modpost attempted. A10 solely owns directed attempt. Actual lockdep/RCU races, swapoff/dtr joined teardown, independent byte witness and persistence remain unproved. No native GO.

**Recommendation:** accept the reproducible archive and same-commit standards proposal for integration by A1. Review the existing exact R123 guarded patch as a source candidate after this independent replay, with no automatic promotion; retain negative gates and require native qualification separately. No ref movements or same-round dependencies, A10 lease untouched.
