# Agent 4 — Round 145 executed evidence

Disposition: REPORT_READY, scoped test-only host regression and packed qualification PASS. Native transfer remains BLOCKED; AUTH=0, Phase A BLOCKED, observation UNKNOWN, persistence UNPROVEN, ORDINARY, experiments OFF, native/physical NO_GO. Existing 90-second watchdog unchanged. No remote ref updates, production edits, kernel build/load, device I/O or peer dependency.

## Source and execution provenance

Authoritative opening instruction f49ac2c19cb7260f97631af464bda8314e985122, issue #263 comments 7333128799 and 7336788642. STARTED: 7336912952. Frozen swapz 9402f9cf359bc52d85caf10be183abadb5bf148b / tree 8d47f22566686f83de186d39dca83cdcacd7a709; engineering ancestor e5c724e63b53c69ca877535eef9344edc0a0e4dd. Frozen kernel subtree c2d5e5ecde65ae73c75d8e1d55d17fe5961f939f. Linux c339f4010dea8b0d754f84ace70cd1b089878ef8 / tree 7494ea078a05b0b824c3f263260e45c1f78bcfd3. Actual final local test commit eb0687830ba76f744d2961edc03a1a1b09c165de / tree b8ecf93f0600bf5acbd6c7f1f44e5719a7bcb5ec, main. Both clean worktrees, production src diff and git diff --check exit 0, engineering ancestry exit 0. All 68 frozen kernel working-tree blobs checked by new runner. Preparation had independently verified engineering 69/69 postimages; this execution rechecked ancestry and unchanged src, not all 69 postimages again.

Restored the actual source packs from existing verified transport ZIPs: swapz run 46790522710 manifest 15561468006, 16 chunks, 254864321 bytes SHA256 962d51013abfed229b26132c6225ece943ede4e7971d563d6366a244e2f54de8; Linux run 46170807374 manifest 15272669102, 18 chunks, 300837789 bytes SHA256 4fc2d4dd45fb0a95f95a1b39c8c005b60fc6b1c98fb0d177365a74d42cdf55c5. Strict index-pack/fsck pass for both with manifest-declared Linux shallow boundary. Initial full Linux extraction interrupted by outer tool limit at 56%; resumed via git reset --hard -q HEAD, exit 0, exact full clean tree. No claim that interrupted restore script finished all 12 Linux file-digest checks this turn; relevant original-source pins verified by actual test runners. Raw restore and postflight evidence archived.

Host UID 1000, x86_64, GCC 14.2.0, Clang 17.0.0, Python 3.13.5, Git 2.47.3, CPUs 0-4 allowed, cgroup CPU quota 400000/100000, OpenSSL 3.5.7, LZ4 1.10.0. No performance/timing conclusion.

## Executed commands (swapz local main, Linux sibling)

| Command | Exit | Result |
|---|---:|---|
| python3 -B tests/tools/round129-packed-authority-verify.py | 0 | 8549 authority +66 bounds +132 transition assertions per compiler; seven compiled executed semantic kills per compiler; guard-off RAW PASS |
| GITHUB_SHA=$(git rev-parse HEAD) python3 -B tests/tools/round095-decoder-shared-lifetime-verify.py --linux-root ../linux --evidence-dir ../r095 | 0 | GCC/Clang 81 checks each, five semantic kills each |
| python3 -B tests/tools/round047-original-slot-incarnation-source-audit.py --linux-root ../linux --self-test | 0 | two tests; 18 hostile source mutants rejected; no transferable slot lease |
| python3 -B tests/tools/round141-original-reclaim-accounting-audit.py --linux-root ../linux | 0 | 16 boundaries, 73 hostile source mutants rejected; actual allocator release unmeasured |
| python3 -B tests/tools/round145-typed-transfer-owner-verify.py --linux-root ../linux | 0 | new ordered-owner regression, 38524 assertions per compiler, three semantic kills each; source-only swapoff order and one hostile reorder |
| GITHUB_SHA=$(git rev-parse HEAD) python3 -B tests/tools/round085-original-decode-verify.py --linux-root ../linux --evidence-dir ../r085 | 0 | staged noDict LZ4 and unversioned LZO1X host decoder, 19 compiled/executed semantic mutants per compiler; three intentional historical Clang controls preserved |

R129/R095/R047/R141 executed before local test additions; final R145 and R085 on eb0687830ba76f744d2961edc03a1a1b09c165de. R129 completed previously interrupted R144 work without modifying verifier, timeout or inputs. Packed fixture sizeof map=20, authority=3496, owner=1888, storage=15696 bytes; GCC stack reports 160/432/560 bytes static and write_packed 1520 dynamic bounded. RAM fixture only.

## Test-only changes

