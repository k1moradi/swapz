# Round 142 — Agent 1 integration and qualification disposition

## Integration decision

The prior remote main was 518a892f4571a4572466c393a80c050fb508c316. The engineering baseline is [ca217204](https://github.com/k1moradi/swapz/commit/ca217204796b77341cc5bf1a93ae03908856eda1), tree `f9e1eb17e4cfa5844939127f08330fa8b3a20919`. Agent 4 supplied [candidate b0bfcee](https://github.com/k1moradi/swapz/commit/b0bfcee73077c66e9721963bc49c570081787c72), whose sole parent is exactly ca217204 and whose tree is `bbe02c4fb20e572b5ac270322b71c7905ea8c2c7`. Its four-file delta was independently inspected.

Accepted four postimages:
- `.github/workflows/phase-a-zswap-dm-original-table-gc-lifetime-noauth.yml`: preserve the existing R048 pinned checkout, add the eight source paths actually required by R047/R141 loaders, and require the exact R141 16-boundary/73-hostile source-only marker.
- `tests/tools/round093-native-evidence-collector.py`: reject all-zero values for each declared scope digest.
- `tests/runtime/native/round093-native-evidence-collector-test.py`: add zero-scope and unknown-reclaim-counter non-credit regressions.
- `docs/testing_standards.md`: append R142 rules. The exact 2,065,360-byte current-main prefix matches the candidate blob byte-for-byte; only the 999-byte R142 section is appended.

The source audit is pinned to the original Linux commit and validates original source blobs. It is not a kernel modification, native capture, allocator-release measurement, or production behavior change. The collector still reports aggregate observations only and cannot grant admission. No production C/H, codec, allocator, on-disk format, package inventory, experiment flag or activation interface changes.

## Agent dispositions

### Agent 2 — BLOCKED whole-tree local qualification; executable-scope evidence accepted

Seven completed rootless full-suite runs passed 185/185 (four system interpreter, three alternate interpreter); one additional alternate invocation ended at the outer execution-tool timeout and is not counted as a pass or an internal watchdog failure. Standalone replay: 83 PASS, one existing memory-lock skip. Worker failure ordering/cleanup and 65-field independent eight-plan oracle passed. Policy 18/18 and local checkpoint enforcement/fsck passed.

Important limit: the local checkout did not contain 31 historical document blobs and was not the complete exact integrated tree. The metadata-only reconstructed tree is not byte restoration. The constrained alternate nested replay took 89.439 s under the unchanged 90 s watchdog, leaving approximately 0.561 s measured margin. No source change was justified. Retain the existing implementation; do not claim broad timing headroom or full exact-tree local qualification.

Evidence: [Agent 2 report](agent2-evidence.md), [results](agent2-results.json), [BLOCKED notice](https://github.com/k1moradi/swapz/issues/260#issuecomment-7317798740).

### Agent 3 — REPORT_READY; no implementation delta

Exact integrated hosted workflow [46666747281/job142710674163](https://github.com/k1moradi/swapz/actions/runs/46666747281/job/142710674163), checked out ca217204, passed package transactions 114/114, systemd 167/167, runtime-health 78/78, workflow contract 8/8 and patch hygiene. Exact integrated project-goals run [46666747120](https://github.com/k1moradi/swapz/actions/runs/46666747120) passed policy/enforcement, source contracts, lifecycle and aggregate exact-SHA checks. Local package transactions correctly stopped before mutation because genuine dmsetup was unavailable. No fake utility or preflight bypass was used. Packaging tree unchanged; no production delta.

Evidence: [Agent 3 report](agent3-evidence.md), [results](agent3-results.json), [REPORT_READY notice](https://github.com/k1moradi/swapz/issues/260#issuecomment-7317095631).

### Agent 4 — scoped source/host checks PASS; full local integrated checkout BLOCKED

Actual pinned Linux sparse checkout restored and verified. The 16 source boundaries/73 hostile mutations passed; the new workflow step and marker-refusal controls passed. The collector passed 5/5 tests; existing offline validators and owner-correlation fixtures passed. GCC/Clang ASan/UBSan recorder fixtures passed 1,027,438 assertions per compiler. The 46 integrated postimage Git hashes were verified, but only 3/46 blobs were materialized locally; full candidate-tree fsck and exact local integrated enforcement were therefore not run. Candidate-hosted CI had not yet run before integration.

The four-file patch is accepted for main integration because its scope is narrowly fail-closed and does not grant runtime authority. Exact-current-main hosted CI must qualify the new workflow and collector changes. If it fails, preserve the first failure and repair only a reproduced defect.

Evidence: [Agent 4 report](agent4-evidence.md), [results](agent4-results.json), [BLOCKED notice](https://github.com/k1moradi/swapz/issues/260#issuecomment-7317259979).

## Integration and safety boundaries

The accepted candidate's standards prefix is byte-identical to current main. The original candidate's four postimages are transplanted onto current main rather than moving its obsolete parent ref. All three worker reports and machine-readable results are archived in this round directory.

The native source findings remain decisive: zswap object charges, shrinker estimates, ZSWPWB/NRSWPOUT submission counters, `zs_free()` object removal and aggregate pool deltas are not allocator-release receipts. Native writeback currently frees the compressed entry before ordinary BIO submission. A future typed RAW transfer requires actual original compressed bytes, codec/decoder lifetime, current counted-slot and table ownership, definitive lower completion, atomic publication, exactly one ACK, and attributable allocator-page release net of disjoint retained costs. No new wait/I/O/GC under MM serialization. Native MM retains cold anon/shmem/tmpfs selection and fairness; swapz may separately compress new rejected pages only when writeback is permitted. Physical benefit remains `N × 4096 -> M × 4096` with `M < N` in supported allocation classes, not compressed-byte ratio.

No native module load, device I/O, swap activation, memory-pressure experiment, physical-media test or deployment authorization. Existing compression retained.

## Round 142 state at publication

- AUTH=0; Phase A BLOCKED; observation UNKNOWN; persistence UNPROVEN.
- ORDINARY; production experiments OFF; native/physical NO_GO.
- Worker reports complete; A4 source candidate accepted for exact-main hosted qualification.
- A1 sole remote-main integrator. One main branch, no pull requests, no worker branch or force push.
