# Round 142 A2 — BLOCKED (full integrated tree transfer), executable-scope qualification

Engineering baseline `ca217204796b77341cc5bf1a93ae03908856eda1`, tree `f9e1eb17e4cfa5844939127f08330fa8b3a20919`. The exact remote commit is the no-source-change candidate. Tested local sole-main checkpoint `1efc5ae8761dae97033c7fc69bb885982fe9ec22`, tree `d2f6a7c35aaccdcc488594d217b56770459fec65`; NOT the complete integrated tree. No production or test source delta proposed.

## Restoration and scope

Verified prior 16-chunk pack (manifest/ZIP CRC, ordered name/length/hash, 254101159-byte pack SHA-256, strict index-pack/fsck, exact original commit/tree). Direct Git DNS failed (exit 128); local transfer of immutable postimages was incomplete. All 11 nonhistorical delta paths and four historical report paths (15/46 total) hash/mode verified. The remaining 31 historical document blobs were not materialized; 2688 versus 2719 leaf entries. Independent manifest-index metadata tree matches the target hash, not proof of complete byte restoration. Remote manifest and full nontruncated tree agree. See JSON for exact verified and missing postimages. The three owned postimages are `5d735bdf748e195709693496247a8cb605e64ef9` (replay), `136a9151747091549d05144d4ece64bc32c45747` (source contract), `65df902399a906092c298b3601fd9900f0bd3791` (fast-test). No obsolete-source-only claim.

## Isolated rootless trials

UID 65534; checkout and ignored build tree unwritable; per-run private mode-0700 temp parent; both Python 3.13.5; clean env as recorded in JSON. CPU quota 4 equivalents, five allowed logical CPUs; constrained taskset 0,1; memory limit 4 GiB. Commands and exit statuses in JSON. No site/interpreter/watchdog/assertion/workload change.

| Trial | Exit | Suite result | Wall s | Nested replay sampled s | Max child RSS KiB | Aggregate sampled RSS KiB | Peak processes | Sampled distinct lower bound |
|---|---:|---|---:|---:|---:|---:|---:|---:|
| system-full-1 | 0 | Ran 185 tests in 23.138s; OK | 23.368 | — | 159540 | — | — | — |
| system-full-2 | 0 | Ran 185 tests in 22.044s; OK | 22.195 | [15.275] | 159500 | 228396 | 7 | 277 |
| system-full-3 | 0 | Ran 185 tests in 23.364s; OK | 23.51 | [16.278] | 159536 | 227164 | 7 | 295 |
| system-constrained | 0 | Ran 185 tests in 24.037s; OK | 24.159 | [16.938] | 159792 | 229688 | 7 | 279 |
| alternate-full-1 | — | OUTER_TOOL_TIMEOUT; last test_identical_off_swapz_replay_contract; no terminal internal error | — | — | — | — | — | — |
| alternate-full-2 | 0 | Ran 185 tests in 89.524s; OK | 90.528 | [82.193] | 237224 | 718844 | 7 | 289 |
| alternate-constrained | 0 | Ran 185 tests in 97.200s; OK | 98.222 | [89.439] | 237316 | 718716 | 7 | 301 |
| alternate-full-3 | 0 | Ran 185 tests in 82.663s; OK | 83.707 | [75.381] | 237012 | 771900 | 7 | 284 |
| system-replay | 0 | Ran 84 tests in 16.091s; OK (skipped=1) | 16.299 | — | 158032 | 162176 | 6 | 198 |
| policy | 0 | Ran 18 tests in 1.957s; OK | 2.059 | — | 13696 | 29028 | 3 | 33 |

All completed runs left private TMPDIR empty. The initial alternate outer interruption was preserved, not counted as a pass or internal watchdog failure. The 50 ms sampler reports lower bounds and approximate nested spans, not exact launch counts; aggregate RSS double-counts shared pages. First system sampler did not see descendants; those fields omitted. Alternate two-CPU nested span 89.439 s, approximate 0.561 s margin, not broad timing headroom. Standalone replay retained the one representative mlockall budget skip.

## Independent checks and audit

Actual check_independent_cases worker injection: six cases, four-worker peak, case 1 ValueError completes before case 0 AssertionError, but main-thread unittest reports case 0 then 1; all futures joined, private case directories cleaned. Reviewed nine call sites: per-case distinct output names/private dirs, fixture inputs read-only, native helper build precedes fan-out, no global mocks in concurrent callbacks. Final-drain cache remains serial, immutable byte pairs copied into each private directory; actual cache-isolation regression passed. Real signal test observes owned child caught SIGTERM and regular-file descriptor, bounded 6 s readiness/communicate, finally kill/reap; later failure cannot overwrite the first record. Actual source-known diagnostic regression passed; complete known headers/status only, bounded capture, no child output exposure. No new defect established.

Independent eight-plan oracle: regenerate original mixed 65536+1024, 3 mixed modes, 4 write QDs and short prefix. Per-line canonical JSONL verification, duplicate-free waves, reads against pre-wave bytes, independent full post-image, write stream <QII plus payload; compare actual check_plan. All 65 fields (eight plans x eight fields plus fixture digest) exactly match immutable R138 results blob ecb23284cc7beea87877b35f1bfd4acfe51a8f52; short prefix and wave/persistent equality pass. Full digests in JSON.

Policy 18/18; push-style enforcement, diff and strict fsck exit 0 on local checkpoint. Exact whole-tree local enforcement BLOCKED. Separate hosted evidence, not a substitute: integrated run 46666747120 completed success; jobs 142710670918 source contract, 142710670791 policy and 142719787397 aggregate succeeded; aggregate emitted EXACT_SHA_ROOTLESS_CI_COMPLETE=ca217204796b77341cc5bf1a93ae03908856eda1. No hosted dispatch.

## Disposition

BLOCKED on complete local integrated-tree qualification. Archive this partial but exact executable-scope evidence; retain integrated source unchanged. No speculative optimization or test weakening. No other agent dependencies, no branch/PR/fork/worktree/ref updates, no owner make test/fast_test, no native/device/physical actions. AUTH=0; Phase A BLOCKED; UNKNOWN; persistence UNPROVEN; ORDINARY; production experiments OFF; native/physical NO_GO. A1 sole integrator.
