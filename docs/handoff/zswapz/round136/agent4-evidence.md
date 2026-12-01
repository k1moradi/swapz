# Round 136 — Agent 4 — BLOCKED

Frozen task: `f1ea21807605ba8016d68ce98bb113b38717e9a4`. Detached provisional candidate: [ce58b67c8cb9d15123490ba8755477fdd5b9d350](https://github.com/k1moradi/swapz/commit/ce58b67c8cb9d15123490ba8755477fdd5b9d350), direct child of frozen task, verified three changed files and exact tested harness blobs. **No remote ref movement.** This is a host diagnostic, not full source-mapped qualification, REPORT_READY, or integration authority.

## Recovery and first blocker

Direct Git DNS failed (exit 128). Recovered historical transport run 46472725232 / manifest 15402504532 and all 16 chunks; verified lengths and SHA-256, assembled 255667585-byte pack SHA-256 `be895883dd25ebe581d392500d7719849fb8158eedd8b154fd6eb7ac88e1a228`. Strict index-pack and fsck both exit 0. Local main remains clean at `aab4d623f9c0be47e834ed8166183e369cf46468` (tree `e3183aef9563e8b603c9f8ae11b4a3f7cd56d8eb`). Exact full frozen checkout not reconstructed; repository-policy check not run. No local candidate commit. Verified exact frozen blob identities for 16 relevant inputs using GitHub API and scratch copies (not a branch/worktree). Three updated production postimages verified; no production edits in candidate. Detached object publication preserves the tested source for Agent 1; full local-main gate remains blocked. Candidate standards append preserves exact original blob prefix (original roundtrip SHA matched).

## Method and results

Rootless UID 1000, Xeon Platinum 8573C, x86_64, single CPU 0, GCC 14.2.0 and Clang 17.0.0, LZ4 1.10.0 and Zstd 1.5.7, actual AVX512 predictor. Seed 136; 576 synthetic pages, 64/profile; corpus SHA-256 `4c1d50830ee517918e8da2db8e78e265664fe0e582c0a18c93249b80edb949ad`. Nine arms; existing adaptive LZ4 mirrored with actual route helpers, Zstd 1/3 plain, delta64, byte-plane SHUF8, adaptive. No bit-level bitshuffle. No imported original zswap bytes recompressed. All arms 64 RAW4096 and 64 zero-elided pages, compressed cap 3568. Actual engine length-only planner, consecutive 64-page profile-major windows, not lower-I/O request measurement. No new product tag, dependency, configuration or enablement. Static contexts, single exact 4096-byte Zstd frame, bounded window, no dictionary, common CRC32C.

Executed rootless runner with `--repeats 8`: GCC and Clang C2x ASan/UBSan and release runs; final 38 commands exit 0. Each sanitizer run 5184 exact round trips and 34944 negative rejection assertions; each release run 41472 exact round trips and 34944 negative rejections. Total 93312 round trips and 139776 negative rejections. Corrupt, truncated, overlength and wrong-codec rejections with valid controls. Libraries themselves not sanitizer-instrumented. Initial build failed on unchanged predictor.c:26:93 sign-conversion under extra warnings; new harness retained -Wconversion -Wshadow -Werror, product objects built with existing -Wall -Wextra -Werror policy. No existing warning policy or watchdog modified.

All sizes identical across compiler/build modes. GCC warm p50/p95/p99 in ns:

| Arm | Payload incl RAW B | Planned blocks | Planned extents | Encode ns | Decode ns |
|---|---:|---:|---:|---|---|
| lz4-adaptive | 620477 | 159 | 110 | 1357/2222/2679 | 567/873/1064 |
| zstd1-plain | 604323 | 157 | 116 | 4465/13245/59678 | 852/5964/6640 |
| zstd1-delta64 | 628254 | 163 | 122 | 6868/20612/76122 | 1074/9976/22187 |
| zstd1-delta64-shuf8 | 640325 | 166 | 130 | 7166/17801/67335 | 1387/8089/20620 |
| zstd1-adaptive | 580069 | 151 | 110 | 4186/9602/36675 | 852/3059/5521 |
| zstd3-plain | 603880 | 157 | 116 | 5148/14781/81085 | 844/5992/7187 |
| zstd3-delta64 | 620206 | 161 | 125 | 7166/18450/52378 | 949/5203/7731 |
| zstd3-delta64-shuf8 | 640846 | 166 | 130 | 7871/17934/53256 | 1369/8089/9363 |
| zstd3-adaptive | 579818 | 151 | 110 | 5114/10300/65768 | 836/2934/5646 |

Companion JSON includes compressed length percentiles, both compiler first-use/warm percentiles and workspace. First pass is not cache-cold; warm timing uses repeated same lane/corpus, no cache flush or pressure. Per-lane explicit workspace incl fixed harness buffers: LZ4 41064 B (1 allocation), Zstd1 194400 B (2), Zstd3 210784 B (2); no per-page fixture allocation. Not a full allocator/stack high-water measure. Excludes real allocator holes, GC, lower requests, metadata authority, kernel concurrency.

## Decision and future-only thresholds

Reject production enablement. Adaptive Zstd1 reduces payload 40408 B (6.51%) and planned blocks 8/159 (5.03%, 32768 B); same 110 extents, not a request guarantee. GCC encode p95 about 4.3x and p99 about 13.7x; decode p95 about 3.5x; explicit workspace 4.73x. Level 3 produces no additional block savings. Adaptive transforms selected the positive delta64 profile; forced transforms worsen the mixed corpus. Proposed future screening (not an authorization): at least 10% packed block gain on representative matched workloads, no increase in extents/actual requests, encode p95 <=1.5x/p99 <=2x and decode p95 <=1.15x baseline, disjoint incremental workspace <=64 KiB/lane or separately proven net reclaim; slow-device opt-in only after saved lower service demonstrably exceeds CPU costs. Future distinct ordinary codec/transform representation must retain bounded metadata, exact decode and CRC; never repurpose imported original zswap passthrough. Further native/physical qualification requires separate authority.

AUTH=0; Phase A BLOCKED; observation UNKNOWN; persistence UNPROVEN; ORDINARY; Experiments OFF; native/physical NO_GO. No branch, PR, fork, force push, remote ref movement, hosted dispatch, native/physical, swap operations or pressure. Historical gates and evidence preserved. Agent 1 must reconstruct and qualify exact full checkout before any acceptance.
