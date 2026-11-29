# R128 Agent13 — REPORT_READY, exact isolated actual-source decoder consistency (AUTH0)

[Authoritative ROUND_OPEN](https://github.com/k1moradi/swapz/issues/246#issuecomment-7258458303), [assignment](https://github.com/k1moradi/swapz/blob/557bbf931365c5af29a55b87279b029754170ccb/docs/handoff/zswapz/round128/agent13-decoder-profile-p1.md), [binding contract](https://github.com/k1moradi/swapz/blob/557bbf931365c5af29a55b87279b029754170ccb/docs/handoff/zswapz/round128/frozen-contract.md). Frozen source ea486df6b04d12ba453e32a2ee68bc1842b9e164, tree 2a3d346dd1c666c374cf53a6cdd27768b6ebcb61; immutable task 557bbf931365c5af29a55b87279b029754170ccb, tree 240933f481892dc7038270cd51d3e34bfe38e9ff, verified sole parent freeze. Independent lane, no peer inputs, no main movement.

**Exact tested source candidate:** [8e5a0c0ab96251b54619f881a57efaee3eb0b3ea](https://github.com/k1moradi/swapz/commit/8e5a0c0ab96251b54619f881a57efaee3eb0b3ea), tree 7bf7ce7abca57ba75910eab3f6094c5c6591dbde, parent 557bbf931365c5af29a55b87279b029754170ccb. Source/test bytes independently verified against the executed local files using Git blob and SHA256 pins below; remote source files read back. Evidence-only child delivers the report and JSON; its identity is in the issue comment. No reference movement. A1 integrates the candidate and reconciles current-source pins after A10 lease release.

## Implementation and scope

Moved the existing import-header version-prefix rule to one static inline bounded predicate, swapz_zswap_import_original_lzo_profile_valid. Both actual zswap_import and swapz_original_decode LZO branches call it after their existing bounds, authority/lease and CRC checks; length >=5 and first byte 17 is not the original unversioned profile. Refuse -EOPNOTSUPP without invoking the shared decompressor, including explicit prefixed v0 and unknown version. Short EOF marker is not mistaken for a version prefix; actual decoder still enforces exact page. Original header comments relocated to shared helper, no API/descriptor layout, numeric codec, LZ4 route, existing M3568/M4095 ceiling, CRC, independent digest, full-consumption, private scratch/output commit, or earlier errno changes. No allocation or fallback introduced. No edit to original-decode.h, historical fixture/runner/workflow, storage, authority or Kbuild.

Frozen source audit: zswap-import-admission.h:225 and zswap-import-decoder-owner.c owner_decode forward to the guarded header. zswap-original-decoder-bridge.c:303, zswap-original-decoder-handles.c:310 and zswap-original-decoder-shared.c:241 call swapz_original_decode, hence use the guard via that entry. Independent callback seams remain: zswap-original-storage-value.c:370 invokes ops.decoder_read; zswap-direct-handoff.h:199 invokes decoder->decode in a different codec namespace; neither callback itself proves the selected native provider enforces this profile. No claim of exhaustive native provider or route enforcement. Native source provenance/SG/lease module lifetime unqualified; host owner lease tested only.

## Exact executed controls

New fixture tests/tools/opaque-original-decoder-profile-test.c uses acquired real host decoder-owner leases (init/get/put/drain, mutex and cond destroyed), independent bitwise CRC verified against frozen CRC and known vector, EVP SHA of the independent original page, pinned real compressor/decoder witnesses, actual import header plus actual compiled second decoder, exact page comparison and complete output sentinel on every refusal.

GCC 14.2.0 Debian 14.2.0-19 and Clang 17.0.0 10999b6d034fe318f3d56c83bddb6572593a8bb0. Each compiler: two isolated pinned LZO objects compile exit0, actual fixture + actual original-decode.c + decoder-owner.c + exact CRC extraction link exit0, execute exit0. C23 -O2 -Wall -Wextra -Werror ASan/UBSan no recovery; product/fixture additionally conversion/sign/shadow/pedantic; no suppressions or sanitizer warnings. Unprivileged runuser -u nobody -- ./run-tests.sh in scratch /tmp/a13-r128, script exit0. nm verified actual definitions of lzo1x_1_compress_safe, lzorle1x_1_compress_safe and lzo1x_decompress_safe under both compilers. Host liblz4 1.10.0, OpenSSL 3.5.7; prebuilt library internals not sanitizer-instrumented. No native kernel execution.

Targeted old second-path negative control: new fixture, exact old original-decode.c, corrected header (isolates the second-path guard; prior header already refused), same actual pinned GCC LZO objects, compile/link exit0, execute exit1:
```
FIRST_ERROR scenario=real_rle_v1_refusal path=original_m3568 expected=-95 actual=0
```
Final GCC and Clang both:
```
PASS_OFFLINE assertions=194 accepted=13 refused=50 lz4=1.10.0
```
Per compiler: 13 exact-page accepted calls and 50 refused calls across import + original M3568 + original M4095. Real RLE v1 (otherwise decodes exactly), explicit prefixed v0 and unknown version all refused; RLE bad CRC EBADMSG, stale authority/wrong actual lease ESTALE precede CRC/profile. Genuine unversioned v0 accepted. Genuine encoded 3568 accepted all, 3569 rejected import and M3568 / accepted M4095 (no broadened ceiling). Fixed xorshift seed 0xdeadbeef, 3300 noise prefix and 83/84 noise tail; independently decoded each. Trailing input raw decoder INPUT_NOT_CONSUMED, both product paths EBADMSG; truncation EBADMSG. True 4095-byte output and 3-byte EOF with zero output: import EBADMSG, second path EMSGSIZE. Short input/output capacity EMSGSIZE, wrong dictionary EOPNOTSUPP, CRC/digest EBADMSG, authority/lease mismatch ESTALE, real host raw LZ4 accepted and wrong digest rejected. All refusals preserve full destination sentinel. No historical suite rerun.

## Input identities and reproduction

Direct git ls-remote exit128: Could not resolve host: github.com. Connector retrieved exact UTF-8 inputs from immutable refs, lossless raw-deflate transport, verified local Git blob and SHA256 against pins; no local full checkout, native source policy gate or CI. Pinned upstream Linux c339f4010dea8b0d754f84ace70cd1b089878ef8, tree 7494ea078a05b0b824c3f263260e45c1f78bcfd3 per contract (not independently reconstructed). All five upstream algorithm/header bytes and three existing R126 shims equal historical exact pins, no change. Host CRC uses exact verified frozen codec.c (blob d920dcaac6f2b7de1334d4133770bd649719c66d) extraction, not full TU. Extract from start of static swapz_u32 swapz_crc32c_state( through immediately before static inline void swapz_get_header, prepend #include "codec.h" newline #include <string.h> and two newlines. Verify extracted hash before compilation.

|Input|Git blob|SHA256|
|---|---|---|
|lib/lzo/lzo1x_compress.c|01586af2347f5e2f8c8528b94e02622fc8b262c8|bce7c072f1040267ec820bea6f76972bd0533ab2175edb398d478dc6d9fe8ed4|
|lib/lzo/lzo1x_compress_safe.c|371c9f849492814afed88a443acb2262dcf35dfe|e999b0f527f066696da13c7a509592ee9c4d5b6563e06a99e6a2662b4e60fbe8|
|lib/lzo/lzo1x_decompress_safe.c|318abb82c63d2c27c0d5497b7cf4e21d87d13154|f481e9df6835eea59c555017e4446cbf6f8d4062d0c04a52fa99d4de5846be04|
|lib/lzo/lzodefs.h|b60851fcf6ce54b57e87d04e917deaa2b6cf62cc|e2e1bab42551bd544d5798ba75570386e0af53f4300a9cca561640c4480c3a94|
|include/linux/lzo.h|4d30e3624acd237290dbfeaefdb9c710e4f85f56|6323519cb8c1a03a9651027d6e576573fcfe1b196ff1798f8ebf441d0c217cb4|
|tests/tools/opaque-codec-host/linux/kernel.h|aa8b948147f58e06ecc9791c0309dd9ebb2b5bc2|1e34d231c0f26908bc3e4b71b6e70049c38963a9d50d132ab11fdd33af3441aa|
|tests/tools/opaque-codec-host/linux/module.h|b8ff5ea1b942fe79c20699ff49fee3bf88771060|f59900307e6bac82a6ab362b03089cd9aad7e8bd8d0b84dfca864867065d243b|
|tests/tools/opaque-codec-host/linux/unaligned.h|a3b6d08cb688b384b71b464d4b14fa16bfabf532|f1d355d6b4e2a55f4e647395ebe1d73b472a561824d2e9e46ed51d665b87b509|
|src/kernel/codec.h|e89d316b9cf49f82df0b77648c1be1731607987d|123f8d5dfb496659c4e5dbac297e835ea2c9b06af5587877e4ba3c813be6710d|
|crc-extract.c|52bfba1d7dabd0a54f7effacf9da924bc76105ad|d4eb8c04482521f2e65e35c4d73e3c72ca3d7bc33adde1ed72f16105fb32f9f5|
|src/kernel/zswap-original-decode.h|a247d1aaf9865de71f97cd980be806b8d8c7c20e|329414126550332298e9df055ffce64956b7e46b590d6e5084a14bdc7198db5e|
|src/kernel/zswap-import-decoder-owner.h|e1b4b903567070e2307f7d05f8e48c14e0bb3768|cfef7e3b3b2d7666769219fa8067bf977390fce91235719df097c9f2841b7b89|
|src/kernel/zswap-import-decoder-owner.c|8e0c8f4d2085af7f2e17df412f3a1af654063571|ce94441cebae169cdab66a5b1cbb0ca6ae135f1b3bb0b701de6063cd099057d5|
|preimage/zswap-import-codec.h|6e1ad279d0384311a4092bdc9a13d5f1f16676e2|f3e90e9ab5f38ca2233b37938e2e1f19c474dc29278f1eaa5560cd9f93d832b7|
|preimage/zswap-original-decode.c|eb1cd7f90d5edade9640e1ffe9dac3c8fe774644|2e105828bdc6eb44b71a58a273df267bebf4148b808b55c4be1f86773bd4e867|
|src/kernel/zswap-import-codec.h|657b51396e26b34d15c430bb2f5856910cb9cbf6|16dee688ac1152c46bc012d725303d1224ba24a23fe144824e9bf7406b61b1ae|
|src/kernel/zswap-original-decode.c|9c41872ce90726af28231d206e34a7c065578a97|c17bac1e8c9796e40dcfd8f7325523f72d1d91aea7392d053afba9b47463beba|
|tests/tools/opaque-original-decoder-profile-test.c|d6ce7042f68521197abfe34bdfb0ea8f501c7550|7999901ef1feb38c28a808b9d994f4d542b89845592ef6a622d3b240ebd4d7f9|

Stage pinned Linux lib/lzo/* at scratch basenames, include/linux/lzo.h and shim linux/* in scratch linux/, product headers and source at scratch basenames, preimage original-decode.c under preimage/, candidate fixture at basename, exact CRC slice as crc-extract.c. Verify above pins; create build directory, execute the exact commands below as an unprivileged user. Negative control exit1 is expected and specifically checked; all remaining commands exit0.

```sh
gcc -std=c23 -O2 -Wall -Wextra -Werror -fsanitize=address,undefined -fno-sanitize-recover=all -I. -DCONFIG_X86_64 -DCONFIG_HAVE_EFFICIENT_UNALIGNED_ACCESS -D__LITTLE_ENDIAN=1234 -c lzo1x_compress_safe.c -o build/gcc-lzo1x_compress_safe.o # exit 0
gcc -std=c23 -O2 -Wall -Wextra -Werror -fsanitize=address,undefined -fno-sanitize-recover=all -I. -DCONFIG_X86_64 -DCONFIG_HAVE_EFFICIENT_UNALIGNED_ACCESS -D__LITTLE_ENDIAN=1234 -c lzo1x_decompress_safe.c -o build/gcc-lzo1x_decompress_safe.o # exit 0
gcc -std=c23 -O2 -Wall -Wextra -Werror -fsanitize=address,undefined -fno-sanitize-recover=all -I. -Wconversion -Wsign-conversion -Wshadow -pedantic -DSWAPZ_ZSWAP_IMPORT_HOST_TEST -DSWAPZ_ZSWAP_IMPORT_ORIGINAL_LZO_HOST_TEST -DSWAPZ_ZSWAP_IMPORT_DECODER_HOST_TEST -pthread opaque-original-decoder-profile-test.c preimage/zswap-original-decode.c zswap-import-decoder-owner.c crc-extract.c build/gcc-lzo1x_compress_safe.o build/gcc-lzo1x_decompress_safe.o -llz4 -lcrypto -o build/old-second-test # exit 0
./build/old-second-test # exit 1
gcc -std=c23 -O2 -Wall -Wextra -Werror -fsanitize=address,undefined -fno-sanitize-recover=all -I. -Wconversion -Wsign-conversion -Wshadow -pedantic -DSWAPZ_ZSWAP_IMPORT_HOST_TEST -DSWAPZ_ZSWAP_IMPORT_ORIGINAL_LZO_HOST_TEST -DSWAPZ_ZSWAP_IMPORT_DECODER_HOST_TEST -pthread opaque-original-decoder-profile-test.c zswap-original-decode.c zswap-import-decoder-owner.c crc-extract.c build/gcc-lzo1x_compress_safe.o build/gcc-lzo1x_decompress_safe.o -llz4 -lcrypto -o build/gcc-test # exit 0
./build/gcc-test # exit 0
clang -std=c23 -O2 -Wall -Wextra -Werror -fsanitize=address,undefined -fno-sanitize-recover=all -I. -DCONFIG_X86_64 -DCONFIG_HAVE_EFFICIENT_UNALIGNED_ACCESS -D__LITTLE_ENDIAN=1234 -c lzo1x_compress_safe.c -o build/clang-lzo1x_compress_safe.o # exit 0
clang -std=c23 -O2 -Wall -Wextra -Werror -fsanitize=address,undefined -fno-sanitize-recover=all -I. -DCONFIG_X86_64 -DCONFIG_HAVE_EFFICIENT_UNALIGNED_ACCESS -D__LITTLE_ENDIAN=1234 -c lzo1x_decompress_safe.c -o build/clang-lzo1x_decompress_safe.o # exit 0
clang -std=c23 -O2 -Wall -Wextra -Werror -fsanitize=address,undefined -fno-sanitize-recover=all -I. -Wconversion -Wsign-conversion -Wshadow -pedantic -DSWAPZ_ZSWAP_IMPORT_HOST_TEST -DSWAPZ_ZSWAP_IMPORT_ORIGINAL_LZO_HOST_TEST -DSWAPZ_ZSWAP_IMPORT_DECODER_HOST_TEST -pthread opaque-original-decoder-profile-test.c zswap-original-decode.c zswap-import-decoder-owner.c crc-extract.c build/clang-lzo1x_compress_safe.o build/clang-lzo1x_decompress_safe.o -llz4 -lcrypto -o build/clang-test # exit 0
./build/clang-test # exit 0
```

Object and executable hashes are in JSON; binaries retained only in scratch, not committed. Local no-index diff --check of both changed product files and new fixture returned1 for differences, no whitespace diagnostics. Full checkout policy/diff NOT_RUN due to DNS. No hosted Actions run or job or CI artifact, no claim of native qualification.

## Same-source standards and gates

Canonical docs/testing_standards.md preimage c10a1cce1338ed3dea5ec68879f74e48c680beb2 text roundtrip recreated same Git blob. Candidate blob 7534e5323161771720637d10b6632bc608c16343, exact original prefix retained and 2247-character append, remote full text readback equality. Standards, source and test in same source commit. A1 reconciles source pins in separately owned existing runners; do not claim those workflows green or repeat historical tests. A superseded unreferenced draft source object e96875af506e5641c0fd25600d6334f24e5550f6 had identical C/test blobs but a standards wording typo ("M3569"); final candidate corrected it without changing tested C bytes.

AUTH0, Phase A BLOCKED, observation UNKNOWN, persistence UNPROVEN, actual ORDINARY, experiments OFF, native runtime/physical NO_GO; both EACCES gates retained. No actual active provider registration, exports, Kbuild, runtime/physical, device I/O, lower completion, native mapping or ordinary fallback. No branch/PR/fork/force/ref movement. Only A10 holds the temporary main lease. REPORT_READY denotes this bounded offline candidate, not Phase A acceptance.