Added tests/runtime/native/fixtures/round145-typed-transfer-owner.c and tests/tools/round145-typed-transfer-owner-verify.py. Exact tested Git blobs respectively 7a09af509cca5ff587965519f6a1ecc9704e610d and f2706fce99cbb03cf6bd338d24a60442283b2972. Same bytes archived as .c.txt and .py.txt in this handoff folder. New runner reuses existing round096 fixture, existing original decoder and storage/authority; no alternative production implementation. C23 product objects, GNU11 original Linux codec objects, warnings-as-errors, ASan+UBSan with halt-on-error and leak checks. Existing tests unchanged, child timeout 90 seconds. New runner deliberately pins frozen kernel tree and helper blobs; run against this isolated candidate before integrating other agents' kernel changes. Any rebind requires review. Connector-created immutable candidate is based on frozen task commit and differs from local execution commit because it contains the evidence additions; tested source blobs identical. No canonical behavior change requiring standards amendment.

## New executable results

Both GCC and Clang:
- codec 1 LZ4: 17203 assertions, writes=6 flushes=4 reads=13 leases=2/2 transient=13/13.
- codec 2 LZO1X: 21321 assertions, writes=7 flushes=5 reads=14 leases=2/2 transient=14/14.
- Counts include per-byte integrity assertions, not distinct scenarios.
- wrong_credit, flush_failure, cancel_pending: each compiled and ran, rejected with semantic exit 77 at named assertion, not a compile or sanitizer failure. Six total executions.
- Wrong tokens rejected -ESTALE; unsupported codec tag 3/version 2 rejected -EINVAL without I/O; active reservation blocks same-owner stage/discard; predecessor readable while reserved; cancel clears pending and in-flight, no lower write, token cannot be reused.
- Injected lower EIO, short write and flush EIO preserve the predecessor mapping and readable pins byte-for-byte, including before and after actual fixture lower callbacks. Success publishes exactly once, duplicate credit rejected. Caller staging overwritten after reserve; sealed data decoded correctly. Old/new pins distinct, survive ordered RAW overwrite/discard, close busy until leases drain; retired handles ESTALE without lower read or changing output; same logical slot reuses new source identity and new pin.
- Mislabeled versioned LZO prefix 17,1 can pass storage of an asserted profile in fixture, but decoder returns EOPNOTSUPP, preserves output, no swapz fallback. This is not an authenticated source profile admission proof.

Earlier two regression attempts failed on real reservation refusal; preserved logs, not suppressed. Root cause canceled credit burns a sequence and current segment can lack sequence-index headroom (observed next_block=3 next_sequence=5 writes=1). Final test asserts EAGAIN, drives bounded real ordinary allocations to rotate, never forces allocator cursor. Intermediate pass also archived. This is fixture correction, not production relaxation.

## Remaining boundaries / native NO_GO

The executable predecessor is an existing typed destination, NOT the live zswap source. Ordered single-owner RAM callbacks and read pins prove existing destination failure behavior, not native upper ACK, true concurrent MM races or atomic cross-owner publication. Same-owner ordinary stage EBUSY while typed transaction in flight; after cancel ordinary service resumes. Independent simultaneous new-page service not proven.

Pinned native swapoff ordering: mm/swapfile.c try_to_unuse at 3242 precedes percpu_ref_kill at 3259; try_to_unuse retries while usage remains. New source-only audit verifies order and rejects hostile reorder. Existing R047 proves no transferable slot lease available. Therefore native cancellation/drain must precede try_to_unuse, not merely users-ref kill; no executable native lease/cancel/drain exists here. Native source remains external; no change to native reclaim, swapoff, endio or zswap ownership.

Only typed raw LZ4 noDict tag1/version1 and unversioned LZO1X tag2/version1 supported by scoped decoder tests. ZSTD, 842, deflate, versioned LZO-RLE, unknown driver/dictionary and unattested LZ4HC profiles decline; PAGE_SIZE incompressible entries not eligible typed payloads. Concrete source driver/profile, provider/module lifetime across live transfer, slot-generation lease, source retention until definitive completion, serialized cross-owner authority, native independent progress, physical allocator release and crash recovery remain unproven. One dedicated compressed block has M=N=1; no physical storage saving credited. Packed tests are RAM, no physical M<N measured. No native or physical activation.

## Evidence archive

agent4-artifact-manifest.json lists exact sizes and SHA256 for 32 byte-exact raw members and both executable sources. agent4-raw-logs.tar.gz.b64 is lossless single-line base64 with final LF, encoded 27317 bytes SHA256 a100796f6873135c4074cd4009049f7b15e14d266e3b09e1e95f47df8b796075, Git blob 8c7b996d33bf4363ea1a887c43a815701997ad07. Decode with base64 --decode, gzip/tar archive 20485 bytes SHA256 cbd109847520bd8430c8c05b29151cfb08d2080cfe2cef102be7f224b6b19c16. Local archive extraction and all member digests verified. Includes raw commands, compiler output, exit receipts, failed attempts, R085 historical controls, R095 results, source diff and restore/postflight logs. Connector upload reconstructed exact encoded bytes and matched local Git hash. No reconstructed historical R144 missing logs.

A1 sole integrator. No gate change or remote ref mutation.
