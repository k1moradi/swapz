# Round 125 Agent 11 — independently replayed MM/DM original ownership and lifetime

**REPORT_READY for exact source-only regression and reproducible host probes. Native qualification remains NO_GO; Phase A stays BLOCKED, AUTH=0.** This evidence does **not** accept activation or the archived R123 native fix as production behavior.

## Immutable identities and inputs

- [Round 125 ROUND_OPEN](https://github.com/k1moradi/swapz/issues/243#issuecomment-7254306579); freeze `1e2430a6ef73846239bf92bf560415645d421f81`, tree `57c2b217f53a12811c5a52c78c2e1a0e134b6b12`; task `fe29d529002fae1f3e6bcc62ec2d3676d92e45f3`, tree `0754b50857466cb22a153bc148ca4eb1478e88d7`; source [`72e4ccdbd5a29dd5f55507aa623e00279ceef265`](https://github.com/k1moradi/swapz/commit/72e4ccdbd5a29dd5f55507aa623e00279ceef265) sole parent task, tree `00d2e7dc8b4110f431b3e34b0a8e427d976cc57a`, only three new archived host fixture blobs, verified.
- Reused 18 original R119 artifact chunks (manifest 15272669102), validated individual checksums, complete pack 300,837,789 bytes SHA256 `4fc2d4dd45fb0a95f95a1b39c8c005b60fc6b1c98fb0d177365a74d42cdf55c5`, strict git index-pack, fsck, detached Linux commit `c339f4010dea8b0d754f84ace70cd1b089878ef8` tree `7494ea078a05b0b824c3f263260e45c1f78bcfd3`, twelve manifest files. R121 action artifact 15295656831 yielded exact genuine R120 connected diff (389,212 bytes) SHA256 `53abfa00564919e4bb8271a10f594902112c3aeb0b6db456955dcc9e5166ebf1`; inherited R111 source already in connected diff, not replayed twice.
- Exact frozen R121/R122/R123 overlays transferred in bytewise checked bounded chunks and verified by file SHA256 **and Git object hash before apply**:
  - R121 `e43f70e1a08c90805af80aa3d6ffdc537cc5489d`, 20,930 bytes SHA256 `db44de6682c3626f6627a2d05c6fbfcf18eea3a73b3df8615d9965ec3e648cac`.
  - R122 `65a7e1c7f2497093cb1d38ec184fb3f01d3cad26`, 9,862 bytes SHA256 `b79278647f44e204f57b9020476e819817ed9c817a5283a74cb650ba1e5aa7c4`.
  - Archived R123 guarded fix `00c6b7c91f24461243383c6f1c5a339aa3d50428`, 3,913 bytes SHA256 `68fdecfc8bfd468dd87369a2dfb58f02219aac8a17767b9cbf705adad259a7f0`.
- Exact test fixture Git blobs: [R122 actual-C tester](https://github.com/k1moradi/swapz/blob/fe29d529002fae1f3e6bcc62ec2d3676d92e45f3/tests/runtime/native/round122-original-bio-native-read-test.py) `e2710d4c202257a01dcdb9195577918605dca534` (SHA256 `812f38a869f21734c29fb8d8c65422303b7b13f022608516a679230c69bd202c`) and [archived R123 lifetime tester](https://github.com/k1moradi/swapz/blob/fe29d529002fae1f3e6bcc62ec2d3676d92e45f3/tests/archive/round123-agent11/round123-original-bio-lifetime-test.py) `6b3ffe0bfbbb4a894684df867c5fb5edef618b3a` (SHA256 `ea9009f7e8b23a53b3ae5273307839515d4159c1ca4276f453b5233f00a86d2f`), downloaded as checked immutable source, not reconstructed fixtures.

## Exact replay, independently run in R125

Restored source-only pinned Linux; applied exact R120 connected diff, then R121, R122 and optional R123 using `git apply --check --index --unidiff-zero --whitespace=error` and indexed apply. `git diff --cached --check` exit 0. On R122 pre-candidate, exact native blob checks PASS (4/4); on corrected R123 candidate, exact four postimage Git hashes PASS. Reverse-indexed check/reverse/reapply of R123 PASS. Independent reversal R123→R122→R121 recovered the genuine R120 preimages, then all three reapplied. **Eight original existing C/header source files** are byte-for-byte equivalent to R120 with new `SWAPZ_ROUND121_ORDINARY_ORIGIN_TEST` guard removed, **8/8 PASS**: `block/bio.c`, `drivers/md/dm-core.h`, `drivers/md/dm.c`, `include/linux/blk_types.h`, `include/linux/swapz_mm_carrier.h`, `mm/page_io.c`, `mm/round098-swapz/native-observation-controller.c`, `mm/swapz-trial-terminal.inc`. This is source guard-off comparison, not an actual normal Kbuild run.

| Executed actual-C test | GCC 14.2 | Clang 17 | Interpretation |
|---|---|---|---|
| Frozen R122 original BIO regression | **42/42 PASS** | Not rerun | Actual C extracted; source, callback anchors and 4-file guard-off PASS |
| R122 baseline lifetime | **45/45 PASS** | **45/45 PASS** | **Three known negative gap fixtures reproduce unsafe attribution**; baseline PASS means the *test* detected gaps |
| Archived R123 candidate lifetime | **51/51 PASS** | **51/51 PASS** | Three gaps refused; sync original READ still completes when DM debt retires but MM debt is retained; 4-file guard-off and callbacks PASS |
| Real pinned debt host probe | **26 assertions PASS** | **26 assertions PASS** | Real inline C ticket ownership, 192-slot saturation; remaining kernel dependencies modeled |
| Archived candidate owner host probe | **34 assertions PASS** | **34 assertions PASS** | Exact candidate helper logic with modeled gate/RCU/epoch/callback; not native scheduling |

The R122/R123 Python runners use GCC/Clang host `-std=gnu2x -Wall -Wextra -Werror -fsanitize=undefined -fno-sanitize-recover=all`; the two published independent probes also use `-fno-omit-frame-pointer`. GCC baseline + candidate and Clang baseline + candidate executions are **new R125 work**, not quoted historical counts. The initial Clang **baseline-only** compilation failed `-Werror` due unused model-injected debt inline functions. A local-only copied fixture added `-Wno-unused-function` for the baseline test (keeping `-Werror`); **45/45** and corrected **51/51** then PASS. No kernel, archived Python or production flag edits. Repetitions are not added to the distinct 45/51 case counts.

## What baseline and correction actually prove

Frozen R122: equal-geometry `BIO_REMAPPED` clone can be accepted; source SIO lacks an independently retained MM callback/debt requirement; DM preclone mint lacks independently retained native DM original callback ticket/wrapper. The archived guarded R123 candidate rejects these three cases using **already existing** MM SIO `SWAPZ_TRIAL_MM` and DM original `SWAPZ_TRIAL_DM` debt, and exact wrapper, under source RCU/terminal gate, without minting extra tickets, allocating refs or changing flags. Retained MM SIO ticket persists to original MM completion after synchronous DM callback debt has already retired; only original completes `READ_COMPLETE`, never clone completion. Native ordinary READ remains `REQ_OP_READ` **without** `REQ_SWAP`, WRITE retains `REQ_SWAP`. One-shot map note and original completed page byte witness remain under existing owners. Host tests prove modeled C behavior only; they cannot prove real concurrent lifetime safety.

## Reproducible source delivered, not just local hashes

- [`tests/archive/round125-agent11/a11-debt-probe.c`](https://github.com/k1moradi/swapz/blob/72e4ccdbd5a29dd5f55507aa623e00279ceef265/tests/archive/round125-agent11/a11-debt-probe.c) SHA256 `83bcd1cb3d7f844f6db2c43eb87c61a248a7f8fd1b55332fb45b411f60bdf4b4`, blob `c38e4706f1b8477b96fb0a267cd367f07cc0ae0c`.
- [`tests/archive/round125-agent11/a11-candidate-owner-probe.c`](https://github.com/k1moradi/swapz/blob/72e4ccdbd5a29dd5f55507aa623e00279ceef265/tests/archive/round125-agent11/a11-candidate-owner-probe.c) SHA256 `44b749113d2f306b86c8941b518c8364127e11f44411d7fe86367f47955faa92`, blob `d95b14b47879a5ace53f84e713aa6e8d2622fde7`.
- [Exact invocation and limitations README](https://github.com/k1moradi/swapz/blob/72e4ccdbd5a29dd5f55507aa623e00279ceef265/tests/archive/round125-agent11/README.md) blob `e3627adb31811e9ba3ceffcbd6488b6b0ab980c2`.

Both sources were verified against the previously executed R124 local SHA256 and separately rerun **four host processes** (GCC + Clang × 2 source files), all exit 0. These probes are isolated host fixtures, not native kernel-object or dtr/swapoff tests. The R123 candidate remains **archived, not merged into normal source**; do not quietly convert this source replay into a production fix.

## First failures, limitations, handoff to A1

The previous R124 compact transfer produced invalid base64/backreference and was properly rejected; the **R125** bounded per-chunk integrity-checked transfer recovered and all exact overlay and test hashes match. Current original Clang baseline first failed **unused fixture-function warnings as errors**, solved only in a local baseline fixture copy as described. No other compiler errors were hidden as qualification.

Native directed kernel and module objects, guarded symbol owner/import/export validation for `dm_swapz_ordinary_origin_snapshot`, `dm_swapz_ordinary_map_note`, and MM retained helper imports, native lockdep/RCU concurrency, actual dtr/swapoff/recorder join, source/user byte join and physical persistence remain **unqualified**. `flex`, `bison`, `bc` and `/usr/include/libelf.h` unavailable locally. Agent 10 owns the only hosted directed attempt. No new hosted attempt, module run, full build or CI rerun was initiated by Agent 11.

**A1 decision:** prefer full reviewed guarded R123 correction over frozen R122's three reproduced attribution gaps, but do not enable or claim native acceptance without actual object/linkage and lifetime proof. Propose to append the specific 45/51 baseline negative controls, 8-file guard-off equality and original vs. clone callback ownership as required tests in applicable shared standards at the next authorized integration; A11 does not edit shared standards during A10's writer lease.

AUTH=0, Phase A BLOCKED, observation UNKNOWN, persistence UNPROVEN, actual ORDINARY, experimental routes/opaque handoff/forced RAW/import OFF, native/physical NO_GO. No additional I/O, allocations, references, flag mutation, new exports, selector retuning, positive admission, branches, PRs, force changes, main ref movement, duplicate CI, or same-round peer dependence.
