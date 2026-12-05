# R161 A10 - exact native infrastructure; source restore PASS, native build and LKMM BLOCKED

## New work and exact identities

Source scope: immutable R161 assignment dcb84f52a76bfe4cc322061ccddc422417017e61; [R160 source run](https://github.com/k1moradi/swapz/actions/runs/47450970120), job 145452340643, artifact 15902323705, engineering commit dfa9869c2e6289738773a797f2200d9da9873b29, parent cd2f450b13928f8d1d3f240858158d7961b27924. No new CI launched; no R159 full-link or R160 combined host replay. All work in private staging; only handoff files on main.

**Full source blocker removed in this session.** Downloaded every historical R119 source chunk from [run 46170807374](https://github.com/k1moradi/swapz/actions/runs/46170807374), 18/18 ZIP digests matched. Verified all inner chunk lengths and SHA256s, 300837789-byte pack, strict index-pack, original Linux 7.3.0 commit c339f4010dea8b0d754f84ace70cd1b089878ef8, tree 7494ea078a05b0b824c3f263260e45c1f78bcfd3, clean original checkout, 97310 tracked files, 102990 reachable objects, connectivity fsck and all 12 manifest-pinned file hashes. Pinned R160 ZIP and restore helper blob checked, helper executed: R160_JOINED_SOURCE_VERIFIED 164 3829959; independent restore agreed byte-for-byte. Verified all 59 Linux postimages in a private original source overlay. Original R126 config and flags receipt hashes verified. Exact artifact IDs/hashes and model hashes are in [source-identities.json](source-identities.json), raw source receipts [restore.log](restore.log), [pinned-restore.log](pinned-restore.log).

**Concrete test-only Kbuild change:** [full-index patch](kunit-kbuild.patch.txt) adds five lines to original block/Makefile, no production or peer function changes. The test object is selected only with explicit SWAPZ_R161_CENSUS_KUNIT=1 and CONFIG_KUNIT=y/m. Ordinary linkage unchanged even with KUNIT=y. Actual patch apply/reverse/reapply and exact pre/post Git blobs verified; diff --check for patch clean. Real GNU make selection test 9/9 rows correct ([raw log](kbuild-optin.log), [test wrapper](check-kbuild.mk.txt)). Candidate unchanged: block/swapz-census-bio-kunit.c blob 0ead9440f597468fe520ab43ca39fe9fb4a58092, six orders times four error sources = 24 serial BIO chain permutations. Those are planned test cases, NOT 24 passes.

## First verified failures and numeric status

Exact 7.3 tree + original config copied, requested KUNIT=y, KUNIT_ALL_TESTS=n, KUNIT_AUTORUN_ENABLED=n. GCC 14.2.0, GNU Make 4.4.1, ld 2.44; original config was gcc 13.3.0. Actual olddefconfig exit 2: /bin/sh: 1: flex: not found at scripts/kconfig/lexer.lex.c, scripts/Makefile.host:9 (underlying exit 127). [Raw first failure](olddefconfig.log). Missing bison, bc and gelf.h also observed; no rootless apt candidates ([log](apt-download.log)), DNS unavailable ([log](network-toolchain.log)). No installation or privileged operations. Effective config NOT_GENERATED; kernel object compilation, KUnit KTAP, RT lockdep/KCSAN compile and all native execution NOT_RUN. A6.12 headers are not the pinned Linux source and were not used.

Exact original LKMM model and both R160 A5 litmus bytes hashed; [fixed epoch](R160-fixed-recovery-epoch.litmus.txt) invocation exit 127 (herd7 not found, [raw log](herd7.log)); [scope-less invalidation](R160-scope-less-invalidation.litmus.txt) NOT_RUN. Original model README requires herd7 7.58 or newer. No tool version or actual Observation outcome exists. No predicted Never reported as measured.

| Item | Result |
|---|---|
| Historical source chunks / original file identities | 18/18 ZIP, 97310 tracked, 102990 objects, 12/12 manifest file hashes |
| Joined source | 164/164, 3829959 B, 59/59 Linux overlay bytes hashed |
| Kbuild patch path | 1, forward/reverse/reapply PASS |
| Make opt-in matrix | 9/9 expansion checks; not native compile |
| Native KUnit | BLOCKED_PREPARE, 0 objects, 0/24 executed |
| LKMM | BLOCKED_TOOL, 0/2 model executions |
| Runtime/physical | NOT_RUN / NO_GO |

[Reproduction](reproduction.md) records exact tested restore/selection/build attempts and separate guard-on/off object compile instructions for a pre-provisioned toolchain. [Native concurrency design](native-concurrency-design.md) specifies real chained BIO race, exact ordered allocator/mailbox/terminal/clone identity and cancellation/retirement refusal, guard-off, RT lockdep and KCSAN gates. Future commands/designs are unexecuted. Current R160 old mailbox stage_open and no native producer remain blocked; never promote through fixtures. No positive native admission or capacity/savings claim.

## Gate disposition

AUTH0; Phase A BLOCKED; observation UNKNOWN; persistence UNPROVEN; ORDINARY; experiments OFF; Phase B OFF; registration -EACCES; watchdog 90s; runtime/physical NO_GO. No install/load, swapon/swapoff, format, device writes, boot, privilege change or bypass. Full Linux source is now verified and independently available; local toolchain is the actual remaining blocker for this lane. A1 retains combined integration and qualification authority. Machine-readable result: [agent10-results.json](agent10-results.json). Delivery status BLOCKED (native toolchain), with reusable tested patch and source receipt.
