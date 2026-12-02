# Round146 Agent2 — lifecycle correction REPORT_READY / replay reliability BLOCKED

## Scope and reproducibility

Authoritative task 4c92ac3119320eee2ac8374a4df6c3311543a20c; issue #264 opening 7344507711, supplemental 7344584712, STARTED 7348618996. AUTH=0, Phase A BLOCKED, ORDINARY, experiments OFF, native/physical NO_GO. Rootless test-only; no device I/O, kernel modules, swap changes, privilege-dependent runtime qualification or environment modification.

Restored frozen 9402f9cf359bc52d85caf10be183abadb5bf148b tree 8d47f22566686f83de186d39dca83cdcacd7a709, source transport 46790522710 manifest 15561468006, all 16 ZIP chunks independently verified, strict index-pack and full fsck. Completed transport 46875860605 manifest 15600103795 used only to retrieve exact 10-file overlay from 79c005b477963543eca8decf8378a729142a4282. Verified file modes, hashes and staged composite e1267374a3a1cece11863bbf8e4c828e5655f128. Local baseline 213d7a1e3fd0073767005aa274ba8ca6a7a0815f. Local tested main 35cfd667596bcb0a7a9a763e5a6707c9f68b48be tree 72fd0b3e0d8fa0af78e78d7d8d07bdfa4d69d518. Kernel c2d5e5ecde65ae73c75d8e1d55d17fe5961f939f and src 1254751ad0bf2829ca2e7cbc98daa04db1a3f957 unchanged. Final clean status; strict fsck recheck exit 0. First final fsck invocation hit the external 45s tool deadline after startup/compile work; retained its interrupted log and repeated fsck independently to completion. Both Python compile checks PASS.

Immutable scoped source candidate 41a915745f9337225e36d7d78687e4f26ca1f4b3, parent 79c005b477963543eca8decf8378a729142a4282, integration tree 97943af54b411950cff7237fa9e75a82d2e87339 equals independently computed local index tree. Exact three changed files, +618/-22: source-contract-test.py c9295ddf81dcbc85cc14e2afa95c63088d060abc; replay_lifecycle.py d8c9c0ceeed77fe8cfa907e6cb3ed5ab4dc7312f; docs/testing_standards.md 0ee089d416ce21b413e810f6245a8e3193a41f8e. No io-replay-test.py changes (blob 5d735bdf748e195709693496247a8cb605e64ef9). Preserve later main and reconcile appended standards in integration; remote main observed b961e41c17ab6beefd759bf5e4282cfe1c26936f. Agent1 sole integrator; no worker refs.

## Correction

Dedicated source-contract supervisor owns one private 0700 temp root, pinned parent/root identity and fd-relative symlink-safe cleanup; private stdout/stderr capture, bounded stderr read and source-known diagnostics only. Exact sys.executable and child CLI, existing numeric exit and success marker, 90s watchdog, unchanged child assertions. Linux session/group owned before launch; scoped subreaper state restored; waitid WNOWAIT keeps leader unreaped before group signal, then reaps owned group. No global process-name kill or glob cleanup, no automatic retry. Prior failure remains primary; cleanup errors reported separately. Refuse changed identity/live writers. Deliberately detached sessions/groups outside this dedicated replay contract, not arbitrary process-tree containment. Same-UID malicious concurrent root replacement outside deterministic checks not claimed. Seven new regressions test timeout/normal descendant cleanup, sentinel, launch/setup/interruption, symlink/ownership, duplicate cleanup, reaped leader refusal, capture/exit/first-cause privacy. Both interpreters 7/7 PASS, diagnostic tests PASS; policy regression 18/18 and exact-SHA policy enforce exit0.

## Measured qualification

All 17 sequential trials uid1000, CPUs0-1, system /usr/bin/python3 and /opt/pyvenv/bin/python3 both 3.13.5. Available GCC14.2, Clang17, make4.4.1, liblz4 1.10.0, cgroup quota4 CPUs, memory.max4294967296, memlock8192KiB. Observer-private parent per trial; inherited TMPDIR/TMP/TEMP and original CLI. 250ms sampled process identities and aggregate RSS include shared-page double counting; sampled nested span lower bound. GNU time maxrss separately recorded. Raw commands, logs, exit codes, resource/cleanup receipts in archive.

| Trial | Exit | Tests | unittest s | wall s | sampled peak tree RSS KiB |
|---|---:|---:|---:|---:|---:|
| full-system | 0 | 192 | 75.642 | 75.993 | 294316 |
| full-venv | 1 | 192 | 125.854 | 126.777 | 697556 |
| nested-venv-1 | 1 | 1 | 90.065 | 91.033 | 682916 |
| nested-system-1 | 0 | 1 | 36.195 | 36.458 | 225312 |
| nested-system-2 | 0 | 1 | 37.496 | 37.765 | 225484 |
| nested-venv-2 | 1 | 1 | 90.071 | 90.975 | 682920 |
| standalone-system | 0 | 84 (1 existing skip) | 35.415 | 35.665 | 196956 |
| standalone-venv | 0 | 84 (1 existing skip) | 104.256 | 105.205 | 558468 |

All trials retained zero fixture files/bytes, no observed residuals after 5s, private observer parent removed. Full venv one failure, isolated ABBA venv two failures: actual internal-watchdog-timeout, first_failed_test=unknown, last_observed_test preserved in receipt, no private child output. All three are cleanup successes, NOT qualification successes. No watchdog change.

## Supplemental and performance diagnosis

Hosted run46874145116/job143435792738 Python3.12.3 non-venv exit1 (NOT watchdog), first_failed_test=test_sustained_replay_rootless_fixed_work_and_failure_record, 185 tests 26.047s, original private child traceback withheld. Local prepatch exact named test PASS both interpreters (0.867s system, 3.618s venv). Postpatch named ABBA four PASS (4.289,0.858,0.949,3.633s). Exact hosted 3.12.3 unavailable locally; cause not established, no speculative assertion change.

Fresh startup-only ABBA diagnostics, 10 samples per interpreter per mode, normal median system11.7235ms vs venv928.7385ms; without site initialization system9.2535ms vs venv8.6995ms. Importtime cumulative site system3223us vs venv669386us, sitecustomize444us vs664581us, caas_jupyter_tools367933us, pandas271634us, artifact_tool.generated.interface.models244535us (overlapping cumulative times, do not sum). Strong startup overhead evidence; no managed environment edit, no -S qualification or interpreter substitution. Recommend environment owners provide verified normal-startup improvement without changing test semantics, then repeat exact qualification. Current-tip integrated CI not executed by Agent2.

## Evidence transport

Complete 73-member tar.xz (40128 bytes) SHA256 b6471b824929dd4623970489fc0adae5fbf167fb0c9fda33ff666c31a490b49e; manifest agent2-artifact-manifest.json; 14 independently base64-encoded parts in agent2-artifacts. Decode in lexical order, verify archive SHA256 before extracting. Original whitespace-exact patch in archive SHA256 8ed43ed2a8df476f21f485301b379e0571967d9a0f7bdbec11d8c261de7c76c8. Local complete reconstruction and all member hashes verified; all 14 remote encoded blob identities match. Raw matrix-results.json includes all 17 exact commands and resource receipts. The hosted failure is independently inspected, not reproduced. REPORT_READY for lifecycle correction, BLOCKED for venv replay reliability and exact hosted failure.
