# Round 144 — Agent 3 consolidated evidence (continuation)

**BLOCKED for full qualification; offline x86-64 qualification PASS.** Supersedes initial timing summary; original reports and raw logs retained in the archive. No production source, dispatch, on-media changes, device operations, swap activation or pressure tests. AUTH=0; Phase A BLOCKED; observation UNKNOWN; persistence UNPROVEN; ORDINARY; experiments OFF; native/physical NO_GO.

## Source identity and restore

Engineering `e5c724e63b53c69ca877535eef9344edc0a0e4dd`, tree `d438708bd2bdba6a2a228baba00cd9a51c31800c`. Verified frozen base `d2f4d994a306cd4190c8f3dd9be4f9a1e5f00f05`, tree `8092d3acd1e7c36c23ba2b4bb75da6a46f4f68d6`. Authorized manifest artifact 15445801444 and all 16 chunk artifacts downloaded via GitHub connector. ZIP CRC, exact names, sizes, ordered SHA-256 and pack SHA-256 passed; 254,101,159 bytes. `git index-pack --strict` exit 0 (8.04 s); `git fsck --full --strict` exit 0 (15.46 s) on base. Direct Git DNS failed (exit 128). All 69 target postimages absent in base; exact target checkout and target fsck remain BLOCKED. Canonical paths, modes, sizes and SHAs in `continuation/restore/missing-target-postimages.tsv` (69 entries), and JSON. No metadata-only reconstruction claimed. Base local main unchanged. The 69-path manifest does not change kernel predictor/codec/planner or native predictor test dependency paths; 11 key blobs checked against pinned target; see `source-blob-shas.txt` and `continuation/restore/lane-source-tree.txt`.

## Existing design and offline wider prototypes

Existing shuffle8 is 8 byte planes of 512 bytes, not bit planes. Scalar oracle and inverse unchanged; the same permutation is required for every ISA. Existing SSE2/AVX2/AVX512 use 16-byte GNU vectors. The offline prototypes widen generic vector transpose to 32 or 64 bytes without changing permutation or metadata. Disassembly: wide AVX2 uses YMM; AVX512F-only expands heavily into narrower instructions; AVX512BW uses ZMM but needs additional feature detection. Register operand counts are static, not dynamic instruction counts. No production promotion.

## Performance: matched 21-trial medians, ns/4 KiB page

GCC 14.2.0, liblz4 1.10.0, KVM Intel Xeon Platinum 8573C, pinned CPU0, 4-CPU quota. -O2, gnu11, -Wall -Wextra -Werror, separate ISA flags. CLOCK_MONOTONIC_RAW, 512 deterministic synthetic pages, seed 0x6a09e667; alternating backend order, eight warm passes, one CLFLUSH cold pass. Warm is repeated working-set, not guaranteed L1. No reliable hardware cycles/byte or frequency control. Exact raw samples, p10/p90 and throughput in JSON; no kernel FPU transition included.

### Address offset 0

| Backend | Shuffle warm/cold | Inverse warm/cold | Delta+shuffle warm/cold | Inverse combined warm/cold | LZ4 encode warm/cold | LZ4 decode warm/cold | Full encode warm/cold | Full decode warm/cold |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| scalar | 2085/2802 | 2107/2466 | 2404/3464 | 2372/3203 | 3877/3849 | 1272/1446 | 5990/7192 | 3553/4128 |
| sse2 | 329/744 | 343/708 | 588/1382 | 529/1114 | 3904/3896 | 1194/1473 | 4205/4844 | 1688/2334 |
| avx2 | 341/770 | 330/702 | 609/1519 | 495/1097 | 3692/3661 | 1172/1529 | 4308/5091 | 1608/2451 |
| avx512 | 331/718 | 324/709 | 591/1449 | 545/1142 | 3793/3609 | 1232/1588 | 4478/5126 | 1569/2492 |
| wide_avx2 | 305/693 | 308/634 | 604/1352 | 514/1064 | 3719/3611 | 1179/1441 | 4433/5292 | 1517/2432 |
| wide_avx512f | 2138/2673 | 2287/2865 | 2355/3397 | 2539/3486 | 3866/3583 | 1182/1457 | 6189/6896 | 3606/4075 |
| wide_avx512bw | 348/637 | 449/860 | 527/1073 | 602/1259 | 3722/3594 | 1237/1546 | 4190/5196 | 1766/2341 |

### Address offset 3

| Backend | Shuffle warm/cold | Inverse warm/cold | Delta+shuffle warm/cold | Inverse combined warm/cold | LZ4 encode warm/cold | LZ4 decode warm/cold | Full encode warm/cold | Full decode warm/cold |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| scalar | 2166/2722 | 2107/2586 | 2374/3334 | 2328/3055 | 3599/3515 | 1163/1441 | 5846/7011 | 3506/3982 |
| sse2 | 388/804 | 343/691 | 634/1485 | 554/1109 | 3568/3478 | 1195/1394 | 4172/4975 | 1691/2469 |
| avx2 | 399/856 | 346/752 | 668/1563 | 531/1154 | 3487/3430 | 1166/1398 | 4286/5202 | 1726/2493 |
| avx512 | 395/872 | 346/710 | 838/2189 | 539/1254 | 3461/3505 | 1164/1407 | 4350/5689 | 1673/2625 |
| wide_avx2 | 329/787 | 328/637 | 612/1541 | 513/1066 | 3558/3444 | 1189/1394 | 4119/4985 | 1645/2682 |
| wide_avx512f | 2143/2850 | 2198/2620 | 2715/4013 | 2395/3029 | 3591/3528 | 1169/1404 | 6219/7653 | 3539/4244 |
| wide_avx512bw | 356/927 | 508/925 | 834/1599 | 660/1467 | 3475/3531 | 1151/1412 | 4535/5549 | 1856/2486 |

