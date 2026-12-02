# Round 144 — Agent 3 evidence: SIMD byte-plane shuffle

## Disposition

**BLOCKED for full Round 144 completion; offline x86-64 source-derived qualification PASS.** No production source, dispatch policy or on-media format was changed. No kernel module, swap device, physical media or memory-pressure experiment was used.

The measured existing scalar/SSE2/AVX2/AVX-512 implementations are byte-identical. SIMD materially accelerates the shuffle stage, but the current AVX2 and AVX-512 translation units do not use wider YMM/ZMM operations for the shuffle helper; their performance is consequently close to SSE2. The benchmark does not include kernel FPU entry/exit or kernel static-call dispatch, so it is not sufficient to promote a production backend.

## Source identity and restore boundary

- Authoritative Round 144 README: `7d4b0700ef967cfc6b5ed689c922fdacd2f1f3f1`.
- Engineering source: `e5c724e63b53c69ca877535eef9344edc0a0e4dd`, tree `d438708bd2bdba6a2a228baba00cd9a51c31800c`, parent `518a892f4571a4572466c393a80c050fb508c316`.
- Current remote `main` observed through GitHub: `b43adbca69ce3d4c5419504599c159604e60dc73`, tree `8f109091ca757fbb0f570f28519117ccbad61bb0`. The Round README's pre-publication main was `d5df2f9d2d5276f23ba6e47548dc59742abd4b27`.
- Comparing the engineering commit to current remote main gives 10 commits / 14 changed paths. None is under `src/kernel/`; the changes are documentation/evidence plus `tests/runtime/native/round143-physical-blocks-test.c`. The predictor source baseline is therefore unchanged at those paths.
- The exact source blobs were fetched individually at the engineering commit. Local `git hash-object` exactly matched the GitHub blob for `predictor-shuffle.h`, `predictor-sse2.c`, `predictor-avx2.c` and `predictor-avx512.c`.
- The full 69-postimage frozen source pack was not materialized in this workspace. A local checkout of `main` was not available: `git ls-remote https://github.com/k1moradi/swapz.git refs/heads/main` exited 128 with `Could not resolve host: github.com`. Thus no full local tree / strict full-fsck claim is made. Other agents' local checkout state was not assumed.

Relevant exact baseline blob identities:

| Path | Git blob SHA |
|---|---|
| `src/kernel/predictor.c` | `b1ce85ef0fb6a20d720dfba562d3a9a3588f127c` |
| `src/kernel/predictor-shuffle.h` | `d0ebd77af875c6d34757eb9b14080934af32b08a` |
| `src/kernel/predictor-sse2.c` | `0993632a2e5f6ff7fe66cd828e7cd88ff8c577d6` |
| `src/kernel/predictor-avx2.c` | `0fa5746f187b2fa017782448e052f7a2c39bfc8f` |
| `src/kernel/predictor-avx512.c` | `a9892552f516ec47157c4aacdd4f3aca994192b2` |
| `src/kernel/predictor-neon.c` | `98554e4c601ee542973bc680a7549c6ad45f073e` |
| `src/kernel/predictor-internal.h` | `6b49267dac50d92e58a950ca80541d2928de6d23` |
| `src/kernel/predictor.h` | `54cce4ad8bcb63ee724001fff4831948ec8e8de5` |
| `src/kernel/codec.h` | `da2bd466b5fdc30cf280e3426c754ca43e8dadda` |
| `src/kernel/Makefile` | `ed6e19ae28a84a4a3e92117812adc445d5c2e8e5` |
| `tests/runtime/native/codec/predictor-qualification.c` | `b995b9c5bf1437b891bbfdf379a8b04af3592e27` |

The standalone harness uses minimal local type/constant and load/store shims, plus scalar functions extracted from the pinned `predictor.c`. The shuffle helper and three x86 ISA translation units compiled in the benchmark are exact copies whose Git blob IDs were verified as above. The planner code in the harness is a source-equivalent bounded 1/2/4-block DP model, not a link to the live production allocator.

## Source findings

