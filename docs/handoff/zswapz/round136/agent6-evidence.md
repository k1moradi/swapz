# Round 136 — Agent 6 / P0 original decoder and ticket-stage CI recovery

**BLOCKED — implementation available, scoped local diagnostic PASS; exact frozen-tree qualification not established.** AUTH=0 · Phase A BLOCKED · ORDINARY · experiments OFF · native/physical NO_GO.

- Frozen task: [f1ea21807605ba8016d68ce98bb113b38717e9a4](https://github.com/k1moradi/swapz/commit/f1ea21807605ba8016d68ce98bb113b38717e9a4).
- Immutable implementation object: [8f07a859e1ee54a92dbf75387470f22b544ba244](https://github.com/k1moradi/swapz/commit/8f07a859e1ee54a92dbf75387470f22b544ba244); sole parent is the exact frozen task, tree cfe689224460514c22326cb8c2cac2bfbfaf3e6e. Readback confirmed all 14 changed postimages byte-identical by Git blob SHA to the local candidate. No remote ref movement; A1 alone integrates. The implementation is unreferenced, not a branch or PR.
- Actual local tested commit: `9e36858560ffe955f750379a18c6cd4b3259c08a`, parent `4f1a76a7a930120edb8cefc68d064db7054e960f`, tree `08b385d1ff080346d5be652085c9448c1b545002`, clean local main. **Not the frozen task/candidate tree.** Local simulated push environment bound to these real diagnostic identities, not to the remote task SHA.

## First failures (unchanged historical hosted verdicts)

| Lane | Original job | Actual first failure |
|---|---|---|
| R085 | [46502822764 / 142145093829](https://github.com/k1moradi/swapz/actions/runs/46502822764/job/142145093829) | exit 1, reviewed current pin mismatch: src/kernel/codec.h |
| R090 | [46502822574 / 142145094026](https://github.com/k1moradi/swapz/actions/runs/46502822574/job/142145094026) | exit 1, reviewed current pin mismatch: src/kernel/authority.h |
| R086 ticket | [46502822740 / 142145093650](https://github.com/k1moradi/swapz/actions/runs/46502822740/job/142145093650) | exit 2, ROUND087_AGENT11_FIRST_ERROR product drift src/kernel/zswap-original-ticket.c |

## Source transport / precise blocker

Verified manifest, chunk order, byte lengths, SHA256, ZIP CRC, strict Git import and fsck of the available R135 swapz source pack ([run 46472725232](https://github.com/k1moradi/swapz/actions/runs/46472725232), manifest 15402504532; 16 chunks; 255667585 bytes). Restored exact clean main aab4d623f9c0be47e834ed8166183e369cf46468, tree e3183aef9563e8b603c9f8ae11b4a3f7cd56d8eb. Original Linux transport ([run 46170807374](https://github.com/k1moradi/swapz/actions/runs/46170807374), manifest 15272669102; 18 chunks; 300837789 bytes) likewise verified exact pinned commit c339f4010dea8b0d754f84ace70cd1b089878ef8 / tree 7494ea078a05b0b824c3f263260e45c1f78bcfd3. Linux restore record uses a different schema from its export/manifest; initial mistaken equality check was corrected by verifying matching source/tree/pack/count fields and PASS_SOURCE_RESTORE_ONLY. Both imported as unprivileged user.

Direct git ls-remote returned exit 128, DNS resolution failure. The four post-pack commits (f479f636, 4b9d6cad, 3c1a1930, f1ea2180) were reviewed, but not fully reconstructed as local Git objects. Exact scoped current codec/authority and standards postimages were reconstructed and hash-checked on a diagnostic parent. The candidate was composed from the frozen task tree via Git objects, and all 14 candidate blobs and sole parent were independently read back. This is **not** exact candidate execution; hence BLOCKED. No claim that all frozen-tree integration gates pass.

## Repair / pin audit

- R085, R090, and R095 decoder lifetime keep historical pin maps separate from current explicit reviewed codec/authority overrides. Historical immutable witnesses verified at a240810314b5951a618619049654c2887e14d2d4 and 21e8533bfdbdc8e09ee86e2a8e8c63f0a36a7cdd, respectively. R135 changes are kernel-only guards around legacy host codec/authority pieces; original host decoder behavior remains exercised.
- R086 ticket historical eight-file map verified against R087 witness 67a036d89a1a7412a27f9450df549347146e758f. The current broker changes predate R135: capability reference accounting, bounded get/put, close/destroy refusal with outstanding capability refs, common queue-lock claim helper. Original unlock-copy/CRC-relock boundary remains. Bind current actual ticket/codec/authority/DM inputs separately, verify historical commit, current committed and working blob identity, preserve disabled activation guard, staged exact postimages and original negatives. DM target pinned but not staged. Full Git history and binding helper pin required by rootless ticket workflow.
- R092 preflight is transitively used by active R094/R096 storage joins. Retain its prior reviewed pin map at aab4d623; add explicit current authority and codec overrides; bind new model and R085 helper identities in both consumers, preserve previous helper witnesses. R095 old shared-storage-shared-decoder verifier has no active workflow/current consumer and is not silently repinned to different gate code. R095 decoder-shared-lifetime verifier is updated.
- Six consuming rootless workflow filter/pin updates; append-only testing standards. No A5-owned paths, production source, original Linux production, existing qualification/negative checks, authorization or historical evidence changed. A1 reconciles any additional integrated trigger/pin contracts. Changed path/hash inventory in companion JSON.

## Actual scoped local checks (GCC 14.2.0 / Clang 17.0.0, C23, unprivileged)

All 16 final commands exited 0. Repository policy --enforce and git diff --check PASS. Commands below ran in the local diagnostic swapz checkout with GITHUB_SHA=its HEAD, SWAPZ_PUSH_BEFORE_SHA=its sole parent, GITHUB_EVENT_NAME=push, GITHUB_REF=refs/heads/main. Evidence dirs outside checkout.

| Command (python3 -B tests/tools/ unless noted) | Result |
|---|---|
| tests/runtime/native/repository-policy-test.py --enforce | PASS |
| round086-original-ticket-kernel-verify.py verify-only / stage / verify-stage --linux-root ../linux --manifest &lt;phase.json&gt; | each PASS, 9 pinned staged files, 8 negative controls |
| git -C ../linux diff --check | PASS |
| round086-original-ticket-kernel-verify.py diagnostic-regressions | PASS 7/7 |
| round085-original-decode-verify.py --diagnostic-regression | both compilers PASS real UBSan, ordinary/exact-kill/mixed failure, private retention |
| round085-original-decode-verify.py --linux-root ../linux --preflight-only --evidence-dir &lt;dir&gt; | PASS 9 stage negatives, 21 whole blobs, 19 semantic anchors |
| round085-original-decode-verify.py --linux-root ../linux --evidence-dir &lt;dir&gt; | PASS_STAGED_HOST_ONLY_THREE_HISTORICAL_CLANG_FAILURES; 19/19 semantic mutants compiled/executed/killed per compiler; 4098 byte-identical streams, 8548267 bytes per compiler |
| round090-original-decoder-bridge-verify.py --binding-regression | 2/2 PASS |
| round090-original-decoder-bridge-verify.py --linux-root ../linux --preflight-only --evidence-dir &lt;dir&gt; | PASS exact pins, 9 negative staging controls |
| round090-original-decoder-bridge-verify.py --linux-root ../linux --evidence-dir &lt;dir&gt; | both compilers PASS 118930 checks each; lease 64, ABA rejected, close-no-reader-wait |
| round095-decoder-shared-lifetime-verify.py --linux-root ../linux --evidence-dir &lt;dir&gt; | both compilers PASS 81 checks, 2 codecs, 5/5 semantic mutants killed each |
| round092-shared-storage-value-verify.py &lt;dir&gt; | both compilers PASS 8972 checks, 13 mutants killed each (first external 15s tool timeout, complete bounded 180s second run exit 0) |
| round094-shared-storage-real-decoder-verify.py ../linux &lt;dir&gt; | both compilers PASS 8349/8348 checks per codec, actual decoder / RAM lower |
| round096-shared-storage-gated-decoder-verify.py ../linux &lt;dir&gt; | both compilers PASS 12550/16646 checks per codec, 3 semantic mutants killed each, actual gated decoder / RAM lower |

R085 deliberately reproduced and preserved three historical Clang UBSan failures at lz4_compress.c:192:42, lz4_compress.c:297:9, lz4_decompress.c:89:55; isolated current noDict staged postimages pass, not general original-source sanitizer qualification. Corpus SHA256 15b5ad18c0a90780d89c1ffd99d01ac9970a167ab1d5245194289e44a4a3c595. Ticket stage operated only on the scratch original checkout, exact staged postimages verified; generated stage files removed and only stage-owned original files restored. Both original Linux and swapz local main were clean afterward. No native kernel build, VM, kernel load, swap activation or physical IO; no hosted CI dispatch. Historical hosted failures not overwritten.

## Handoff

A1 may integrate the immutable candidate object, reconcile exact current dependencies and run the actual integrated full qualification. No worker remote ref movement, branch, PR, fork, force push or CI dispatch. This report is not authorization, and no acceptance gate is waived. Stop after notifying issue #254.
