# Round136 A3 — host-only engine cleanup (P1, AUTH0)

**REPORT_READY** for A1 integration review, not Phase A acceptance. [Frozen assignment](https://github.com/k1moradi/swapz/blob/f1ea21807605ba8016d68ce98bb113b38717e9a4/docs/handoff/zswapz/round136/agent3-host-only-engine-cleanup-p1.md), [ROUND_OPEN](https://github.com/k1moradi/swapz/issues/254#issuecomment-7290745696). AUTH0; observation UNKNOWN; Phase A BLOCKED; persistence UNPROVEN; ORDINARY; experiments OFF; native/physical NO_GO.

## Exact source and scope

Reassembled R135 source transport from run 46472725232, manifest artifact 15402504532 and all 16 ordered chunks (255667585 bytes, pack SHA256 be895883dd25ebe581d392500d7719849fb8158eedd8b154fd6eb7ac88e1a228; manifest ZIP SHA256 eb1ec7717de95572c53d5b7c34fe11e48d00696afdd7cdb1a9a738a7d827d94b). Verified archive CRC, chunk name, size and digest, manifest/export/restore equality and strict pack/fsck. Reconstructed exact immutable ancestry aab4d623f9c0be47e834ed8166183e369cf46468 -> f479f63691be70d4e6a8c47040214d1af5fd14b2 -> 4b9d6cad4d205e1df1f97500ff629fd7054f1ca3 -> 3c1a193031e5c8575d578a702d434b91e7f5d205 -> f1ea21807605ba8016d68ce98bb113b38717e9a4, tree 3c215a90e1b384047f623e5bc83e5233721d0387; all ten task document blobs exact, 58449 reachable objects, strict fsck exit 0. Local main only, execution UID1000. Initial direct git ls-remote DNS error exit128; recovered via connector artifact transport. Initial delta application missing new-file mode fixed. Initial manually copied frozen contract had an extra word (blob c58bde97c0a1005dbf79353f211aab925e6af62c, tree 27763692e2dfb97385c6c8be7b822127d351c522); recovered via base64 connector byte comparison, verified correct blob 8a0ab2f6a9450d59facf018f9a02474e3f92053e, task tree and strict fsck before editing or baseline building. No source qualification claimed for intermediate restoration state.

Local tested commit d5c40babcd45b959ecca1820e2b8972cb35d92be; immutable [GitHub candidate](https://github.com/k1moradi/swapz/commit/3f5dad7eda3b67ba4158dbdd69dc1191b8b1f851), sole parent f1ea21807605ba8016d68ce98bb113b38717e9a4, identical tested tree 246b64eaf6a354e22aae3d0e4e4d96999ecf28cf. GitHub-created commit metadata differs from local commit metadata, not content. Remote compare one ahead, zero behind, exactly five owned files, 76 insertions/0 deletions. All five remote-created blob hashes matched local tested postimages. No remote ref movement by A3.

## Consumer/build proof and implementation

Full tracked non-document source/test/build/workflow/packaging identifier search (git grep -n -E with exact word boundaries): the three APIs have only definitions/declarations in product files, 21 direct fixture references (required_read_range 8, coalesced_span 4, coalesce_read_pair 9) in tests/runtime/native/mapping/online-packing.c and transaction-publication.c, plus source-contract textual checks. Documentation references describe the assignment. Kbuild dm-swapz-y includes engine.o; production DM uses swapz_engine_required_read_range_cached, swapz_engine_seed_read_range, swapz_engine_coalesce_read_chain and swapz_engine_read_page, not the three wrappers. Shared resident and coalesced seed helpers remain intact. Engine has ordinary kernel/host and shared-original-test guards; existing four projection profiles retained.

Three narrow #ifndef __KERNEL__ definition guards in engine.c (+6) and matching declaration guards in engine.h (+7 including one comment). No function-body edit, deletion, new runtime branch, hot-path policy, ABI/layout, RAW, DM, GC, routing, authority or safety change. Existing host callers and tests are unchanged. RAM-metadata source contract (+55) checks actual engine C and H with kernel and host projections across four existing dormant import profiles; 20 negative controls per compiler (six leakage, six loss of host APIs, eight missing shared production identifiers). Existing legacy codec eight controls and protected SWAPSPACE2 checks retained. Coding/testing standards +4 lines each, exact prior prefix retained. No pin/workflow edits.

| Path | Tested postimage |
|---|---|
| src/kernel/engine.c | c3d28ea6fbb9459e91f34cafc01e10e2982e2380 |
| src/kernel/engine.h | 8fd95277f77c309a51b7b54b15eff059a75c6bf6 |
| tests/runtime/native/ram-metadata-admission-test.py | 2f0a72fd82f2facaf40a43dfb26f2a79a271b0e9 |
| docs/coding_standards.md | b4ffaa55f0e2c5de71ad29be78d5fd9ece3f62d2 |
| docs/testing_standards.md | e4956974c3346782538c5754c0fe885f678ca6eb |

Baseline engine.c e7c50c3e78449157439fba9c69e5d23b1c317f4e and engine.h 0e505915fb2e1578b4c1cee36e32be8a30f3745f.

## Genuine installed-header compile-only qualification

Both frozen baseline and candidate: make -C src/kernel KDIR=/usr/src/linux-headers-6.12.107+deb13-amd64 CC=x86_64-linux-gnu-gcc-14 W=1 -j4 (exit0); repository staging compiled actual engine.o and full dm-swapz.ko link including MODPOST. Scoped make -C /usr/src/linux-headers-6.12.107+deb13-amd64 M="$PWD/build/kernel/w1" CC=x86_64-linux-gnu-gcc-14 W=1 engine.o (exit0 both, already-built target verification). Debian headers/common/kbuild 6.12.107-1, GCC14.2.0-19 matches CONFIG_CC_VERSION_TEXT; auto.conf SHA256 2035ee7fdc252d7979f57a3b062d6166178fba765617872694b24510def57edc. Exact .engine.o.cmd byte-identical SHA256 71ade07c6d6ca8e5f741a0a810133b1fdf17fd3ebf915a31f1d650e00e8ee774. No product warning in either build log. Initial streaming execution unsupported, retried synchronous.

| GNU size | Baseline text/data/bss | Candidate text/data/bss | Saved text/data |
|---|---:|---:|---:|
| engine.o | 19004/280/0 | 18236/248/0 | 768/32 |
| dm-swapz.ko | 207383/3828/16 | 206205/3796/16 | 1178/32 |

Engine total text+data reduction 800 bytes (~4.15%). Full linked text+data reduction 1210 bytes; not an allocator/RAM release or runtime performance measurement. nm -g --defined-only: exactly the three removed global wrapper symbols from engine.o; linked module removed those three plus their __pfx_ symbols. All four shared APIs still defined in both, and all seven APIs present in each GCC/Clang online-packing host binary. Genuine object and module compile/link, not pinned target kernel, loaded test or native provenance. Module SHA256 baseline c165cc3250521a1b391771aca26a21990bbac9f05173c43ed7064382bdfcf91d; candidate 57520c7b23d9963bba6b4073df2d31b6c646e7cf030180d3f82f71c90c7427ac.

## Executed rootless gates

GCC 14.2.0 (Debian 14.2.0-19), Clang17.0.0 (10999b6d034fe318f3d56c83bddb6572593a8bb0), Python3.13.5, git2.47.3. UID1000. Canonical host targets make -C tests/suites -j4 CC=<gcc|clang> CFLAGS='-std=c11 -O1 -g -Wall -Wextra -Werror -fsanitize=address,undefined -fno-sanitize-recover=all -fno-omit-frame-pointer -fno-pie -no-pie' <target>; Clang additionally -Wno-unused-command-line-argument; ASAN_OPTIONS=detect_leaks=1:halt_on_error=1 UBSAN_OPTIONS=halt_on_error=1. Clean host suite between compilers. GCC and Clang each test-codec, test-mapping, test-gc, test-lower-io exit0. First combined GCC invocation hit tool's 120s execution limit at Makefile:194 test-gc after five GC markers (make Terminated; no suite exit captured). Retried same test-gc in separate command exit0, no source/assertion/watchdog weakening. Clang all targets independently exit0. Each codec mutations1536 and exact C tests28; exact engine tests22, randomized engine 400 iterations/13279 records, mixed production C fault tests, 64 GC rotations, lower-I/O lane gap 59049 grids. All existing codec, mapping, GC, lower-I/O assertions executed.

CC=gcc and CC=/usr/local/swift/usr/bin/clang /usr/bin/python3 -B tests/runtime/native/ram-metadata-admission-test.py: each PASS four profiles, eight legacy negatives, 20 new engine negatives, RAM metadata/range; also run by canonical test-codec. /usr/bin/python3 -B tests/runtime/native/source-contract-test.py -v exit0 (183/183); repository-policy-test.py -v exit0 (18/18); GITHUB_SHA=$(git rev-parse HEAD) SWAPZ_PUSH_BEFORE_SHA=$(git rev-parse HEAD^) GITHUB_EVENT_NAME=push GITHUB_REF=refs/heads/main /usr/bin/python3 -B tests/runtime/native/repository-policy-test.py --enforce exit0; git diff --check HEAD^ HEAD exit0; git fsck --strict --no-reflogs exit0; clean local main.

## Remaining integration

No hosted CI dispatch or native/physical/owner make test/fast_test, no new Linux source build, original Linux KUnit/KTAP not run, no pressure or swap/device operations. No peer wait. Rootless and installed-header compile-only results do not replace R135's eight real hosted failures or qualify Phase A. A1 alone reconciles current engine/test pins, merges append-only standards and performs exact integrated CI. Historical evidence and gates intact. No branches/PRs/forks/worktrees/force; no worker remote ref movement. Stop after report.
