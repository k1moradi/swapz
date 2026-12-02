# Agent 4 — Round 145 decoder-bridge follow-up (additive REPORT_READY)

This independently executed supplement complements, not replaces, the existing [Round145 Agent4 candidate 9ea12a12](https://github.com/k1moradi/swapz/commit/9ea12a12a97be144fdd6a7ff0a436a47b2529228) and #263 receipt 7337726205. No same-round dependency or new round. Scope: existing dormant bridge/decoder test ownership only. No production edits, no Linux changes, no device I/O or activation. AUTH=0, Phase A BLOCKED, observation UNKNOWN, persistence UNPROVEN, ORDINARY, experiments OFF, native/physical NO_GO. 90-second watchdog preserved.

## Actual source restore and execution provenance

The new isolated runtime lacked the previous checkout; used existing artifact ZIPs, not other agents' work. Verified ordered ZIP members, CRC, sizes and SHA256 on 16 swapz and 18 Linux chunks; manifest/export equality, exact pack digests and strict index-pack. Swapz initial tool call interrupted after strict index-pack, before full restore completion; repeated full strict fsck exit 0, reset exit 0, clean local main at 9402f9cf359bc52d85caf10be183abadb5bf148b / 8d47f22566686f83de186d39dca83cdcacd7a709. Linux manifest-declared shallow boundary, strict index-pack/fsck, full checkout and all 12 manifest file hashes verified, restore exit 0: c339f4010dea8b0d754f84ace70cd1b089878ef8 / 7494ea078a05b0b824c3f263260e45c1f78bcfd3. No source transport gap. Actual new test local commit 3f9cd7268764c8b0ad89823c29e508f804db4a55 / 102981d59045d268a324ec07026e19463336bca8, local main; kernel subtree c2d5e5ecde65ae73c75d8e1d55d17fe5961f939f unchanged. Final clean worktrees, production source diff exit 0, git diff --check exit 0. Remote main observed 6a21fe7a478584d33ad9b8df140102cdad278fe0 before work; no integrated-peer execution claim. Connector candidate parent is the frozen source, and source blobs match the actual local test commit.

Host UID1000 x86_64, GCC14.2.0, Clang17.0.0, Python3.13.5, Git2.47.3, CPU affinity 0-4, quota 400000/100000. No timing/performance claim. Existing reviewed R090/R085 source-binding and staging checks reused without modification, including original pristine Linux identity and nine isolated staged-LZ4 hostile guards. Original codec scope is staged noDict LZ4 and unversioned LZO1X only.

## Executed commands and outcomes

From swapz local main with Linux sibling:

1. At frozen HEAD: GITHUB_SHA=$(git rev-parse HEAD) python3 -B tests/tools/round090-original-decoder-bridge-verify.py --linux-root ../linux --evidence-dir ../r090
   Exit 0, PASS_STAGED_HOST_ONLY. GCC and Clang C23 each 118930 assertions, 64 single-use token capacity, ABA/stale refusal, parallel readers, existing busy-close and source-binding controls. This is a new actual execution, not the historical receipt.
2. At local test commit above: python3 -B tests/tools/round145-decoder-bridge-drain-verify.py --linux-root ../linux
   Exit 0. GCC and Clang C23 product objects, GNU11 original codec objects, high warnings including -Wpedantic -Wconversion -Wshadow and -Werror for product, ASan/UBSan halt on error, leak detection. Each 4 deterministic cases and 8273 checks including byte integrity, not 8273 independent interleavings. Both compilers 3 compiled, linked, executed semantic mutants killed at expected fixture assertions with exit 77; no timeout or sanitizer failure used as mutant kill. Mutants: no_reader_count (independent_read), ignore_put_failure (read_result), no_fault_latch (fault_latch). New runner per-child timeout 90s; no modification to existing test watchdog, tests or helpers.

## Missing interleaving now tested

The existing bridge reader API acquires an independent decoder lease under its lock and increments active_reads before decoding outside that lock. The new fixture uses the actual bridge and owner implementation, original codec objects and existing round090 fixture helpers. Link wrap pauses the worker at the real decode boundary (after admission, before actual decompression), with deterministic pthread condition synchronization; worker uses independent lease and fixture-owned immutable bytes. For each of LZ4 and LZO1X:

- Verified one active bridge read, one record token and two decoder owner references. Retiring the record token reduces the owner count to one, not zero. Reader remains active; final close returns EBUSY with closing/faulted unchanged. A new read on the retired record returns ESTALE.
- Resume actual decoder; successful read produces byte-exact original page; reader lease drains; newly issued record token differs from old address; stale token remains rejected. Close succeeds after entrants quiesce.
- Reported-put-error variant wraps the real owner_put, permits actual successful cleanup, then injects EIO for the admitted reader only. Caller output stays entirely at sentinel; bridge faulted latches; new get/read and lower read/write/flush fail closed without reaching lower callbacks. Counts drain, close succeeds.
- Failure wrappers are test-only, with no production implementation or fake source credential. Neither an actual failed reference release leaving an outstanding lease nor simultaneous native callback/lower-I/O concurrency is qualified. TSan not run; deterministic pthread synchronization plus ASan/UBSan, not a global race-free claim. Active read retention here is a host lease contract; real module/provider retention during native transfer remains unproven.

## Deliverables and reproduction

Only two new executable test files under tests; no pre-existing files altered:
- tests/runtime/native/fixtures/round145-decoder-bridge-drain.c, Git blob eba28357555a0dacdc1d0ed268c4650e20edff58.
- tests/tools/round145-decoder-bridge-drain-verify.py, Git blob 773c8cac79d7e2cd07dbb927e166a2e8363d346b.

Byte-identical archival .c.txt/.py.txt copies under the round145 folder. Runner explicitly checks frozen kernel tree and every kernel working blob, exact R090 binding, helper and fixture identities, and original Linux pins. Run candidate isolated on local main before integrating other agents' kernel edits; later integrated tree requires deliberate reviewed requalification, not weakening pins. No change to behavior requiring canonical standards update. Local patch and 10 actual raw log/result/restore members are in agent4-bridge-raw-logs.tar.gz.b64; manifest agent4-bridge-artifact-manifest.json contains per-member SHA256, exact source identities and sizes. Locally extracted archive and member digests verified; connector-created encoded blob matches exact local Git hash d2f742eaeebde6df3016d19adc00152354c4def4. Decode base64 then tar gzip; raw gzip 10072 bytes SHA256 605df6073d4063e710c0025801959a3870dea08366be2a873ac4d50f5e1914fd. No reconstructed historical raw evidence.

## Remaining native blockers

No native zswap transferable slot-generation lease, no pre-try_to_unuse cancellation implementation, no cross-owner source retention through definitive endio and single authority commit, and no independently proven native ordinary progress. No physical savings or actual released allocator pages measured. One dedicated block remains M=N=1. Unsupported/mislabeled codec profiles must fail closed; no swapz fallback or new codec ID. Retain native MM sole selector, no competing shrinker. The new bridge regression strengthens host ownership evidence but cannot authorize native or physical work. A1 sole integrator; additive immutable candidate, no remote refs moved.
