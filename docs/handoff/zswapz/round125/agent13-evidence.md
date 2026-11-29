# R125 A13 — REPORT_READY (actual host codec integrity only)

Frozen [source](https://github.com/k1moradi/swapz/commit/1e2430a6ef73846239bf92bf560415645d421f81) tree 57c2b217f53a12811c5a52c78c2e1a0e134b6b12; immutable [task](https://github.com/k1moradi/swapz/commit/fe29d529002fae1f3e6bcc62ec2d3676d92e45f3) tree 0754b50857466cb22a153bc148ca4eb1478e88d7, sole parent frozen source. Candidate rooted at task, no ref move. [Assignment](https://github.com/k1moradi/swapz/blob/fe29d529002fae1f3e6bcc62ec2d3676d92e45f3/docs/handoff/zswapz/round125/agent13-real-codec-contract-p1.md), [binding contract](https://github.com/k1moradi/swapz/blob/fe29d529002fae1f3e6bcc62ec2d3676d92e45f3/docs/handoff/zswapz/round125/frozen-contract.md). Read frozen R124 contract/model/A1 actual probe and closeout, R123/R124 contracts, AGENTS, AGENT_CONTEXT, VISION and applicable canonical testing standards blob b8eaa0ef165eb80a92554485bf4abebca271d877. No same-round peer dependency. Model not rerun; real codec tests are new.

## Actual source / interoperability audit

Pinned [mm/zswap.c](https://github.com/torvalds/linux/blob/c339f4010dea8b0d754f84ace70cd1b089878ef8/mm/zswap.c#L872-L988) uses crypto_acomp with the actual pool tfm_name, PAGE_SIZE input and exact compressed dlen; on failed/empty/nonshrinking compression it stores original uncompressed PAGE_SIZE when native writeback permits. Read obtains 1–2 SG entries from zsmalloc under actual pool mutex; length PAGE_SIZE means original full uncompressed page, otherwise passes exact entry length and PAGE_SIZE output to originating crypto decoder, ends SG borrow and validates success + decoded size. No independent store-time SHA in that path established here. [Writeback](https://github.com/torvalds/linux/blob/c339f4010dea8b0d754f84ace70cd1b089878ef8/mm/zswap.c#L1005-L1088) still decodes then erases/frees source prior to ordinary submit; [load/invalidate](https://github.com/torvalds/linux/blob/c339f4010dea8b0d754f84ace70cd1b089878ef8/mm/zswap.c#L1642-L1718) do not implement native typed disk routing. Existing ordinary folio is authoritative, not a demonstrated data-loss bug.

|Profile|Actual pinned wrapper|Host evidence / refusal|
|---|---|---|
|Raw LZ4 block|[crypto/lz4.c](https://github.com/torvalds/linux/blob/c339f4010dea8b0d754f84ace70cd1b089878ef8/crypto/lz4.c): LZ4_compress_default / LZ4_decompress_safe, lz4-scomp|liblz4 1.10.0 same-library raw block, not kernel bitstream interoperability|
|Original LZO1X|[crypto/lzo.c](https://github.com/torvalds/linux/blob/c339f4010dea8b0d754f84ace70cd1b089878ef8/crypto/lzo.c): lzo1x_1_compress_safe / lzo1x_decompress_safe, lzo-scomp|NOT_RUN; liblzo2 runtime present but development headers absent. No invented substitute.|
|ZSTD|[crypto/zstd.c](https://github.com/torvalds/linux/blob/c339f4010dea8b0d754f84ace70cd1b089878ef8/crypto/zstd.c): zstd-generic, default level3, windowlog18, estimated max size 256KiB; contiguous one-shot and SG streaming branches. [compress wrapper](https://github.com/torvalds/linux/blob/c339f4010dea8b0d754f84ace70cd1b089878ef8/lib/zstd/zstd_compress_module.c) uses ZSTD_getParams(level, estimated_src_size, 0), configures frame parameters then ZSTD_compress2; [decode wrapper](https://github.com/torvalds/linux/blob/c339f4010dea8b0d754f84ace70cd1b089878ef8/lib/zstd/zstd_decompress_module.c) uses ZSTD_decompressDCtx or stream.|libzstd 1.5.7 level3 one-shot standard single frame, no advertised dictionary ID; kernel params/streaming/version/consumption not reproduced. No cross-ABI claim.|

Frozen [direct draft](https://github.com/k1moradi/swapz/blob/1e2430a6ef73846239bf92bf560415645d421f81/src/kernel/zswap-direct-handoff.h) production 0, LZ4 tag1/ZSTD tag2; [import codec](https://github.com/k1moradi/swapz/blob/1e2430a6ef73846239bf92bf560415645d421f81/src/kernel/zswap-import-codec.h) LZ4 tag1/LZO1X tag2, v1/dictionary-free, actual test-only decoder; [original decode](https://github.com/k1moradi/swapz/blob/1e2430a6ef73846239bf92bf560415645d421f81/src/kernel/zswap-original-decode.c) checks lease+CRC+SHA and exact decoded length. Tag2 collision is a hard namespace separation, not compatibility. [Admission](https://github.com/k1moradi/swapz/blob/1e2430a6ef73846239bf92bf560415645d421f81/src/kernel/zswap-import-admission.h) live EOPNOTSUPP. [Original storage](https://github.com/k1moradi/swapz/blob/1e2430a6ef73846239bf92bf560415645d421f81/src/kernel/zswap-original-storage.h) ACTIVE=0 serialized test owner with independently retained decoder, real adapter not present. [Target read](https://github.com/k1moradi/swapz/blob/1e2430a6ef73846239bf92bf560415645d421f81/src/kernel/dm-target.c#L12430-L12479) guarded typed branch decodes inside target, not proposed MM route. No production changes. Exact blob pins in JSON.

## Execution and first failure

Local git ls-remote pinned upstream transport probe exit128: Could not resolve host: github.com. Pinned wrapper source fetched by GitHub connector; two initial guessed ZSTD wrapper filenames returned 404, corrected actual directory paths verified. No exact pinned objects isolated or compiled. Assignment explicitly permits host fallback: available liblz4 1.10.0, libzstd 1.5.7, OpenSSL pkg-config 3.5.7. No composed artifacts used/restored or hash-verified, no historical replay. Standalone source [tests/tools/opaque-codec-conformance.c](../../../../tests/tools/opaque-codec-conformance.c) blob 515821c817cbd6c3c29692b6c0721223aa5844e2, SHA256 5995943b7b56d0e2fa97ec34990fec473c894218d4d5e4dd52a41715a80bc44d (13707 bytes). Exact local git hash-object equals remote blob. Test harness built/run as nobody via privilege drop, no privileged device access. Actual flags: -std=c23 -O2 -Wall -Wextra -Wconversion -Wsign-conversion -Wshadow -Werror -pedantic -fsanitize=address,undefined -fno-sanitize-recover=all. Both compiler exits 0, both execution exits 0, no warnings/sanitizer findings emitted, first host-test failure none.

Reproduce from candidate checkout, independently per compiler:
```sh
gcc -std=c23 -O2 -Wall -Wextra -Wconversion -Wsign-conversion -Wshadow -Werror -pedantic -fsanitize=address,undefined -fno-sanitize-recover=all tests/tools/opaque-codec-conformance.c -llz4 -lzstd -lcrypto -o /tmp/opaque-codec-gcc
/tmp/opaque-codec-gcc
clang -std=c23 -O2 -Wall -Wextra -Wconversion -Wsign-conversion -Wshadow -Werror -pedantic -fsanitize=address,undefined -fno-sanitize-recover=all tests/tools/opaque-codec-conformance.c -llz4 -lzstd -lcrypto -o /tmp/opaque-codec-clang
/tmp/opaque-codec-clang
```
Actual commands used scratch source /mnt/data/a13-r125/opaque-codec-conformance.c and /tmp/a13-r125/{gcc,clang}, runuser -u nobody -- prefix. GCC 14.2.0 Debian 14.2.0-19; Clang 17.0.0 10999b6d034fe318f3d56c83bddb6572593a8bb0. System codec libraries not rebuilt with sanitizers. Full results in JSON.

|Per compiler (identical results)|Count|
|---|---:|
|Assertions passed|137224|
|Admitted byte-preserving mixed LZ4/ZSTD records|6|
|Over-cap actual encoded samples refused|2|
|Directed exact negative cases|152|
|Strict nonempty prefixes refused after CRC re-seal|4710|
|Single-bit changes rejected by original CRC|37728|
|After recomputed CRC: decoder/framing refused|908|
|After recomputed CRC: independent SHA refused|36804|
|After recomputed CRC: exact original plaintext|16|
|Modeled receipt/publication combinations|16|

All 37728 changes independently exercised per compiler; 908+36804+16=37728. No changed plaintext published. The 16 successful altered encodings are decode-equivalent after re-seal; exact 4096 equality checked, not evidence of an undetected plaintext corruption. Original compressed CRC rejected all 37728 before re-seal. The independent digest is actual SHA256 captured before encoding, checked against independent known zero-page vector; actual CRC32C checked with 123456789 vector. Destination sentinel unchanged on directed and bit/truncation failures, typed route negative controls ordinary_calls=0. Mixed records copied unchanged, zero padding checked. Wrong codec with independently wrong lease refused as metadata, deliberately relabeled payload dispatched to wrong real decoder and refused. Host-only IDs 101/102; never product tags.

|Pattern|LZ4 bytes|ZSTD bytes|
|---|---:|---:|
|Zero|26|19|
|Repeating|123|117|
|Half pseudorandom|2210|2221|
|Pseudorandom|4114|4106|

Both last samples refused as opaque compressed; no inference that length means RAW. 0/3569/4095/4096/4097 refused; 3568 accepted by **metadata predicate only**, no actual exactly-3568 compressed fixture. Scope/generation fields and codec/version/framing/dictionary/lease identities are test values, not actual native provenance. ZSTD checks one standard frame magic, frame size == input, no advertised dictionary ID; LZ4 API does not expose consumed count, tested all sample strict prefixes and one appended zero per accepted record only. No actual dictionary/concatenated/skippable fixture, no universal malformed-input proof, no native codec objects or LZO execution. This is host self-roundtrip and integrity evidence, not cross-ABI compatibility, actual product decoder, speed, real lower I/O or cryptographic authentication. CRC and digest trust separate native source metadata, not attacker-controlled recomputation of both. Ownership test models 16 receipt combinations and once-only publication with one C assignment, source held on refusal; no real lock, refcount, lease release, GC or concurrency. No native/physical/compiler claim beyond actual standalone host compilers.

## Bounded next increment (still OFF)

1. Isolate exact original LZ4/LZO1X and ZSTD producer/consumer objects from pinned Linux with exact hashes and compiler/ABI shims, including one-shot vs two-SG streaming, full consumed input, genuine dictionary/profile rejection, valid exact-cap and short decoded pages. Verify raw vs framed codec distinctions, independently stored SHA, length/CRC and mixed byte-preserving reads. No new live interfaces.
2. Only after source ownership review, prototype a test-only pre-erase capture at zswap_writeback_entry after locked-folio xa_load match, using actual zsmalloc SG begin/end and pool references. Compute independent SHA at store while original plaintext valid; acquire a separate bounded decoder lease before seal, no waiting on credit or allocation under foreign locks. Never use current global tfm or a retired pool's borrowed pointer. Keep source authoritative on every failure; no new production call or export.
3. Design a shared native slot/type+incarnation and target mapping commit witness, staged invisible until definitive exact lower receipt, no ordinary fallback for typed error. Native read dispatch before zeromap/ordinary, decoder remains MM-side, private verified page until uptodate. Independently prove slot/folio/GC/teardown lock order and entrant quiescence before any native claim. No runtime or persistence promotion. [Testing standards proposal](agent13-testing-standards-proposal.md) append-only for A1 review; not canonical file edit.

## Gates
AUTH0 Phase A BLOCKED observation UNKNOWN persistence UNPROVEN actual ORDINARY all experimental switches OFF native/physical NO_GO. Both EACCES denials preserved; SWAPSPACE2 page zero/UUID/table protected. No production code/export/workflow/Kbuild or main ref movement, no branch/PR/fork/force, no historical rerun/full build/CI dispatch. Current automatic 46251052212/46251052202 left to A1; not inspected or credited. No exact repository policy/diff execution locally (no Git checkout). Candidate paths are immutable Git objects, A1 integrates after A10 lease release. Report exact candidate/tree through #243.
