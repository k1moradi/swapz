# Round 153 Agent 4 — REPORT_READY (native/physical BLOCKED)

## Implemented successor, not audit-only

Frozen engineering parent `cfc003b6b6c2fec427455ff83b770b8eccd927ad` / tree `ec76aad61d952264a4bc46f11ee1ee6817bea238`. Independently restored newer completed product pack 47139696312 (16/16 exact CRC/member/length/SHA256, 262222040 bytes, 59850 objects, strict index-pack/fsck exit 0) and original Linux run 46170807374 (18/18 exact chunks, 102990 objects, strict index-pack/fsck exit 0). Restored product commit `09b3e9ee99858f94695487feee770f6a1b8cf920` / tree `7a4485eb45398b90ec7b93f1ec0c45fb7519f3b7`; frozen-parent src subtree independently connector-verified unchanged `d6030c23a36e03521f3afbc21ae6c909549e06e3`. Exact relevant delta projection (stage helper, manifest, encoded patch) verified; no claim full newer history. Official R152 stage helper verified six staged postimages; no active source edits.

The indexed census uses existing segment page lists and mapping counts, one independent full logical-map pass and one per-segment indexed traversal + sidecar pass. Exact 2048-byte scratch at any supported geometry, O(L+P) work, bounded per-segment chain length, unique record indices, exact refs, geometry, nonoverlap, map/sidecar totals. Independent total catches coherent list omission even when local counters are adjusted. Dead extents and abandoned blocks excluded. Refusal leaves result unchanged. Checkpoints every 4096 logical pages, every segment and final; sequence is a stale-cut guard, not synchronization. No allocation proportional to card capacity.

Explicit guarded `test_live_census` DM message only after completed external suspend. Source analysis of exact original dm.c and dm-ioctl.c demonstrates normal suspend block-admission/SRCU/upper completion barriers, and target-message lifetime under live-table SRCU + mapped-device reference. Destroy can invoke postsuspend without the normal upper barrier and leaves the post-suspending flag set; reject that path and in-progress/internal suspend. Wrapper runs actual existing drain, records target-local nonce/cut/sequence, validates closed admission/prep/worker/lower/terminal/GC and batch states, trylocks ordered_owner; resume invalidates the cut under same owner before reopening. No suspend_lock acquired under message SRCU; no scan in status, ordinary I/O, suspend or dtr. Verify immutable backing geometry including protected header offset and nonaliasing compact sparse translation; no new device I/O. Typed registry composition refused.

## Executed results

| Scope | Result |
|---|---|
| GCC/Clang strict C17 ASan/UBSan actual authority, full-card RAM fixture | both compile 0, run 0 |
| Full-card geometry | logical 27080192, physical 30465536 blocks; scratch 2048 bytes; 125619 checkpoints |
| Actual shared packed map publication, overwrite, discard, GC | PASS; host Nmap=3 M=1; later GC Nmap=2 M=2 |
| Coherent omission, final timeout, duplicate record, overlapping extent, refs, class, generation, typed, orphan, missing list, geometry, stale, pending/abandoned | refused or checked as appropriate |
| GCC/Clang actual DM drain/resume/census bodies with explicit host facilities | both compile/run 0 |
| DM host controls | contention, unfinished/internal suspend, failed drain, resume, pending completion, recovery, allocation failure, timeout, stale, short output, backing size drift, sparse alias and page0 refusal |
| Installed headers 6.12.107+deb13-amd64 W=1 -Werror, guard on/off authority.o and dm-target.o | both exit 0, guarded census symbol present, off absent |
| Exact reversible patch / modes | PASS |
| Local archive inner SHA256 checks | 29/29 PASS |

GCC 5.18s, Clang 6.94s whole large host fixture; max RSS 839048 / 838732 KiB respectively, no swap. These are whole fixture + sanitizer memory, not additional census scratch. Old R152 scratch would be 243724288 bytes at this geometry, versus 2048 bytes now.

## Scope and limits

Original Linux full compile blocked: flex and bison unavailable (exit 127); actual kernel object compile uses installed headers, not original Linux full linked image. Source-composed host runs real DM function bodies but shim workqueue, SRCU/core flags and BIO facilities; not native asynchronous owner proof. Native target nonce/cut is not authenticated workload identity. Cooperative scan deadline is unchanged 90s; real native scheduler latency and preexisting drain duration not measured. No native load, swap, physical device operations or new hosted run. Nmap is mapped logical pages, not independently verified useful nonzero N. C and physical N/M/C remain UNKNOWN; packed host inputs prove publication, not byte-exact decode/readback. A5 oracle and cost ledger remain separate. First local transfer reconstruction refusal (four spurious patch separators, corrected to exact hash), and first streaming tool refusal, plus missing original toolchain, retained. No retired experiments rerun as primary result.

A1 proposed standards delta: exact staged preimages + overlay only; GCC and Clang selected-card RAM actual authority + actual DM-body source composition; strict guarded and guard-off kernel object builds; 90s bound and fail-closed controls. Do not promote host Nmap/M to physical benefit. A1 owns integration, pins, and CI.

## Exact artifact recovery and verification

All artifacts are inert in this directory. Archive contents include exact reversible `agent4.patch.txt` (39832 bytes, SHA256 `280b3fc9ff692d0baa3d754237f663369135490c01720e6dd319eca29fde2476`), source pre/postimage Git IDs and modes, original Linux core blob IDs, raw logs, first failures, numeric receipts, commands, technical report and inner SHA256 manifest. The six-file patch is against R152 guarded staging, not active production. Forward/reverse application and hashes verified.

At immutable [archive cut 552ad8be](https://github.com/k1moradi/swapz/tree/552ad8beccd493e377949f09ed372abd8183006c/docs/handoff/zswapz/round153/agent4), all seven remote parts independently fetched; Git blob and SHA256 matches 7/7. Concatenated remote ASCII SHA256 `f6c38b8a501abc20bf78b7979a3d85d2ca418233e5dc5e44eb6de9168f88333a`, decoded remote archive 19084 bytes SHA256 `87085c36838c9b8a910486f74d0053d2c8444503faf02658b767d53f2862d85b`, equal to local verified archive. [Outer manifest](https://github.com/k1moradi/swapz/blob/0f7b3a524a414802f24505437cc2ae919efa7cac/docs/handoff/zswapz/round153/agent4/SHA256SUMS.txt) blob `309633a00b19027f0d8b9e186afa44b9e5370492`, SHA256 `50df0c4db12f138338112bc65f4a7708c069a85e69e55143ec1f7888c3a909c7`, readback identical.

```sh
cat raw-evidence.part0[0-6].txt > raw-evidence.tar.xz.base64.txt
base64 -d raw-evidence.tar.xz.base64.txt > raw-evidence.tar.xz
sha256sum raw-evidence.tar.xz
mkdir a4-evidence
tar -xJf raw-evidence.tar.xz -C a4-evidence
(cd a4-evidence && sha256sum -c SHA256SUMS.txt)
```

Local main only, artifact-only remote publication; no production integration, branches, PRs, forks, worktrees or force push. AUTH=0; Phase A BLOCKED; observation UNKNOWN; persistence UNPROVEN; ORDINARY; experiments OFF; native/physical NO_GO; watchdog 90s.
