# Round 136 — Agent 5 — P0 authority host CI recovery

**BLOCKED qualification; immutable corrective candidate available for Agent 1 review.** AUTH=0; Phase A BLOCKED; ORDINARY; experiments OFF; native/physical NO_GO.

Frozen assignment/contract: [ROUND_OPEN](https://github.com/k1moradi/swapz/issues/254#issuecomment-7290745696), parent `f1ea21807605ba8016d68ce98bb113b38717e9a4`. Corrected [candidate](https://github.com/k1moradi/swapz/commit/33996bdda096f67229ed2db2e203797b071ffa7a), tree `21f90798e66aedf8b2a1528126b6684f1e929fa5`. Only this candidate is proposed; earlier detached candidate 1eea48f0e6c7de82855196234e616e590426e328 is superseded. No remote ref movement, branch, PR, fork, force push, hosted dispatch, native or physical activity.

## Independent hosted diagnosis

All five prior failed jobs were read directly, on integrated source 3c1a193031e5c8575d578a702d434b91e7f5d205. First errors:
- R069: [run 46502822316, job 142145092262](https://github.com/k1moradi/swapz/actions/runs/46502822316/job/142145092262), exit 1: `FIRST_ERROR round069-joined-original-authority: actual-product-blob-mismatch:authority.c`.
- R072: [run 46502822632, job 142145096528](https://github.com/k1moradi/swapz/actions/runs/46502822632/job/142145096528), exit 1: `FIRST_ERROR round072-original-native-join: ROUND072_JOIN_FIRST_ERROR actual-product-C-blob:authority.c`.
- R073: [run 46502822765, job 142145093667](https://github.com/k1moradi/swapz/actions/runs/46502822765/job/142145093667), exit 2: `ROUND073_READER_FIRST_ERROR phase=host cause=current-production-C-host:round069-original-bio-authority-joined-verify.py:FIRST_ERROR round069-joined-original-authority: actual-product-blob-mismatch:authority.c`.
- R074: [run 46502822499, job 142145092581](https://github.com/k1moradi/swapz/actions/runs/46502822499/job/142145092581), exit 1: `ROUND074_HOST_FIRST_ERROR reviewed current pin mismatch: src/kernel/authority.c`.
- R089: [run 46502823228, job 142145096611](https://github.com/k1moradi/swapz/actions/runs/46502823228/job/142145096611), exit 1: `ROUND091_AGENT5_FIRST_ERROR blob mismatch src/kernel/authority.c`.

## Repair and provenance

Reviewed the actual approved authority/codec postimages, including kernel-only exclusion of legacy serialized host paths. R069/R072/R074 use explicit current overrides without rewriting historical witnesses. R089 retains its previous reviewed source map at aab4d623f9c0be47e834ed8166183e369cf46468, verifies exact historical blob hashes, and overrides only the four reviewed current inputs. No semantic mutant, acceptance control, watchdog or production source changed. R073 triggers include inherited R069 runner and authority/codec inputs; R089 includes codec inputs. R069/R072 existing self-runner triggers cover this repair; optional expanded filters were withdrawn after R091 exact historical routing replay detected an EOF-witness mismatch. Any later expansion requires Agent 1 coordination with R091 replay; do not weaken that gate. Testing standards append only.

Approved current blobs:
- `src/kernel/authority.c`: `7f70fb2467b6ed1f0ee684ecd29451af6cc01799`
- `src/kernel/authority.h`: `57cdc2b26052bbdeef6871aa1a71c3644f0d564a`
- `src/kernel/codec.c`: `5797ed182bd2db4a24c525de7b58df431caa8c6d`
- `src/kernel/codec.h`: `da2bd466b5fdc30cf280e3426c754ca43e8dadda`

Seven exact candidate postimages:
- `.github/workflows/phase-a-round073-original-reader-pin-gc-noauth-source-push.yml`: `00b9d5bb6f35c7c10e385931251fd1aa81dfaa5f`
- `.github/workflows/phase-a-round089-shared-original-storage-host-noauth.yml`: `368ba707b077be292868bdb9b861e579efc6be5a`
- `docs/testing_standards.md`: `74ee4034baf75d0921808fd4a442568185aaf21a`
- `tests/tools/round069-original-bio-authority-joined-verify.py`: `49aad2c72af4de254f3e1d63538c1988e6155f46`
- `tests/tools/round072-original-mm-bio-authority-decoder-joined-verify.py`: `64b8f2de86f0d03ddf52c90152ee6a8a9ae272b7`
- `tests/tools/round074-original-owned-copy-lifetime-verify.py`: `367bdd9e4f94eb07db4175284bded34b7109e418`
- `tests/tools/round089-shared-original-storage-verify.py`: `0299c339dd5e02a3c648946a1a63d5f00dce0c10`

## Local diagnostic execution and limitations

UID 1000, local main only. Direct GitHub DNS failed (git ls-remote exit 128); downloaded prescribed manifest and 16 chunks from run 46472725232, artifact 15402504532 and ordered chunk artifacts; manifest/export/restore equality, ZIP CRC, lengths and SHA256 verified. Reassembled 255667585 bytes, SHA256 be895883dd25ebe581d392500d7719849fb8158eedd8b154fd6eb7ac88e1a228. Strict index-pack and base fsck passed. Exact frozen commit/tree and intermediate commit metadata reconstructed; initial newline serialization mismatch recovered by exact SHA verification. Approved source blobs independently reconstructed and verified. However, 34 unrelated post-pack blobs were initially unavailable; two subsequently restored (R091 test and R131 workflow), leaving 32 missing. Sparse worktree only; git commit initially rejected missing object; candidate tree produced with missing-ok index and immutable commit objects. Final strict fsck exit 2, 32 missing blobs. Final local HEAD exactly 33996bdda096f67229ed2db2e203797b071ffa7a, tree 21f90798e66aedf8b2a1528126b6684f1e929fa5, parent f1ea21807605ba8016d68ce98bb113b38717e9a4, clean sparse worktree. Not a complete checkout or full-source qualification.

GCC 14.2.0, Clang 17.0.0, Python 3.13.5, Git 2.47.3; liblz4-dev 1.10.0-4, libssl-dev 3.5.7-1~deb13u2, LZO runtime 2.10-3+b1 but no lzo/lzo1x.h development header. apt-get download liblzo2-dev exited 100; alternate official download unavailable. No fabricated headers or bypass.

Actual original rootless runner executions on local `3c57c78a5b37eee7dd3ee9b5b94a1b13a4ac557c` (parent frozen task), with push SHA/parent, push event/main ref and sanitizer halt options. Its authority/codec inputs and all four modified runner bytes equal corrected candidate; only two optional workflow edits and standards differ. Do not equate its test SHA with corrected SHA.
- R069: python3 -B tests/tools/round069-original-bio-authority-joined-verify.py, exit 1. Historical/current pins and native fixture static checks passed; inherited GCC actual source compile stopped at round067-import-disk-payload-read.c:11:10, missing lzo/lzo1x.h. No authority mutant qualification.
- R072: python3 -B tests/tools/round072-original-mm-bio-authority-decoder-joined-verify.py, exit 1. Historical/current checks and inherited original source baseline (16 scenarios and 10 executed C mutants per GCC/Clang) passed; inherited R069 LZO blocker; downstream decoder lifetime not run.
- R073 reader self-test exit 0: 10 forged-verdict mutants rejected, four cases. Host exit 2: preflight and original C scenarios/mutants per compiler passed, inherited R069 LZO blocker. Hosted rerun belongs to Agent 1.
- R074: python3 -B tests/tools/round074-original-owned-copy-lifetime-verify.py --json /tmp/a5-results/r074.json, exit 1. Historical/current preflight cleared; actual GCC compile missing LZO development header; no compiler/mutant acceptance.
- R075 stage manifest order self-test exit 0: baseline_pre=1, baseline_final=10, negatives=13.
- R089: python3 -B tests/tools/round089-shared-original-storage-verify.py /tmp/a5-results/r089, exit 0, push preflight PASS. Actual strict GCC and Clang ASan/UBSan each PASS checks=3703 storage=15696 map=20 sidecar=1888 semantic_mutants=19; 38 executed semantic mutant instances total. Historical source checks PASS, first_error null. Private failure logs moved outside worktree before final cleanliness check; retained locally. Not rerun on final candidate SHA.
- Repository policy --enforce and 18 controls, current-source qualification unittest, and diff check passed. Corrected candidate: exact R091 immutable replay passed 12 negatives, 13 mixed, 136 witnesses, 11 EOF, 24 jobs, zero automatic VM across six scenarios. Final policy --enforce with final push SHA/parent and diff check passed.

## Handoff

Agent 1 alone integrates after independent full-source reconstruction, verifies LZO development prerequisites, repeats full exact final source gates and affected hosted jobs. Prior hosted failures remain failures; no acceptance claimed. R069/R072/R073/R074 complete matrices BLOCKED, R089 scoped local PASS only, exact corrected integrated qualification NOT_RUN. Stop after report.
