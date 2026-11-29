# Round127 Agent13 — REPORT_READY, actual dormant header correction (AUTH0)

Frozen source [cc12e354d8dd39e66952b988a908649f06b1d96f](https://github.com/k1moradi/swapz/commit/cc12e354d8dd39e66952b988a908649f06b1d96f), tree 5acc7919016a91cc23a54381ea072b00e5bd9e49; immutable task [75d4082884b15ea327d3aea6b9f964c51b6ff07c](https://github.com/k1moradi/swapz/commit/75d4082884b15ea327d3aea6b9f964c51b6ff07c), tree 3534a2025c8abc5c3de43592469fc214ce7221a8, sole parent frozen source. Read [assignment](https://github.com/k1moradi/swapz/blob/75d4082884b15ea327d3aea6b9f964c51b6ff07c/docs/handoff/zswapz/round127/agent13-original-profile-p1.md), [binding contract](https://github.com/k1moradi/swapz/blob/75d4082884b15ea327d3aea6b9f964c51b6ff07c/docs/handoff/zswapz/round127/frozen-contract.md), R126 binding contract, exact A13 evidence/results, AGENTS, AGENT_CONTEXT, VISION and applicable canonical standards. R126 A1 closeout at specified path returned 404 twice, so used R127 binding contract's accepted baseline facts, not guessed closeout content. No same-round peer inputs. A13 owns only import header and new actual-header fixture plus required standards append. No storage, target, scheduler or workflow edit.

## Actual defect, correction and exact regression

The frozen import header calls lzo1x_decompress_safe directly for original LZO tag2 with descriptor API version 1. The exact pinned Linux lzo-scomp producer emits **unversioned bitstream v0**; the separate RLE producer emits 17,1 and the shared decoder accepts both. A new actual-header test with a genuinely encoded RLE v1 zero page, valid CRC, independent SHA, authority and exact page decode **reproduces the defect on frozen header**: compile0, execution1, `FIRST_ERROR scenario=real_rle_v1_refusal expected=-95 actual=0`. This is a targeted new negative control using the same newly compiled LZO objects, not a historical baseline run.

Changed [zswap-import-codec.h](https://github.com/k1moradi/swapz/blob/cc12e354d8dd39e66952b988a908649f06b1d96f/src/kernel/zswap-import-codec.h) narrowly: clarify API version vs bitstream and distinct direct ZSTD tag2; after existing validated length/authority/CRC, reject any version-prefix stream recognized by pinned Linux decoder (compressed_length >=5 && first byte==17) with -EOPNOTSUPP before actual LZO decode. Explicit prefixed v0 also refused (not emitted for nonempty pages by original producer), RLE v1 and unknown version refused. A 3-byte empty EOF marker remains subject to exact 4096 output and existing length checks; no new arbitrary prefix inference. Unversioned producer v0 accepted. Retain descriptor layout, constants, comment context, original decoder full-input return code, exact length, independent original SHA, private scratch and final memcpy; preserve first-cause authority/CRC checks. No allocation, I/O, ACK, new API or new ordinary fallback. ACTIVE=0 unchanged. Header preimage 0d888fe4c74115ab2388f1df1dc0b86ae4b9b6c6, SHA256 bcf833a6595d2fd17aa4795e584fbae69d57dc465b1e82d9def62e7e2fa35cb0; postimage 6e1ad279d0384311a4092bdc9a13d5f1f16676e2, SHA256 f3e90e9ab5f38ca2233b37938e2e1f19c474dc29278f1eaa5560cd9f93d832b7.

Important remaining seam: distinct dormant src/kernel/zswap-original-decode.c blob eb1cd7f90d5edade9640e1ffe9dac3c8fe774644 lines 60–100 still directly invokes original shared LZO decoder; not routed through this header's decode function and no prefix guard seen. It is outside assigned file ownership, not corrected or qualified. Do not claim every dormant decoder entry is strict v0 or enable any route. A1 should assign separate focused guard reuse/review before native enablement; no provider or real origin authentication proven.

## Source-bound host execution

Direct pinned Linux curl exit6 DNS. Connector returned exact base64 bytes; transferred with reversible lossless packing, verified local Git blob and SHA256 before compiling. Pinned Linux commit c339f4010dea8b0d754f84ace70cd1b089878ef8, tree 7494ea078a05b0b824c3f263260e45c1f78bcfd3 from contract (tree not independently reconstructed). No edits to upstream algorithm or R126 shims; all five inputs and all three shims matched exact pins:

|Source/local input|Git blob|SHA256|
|---|---|---|
|lib/lzo/lzo1x_compress.c|01586af2347f5e2f8c8528b94e02622fc8b262c8|bce7c072f1040267ec820bea6f76972bd0533ab2175edb398d478dc6d9fe8ed4|
|lib/lzo/lzo1x_compress_safe.c|371c9f849492814afed88a443acb2262dcf35dfe|e999b0f527f066696da13c7a509592ee9c4d5b6563e06a99e6a2662b4e60fbe8|
|lib/lzo/lzo1x_decompress_safe.c|318abb82c63d2c27c0d5497b7cf4e21d87d13154|f481e9df6835eea59c555017e4446cbf6f8d4062d0c04a52fa99d4de5846be04|
|lib/lzo/lzodefs.h|b60851fcf6ce54b57e87d04e917deaa2b6cf62cc|e2e1bab42551bd544d5798ba75570386e0af53f4300a9cca561640c4480c3a94|
|include/linux/lzo.h|4d30e3624acd237290dbfeaefdb9c710e4f85f56|6323519cb8c1a03a9651027d6e576573fcfe1b196ff1798f8ebf441d0c217cb4|
|tests/tools/opaque-codec-host/linux/kernel.h|aa8b948147f58e06ecc9791c0309dd9ebb2b5bc2|1e34d231c0f26908bc3e4b71b6e70049c38963a9d50d132ab11fdd33af3441aa|
|tests/tools/opaque-codec-host/linux/module.h|b8ff5ea1b942fe79c20699ff49fee3bf88771060|f59900307e6bac82a6ab362b03089cd9aad7e8bd8d0b84dfca864867065d243b|
|tests/tools/opaque-codec-host/linux/unaligned.h|a3b6d08cb688b384b71b464d4b14fa16bfabf532|f1d355d6b4e2a55f4e647395ebe1d73b472a561824d2e9e46ed51d665b87b509|

Frozen codec.h blob e89d316b9cf49f82df0b77648c1be1731607987d, SHA256 123f8d5dfb496659c4e5dbac297e835ea2c9b06af5587877e4ba3c813be6710d. Linked actual frozen codec.c blob d920dcaac6f2b7de1334d4133770bd649719c66d exact CRC32C state+public function slice lines85–154 with #include "codec.h", #include <string.h> and blank line prepended. Exact extracted TU blob 52bfba1d7dabd0a54f7effacf9da924bc76105ad, SHA256 d4eb8c04482521f2e65e35c4d73e3c72ca3d7bc33adde1ed72f16105fb32f9f5; compared local and connector extraction blob. Full codec.c not compiled or transferred, host software nibble branch only. Independent bitwise CRC per payload + known vector 123456789, independent EVP SHA256 precompression and header SHA256 at decode, exact original page equality. No mock decoder or CRC. Actual fixture tests/tools/opaque-original-import-profile-test.c, blob bdba5318edc756f3bc66ed0c2cb6c98e5727d5d2, SHA256 3815a62455c5f2c395637fc7bfc1281d07528642aa581b208c6dbf4979025562. Host libraries liblz4 1.10.0/libzstd 1.5.7/OpenSSL pkg-config 3.5.7. Host LZ4/ZSTD not exact kernel objects; prebuilt system libraries not instrumented. Exact pinned LZO algorithm TUs and fixture instrumented.

Actual unprivileged builds in /tmp/a13-r127 via runuser -u nobody --, GCC 14.2.0 Debian 14.2.0-19 / Clang 17.0.0 10999b6d034fe318f3d56c83bddb6572593a8bb0. All four isolated LZO object compiles exit0, both final harness compile/link exit0 and execute0, no warnings/sanitizer output. No suppression. nm verifies actual definitions lzo1x_1_compress_safe, lzorle1x_1_compress_safe, lzo1x_decompress_safe. Object and executable hashes in JSON. Exact command sequences in JSON.

Reproduce in fresh unprivileged scratch after retrieving exact source inputs from pinned Linux and candidate (local names in JSON) and verifying all pins. Extract frozen actual CRC function from verified codec.c:
```python
from pathlib import Path
s = Path("codec.c").read_text()
a = s.index("static swapz_u32 swapz_crc32c_state(")
b = s.index("static inline void swapz_get_header", a)
Path("crc-extract.c").write_text('#include "codec.h"\n#include <string.h>\n\n'+s[a:b])
```
Verify extracted hash above before compiling. Copy exact candidate fixture/header and frozen codec.h to scratch; use verified existing shims and Linux headers in linux/. Reproduce:
```sh
mkdir -p build
for cc in gcc clang; do
  for src in lzo1x_compress_safe lzo1x_decompress_safe; do
    "$cc" -std=c23 -O2 -Wall -Wextra -Werror -fsanitize=address,undefined -fno-sanitize-recover=all -I. -DCONFIG_X86_64 -DCONFIG_HAVE_EFFICIENT_UNALIGNED_ACCESS -D__LITTLE_ENDIAN=1234 -c "$src.c" -o "build/$cc-$src.o" || exit $?
  done
  "$cc" -std=c23 -O2 -Wall -Wextra -Werror -fsanitize=address,undefined -fno-sanitize-recover=all -I. -Wconversion -Wsign-conversion -Wshadow -pedantic opaque-original-import-profile-test.c crc-extract.c \
    "build/$cc-lzo1x_compress_safe.o" "build/$cc-lzo1x_decompress_safe.o" \
    -llz4 -lzstd -lcrypto -o "build/$cc-test" || exit $?
  "./build/$cc-test" || exit $?
done
```
For targeted regression, use new fixture with exact old header in preimage/ and reuse GCC LZO objects; compile0, expected execution1 (above). No unchanged R126 test or R125/R126 native baseline rerun. Final no-index --check on header and fixture returned1 (files differ), no whitespace diagnostics; outer repository policy/diff check NOT_RUN. Remote standards byte prefix verified separately.

## Actual new behavior per compiler

|Control|Outcome|
|---|---|
|Assertions|130|
|Exact pages accepted|4|
|Directed refusals with full output sentinel unchanged|38|
|Genuine LZO v0 3568 bytes|ACCEPT|
|Genuine LZO v0 3569 bytes|EMSGSIZE|
|Real RLE v1, otherwise decodable to exact page|EOPNOTSUPP|
|Versioned v0 and unknown prefix|EOPNOTSUPP|
|RLE with bad CRC / stale authority|EBADMSG / ESTALE (prior precedence)|
|Appended input|Original decoder INPUT_NOT_CONSUMED, header EBADMSG|
|Truncated / genuine 4095 decoded bytes|EBADMSG|
|Wrong representation, version, dictionary, codec, ownership flags|EOPNOTSUPP|
|Identity, generation, GC epoch, ACK and teardown failures|ESTALE|
|Short or failed lower witness|EIO|
|Wrong CRC, original SHA, independent original page|EBADMSG|
|0/4096 compressed length, insufficient capacity|EMSGSIZE|
|Valid host raw LZ4|ACCEPT|
|Real ZSTD mislabelled as import LZO tag2|EBADMSG; wrong representation EOPNOTSUPP|

Actual 3568/3569 witnesses: pinned original producer, seed 0xdeadbeef, 3300 noise prefix, 83/84 noise tail, zero middle; real raw decoder verifies exact full 4096 output before admission for each. RLE v1 witness independently decodes; explicit prefixed v0 constructed from real unversioned stream also independently decodes. Rejected output stays unchanged, authority and CRC precedence unchanged. The header returns negative errno with no fallback path, caller-level native typed dispatch not executed. Mislabelled ZSTD is one sample, not a general authenticity proof; codec provenance remains an external obligation. No actual lease, SG, native MM/DM or physical behavior. Only isolated original LZO objects, not kernel link or modpost. Prior R126 source/build evidence reused by reference per binding contract, no artifact download or requalification, no new CI.

## Standards and gates

Same-candidate canonical docs/testing_standards.md exact preimage e13f5440f4ec1a6f7b918a5aa58b99221ddd5309 (1996241 bytes), postimage 52996f45f029a26912116c9d6e5ca600b22714a3 (1998437 bytes), 2196-byte meaningful append, independently computed Git blob hashes and complete remote readback equality plus exact prefix check. No historical standards removed. A1 integrates append after A10 lease release. AUTH0, Phase A BLOCKED, observation UNKNOWN, persistence UNPROVEN, actual ORDINARY, experimental routes OFF, native runtime/physical NO_GO; both EACCES denials preserved. No production registration, active exports, Kbuild, device I/O, workflow, main movement, branches/PRs/forks/force. No physical or persistence claim. Native scope remains blocked.
