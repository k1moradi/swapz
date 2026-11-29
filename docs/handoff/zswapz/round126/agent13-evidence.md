# Round126 Agent13 — REPORT_READY (exact isolated LZO + host representations only)

Frozen [source](https://github.com/k1moradi/swapz/commit/344ea42d6e3e41d739c164e1e85cc40b609ad4f7) tree 2a0f96fce1af60c901b8a3e2e914c5ce3c49ce2d; immutable [task](https://github.com/k1moradi/swapz/commit/8552121d8958a8df7833f8dc9e39973f1283cbb9) tree ec3eb9051d410945d80461be34aeb00e1212b09a, parent frozen source. Candidate rooted at task, A1 integrates after A10 lease release, no ref movement. [Assignment](https://github.com/k1moradi/swapz/blob/8552121d8958a8df7833f8dc9e39973f1283cbb9/docs/handoff/zswapz/round126/agent13-pinned-codec-p1.md), [contract](https://github.com/k1moradi/swapz/blob/8552121d8958a8df7833f8dc9e39973f1283cbb9/docs/handoff/zswapz/round126/frozen-contract.md). Read R125/R124 contracts, R125 A1 closeout/A13 report, AGENTS, AGENT_CONTEXT, VISION and relevant canonical testing standards blob d847609b6e06e7ae4d63390a1d2b34e1ee4060db. Independent work only; no same-round inputs.

## Decision and actual source audit

Pinned Linux [crypto/lzo.c](https://github.com/torvalds/linux/blob/c339f4010dea8b0d754f84ace70cd1b089878ef8/crypto/lzo.c) uses lzo1x_1_compress_safe and lzo1x_decompress_safe (lzo-scomp). Actual pinned lzo1x_1_compress_safe dispatches bitstream version **0**; lzorle1x_1_compress_safe separately uses LZO_VERSION=1, emits prefix 17/version, and decoder accepts both. The original import **profile API v1** is not bitstream v1. Decoder's eof_found returns OK only when t==3 and ip==ip_end; appended input returns LZO_E_INPUT_NOT_CONSUMED. [crypto/lz4.c](https://github.com/torvalds/linux/blob/c339f4010dea8b0d754f84ace70cd1b089878ef8/crypto/lz4.c) lz4-scomp uses raw LZ4_compress_default / LZ4_decompress_safe, not LZ4 frames. [crypto/zstd.c](https://github.com/torvalds/linux/blob/c339f4010dea8b0d754f84ace70cd1b089878ef8/crypto/zstd.c) zstd-generic uses level3/windowlog18/estimated max 256KiB and one-shot or acomp_walk SG streaming. R125 pinned mm/zswap.c source audit remains applicable to frozen exact Linux pin: original entry length PAGE_SIZE means full uncompressed page; compressed inputs passed at exact length to originating pool decoder. Original writeback decompresses before erase/free, ordinary writeout; no typed native MM disk read route established. No new native ownership claim.

Frozen [direct header](https://github.com/k1moradi/swapz/blob/344ea42d6e3e41d739c164e1e85cc40b609ad4f7/src/kernel/zswap-direct-handoff.h) has LZ4=1/ZSTD=2 while [import header](https://github.com/k1moradi/swapz/blob/344ea42d6e3e41d739c164e1e85cc40b609ad4f7/src/kernel/zswap-import-codec.h) has original LZ4=1/LZO1X=2; both must remain distinct. The fixture uses host-only namespace+tag+profile API version+bitstream version+framing+dictionary+lease generation, with independent slot/map-generation values. No numeric cast or new production tag. Original codec registry must bind actual native pool/provider identity, immutable lease and full codec profile; no guessing from length, tag or successful decode. Unknown or incompatible profile refuses before payload decode. Preserve 1..3568, genuine 4096 uncompressed only RAW_4096, 3569..4095 no truncation, reclassification or recompression. LZO v0 only in this proposed import profile; actual RLE v1 witness proves decoder acceptance does NOT establish codec policy. ZSTD strict one standard dictionary-free frame; reject skippable or concatenated bytes even if they yield exact original page. Frame dictionary ID zero alone is not authenticated dictionary-free provenance. Native profile must cap memory/window, require full consumed input, preserve source ownership and independent store SHA, no target decoding/recompression in future opaque contract. Read errors never ordinary/zero fallback. No implementation promotion.

## Exact input transfer and host qualification

Direct curl of pinned original decoder exit6 DNS (Could not resolve host: raw.githubusercontent.com). Connector supplied exact UTF-8 source + Git blob IDs, manually staged into scratch and checked with git hash-object and sha256sum. Two header text-transfer hashes for include/linux/lzo.h mismatched (1aa996734ce97c95108aa5959175dd74ebaaa79a then 5b3a3c2c15fe640eb06759151c459eb2e16d13f9), refused before compile and corrected by exact base64 transfer. All final five pinned source/header blobs match. No upstream algorithm edits. Pinned Linux tree stated by contract, not independently rebuilt.

|Linux path|Git blob|SHA256|
|---|---|---|
|lib/lzo/lzo1x_compress.c|01586af2347f5e2f8c8528b94e02622fc8b262c8|bce7c072f1040267ec820bea6f76972bd0533ab2175edb398d478dc6d9fe8ed4|
|lib/lzo/lzo1x_compress_safe.c|371c9f849492814afed88a443acb2262dcf35dfe|e999b0f527f066696da13c7a509592ee9c4d5b6563e06a99e6a2662b4e60fbe8|
|lib/lzo/lzo1x_decompress_safe.c|318abb82c63d2c27c0d5497b7cf4e21d87d13154|f481e9df6835eea59c555017e4446cbf6f8d4062d0c04a52fa99d4de5846be04|
|lib/lzo/lzodefs.h|b60851fcf6ce54b57e87d04e917deaa2b6cf62cc|e2e1bab42551bd544d5798ba75570386e0af53f4300a9cca561640c4480c3a94|
|include/linux/lzo.h|4d30e3624acd237290dbfeaefdb9c710e4f85f56|6323519cb8c1a03a9651027d6e576573fcfe1b196ff1798f8ebf441d0c217cb4|

Actual isolated algorithm TUs: lzo1x_compress_safe.c (includes exact lzo1x_compress.c) and lzo1x_decompress_safe.c. Compile x86_64 little-endian efficient-unaligned branch with explicit host shims for types, kernel macros, module metadata suppression only, unaligned load/store via memcpy/bytewise. No native kernel/API registration, kernel build or module objects. Source bytes unchanged. nm -g --defined-only of each compiler's objects verifies all three original symbols: lzo1x_1_compress_safe, lzorle1x_1_compress_safe, lzo1x_decompress_safe. Actual linked/executed original algorithm code, not mocked predicates. LZO pinned v0 producer -> pinned decoder exact page; also one-way v0 producer -> installed liblzo2.so.2 via POSIX dlsym on x86_64, independent runtime decoder with 5-argument ABI. Package liblzo2-2 2.10-3+b1; no reverse host producer test. Exact LZ4/ZSTD algorithm objects not isolated (larger transitive source/shim surface under restricted direct transport); use permitted real host libraries only. No claim native LZ4/ZSTD interoperability. Library versions liblz4 1.10.0, libzstd 1.5.7, OpenSSL pkg-config 3.5.7. GCC 14.2.0 Debian 14.2.0-19, Clang 17.0.0 10999b6d034fe318f3d56c83bddb6572593a8bb0. Actual build/run as nobody, only scratch files, no privileged device operations. Host library binaries not rebuilt/instrumented.

|Test/host shim source|Git blob|SHA256|
|---|---|---|
|tests/tools/opaque-codec-profile-conformance.c|833686264d2901ae52e98aafa55a77d82853af78|76892f70472f22f36eddcd8672a758bf9cb8589ff5b7cefb0f7156df883655db|
|tests/tools/opaque-codec-host/linux/kernel.h|aa8b948147f58e06ecc9791c0309dd9ebb2b5bc2|1e34d231c0f26908bc3e4b71b6e70049c38963a9d50d132ab11fdd33af3441aa|
|tests/tools/opaque-codec-host/linux/module.h|b8ff5ea1b942fe79c20699ff49fee3bf88771060|f59900307e6bac82a6ab362b03089cd9aad7e8bd8d0b84dfca864867065d243b|
|tests/tools/opaque-codec-host/linux/unaligned.h|a3b6d08cb688b384b71b464d4b14fa16bfabf532|f1d355d6b4e2a55f4e647395ebe1d73b472a561824d2e9e46ed51d665b87b509|

### Development failures retained

Initial GCC fixture blob 605b7114ed97a2c384098cb649edda254712d6b7 compile0/execute1 FIRST_ERROR scenario=exact_encoded_boundaries invariant=constructed_both_boundaries. Prefix-only extended seed search blob 020185ed5b96e64744474ac63e070592846056a4 compile0/execute1 same assertion. Diagnostic incomplete fixture fad085b950c25e2fc0c843655ff508b476761eec exit0 but BOUNDARY_GAP codec=1 and codec=2; no final qualification credit. Bounded new prefix/tail probe found actual both sizes; final fixture uses fixed witnesses, no search at test time. Initial final-fixture GCC PASS, Clang compile0/execute1 first sanitizer error linux/unaligned.h:20:54 misaligned u64 store in host shim blob a07e61ac38cd3b087b0a409bcfff12ef6f862192. This was our host shim bug, not a verified upstream algorithm defect. Corrected helper parameters to void*/const void* and retained memcpy, no sanitizer suppression or pinned-source changes. Both changed-shim object builds and final harness runs exit0 with no warnings/sanitizer findings. No R125 baseline rerun; intermediate local development attempts are new/changed sources only.

### Reproduction (final exact source)

Stage the 5 upstream inputs above at the listed local names in a fresh scratch directory using the exact commit, e.g. git -C VERIFIED_LINUX show c339f4010dea8b0d754f84ace70cd1b089878ef8:lib/lzo/lzo1x_compress.c > lzo1x_compress.c. Do this for all five with paths and local names in JSON; include/linux/lzo.h -> linux/lzo.h. Copy candidate fixture to conformance.c and three host shim headers into linux/. Verify **all nine Git blob and SHA256 pairs** before compilation, fail on mismatch. No full build. Actual commands in JSON; run unprivileged (the actual sandbox used runuser -u nobody -- prefix and /tmp/a13-r126). Reproduction for either compiler after pins verified:

```sh
mkdir -p build
for cc in gcc clang; do
  for src in lzo1x_compress_safe lzo1x_decompress_safe; do
    "$cc" -std=c23 -O2 -Wall -Wextra -Werror -fsanitize=address,undefined -fno-sanitize-recover=all \
      -I. -DCONFIG_X86_64 -DCONFIG_HAVE_EFFICIENT_UNALIGNED_ACCESS -D__LITTLE_ENDIAN=1234 -c "$src.c" -o "build/$cc-$src.o" || exit $?
  done
  "$cc" -std=c23 -O2 -Wall -Wextra -Werror -fsanitize=address,undefined -fno-sanitize-recover=all -Wconversion -Wsign-conversion -Wshadow -pedantic -I. \
    conformance.c "build/$cc-lzo1x_compress_safe.o" \
    "build/$cc-lzo1x_decompress_safe.o" -llz4 -lzstd -lcrypto -ldl \
    -o "build/$cc-test" || exit $?
  "./build/$cc-test" || exit $?
done
```

Exact kernel code TUs use -Wall -Wextra -Werror; strict conversion/sign/shadow/pedantic additionally apply to the standalone fixture, not the unmodified upstream kernel source. No claims of kernel W=1/link/modpost. Final object/executable hashes and all exit statuses retained in JSON; binary objects not committed.

## Final actual results (identical per compiler)

|Control|Result|
|---|---:|
|Final LZO algorithm object compiles|2/2|
|Standalone harness compile/link/execute|0/0|
|Assertions|1480|
|Accepted exact pages|6|
|Directed refusal cases with unchanged sentinel and no typed ordinary fallback|66|
|ZSTD two-slice split positions, complete consumed input and exact page|116|
|Pinned LZO v0 -> host LZO decoder|1|

Actual codec samples (seed 0xdeadbeef, deterministic xorshift noise, prefix and tail, zero middle):

|Codec|3568-byte sample prefix/tail|3569-byte sample prefix/tail|Outcome|
|---|---|---|---|
|Host raw LZ4|3531 / 0|3532 / 0|3568 admitted, 3569 refused|
|Exact pinned LZO v0|3300 / 83|3300 / 84|3568 admitted, 3569 refused|
|Host ZSTD standard frame|3528 / 7|3528 / 8|3568 admitted, 3569 refused|

All six encoded streams independently decoded into original exact 4096 bytes before applying typed admission to the over-limit witnesses (no over-limit payload admitted). Actual wrong-decoder relabel, namespace, profile version/bitstream/framing/dictionary/lease generation, slot generation, CRC, independent pre-compression SHA, zero/4096 metadata size, actual valid 4095-byte decoded page, truncated/appended inputs refused. Exact LZO append returns -8 (INPUT_NOT_CONSUMED); actual LZO RLE v1 encoded stream valid to underlying decoder but refused v0 profile. Host raw LZ4 rejects genuine LZ4F encoded frame. Host ZSTD valid two concatenated half-page frames decode to same 4096; genuine empty skippable prefix/suffix likewise decode to same page; real trained dictionary-ID frame decodes only with correct dictionary context witness. All four rejected by strict typed profile despite correct plaintext and recalculated compressed CRC. One standard frame decoded over all 116 nonempty two-slice split positions using ZSTD_decompressStream; verifies exact input consumption, terminal ret=0, exact output, per-call progress and window parameter18. This is host chunk processing, not actual kernel SG. No universal parser completeness, hidden dictionary-ID0 case or native one-shot/stream producer equivalence proven. Raw LZ4 safe API returns output size, not explicit consumed-byte count; tested truncation and append for this fixture only. No new broad mutation census, R125 integrity results retained.

## Limitations and next increment

Native crypto acomp/SG/pool lifetime not executed; exact LZ4 and ZSTD algorithm objects not compiled; LZO host interoperability one direction/one fixed page per compiler, not universal ABI certification. Model registry/lease/slot metadata and typed dispatch only; no native authority or actual source retention/atomic commit, GC, read lease, teardown or persistence proof. Bounded future step: independent exact pinned LZ4 and ZSTD algorithm/crypto wrappers with all original dependencies, actual SG geometry and consumed input, registry strict bound to originating decoder/provider generation with independent store digest; enforce one frame, dictionary provenance and bounded decoder memory. Keep production registration/import off, ordinary RAW_4096 distinct and no added I/O. [Standards proposal](agent13-testing-standards-proposal.md), append-only for A1, canonical standards not changed by this immutable candidate. No local exact repo policy/diff check (no outer git checkout).

R125 baseline run46252577224/job141313958364 artifact15306896692 A1 verified, not re-downloaded/restored or repeated by this lane. Existing fresh runs46257104037/46257104036 left to A1; no CI credit for A13. No full/native kernel build, link/modpost, physical or live native execution, workflow, registration, export or product changes. AUTH0 Phase A BLOCKED observation UNKNOWN persistence UNPROVEN actual ORDINARY experimental/opaque/forced RAW/import OFF native/physical NO_GO, both EACCES gates unchanged. SWAPSPACE2 first page/UUID/table unchanged. No branch/PR/fork/force/ref movement. Candidate source and shim blobs equal locally executed files. A1 verifies immutable candidate and integrates after A10 lease release.
