# R128 A3 — BLOCKED full-source qualification; actual guarded packed authority candidate

[ROUND_OPEN](https://github.com/k1moradi/swapz/issues/246#issuecomment-7258458303), [pinned assignment](https://github.com/k1moradi/swapz/blob/557bbf931365c5af29a55b87279b029754170ccb/docs/handoff/zswapz/round128/agent3-packed-authority-p1.md), binding contract and R127 closeout inspected. Freeze ea486df6b04d12ba453e32a2ee68bc1842b9e164, tree 2a3d346dd1c666c374cf53a6cdd27768b6ebcb61; immutable task parent 557bbf931365c5af29a55b87279b029754170ccb, tree 240933f481892dc7038270cd51d3e34bfe38e9ff. Source-only tree 203588d94e82836093ce5d8bb4b3389a45f92edb (source, fixtures and standards; before adding this report and JSON). Final candidate and final tree identified in the issue report to avoid self-referential Git hashes. No peer inputs, ref movement, branch, PR, fork, force, CI dispatch, or historical rerun. A10 retains exclusive main writer lease.

## Actual source increment

The existing shared original allocator's single-record stage/finish API remains distinct; the new guarded packed preflight/stage/issue/cancel/finish methods use the real swapz_stage allocator and primary maps/live_records/extent_classes. The existing volatile sidecar gains bounded immutable staged input metadata (up to eight specs/decoder pointers) and per-record prefix padding for retained readers. No second current map. The storage adapter uses the R127 actual pack API, independently gets one decoder reference per record, and submits one full 4KiB write followed by the existing definitive flush callback. Only after both succeed does the packed finish attempt publication. Preflight and finish check conservative 3568 limit, exact descending suffix tiling and prefix zeroes, independent CRC, source spec fields, duplicate logical/source identities, strictly increasing replacement source generation, current map generations, actual sidecar/pin census and free capacity, foreground geometry, liveness/counter bounds, and primary-map references including overlapping extents. New packed sequence fence excludes generic finish/raw/abort/bind; no partial publish before later record validation. Irreversible transition updates every primary map, physical reference count and new decoder sidecar without callbacks or fallible work; old unpinned decoder puts follow complete transition, retained old pins continue to own their references. Exact unissued tail cancellation restores physical cursor, not sequence, and retains existing cancellation throttle. Issued error/short/flush failure abandons the block in append-only geometry, with prior maps intact and no source release. Invalid/corrupted active handle can remain fenced rather than guessing recovery. Existing ordinary guard-off behavior untouched, ACTIVE=0.

Deliberate unsupported seams: rotating allocator, optional sequence and segment/GC accounting sidecars, GC relocation, ordinary predecessor replacement by packed API, external TRIM and compound logical discard involving packed maps. Single-page logical retirement remains possible in the bounded append-only profile. No native MM debt owner or native claim/commit callback exists in these frozen interfaces; caller-supplied source identity is not authentication, source debt remains with the native owner, and no native release or ACK is implemented or asserted. Decoder acquisition is independently called per record, not proof of native provider behavior. No timed reuse, physical I/O, production route, normal Kbuild or selector change. A1 must not activate this or accept it as qualified without exact full-source tests and a separately reviewed native debt proof. No claim of net RAM release; new pending metadata is additional guarded owner state, bounded by eight entries, not measured here.

## Executed evidence and first blocker

Local exact source access failed: `git ls-remote https://github.com/k1moradi/swapz.git refs/heads/main`, exit 128, first error `fatal: unable to access 'https://github.com/k1moradi/swapz.git/': Could not resolve host: github.com`. Local `git rev-parse --is-inside-work-tree`, exit 128. GitHub connector UTF-8 source reads and immutable object writes worked. No full checked-out authority/storage/codec/extent compile or actual integration execution; no native test or CI run/job IDs. The full fixture is authored but NOT_RUN, not a PASS.

Isolated test: manually transferred the exact new 898-byte static shared_packed_image function from the candidate authority blob. Remote/local FNV-1a32 both ccf1153d; local Git blob caac75cc39f986a59441c60152ea4d57b9970e87, SHA256 f5a4f27f3294c6949e9cdaf3f78cd85ddc9e3d11ccb35fbb8bf59b77ec132710. Exact test fixture Git blob bc4d0307c10162c72ae7681cdab14e6189e0ceb1 matches uploaded object, SHA256 79ed5a06ecac6e483d26816bc19650bec0c27d56f97454d78d28f1e927b6af67. Minimal real-layout typedef/spec shim and independent bitwise CRC32C (123456789=e3069283); not full codec.c or authority TU. GCC 14.2.0 (Debian 14.2.0-19) and Clang 17.0.0 each compiled and executed exit 0 with ASan/UBSan, -Wconversion/-Wshadow/-Werror; each printed `PASS packed_image_extract checks=98`. Tested 2..8 boundaries, exact 3568+528, bad size/count/null, malformed offset, final-record CRC, prefix padding, zero/oversize length and unchanged prefix output on failure. Labels are opaque synthetic fixture bytes, not native codec streams. No claims about map publication, cancellation, decoder lifetime, or old readers from this extract.

Reproduction of executed isolate (manual exact extraction replaced here by deterministic source slicing; compiler and execution commands identical):

```sh
mkdir -p /tmp/r128-a3-extract
python3 - <<'PY'
from pathlib import Path
source = Path("src/kernel/authority.c").read_text()
start = source.index("static int shared_packed_image(")
end = source.index("\n/* Prove every referenced", start)
Path("/tmp/r128-a3-extract/image-extract.c").write_text(source[start:end])
PY
cp tests/runtime/native/fixtures/round128-packed-image-extract.c /tmp/r128-a3-extract/image-test.c
cd /tmp/r128-a3-extract
for cc in gcc clang; do
  "$cc" -std=c17 -O1 -g -Wall -Wextra -Wconversion -Wshadow -Werror \
    -fsanitize=address,undefined -fno-omit-frame-pointer -fno-pie -no-pie \
    image-test.c -o "$cc-test"
  ASAN_OPTIONS=detect_leaks=1 UBSAN_OPTIONS=halt_on_error=1 "./$cc-test"
done
```

Full authored integration fixture uses actual TUs and RAM callbacks. It covers mixed labels, counts 2..8, exact full/short/failed/flush-failed receipts, stale generation/source generation, duplicate logical/source identity, sidecar/physical capacity, decoder failure, malformed image/ranges, forged cancel, generic finish negative, no maps visible in lower callbacks, post-transition decoder callback, old pinned readers, exact tail cancel/throttle and ordinary raw progress. The following is the intended rootless command, NOT EXECUTED (no exact checkout). A1 must run and record each compile/execute exit and first real failure, with exact postimages; correct any defects, do not treat this fixture as passing.

```sh
for cc in gcc clang; do
  "$cc" -std=c2x -O1 -g -Wall -Wextra -Werror \
    -fsanitize=address,undefined -fno-omit-frame-pointer -fno-pie -no-pie \
    '-Dcurrent=get_current()' -DSWAPZ_ORIGINAL_STORAGE_TEST \
    -DSWAPZ_ORIGINAL_EXTENT_TEST -DSWAPZ_ROUND066_IMPORT_DISK_TEST \
    -DSWAPZ_ROUND067_IMPORT_DISK_PAYLOAD_TEST -DSWAPZ_SHARED_ORIGINAL_TEST \
    -Isrc/kernel src/kernel/authority.c src/kernel/zswap-original-storage.c \
    src/kernel/zswap-original-extent.c src/kernel/codec.c \
    tests/runtime/native/fixtures/round128-packed-authority.c -o "/tmp/r128-a3-$cc"
  ASAN_OPTIONS=detect_leaks=1 UBSAN_OPTIONS=halt_on_error=1 "/tmp/r128-a3-$cc"
done
```

## Exact postimages

| Path | Git blob |
|---|---|
| src/kernel/authority.c | 8be898ab3eac1769896e77b9da63a1e834d699fe |
| src/kernel/authority.h | a9d3250b40a41cfe1df895570d0dba146a9450b6 |
| src/kernel/zswap-original-storage.c | 63aca3d3e0220f8b7ddd41ae0473730b620ce6ff |
| src/kernel/zswap-original-storage.h | 41fbc2e67a66877a6f6ec7de2d2dccf073adfaa6 |
| tests/runtime/native/fixtures/round128-packed-authority.c | 81deb5e2697c426857a121b1918f695bc6b51770 |
| tests/runtime/native/fixtures/round128-packed-image-extract.c | bc4d0307c10162c72ae7681cdab14e6189e0ceb1 |
| docs/testing_standards.md | 13d6eb264b1405ec16d77aaecb7af19fd83e5058 |

Standards append only from canonical c10a1cce1338ed3dea5ec68879f74e48c680beb2. Frozen extent C/H, codec and all previous tests unchanged. A1 reconciles current-source pin regressions after integration. The source-only tree has no ref; final candidate includes evidence and results. No publication to main by A3.

AUTH=0; Phase A BLOCKED; observation UNKNOWN; persistence UNPROVEN; actual ORDINARY; experimental OFF; native runtime/physical NO_GO; both EACCES retained; no ordinary fallback after typed commit. REPORT: BLOCKED (isolated image validation passed; full actual authority/storage/codec/extent strict sanitizer qualification and exact native debt owner proof not performed).