No consistent full-pipeline win from generic 256-bit or 512-bit widening. AVX512F-only widening regresses badly. SSE2 materially accelerates isolated shuffle versus scalar. AVX512BW extra requirement must not be silently assumed. Keep production dispatch unchanged.

## Correctness and allocation

All seven backends: scalar byte oracle, inverse, non-overlap, offsets 0/3 and canaries; 128 arbitrary random pages across 64 offsets; exact LZ4 bytes, lengths and planner decisions. ASan/UBSan/leak checks passed for wide and proxy harnesses. At acceleration 1 synthetic candidate lengths min/p50/p90/p99/max 476/1089/2194/2986/2992, no-fit 0; 512 raw baseline -> 187 planned blocks, class counts 71/36/11. Plain LZ4 + RAW fallback 413 modeled blocks. `6fbd7d396260a370` is a legacy length fingerprint (not standard FNV-1a); SHA-256 raw data hashes in JSON. Production bounded planner cross-checked in check-only harness, including proxy.

| Corpus / encoding | Compressed N | Compressed M | RAW fallback | Zero elided | Total planned M | Nonzero baseline N |
|---|---:|---:|---:|---:|---:|---:|
| Synthetic SHUF8 accel 1 | 512 | 187 | 0 | 0 | 187 | 512 |
| Synthetic SHUF8 accel 4 | 509 | 195 | 3 | 0 | 198 | 512 |
| Mixed file proxy plain LZ4 accel 1 | 309 | 224 | 132 | 71 | 356 | 441 |
| Mixed file proxy SHUF8 accel 1 | 180 | 77 | 261 | 71 | 338 | 441 |

Proxy is deterministic public executable-file slices (git/python3.13), synthetic, PRNG and zeros, shuffled with seed 0x144a3, not anonymized RAM. 71 actual zero pages. This makes entropy/no-fit and fallback visible; it is not a representative workload claim. Proxy SHUF8 has more no-fit pages but 18 fewer modeled blocks than plain LZ4. All M values are planner totals, not allocator cursor consumption, actual lower writes, segment tail, GC debt or physical savings. No physical capacity credit.

## Exact source standalone qualification and actual userspace dispatch

`timeout 90 taskset -c 0 make -C tests/suites OUT=<private-output> CC=gcc test-predictor` ran as uid 1000 on restored unchanged lane sources, exit 0, 6.34 s. Original assertions intact. 576 pages: successful stored-page round trips plain LZ4 384, delta64 512, SHUF8 512; no-fit controls 192/64/64. Full official output and parsed JSON retained. No whole source-contract suite claimed. Exact production `codec.c`, `authority.c`, `engine.c`, `predictor.c` and ISA objects linked into separate offline test. Actual userspace dispatcher selects AVX512. Default predictor LZ4 acceleration 4 exposed no-fit page 7 on first attempt (exit 1); corrected harness handles 3 RAW fallbacks with independent round-trip verification. No assertions were suppressed. Matched actual dispatch vs direct AVX512, 21 trials, ns/page:

| Offset | Backend | Encode warm/cold | Decode warm/cold |
|---|---|---:|---:|
| 0 | direct_avx512 | 3451/4598 | 1481/2472 |
| 0 | userspace_dispatch | 3435/4467 | 1503/2329 |
| 3 | direct_avx512 | 3697/4951 | 1720/2471 |
| 3 | userspace_dispatch | 3869/5027 | 1708/2471 |

Actual dispatcher covers production userspace transform and inverse, LZ4 and modeled RAW fallback, not full kernel routing/static-call/FPU/lower-I/O. Mocked init/context test: 256 combinations, 235 scalar fallback, 21 simulated SIMD, balanced FPU sections; not kernel execution proof. Exact pinned NEON TU blob `98554e4c601ee542973bc680a7549c6ad45f073e` cross-compiled for AArch64 with Clang 17 freestanding shim; disassembly retained; no ARM64 runtime host.

## Reproduction and limitations

Archive includes initial results, generated C sources, generation and build scripts, raw samples, sanitizer logs, frozen manifest and verifier, canonical missing list and standalone native test output. Restore original pinned base or exact target using canonical artifacts first; `continuation/build-exact.sh` uses ROOT pointing to that checkout. Archive excludes large frozen pack/repo and executable-file proxy raw bytes; manifest records inputs and raw SHA-256. See `CONTINUATION-README.md`. Initial Markdown timing summary is superseded by raw data and this consolidated report; legacy length fingerprint relabeled. First compiler failure was misleading indentation under -Werror, fixed only in harness. Real anonymized page corpus, ARM64 execution, kernel FPU/context latency, full target restoration and actual allocation remain NOT_RUN/BLOCKED. These cannot be converted into passes by simulation. No production change recommended.
