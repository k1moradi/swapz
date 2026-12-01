# Round 141 Agent 2: REPORT_READY (rootless only)

## Immutable implementation and ownership

Frozen `d2f4d994a306cd4190c8f3dd9be4f9a1e5f00f05`, tree `8092d3acd1e7c36c23ba2b4bb75da6a46f4f68d6`. Revalidated all 17 retained transport artifacts (CRC, manifest/order/length/hash, strict index-pack/fsck, 58,527 objects). Pack 254,101,159 bytes SHA-256 `479d92da94e58e81affefdbfe743c483e7537a4af97d39805c5034b0968f6b11`. Exact R140 candidate `623a120a953edfa35075a0a412be8350bc4df170` tree `e1b73347b979abaf6c7bb1f15a109a4de695336c` restored. Local equivalent commits differ only in commit metadata, not tree contents. Sole local main, no branch/PR/fork/remote-ref movement. Agent 1 owns integration.

- Scoped diagnostic/readiness correction: [e8fc7a99ff9bb57dd04af90e2a1c656ece6a3a56](https://github.com/k1moradi/swapz/commit/e8fc7a99ff9bb57dd04af90e2a1c656ece6a3a56), tree `cef2574a4c8e515e93aef6a6e194b35cb82146fb`, parent exact R140 candidate.
- Final [candidate 41e32c15dad4cbe6a29bed95de3769fd2685cfc0](https://github.com/k1moradi/swapz/commit/41e32c15dad4cbe6a29bed95de3769fd2685cfc0), tree `9148c71075791a57d54b30e5f3de260b202d6725`, parent scoped correction. Local tested commit `3f1e3a78591961879dadd4d1e141b091a9ce0cf7`. Remote objects verified against local trees; direct git DNS unavailable. Remote main observed at task SHA `a6ebb26d15bb3de906feb3494f07bae7dca0f3d3` before report publication.
- Changed paths from frozen: docs/testing_standards.md, tests/runtime/benchmark/io-replay-test.py, tests/runtime/native/source-contract-test.py, tests/tools/fast-test.py. Exact postimage IDs in results JSON. Standards prefix preserved byte for byte. Actual replay and sustained implementation unchanged. No production change.

## Reproduction and correction

All tests run nonroot UID 1000, root-owned unwritable build/tests mode 2755, private HOME mode 0700; Python 3.13.5 both system and venv, GCC 14.2.0, Clang 17, Git 2.47.3, four-CPU quota, cpuset 0-4, 4 GiB memory. Frozen system full suite 183 tests, one failure and one error, exit 1, 16.713s: first child failure PermissionError fast-test.py:670 at ROOT/build/tests, six native leaf build failures, additional plan and striped-plan failures. R140 alternate full suite 184/185, exit 1, 96.752s: internal 90s watchdog, first failed test unknown, last observed test_python_partial_worker_completion_rejects_without_final_drain, not proven cause. Failed durations not complete-work baselines. Additional current frozen repetitions NOT_RUN; prioritized final candidate repeats. Prior R140 evidence remains immutable.

Keep verified R140 explicit private canonical parent, owned temporary cleanup, private native leaf builds, real CLI/default refusal. Tighten diagnostic attribution to complete source-known unittest records including docstrings/subtests, reject unknown/truncated/unrelated suffixes, preserve earlier genuine failure before timeout, bounded redaction; focused regression passed. Alternate direct actual replay profile 83 tests, 81 pass/1 error/1 existing skip, 118.503s. Error: fixed 0.5s startup sleep can send SIGTERM before actual handler, absent interrupted.json. Observe owned child caught SIGTERM and exact test regular file open through Linux /proc, bounded 6s readiness and original 6s exit, kill/reap owned child on failure. Actual CLI and signal retained. Focused alternate sustained test passed (4.438s). No independent scoped full-suite claim; final includes both.

Startup medians from three launches: system ~12ms, alternate ~820ms; site-disabled diagnostic only ~7-12ms, importtime confirms site initialization overhead. No actual test uses -S, changes interpreter/site, environment semantics, timeouts, or retry. Actual R140 alternate replay profile measured 137 venv replay subprocess.run calls aggregating 104.082s and six make calls 1.669s. Intermediate independent-case concurrency passed standalone (82 pass/1 skip) but 94.295s exceeded 90s; not qualified. Final bounds explicitly disjoint regular-file cases at four workers, joins all, checks futures in source order, retains serial mutation-dependent cases. Shared inputs immutable and native build outputs completed; no global mocks in parallel cases. Cache only identical canonical final-drain manifest/trace bytes per mode, publish after real CLI succeeds; copy into private per-case files. New regression validates actual independent generation and mutation isolation. No workloads/negative assertions removed, no interpreter bypass. No production performance claim.

## Qualification

| Trial | Passed | Suite seconds | Nested replay seconds | Exit |
|---|---:|---:|---:|---:|
| system1 | 185/185 | 23.298 | 16.715 | 0 |
| system2 | 185/185 | 22.811 | 15.959 | 0 |
| system3 | 185/185 | 23.238 | 16.55 | 0 |
| alt1 | 185/185 | 83.976 | not separately timed | 0 |
| alt2 | 185/185 | 82.411 | 75.393 | 0 |
| alt3 | 185/185 | 88.199 | 81.185 | 0 |

All six isolated final full source-contract runs pass, exact 90s watchdog intact. Slowest measured nested 81.185s (8.815s margin). Alternate first trial no durations instrumentation; whole suite 83.976s. Timing is measured-host evidence only, not unconditional reliability on slower hosts.

Independent replay 84 tests: 83 pass, one existing representative mlockall budget skip, 16.871s, exit 0. Independent eight-plan oracle exactly matches prior R138 witness hashes (R140 JSON carries witness): fixture, canonical manifest/trace, prefill/post image, write stream, all rows, exact 65,536+1,024 mixed work, 16,745 reads and 49,815 writes, short prefix 17,408 rows, each write control 4,352 rows. Verified independent per-wave pre-read image, no duplicate slots, actual check_plan rows and final image, prefix and mixed-wave/persistent equality. All hashes in JSON. Repository policy 18/18; push-style enforce, diff --check, strict fsck all exit 0. Fsck reports only dangling attempted metadata reconstruction commit, not corruption. Exact commands, timing and exits in JSON. No owner make test, hosted dispatch, native activation, swap/pressure/device tests or compression changes. Existing representative memory-lock safeguard and skip preserved. Linux proc readiness requires same-UID visibility; fails boundedly if unavailable.

Disposition: REPORT_READY for Agent 1 review/integration of rootless corrections, no authorization change. AUTH=0; Phase A BLOCKED; ORDINARY; production experiments OFF; native/physical NO_GO.
