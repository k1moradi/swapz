# Round 132 — Agent 3 bounded packed proof

**Disposition: BLOCKED for complete downstream execution; REPORT_READY for immutable candidate delivery. Packed qualification PASS.** AUTH=0; Phase A BLOCKED; ORDINARY; experiments OFF; native runtime and physical execution NO_GO. No activation, kernel build, hosted CI dispatch or remote ref movement.

## Source and delivery

- [ROUND_OPEN](https://github.com/k1moradi/swapz/issues/250#issuecomment-7270434012), [assignment](https://github.com/k1moradi/swapz/blob/16affe6813a363fbda90202017433fe31eaa452a/docs/handoff/zswapz/round132/agent3-packed-bounds-p0.md).
- Task parent `16affe6813a363fbda90202017433fe31eaa452a`, task tree `6b3ab82a6321b6125a364bd7e675cc3b41255e91`. Engineering freeze `2da50e51cb692c442591105c00d25ec77e909e5f`, tree `6e950860531c8e3c877dc6a3906581711a6fa068`.
- Fresh manifest 15350823545, run 46363456681, job 141663601407; manifest ZIP SHA256 `61dbbe6a8ae2ab8d673acf1d9bf473959e772149c9014bd4547a1f0ee1b3cbc3`. All 16 named chunks: 15351127989, 15350943232, 15350354587, 15351028132, 15350613858, 15350918276, 15350369606, 15350643735, 15350613875, 15350648906, 15350918298, 15351073011, 15350848527, 15351078135, 15350484106, 15351192818. ZIP CRC, exact sizes and SHA256 checked; manifest/export/restore bytes identical. Concatenated pack 255421908 bytes, SHA256 `92e9cec0a924bf5834b9865856029720e1d1978f13411221684e794b468d9b78`, pack ID `4b34691b3579952444be0e4292613394b1b7178a`. Strict index-pack and full strict fsck exit 0, 58147 reachable objects; restored head `4cb74ec692b3a1738a02ae1fea437469e10a6bdd`, tree `809d066b372d98452bb88124b83a655e032670c2`. Sole local branch main.
- Applied both exact immutable repair deltas and verified original reconstructed commit objects/tree before updating local main: `c6c1a14f63d929b707b3e25bb0808fc3bf6519e0` / `e873338c9fb1c01ac1c61f42b102d809a92a2a67`; then engineering freeze above. First repaired package fixture blob `6abd822e4be1ea3e153aabf8c624bb2f7fd0dad3`, standards `f21b2f845fcd6ff0e16e97a557a8bf15ec38470d`; second R094 blob `b5310eda7c41ba7e3dac08d0becbbc8e733f5c84`, standards `a9b5e8e54f73f3ae56f578b51dc4fc41831275ca`.
- Actual local tested commit `680955eb4fd3337dc6e64c98a4f0655f7819123b`, tree `b2d3dbd97d3573609efd7efadc8592802e5f548f`, parent freeze. Task docs-only delta not replicated locally. Remote source-only candidate [961684231aeed4c4ee602d4031665dccbfdef574](https://github.com/k1moradi/swapz/commit/961684231aeed4c4ee602d4031665dccbfdef574), tree `c9f0723c3813d84e12ef924f4fb75e29a97b7033`, parent exact task. All 17 changed source/pin/standards postimages verified byte-identical by Git blob ID; the report-bearing candidate adds just the two requested evidence paths. Select only the report-bearing candidate. Its hash is published separately in issue #250 to avoid self-reference.
- Original pinned Linux source retained from independently verified R131 transport (manifest 15272669102), HEAD `c339f4010dea8b0d754f84ace70cd1b089878ef8`, tree `7494ea078a05b0b824c3f263260e45c1f78bcfd3`; rechecked clean and exact, used by R090/R094/R096 staging checks. No repeat Linux restoration or native build.

## Implementation decision and bounds

The existing reverse membership accounting cannot independently exclude an omitted ordinary alias when list and count are coordinated stale-low (documented in existing shared extent release proof). Packed mode excludes the segment/sequence sidecars. Adding an authoritative index requires independent completeness and mutation accounting across every relevant transition. Therefore use the assignment's explicitly permitted fail-closed fallback, not a purported scalable index: `SWAPZ_SHARED_PACKED_MAX_LOGICAL_PAGES = SWAPZ_SEGMENT_BLOCKS = 256`. This is dormant-only eligibility, not a production policy threshold.

Retain the authoritative full-map overlap/ABA scan. Reject zero/oversized geometry with -E2BIG before packed reservation/acquisition/I/O, recheck issue and proof-set/record entry. Failed issued finish quarantines and drops acquired references. Uncertain never-issued cancellation returns -ESTALE and retains ownership until valid geometry permits resolution. Direct packed discard now invokes the authoritative overlap proof even for nonfinal sibling retirement; final ordinary replacement of a typed packed extent respects the same geometry cap. Ordinary RAW above the cap, guard-off ABI and existing nonpacked behavior remain unchanged. No new per-page or owner memory. At most 256 map entries and nine reference targets (2304 map/target comparisons per reference-set pass); adapter has multiple passes, not one. Existing owner attachment initialization scan is not changed or claimed bounded. Geometry is initialized caller-owned under the existing ordered serialization; arbitrary memory corruption is not solved. Injected geometry test allocates 257 actual slots, so the fault tests do not depend on out-of-bounds access. No native latency or scalable packed profile claim.

New fixture exercises cap and cap+1, last-map ordinary alias, issue/cancel/finish geometry fault, failed-write quarantine, direct pinned/nonfinal retirement, ordinary final replacement and RAW above cap. Original 8549 checks unchanged. Strict second marker requires 66 added assertions. Five whole-authority semantic mutants per compiler require original baseline marker followed by exit 77 and semantic failure at expected line (geometry_cap 454, issue_cap 481, scan_cap 482, direct_discard_proof 503, ordinary_final_release_cap 521); compiler/sanitizer failure is not a kill. Existing receipt/flush/lost-write/read/stale generation/callback/GC-debt/all-or-none controls preserved.

## Executed rootless tests

UID 1000; GCC 14.2.0, Clang 17.0.0, Python 3.13.5, Git 2.47.3. Final clean local commit above. Packed strict build uses -std=c2x -O1 -g -Wall -Wextra -Werror -fsanitize=address,undefined -fno-omit-frame-pointer -fno-pie -no-pie -Dcurrent=get_current() -fstack-usage, existing five guards and guard-off RAW build. Other verifiers use their own unchanged strict build settings. Locally supplied actual main HEAD/parent and push event/ref metadata for canonical policy (not hosted CI).

All commands below run with python3 -B from product root; <work>/<report> denote private rootless result paths, <linux> the exact retained Linux tree.

| Command | Exit | Result |
|---|---:|---|
| tests/tools/round129-packed-authority-verify.py --self-test | 0 | 27 checks |
| tests/tools/round129-packed-authority-verify.py | 0 | GCC and Clang each 8549 + 66; five actual semantic kills each; ordinary guard-off RAW both PASS |
| tests/tools/round084-original-extent-verify.py <report> | 0 | Full entrypoint each compiler 23106 extent checks, 24 semantic kills, 217 pack, 52089 scalar, 256 batch |
| tests/tools/round088-original-storage-verify.py <work> | 0 | 12990 checks + 9 semantic kills each |
| tests/tools/round089-shared-original-storage-verify.py <work> | 0 | 3703 + 19 each |
| tests/tools/round090-original-decoder-bridge-verify.py --binding-regression | 0 | 2 tests |
| tests/tools/round090-original-decoder-bridge-verify.py --linux-root <linux> --evidence-dir <work> --preflight-only | 0 | exact binding/staging |
| tests/tools/round090-original-decoder-bridge-verify.py --linux-root <linux> --evidence-dir <work> | 0 | 118930 each, PASS_STAGED_HOST_ONLY |
| tests/tools/round092-shared-storage-value-verify.py <work> | 0 | 8972 + 13 each |
| tests/tools/round094-shared-storage-real-decoder-verify.py <linux> <work> | 0 | LZO 8349, LZ4 8348, total 16697 each; balanced decoder and record ownership |
| tests/tools/round096-shared-storage-gated-decoder-verify.py <linux> <work> | 0 | LZO 12550, LZ4 16646, total 29196 each; 3 semantic kills each |
| tests/tools/round072-original-mm-bio-authority-decoder-joined-verify.py | 1 | inherited R069 source controls 16 scenarios + 10 semantic kills each PASS; linked GCC baseline blocked by missing LZO dev header |
| tests/tools/round074-original-owned-copy-lifetime-verify.py --json <report> | 1 | current/historical pins checked, GCC baseline blocked by same header |

146 actual compiler-specific semantic kills in completed packed/extent/storage/decoder lanes; additional 20 in inherited R069 source controls. R069 linked authority baseline/mutants, subsequent R072 decoder drain and R074 remaining baseline/mutants NOT RUN. R095 standalone historical mismatch held, not rerun. Canonical repository policy, diff check, full history verification, clean checkout PASS.

## ABI, memory and binding audit

Map 20 B; authority 3496 B guarded, 3472 B guard-off; packed owner 1888 B; shared storage 15696 B, unchanged. GCC sanitized individual frame sizes: reference set 160 B, records 432 B, finish 560 B, packed write 1520 B bounded dynamic. Clang selected frame rows absent; no cumulative/native stack guarantee.

Actual current pins: R069 5/5; R072 2/2; R074 8/8; R084 9/9; R088 13/13; R089 14/14; R090 18/18; R092 17/17; R094 7/7; R095 4/6 held; R096 6/6; packed 10/10. Historical pins: R069 5/5; R072 2/2; R074 3/3; R084 13/13; R088 11/11; R090 17/17; R095 17/17; R096 19/19. Old/new C/H/MODEL literal census limited replacements to actual current bindings, preserving frozen historical maps and all historical reports. R094 actively imports current R085 staging helper and compiles current LZO decoder; previously stale pins changed `6beb60c0c42662e11c3fc827dcbdacb1c6167370` → `84d25ec9caa3c036b33393c0a2e17ecc614f6303`, and `eb1cd7f90d5edade9640e1ffe9dac3c8fe774644` → `df73cfe682d01a52cec98e9ef7ac5c429c700926`; current R085 product verified. R094 MODEL points to new R092. R095's old standalone shared decoder C/H mismatch remains (expected `05fa6a716dcd5b5fd6a531a63908b2e9bb53cb8f`/`b18f05a0d326dfe594e6695f13f757e313a1c3d8`, actual `c59cdf4d4e203a9a40d09e9048d3eba786d2e0cc`/`6b1e3dc0230740be0d5f0e038b270d4984b5277d`). R090 workflow updated runner pin only; bootstrap/policy helpers unchanged. Standards complete prior 2034207-byte prefix retained, 1551 bytes appended.

## First errors and limits

1. Development self-test check 2 initially exit 1 (literal newline versus regex escape); corrected; final self-test exit 0.
2. R072 inherited R068/R069 failure emitted an untracked private failure log, causing parallel R090 final revalidation and R094/R096/R074 cleanliness rejection. Retained log outside checkout; affected lanes retried. R090/R094/R096 now terminal PASS.
3. Remaining first meaningful error: `tests/runtime/native/fixtures/round067-import-disk-payload-read.c:11:10: fatal error: lzo/lzo1x.h: No such file or directory`. R072 and R074 exit 1. Debian liblzo2-2 2.10-3+b1 runtime present, development headers and unversioned linker name absent. Official Debian dev package metadata verified (102692 bytes, SHA256 d8d981ce661266211bed1e2c54ae525ff6f197f4e862530afc1d30eb38ea97e0), package retrieval unavailable; rootless curl exit 6 DNS. No package install, replacement headers, test relaxation or privilege escalation. A1 may run these consumers with actual matching dev dependency; no hosted CI result asserted.
4. Connector batch call limit encountered during blob transfer; retried in smaller groups with exact IDs. No effect on source/tests.
5. No native runtime, physical execution, live pressure tests, activation, native stack/latency inference or remote integration. Candidate remains dormant and unreferenced.

## Exact implementation postimages

- `4cab45644ada5f7d621e8966074f5a8535890fdc` .github/workflows/phase-a-round090-original-decoder-lease-host-noauth.yml
- `8b6b90cf2226b743eddc7d1258ae6c90dbfdab8b` docs/testing_standards.md
- `0b102ba5f53244e09a3a865de6e18d5512f47002` src/kernel/authority.c
- `50bc4722dbdd9011e1d61b3fd61c1a581771f83d` src/kernel/authority.h
- `4b6913b05d5f437f3439ec271a79e9a172bf20b5` tests/runtime/native/fixtures/round128-packed-authority.c
- `6bd9eed7b2fda31cced4c37c1b76d290b3e62cb7` tests/tools/round069-original-bio-authority-joined-verify.py
- `f0ed74a82b06373783526c6c904a5de91606fe65` tests/tools/round072-original-mm-bio-authority-decoder-joined-verify.py
- `ff690b4119a0f274007863590fce9a2f9d81b26b` tests/tools/round074-original-owned-copy-lifetime-verify.py
- `ea0b6f7a881ebba8a3fdba9ee57f5fe2f8b3960d` tests/tools/round084-original-extent-verify.py
- `14ac9424702226feeae79041b4377a234893a4a1` tests/tools/round088-original-storage-verify.py
- `af1d3fa89bd0053aac3512399aae4edee3937a92` tests/tools/round089-shared-original-storage-verify.py
- `eb022a7d3f55847b98178e6835fe4dab4b6593eb` tests/tools/round090-original-decoder-bridge-verify.py
- `c1bdea0efb48251abba4b65dab632c21ac1ca20a` tests/tools/round092-shared-storage-value-verify.py
- `6d33a90c5bd4efd0f79bc382fcdb7ea456c12662` tests/tools/round094-shared-storage-real-decoder-verify.py
- `1e79be1065743cd4c835e04c2b583c17075a2ab9` tests/tools/round095-shared-storage-shared-decoder-verify.py
- `9a906146f558a1cee5f02b5d0bed38120f3dc215` tests/tools/round096-shared-storage-gated-decoder-verify.py
- `2125f45b74dccbfe20132803d54784ce2ad13b7a` tests/tools/round129-packed-authority-verify.py

Packed compile input blob IDs (ten):
- `0b102ba5f53244e09a3a865de6e18d5512f47002` authority.c
- `50bc4722dbdd9011e1d61b3fd61c1a581771f83d` authority.h
- `cea91dda9c7810858292bd82e11f87354c79872a` zswap-original-storage.c
- `b84f033abf2518399d025c8941302917018892d8` zswap-original-storage.h
- `533c7d29cafd34b8a1019a2ac2cc7805a081cf9d` zswap-original-extent.c
- `5664e6078f7186a7791ea16764f770b8f67d6626` zswap-original-extent.h
- `d920dcaac6f2b7de1334d4133770bd649719c66d` codec.c
- `e89d316b9cf49f82df0b77648c1be1731607987d` codec.h
- `2d317f1274ef36bdde157ff72acc26a9f7ae1e0e` gc-cost.h
- `4b6913b05d5f437f3439ec271a79e9a172bf20b5` round128-packed-authority.c
