# Round 145 — Agent 2: exact source-contract and replay reliability

**BLOCKED for overall replay qualification (real venv internal-watchdog failure); exact source restoration PASS; alternate interpreter full 185-test suite PASS; four independent standalone replay trials PASS with one existing protection skip each.** No source, test, watchdog or CLI changes.

## Exact source and prerequisites

Frozen checkout `9402f9cf359bc52d85caf10be183abadb5bf148b` / tree `8d47f22566686f83de186d39dca83cdcacd7a709`, parent `b43adbca69ce3d4c5419504599c159604e60dc73`; task `f49ac2c19cb7260f97631af464bda8314e985122`; engineering ancestor `e5c724e63b53c69ca877535eef9344edc0a0e4dd` / `d438708bd2bdba6a2a228baba00cd9a51c31800c`. Fresh run 46790522710, job 143151502054: 16/16 chunk ZIP names/CRCs/size/SHA/order, manifest consistency and exact 254864321-byte pack SHA256 `962d51013abfed229b26132c6225ece943ede4e7971d563d6366a244e2f54de8`; strict index-pack and full strict fsck exit 0. Local main only, 2770 leaves, all 69 ancestor postimages verified; src subtree identical (`1254751ad0bf2829ca2e7cbc98daa04db1a3f957`). Current remote main observed `6a21fe7a478584d33ad9b8df140102cdad278fe0` is four commits/61 docs-only paths ahead; no current-tip test claim. See [independent preflight receipt](agent2-preflight.md), [results](agent2-results.json), and [artifact manifest](agent2-artifact-manifest.json).

Source-contract script blob `136a9151747091549d05144d4ece64bc32c45747`, SHA256 `740c4d64eb8b3b6921242df958daa697b226146d642ab1108a48bc7aae07eb31`; replay blob `5d735bdf748e195709693496247a8cb605e64ef9`, SHA256 `0c3c5d993971dccec60005156e9145f3e47649a0723e4d3fefb4baf9ad11cdd9`. Both exact frozen source scripts unchanged; no new tests. Existing source-contract count 185 and replay count 84. Both Python 3.13.5, different builds (venv July 15 2026 vs system June 25 2025), gcc 14.2, Clang 17, Make 4.4.1, liblz4 1.10.0. Unprivileged uid 1000; CPU affinity initially 0-4, cgroup quota 4 CPUs, memory.max 4 GiB, memlock 8 MiB. No package mutation or generated memory pressure.

## Executed full source-contract

| Interpreter / affinity | Tests | unittest s | Exit / conclusion |
|---|---:|---:|---|
| /opt/pyvenv/bin/python3 / 0-4 | 185 | 121.141 | FAILED (1 failure); numeric exit unavailable after observer tool disconnect |
| /usr/bin/python3 / 0,1 | 185 | 71.071 | 0 / OK |

Command in both cases: selected interpreter `-B tests/runtime/native/source-contract-test.py -v`. First meaningful failure at source-contract-test.py:2254 in test_identical_off_swapz_replay_contract: status=internal-watchdog-timeout, first_failed_test=unknown, last_observed_test=test_write_qd_batch_matches_individual_immutable_plans, watchdog_seconds=90. The last observed test is not proven causal. Initial observation wrapper disconnected before child finished; actual child continued and wrote the complete terminal failure log. Do not invent numeric exit or outer RSS/process counts for that run. This was the test's own internal watchdog, not the disconnected tool's timeout. No automatic retry to replace the failure.

System full suite exit 0: observer wall 71.362 s, nested child first/last observed 8.558/48.441 s (39.883 s interval, approximate 50.117 s headroom); sampled peak 7 processes, 189 distinct observed PIDs, summed tree RSS 288948 KiB, rusage maxrss 144688 KiB, nested child sampled RSS 109920 KiB. Observer polls at 250ms; sampled duration is approximate and lower bound on lifetime; sampled process counts may miss short-lived children; RSS sums can double count shared memory.

## Matched independent standalone replay

Actual unchanged CLI: selected interpreter `-B tests/runtime/benchmark/io-replay-test.py -v`. Sequential ABBA order on CPUs 0,1; A=venv, B=system. Four complete runs exit 0, 84 tests each, one existing protection skip each: representative plan BLOCKED: mlockall budget unavailable. That skip is not representative-data qualification; no privacy workaround.

| Trial | unittest s | outer wall s | 90s budget minus unittest s | Peak sampled processes | Peak summed tree RSS KiB |
|---|---:|---:|---:|---:|---:|
| venv 1 | 98.433 | 99.392 | -8.433 | 5 | 557884 |
| system 1 | 34.911 | 35.283 | 55.089 | 7 | 182940 |
| system 2 | 34.878 | 35.293 | 55.122 | 6 | 184072 |
| venv 2 | 99.587 | 100.599 | -9.587 | 5 | 558832 |

Venv mean 99.010s, range 1.154s; system mean 34.8945s, range 0.033s. Venv approximately 2.84x slower on these matched runs. These are standalone timings, not nested watchdog results. System full nested execution independently passed. Difference is reproducible in this limited sample but not proof of the interpreter build alone causing it; uncontrolled host/cache differences remain. Two samples per interpreter, not a statistical population estimate. Full venv two-CPU repeat and additional matched nested pairs NOT_RUN; do not claim all matrix cells. Minimal isolated reproduction (command not separately run, exact failure observed in full suite): `taskset -c 0,1 /opt/pyvenv/bin/python3 -B tests/runtime/native/source-contract-test.py SwapzProductionSourceQualification.test_identical_off_swapz_replay_contract -v`. Keep sys.executable, exact workload, 90s watchdog, all negative tests, private fixtures and cleanup; no interpreter substitution to hide a failure. Investigate actual interpreter/runtime cost before any optimization or qualification decision.

## Raw evidence and safety

[Artifact manifest](agent2-artifact-manifest.json) indexes a lossless 13176-byte tar.xz in eight ordered binary parts. All eight uploaded blobs match the original local part Git IDs. Reassembled archive SHA256 `7bb3c680ad033c37fbec68f311293c2d7b7065e6d2fddad98a4b105a6f9a27f8`; original full archive local extraction verified 22 member SHA256 values. Contains six complete raw suite logs, five measured JSON receipts, runners, full source transport manifest, preflight/dependency logs and exact executed observer/restore scripts archived as .py.txt. Original venv nested child stderr intentionally withheld by source contract; no fictitious recovered child log. No active test processes observed at end; tracked git status and diff empty. No new production/test code or on-media changes, no device I/O, swap activation, generated pressure, module load, kernel build, privileged package changes, make test/fast_test, branch/PR/fork/force/ref update. Agent1 integrates evidence-only candidate. Hosted task-pin 13 jobs cited by Agent1 are separate from local results; no new CI launched. AUTH=0; Phase A BLOCKED; observation UNKNOWN; persistence UNPROVEN; ORDINARY; experiments OFF; native/physical NO_GO; unchanged 90s watchdog.