1. The existing `DELTA64_SHUF8` is delta64 followed by an eight-byte byte-plane transpose: 512 64-bit words become eight 512-byte planes. It is not a bit-plane shuffle. `predictor-shuffle.h` uses `swapz_u8x16` (`vector_size(16)`) and processes 16 words / 128 input bytes per iteration using three UZP rounds; inverse uses ZIP rounds.
2. `src/kernel/Makefile` includes SSE2/AVX2/AVX-512 objects on x86-64 and NEON only for ARM64 with `CONFIG_KERNEL_MODE_NEON`. The per-object flags are `CC_FLAGS_FPU` plus `-mavx2` or `-mavx512f`, with inherited no-FPU flags removed.
3. Kernel dispatch defaults to scalar and only selects an x86 SIMD backend when `kernel_fpu_available()`, the CPU feature and the corresponding XSTATE features are present (`predictor.c:187-220`). The per-page `DELTA64_SHUF8` wrapper calls `kernel_fpu_begin()` once around delta64 plus shuffle, then `kernel_fpu_end()`; `!in_task()` falls back to the scalar combined transform/inverse (`predictor.c:135-140`). These guards were source-audited, not executed in this userspace benchmark.
4. Existing `verify_shuffle_backends()` already checks an independent byte formula, scalar equality, inverse, unaligned addresses and combined-transform round trips (`predictor-qualification.c:895-988`). It does not provide isolated shuffle timings or canary checks around the buffers.
5. Existing `collect_backend_benchmarks()` selects scalar/SSE2/AVX2/AVX-512 (or NEON) but passes only delta64 predictor/inverse functions to `benchmark_backend()` (`predictor-qualification.c:842-890, 991-1009`). It does not time `shuffle8` / `unshuffle8` separately. This is the specific performance-evidence gap addressed here.
6. Disassembly of the exact helper compiled with GCC 14.2 shows SSE2 legacy XMM instructions for SSE2, but VEX-encoded XMM instructions for AVX2 and AVX-512. No YMM or ZMM registers occur in the shuffle/unshuffle functions. The 16-byte vector type prevents these two translation units from using their wider register widths for this helper.

## Offline benchmark method

- 512 deterministic synthetic 4 KiB pages, ten structured patterns, seed `0x6a09e667` (`1779033703`). All pages are nonzero. No anonymized/private page corpus was available.
- Scalar, SSE2, AVX2 and AVX-512 functions were called directly. The x86 ISA translation units were compiled separately with `-O2 -std=gnu11 -Wall -Wextra -Werror` and their corresponding ISA flags.
- LZ4 encode/decode used system liblz4 1.10.0. The full measured path is delta64 + shuffle + LZ4 compression, and LZ4 decompression + unshuffle + inverse delta64.
- 21 matched trials per backend/operation/cache mode, with backend order reversed on alternating trials. Warm mode performs a warm-up pass and eight timed passes. Cold mode flushes the relevant input/output/scratch buffers with CLFLUSH before one timed pass. Timings use `CLOCK_MONOTONIC_RAW` and report median, p10 and p90 ns/page.
- The page arrays are 64-byte aligned. Correctness qualification additionally uses deliberately unaligned input/output/scratch/recovered offsets and verifies canary bytes before and after each range. Source, scratch, output and recovered buffers are distinct and non-overlapping.
- The benchmark's full encode/decode path does **not** include kernel FPU transitions, kernel static-call dispatch, or runtime kernel FPU-unavailable fallback. It uses direct backend function pointers. It is an offline userspace microbenchmark, not a loaded-kernel benchmark.

### Host and compiler

- Linux x86-64, KVM guest, Intel Xeon Platinum 8573C, 5 online CPUs (0–4); benchmark pinned with `taskset -c 0`.
- Observed CPU flags include SSE2, AVX2, AVX512F and CLFLUSH. `/proc/cpuinfo` reported a 2299.998 MHz sample; cpufreq policy/governor was not exposed. KVM scheduling and the lack of a reliable core-cycle source are why cycles/byte are not reported.
- GCC Debian 14.2.0-19; LZ4 1.10.0. Clang 17 was present but not used. No ARM64 hardware or AArch64 GCC cross compiler was available.

## Results

All times are median ns per 4 KiB page. Parenthesized ranges are p10–p90. Full values for every operation are in `agent3-results.json` and `shuffle-bench-output.txt`.

| Operation | Backend | Warm median (p10–p90) | Cold median (p10–p90) |
|---|---|---:|---:|
| Shuffle forward | Scalar | 2,296 (2,013–3,361) | 2,762 (2,661–4,172) |
|  | SSE2 | 355 (306–492) | 774 (703–2,097) |
|  | AVX2 | 324 (316–512) | 746 (715–825) |
|  | AVX-512 | 335 (309–1,090) | 824 (713–1,017) |
| Unshuffle inverse | Scalar | 2,081 (2,006–2,595) | 2,447 (2,379–2,763) |
|  | SSE2 | 317 (311–350) | 724 (658–1,009) |
|  | AVX2 | 334 (311–368) | 744 (663–1,154) |
|  | AVX-512 | 331 (312–377) | 722 (673–1,071) |
| Delta64 + shuffle forward | Scalar | 2,498 (2,296–2,993) | 3,514 (3,290–3,828) |
|  | SSE2 | 563 (537–654) | 1,326 (1,247–1,922) |
|  | AVX2 | 629 (592–672) | 1,508 (1,365–2,080) |
|  | AVX-512 | 605 (563–935) | 1,481 (1,396–1,819) |
| Delta64 + unshuffle inverse | Scalar | 2,311 (2,220–2,877) | 3,125 (2,935–4,134) |
|  | SSE2 | 526 (490–551) | 1,076 (1,000–1,460) |
|  | AVX2 | 501 (471–750) | 1,107 (1,033–1,151) |
|  | AVX-512 | 488 (477–568) | 1,085 (1,049–1,240) |
| Full encode (transform + LZ4) | Scalar | 6,062 (5,769–6,946) | 7,469 (6,900–8,542) |
|  | SSE2 | 4,247 (3,953–4,746) | 5,209 (4,781–6,020) |
|  | AVX2 | 4,307 (4,035–4,917) | 5,252 (4,881–6,185) |
|  | AVX-512 | 4,300 (3,974–4,731) | 5,178 (4,908–6,122) |
| Full decode (LZ4 + inverse transform) | Scalar | 3,569 (3,436–4,144) | 4,115 (3,883–5,284) |
|  | SSE2 | 1,628 (1,524–1,775) | 2,422 (2,273–2,782) |
|  | AVX2 | 1,618 (1,509–1,840) | 2,511 (2,299–2,836) |
|  | AVX-512 | 1,628 (1,502–2,000) | 2,595 (2,346–3,309) |

