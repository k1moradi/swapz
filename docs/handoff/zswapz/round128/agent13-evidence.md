# R128 Agent13 — REPORT_READY (actual dormant dual-decoder consistency only)

[Authoritative ROUND_OPEN](https://github.com/k1moradi/swapz/issues/246#issuecomment-7258458303), [assignment](https://github.com/k1moradi/swapz/blob/557bbf931365c5af29a55b87279b029754170ccb/docs/handoff/zswapz/round128/agent13-decoder-profile-p1.md), [binding contract](https://github.com/k1moradi/swapz/blob/557bbf931365c5af29a55b87279b029754170ccb/docs/handoff/zswapz/round128/frozen-contract.md). Frozen ea486df6b04d12ba453e32a2ee68bc1842b9e164, tree 2a3d346dd1c666c374cf53a6cdd27768b6ebcb61; immutable task 557bbf931365c5af29a55b87279b029754170ccb, tree 240933f481892dc7038270cd51d3e34bfe38e9ff, sole parent freeze independently verified via Git API. Read applicable AGENTS/CONTEXT/VISION, R127 binding, A1 closeout, A13 evidence and full current canonical standards. No same-round inputs. Candidate rooted directly at task; exact candidate and tree reported on #246; no ref movement.

## Actual implementation

The frozen import header already rejected recognized version-prefix LZO streams after CRC; the separate `swapz_original_decode` did not. Relocate the existing comment and predicate into static inline `swapz_zswap_import_lzo_unversioned` in the import header, called by both actual LZO decode branches after all existing checks and before the original decoder. It reads only first byte when length >=5; callers validate span and CRC first; predicate is not stream validity or admission. No change to descriptor layout, public API, ceiling, namespace, host-only compile guards, CRC/SHA, exact output length, private scratch or final copy. No LZ4 branch changes or fallback. Unversioned short EOF remains subject to original exact output length checks. Import short decode remains EBADMSG; separate successful short decode remains EMSGSIZE. M3568 import/owner and narrow separate decoder remain <=3568; M4095 separate existing test profile remains <=4095. No expansion of live routes.

| Changed source | Frozen Git blob | Exact tested postimage Git blob | SHA256 |
|---|---|---|---|
|src/kernel/zswap-import-codec.h|6e1ad279d0384311a4092bdc9a13d5f1f16676e2|5620e090815943407e863fd8888e390f1cd00c2f|9284db5a3720330123f6fe6741d917d086eea79675612a08173fc97f9da21f00|
|src/kernel/zswap-original-decode.c|eb1cd7f90d5edade9640e1ffe9dac3c8fe774644|df73cfe682d01a52cec98e9ef7ac5c429c700926|cda47a35842659292e878b9d1674a4310e4ddd4c4bed7eb85912ee7b9722b242|
|tests/tools/opaque-original-decoder-profile-test.c|new|14bd410528b0c82b40f752392892f2828e4f146d|487c60475149da940387e7f624d3883cadf21c45fc3bc1b09dc11c0d960ddda9|

All three postimage blobs match exact local tested bytes by Git hash. Canonical standards complete prefix independently rehashed by Git object creation to c10a1cce1338ed3dea5ec68879f74e48c680beb2, then appended 2461 meaningful bytes, resulting 30f35f538cd8ff77c63c346a15c9f48cbcbcb5f8; 2004534 bytes original preserved, 2006995 bytes read back exactly. Same source candidate, no old fixture/runner/workflow edits (A11 lane) or other worker path edits.

## Actual source-bound tests

First environment error: direct pinned raw GitHub curl exit6 DNS. Exact GitHub connector UTF8 content transferred losslessly and verified Git and SHA256 for all inputs before compile; CRC extraction initially lacked the final blank newline (Git hash 6acf0149d9842f8ac4d9d696cd888f2d5e34e2eb), restored exact R127 extraction hash before any build. Later direct git ls-remote exit128 DNS. Full local checkout and repository-wide policy/diff NOT_RUN. No historical accepted corpus rerun or baseline build. Pinned Linux commit c339f4010dea8b0d754f84ace70cd1b089878ef8, tree from contract 7494ea078a05b0b824c3f263260e45c1f78bcfd3 (not independently reconstructed). All five upstream files unchanged, three existing host shims unchanged. Real frozen CRC function slice lines85–154 of codec.c d920dcaac6f2b7de1334d4133770bd649719c66d with includes and final blank newline exactly matches prior extraction. Host software nibble CRC, independent bitwise CRC and EVP SHA256 captured before encode; full 4096 page comparison and refusal sentinel. Host LZ4 1.10.0, OpenSSL pkg-config 3.5.7; system libraries not rebuilt with sanitizers. Actual LZO objects and C fixture/actual decoder/actual pthread owner instrumented.

New fixture against old exact header+second decoder: GCC build exit0; execute exit1, `FIRST_ERROR scenario=real_rle_v1_both_paths path=original_M3568 expected=-95 actual=0`. Genuine valid LZO RLE v1 was otherwise decodable by original pinned decoder; import and owner-import already refuse. This is a new focused baseline witness, not a rerun of historical corpus.

| Final isolated host runs | GCC 14.2.0 C23 | Clang 17.0.0 C2x |
|---|---:|---:|
| Build exit | 0 | 0 |
| Execute exit | 0 | 0 |
| Assertions | 248 | 248 |
| Exact page results | 18 | 18 |
| Refusals / unchanged output | 78 | 78 |
| Warnings / sanitizer findings | 0 | 0 |

24 scenarios x four decoder invocations = 96 results each; includes direct import, actual owner-import with acquired lease, separate M3568 and M4095. Actual 3568 and 3569 producer lengths verified and valid original decoder plaintext; narrow 3568 accepted and 3569 refused, wide 3569 accepted as before. New profile checks exercise genuine v1 RLE, valid explicit prefixed v0, unknown version, unversioned v0, CRC and authority/lease error precedence, short capacity, API version/dictionary/representation, independent digest, zero/4096 lengths, trailing/truncated and 4095-byte decoded plaintext, three-byte EOF, actual raw LZ4 and mismatched owner. Every negative result compared all 4096 sentinel bytes; no incorrect output publication. Owner init/get/put/close actual host pthread path, synchronous only. No claim of runtime fallback testing; decoder functions return errors, no fallback added.

Commands executed in isolated scratch via `runuser -u nobody --` (actual exact argv/exits in JSON). Reproduction: place Linux lib/lzo files and include/linux/lzo.h at linux/ paths, copy three existing shims to shims/linux/, exact repository sources to src/kernel/, new test to scratch root, create crc.c using the exact slice + prefix as in JSON (ensure trailing blank newline and verify hash). Make build dir writable to unprivileged user. Run new baseline with frozen two source preimages; replace only them with candidate and run final. GCC LZO objects reused from new baseline for final, Clang compiled once. All actual original LZO symbols verified by nm on both object sets.

```sh
gcc -std=c23 -O2 -Wall -Wextra -Werror -fsanitize=address,undefined -fno-sanitize-recover=all -Ishims -Ilinux/include -Isrc/kernel -DCONFIG_X86_64 -DCONFIG_HAVE_EFFICIENT_UNALIGNED_ACCESS -D__LITTLE_ENDIAN=1234 -c linux/lib/lzo/lzo1x_compress_safe.c -o build/gcc-lzo1x_compress_safe.o
gcc -std=c23 -O2 -Wall -Wextra -Werror -fsanitize=address,undefined -fno-sanitize-recover=all -Ishims -Ilinux/include -Isrc/kernel -DCONFIG_X86_64 -DCONFIG_HAVE_EFFICIENT_UNALIGNED_ACCESS -D__LITTLE_ENDIAN=1234 -c linux/lib/lzo/lzo1x_decompress_safe.c -o build/gcc-lzo1x_decompress_safe.o
gcc -std=c23 -O2 -Wall -Wextra -Werror -fsanitize=address,undefined -fno-sanitize-recover=all -Ishims -Ilinux/include -Isrc/kernel -Wconversion -Wsign-conversion -Wshadow -pedantic -DSWAPZ_ZSWAP_IMPORT_HOST_TEST -DSWAPZ_ZSWAP_IMPORT_ORIGINAL_LZO_HOST_TEST -DSWAPZ_ZSWAP_IMPORT_DECODER_HOST_TEST opaque-original-decoder-profile-test.c crc.c src/kernel/zswap-original-decode.c src/kernel/zswap-import-decoder-owner.c build/gcc-lzo1x_compress_safe.o build/gcc-lzo1x_decompress_safe.o -llz4 -lcrypto -pthread -o build/gcc-baseline
build/gcc-baseline # expected exit 1
gcc -std=c23 -O2 -Wall -Wextra -Werror -fsanitize=address,undefined -fno-sanitize-recover=all -Ishims -Ilinux/include -Isrc/kernel -Wconversion -Wsign-conversion -Wshadow -pedantic -DSWAPZ_ZSWAP_IMPORT_HOST_TEST -DSWAPZ_ZSWAP_IMPORT_ORIGINAL_LZO_HOST_TEST -DSWAPZ_ZSWAP_IMPORT_DECODER_HOST_TEST opaque-original-decoder-profile-test.c crc.c src/kernel/zswap-original-decode.c src/kernel/zswap-import-decoder-owner.c build/gcc-lzo1x_compress_safe.o build/gcc-lzo1x_decompress_safe.o -llz4 -lcrypto -pthread -o build/gcc-final
build/gcc-final
clang -std=c2x -O2 -Wall -Wextra -Werror -fsanitize=address,undefined -fno-sanitize-recover=all -Ishims -Ilinux/include -Isrc/kernel -DCONFIG_X86_64 -DCONFIG_HAVE_EFFICIENT_UNALIGNED_ACCESS -D__LITTLE_ENDIAN=1234 -c linux/lib/lzo/lzo1x_compress_safe.c -o build/clang-lzo1x_compress_safe.o
clang -std=c2x -O2 -Wall -Wextra -Werror -fsanitize=address,undefined -fno-sanitize-recover=all -Ishims -Ilinux/include -Isrc/kernel -DCONFIG_X86_64 -DCONFIG_HAVE_EFFICIENT_UNALIGNED_ACCESS -D__LITTLE_ENDIAN=1234 -c linux/lib/lzo/lzo1x_decompress_safe.c -o build/clang-lzo1x_decompress_safe.o
clang -std=c2x -O2 -Wall -Wextra -Werror -fsanitize=address,undefined -fno-sanitize-recover=all -Ishims -Ilinux/include -Isrc/kernel -Wconversion -Wsign-conversion -Wshadow -pedantic -DSWAPZ_ZSWAP_IMPORT_HOST_TEST -DSWAPZ_ZSWAP_IMPORT_ORIGINAL_LZO_HOST_TEST -DSWAPZ_ZSWAP_IMPORT_DECODER_HOST_TEST opaque-original-decoder-profile-test.c crc.c src/kernel/zswap-original-decode.c src/kernel/zswap-import-decoder-owner.c build/clang-lzo1x_compress_safe.o build/clang-lzo1x_decompress_safe.o -llz4 -lcrypto -pthread -o build/clang-final
build/clang-final
```

Baseline before applying patch, final after applying patch. No full kernel/module build, modpost, CI, device I/O or native execution. Raw logs and executables scratch-only; bounded SHA256 receipts in JSON, no claim of archived binaries.

## Other decoder seams (source inspection only)

Frozen owner decode delegates directly to import decode (actual tested); mock admission read delegates to same import. Bridge (9324a581e27bad62d4e2d9c90192f6ad8b96faca:303), handle owner (c01c056fdd7f9f8aa68c7083a9e4e3ca2cdc8d6d:310), and shared owner (3b48a4f6f31ef9c45034db7e0509efe92583e404:241) call the corrected separate decoder; shared storage adapter (c59cdf4d4e203a9a40d09e9048d3eba786d2e0cc:253–254) calls shared gate with M3568. Those chains inherit predicate if linked to this postimage, not qualified by these tests. Value storage external decoder_read callback (8f532824e9c63a6498d71fcb1ce4c35b18130f1e:370) cannot by itself enforce original profile; its actual provider must forward. Direct handoff (864abf9a12071b98f5c157a44f4ed0c04d4a594c:199) is separate LZ4/ZSTD namespace and independent callback; do not equate tag2 with LZO. No provider edits or broader claim. Native crypto/SG, pool/module reference, native auth, atomic ownership, typed routing and concurrent teardown unqualified.

## Gates

AUTH0 Phase A BLOCKED observation UNKNOWN persistence UNPROVEN actual ORDINARY experimental routing/opaque/forced RAW/import OFF native runtime/physical NO_GO. Both EACCES gates unchanged by untouched source. No production registration, storage/authority, target, normal Kbuild, exports, selector, workflow or runner changes. No branch/PR/fork/force/ref movement; A1 integrates after A10 lease release and reconciles current source pins. No peer dependency. REPORT_READY only for the tested dormant implementation. Outer repo policy, full native, physical and persistence qualification NOT_RUN.