LZ4-only warm medians (encode/decode) were scalar 3,521/1,152 ns, SSE2 3,536/1,180 ns, AVX2 3,673/1,194 ns and AVX-512 3,497/1,193 ns. There is no meaningful backend-dependent LZ4 difference because the transformed input bytes are identical.

### Compression and bounded planner model

- Baseline LZ4 on the original 512 pages: min 0, p50 2,123, p90 2,624, p99 2,639, max 2,644 bytes; 205 pages did not fit the 3,568-byte compressed cap and would need RAW fallback.
- LZ4 after delta64 + byte-plane shuffle: min 476, p50 1,089, p90 2,194, p99 2,986, max 2,992 bytes; zero no-fit pages.
- All four backends produced the same per-page candidate compressed lengths; FNV-1a-64 length fingerprint `6fbd7d396260a370`. The exact same length vector produced identical source-equivalent 1/2/4-block planner decisions for every backend.
- For the synthetic all-nonzero corpus, raw baseline `N=512` 4 KiB blocks. The source-equivalent bounded planner selected `M=187` candidate extent blocks (118 extents: 71 one-block, 36 two-block and 11 four-block), so `M<N` in this offline model by 325 blocks. For context, baseline LZ4 plus RAW fallback required 413 source-equivalent planner blocks (314 extents: 215 one-block and 99 two-block). These are planner outputs over eight 64-page windows with no live allocator cursor, segment-tail accounting, lower-write callback or physical device. **They are not physical allocation or capacity credit.**

## Interpretation and next experiment

- The 16-byte shuffle helper already gives about 6–7× warm shuffle speedup over scalar on this host. Full transform-plus-LZ4 encode improves about 1.4× warm; decode improves about 2.2× warm. LZ4 consumes most of the encode cost.
- AVX2 and AVX-512 do not show a consistent material advantage over SSE2 for shuffle8. The current helper is 128-bit; the compiler emits XMM operations even in the AVX2/AVX-512 translation units. A wider 32-byte/64-byte register implementation is a reasonable **offline-only** next experiment, provided it retains the exact byte-plane mapping and scalar-oracle tests. No dispatch change or production edit is recommended from this run.
- Do not treat the modeled `M<N` result as a physical win. Actual allocator cursor, segment-tail holes, lower WRITE blocks and retained RAM must be measured before any storage claim.

## Qualification gaps and safety

- `kernel_fpu_begin/end` and static-call dispatch timing: **NOT_RUN**. Kernel source shows one FPU section around both transform stages and scalar fallback when FPU/context conditions are not met, but the fallback was not executed.
- ARM64 NEON: **NOT_RUN** (no ARM64 hardware).
- Anonymized corpus: **NOT_RUN** (synthetic-only corpus).
- Cycles/byte: **NOT_REPORTED** (KVM guest; no reliable core-cycle attribution).
- Full 69-postimage local restore / full local `main`: **BLOCKED** (DNS failure; no weakened source restore or metadata-only substitute).
- No `make test`/`fast_test`, kernel build, module load, swap activation, device I/O, memory-pressure experiment or production experiment was run.

AUTH=0; Phase A=BLOCKED; observation=UNKNOWN; persistence=UNPROVEN; route=ORDINARY; production experiments=OFF; native/physical=NO_GO. No production code or on-media format changes. No branch, PR, fork, force push or remote-ref update.

## Reproduction artifacts

The offline bundle contains the harness, the exact pinned shuffle helper and x86 translation units, harness-only scalar/type shims, deterministic raw/transformed corpus files, build/run script, raw benchmark output and sanitizer output. See `agent3-results.json` for commands, exit codes, all operation medians/variance and SHA-256 values.
