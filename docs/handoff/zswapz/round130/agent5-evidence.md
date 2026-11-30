# Round 130 Agent 5 — bounded MM-owned cold anon/shmem scheduling advice (AUTH0)

**message: REPORT_READY — actual dormant source candidate and rootless fixture PASS; integrated/native/physical qualification NOT_RUN/NO_GO.** Agent1 is sole integrator; no remote ref movement.

## Immutable source and scope

[ROUND_OPEN](https://github.com/k1moradi/swapz/issues/248#issuecomment-7268188791), [binding](frozen-contract.md), [A5 assignment](agent5-mm-scheduling-p1.md). Frozen source `1aca4c3f187f572ad67e6096032aeead9f20cee5`, tree `96b47d13a526a2fd5272a5888319e98a0f03cdb0`; task/sole parent `97e3c55ef7b9d1754f4be9b8c5537281c64b21d4`, tree `b0e83cd980819b5ea4999e6770ee6b7c5d0f29f3`. Tested source [candidate](https://github.com/k1moradi/swapz/commit/54065699eaac40283c17ba325f74747dfccf2c27) `54065699eaac40283c17ba325f74747dfccf2c27`, tree `5b5975b7a5a836ca8a8ab36bb3199b5c89bc7523`. Connector compare confirms exactly one commit ahead of task, zero behind; only three owned paths, +250/-0: header +89, existing fixture +157, standards +4. Exact postimage readback matches tested local Git blobs; standards append retains entire original prefix, confirmed by blob readback.

| Path | Frozen Git blob | Candidate Git blob |
|---|---|---|
| `src/kernel/zswap-reclaim-policy.h` | `e43e589508ec04e6c278ba17bc75df2690b22a7c` | `3174947161a448c175d98496b047b14d2be4f5c2` |
| `tests/tools/zswap-reclaim-policy-test.c` | `87e35704f8b9f6a7c13e7cd281aa1470e4ab1ced` | `c75419f9141f5dc3f080f7d1e10205f159df61af` |
| `src/kernel/codec.h` | `e89d316b9cf49f82df0b77648c1be1731607987d` | `e89d316b9cf49f82df0b77648c1be1731607987d` |
| `docs/testing_standards.md` | `11d33c31480e9f642c252d125bfeadc09e920254` | `8b1af6915814eeaac3f77d76effa39470fdfff74` |

No credits/authority/target/active path or peer files changed. Existing scalar ABI, body and original fixture assertions untouched. Header adds a bounded, allocation-free, one-pass advisory selection using swapz_reclaim_decide; 32 entries is a conservative engineering work bound, not a production threshold. Explicit exact same-epoch ranking opt-in; no permission means no traversal/no index. Null, empty, oversized and invalid epoch/opt-in reject before reading; any later mixed epoch, contradictory shared global credit/read/storage data or unknown/overflow decision discards earlier winner. Strictly greater positive gain preserves native order on ties. Candidate-specific feedback and budgets remain caller-owned. Caller must supply real immutable contiguous memory, valid ordering boundary, live MM eligibility/exclusions and coherent facts; revalidate, reserve or abandon before obtaining fresh facts for another selection. No sorting, allocation, locks, waits, credits, RAM release or I/O.

## Actual rootless commands and results

Local git discovery exit128 (not a git repository), then git ls-remote exit128 DNS (Could not resolve host: github.com). Exact three-file transfer from immutable task via connector; git hash-object verified all preimages before compile. First copied codec blob 008ca9cc8b1a83bbec9b1fa79388f9370f717185 mismatched; corrected escaping and copied declaration lines, exact e89d316b9cf49f82df0b77648c1be1731607987d verified before compile. Standards fetch_file returned empty content; fetch_blob returned full prior text, append prefix verified on remote readback. No claim of full checkout. Tests executed as UID 1000 using runuser -u oai, in a disposable three-file subset, not a branch/worktree.

For gcc and clang, from subset (output in private temporary directory):
```sh
$compiler -std=c17 -O2 -g -Wall -Wextra -Werror -Wpedantic -Wconversion -Wsign-conversion -Wshadow -Wstrict-prototypes -fsanitize=address,undefined -fno-sanitize-recover=all -fno-omit-frame-pointer -fno-pie -no-pie tests/tools/zswap-reclaim-policy-test.c -o "$out/$compiler-test"
ASAN_OPTIONS=detect_leaks=1 UBSAN_OPTIONS=halt_on_error=1 "$out/$compiler-test"
```

GCC 14.2.0 Debian 14.2.0-19, Clang 17.0.0 (10999b6d034fe318f3d56c83bddb6572593a8bb0). Final compile/run exits 0/0 each; no sanitizer findings or compiler/test error. Existing 249 directed assertions, 17,280 exhaustive credit combinations, 52,089 assertions retained per compiler; 256 added batch assertions each (52,345 total/compiler; 104,690 combined). Covers null/empty/max+1/UINT64_MAX, invalid opt-in, first and late mixed epoch, contradictory globals, stable ties across anon/shmem, hot shmem and EXCLUDED (noswap/locked/pinned supplied as native exclusion), unknown/overflow, pressure/refault/congestion threshold and hysteresis, read priority, ordinary reserve, peer memcg caps, staging/workspace/pin/GC debt, zero/negative and maximum positive gain, no candidate and bytewise input immutability. Maximum visited count 32; late stale refusal clears prior winner.

Separate optimized unsanitized wrapper probe (temporary only; same header):
```c
#include "zswap-reclaim-policy.h"
struct swapz_reclaim_batch_advice a5_probe(
    const struct swapz_reclaim_snapshot *snapshots,
    swapz_u64 count, swapz_u64 epoch, swapz_u8 allowed)
{
    return swapz_reclaim_choose_batch(snapshots, count, epoch, allowed);
}
```
```sh
$compiler -std=c17 -O2 -Wall -Wextra -Werror -Wpedantic -Wconversion -Wsign-conversion -Wshadow -Wstrict-prototypes -fstack-usage -c probe.c -o "$compiler-probe.o"
cat "$compiler-probe.su"
nm -u "$compiler-probe.o"
nm --defined-only "$compiler-probe.o"
```
Actual probe included the exact restored header by absolute private path. Both probes compiled exit0; GCC stack 56 bytes static, Clang 48 bytes static, nm -u empty and only defined text symbol a5_probe in both. No allocator references, no dynamic allocation tracing. Host sizeof snapshot=320, scalar advice=16, cost=72, feedback=40, budget=16, batch advice=24, caller-owned static fixture batch=10240 bytes; not native stack or measured released RAM. No allocations by code inspection and wrapper object evidence. No native scheduler or measured policy optimum.

## Limits and next action

Rootless userspace C17 portable host test with stricter warnings, not kernel Kbuild/KUnit/KTAP, no native execution. No full checkout/full repo policy, hosted CI, owner make test/fast_test/test_full, native allocator measurements, actual pressure, lifecycle or physical I/O; all NOT_RUN. No same-round peer dependency. A1 reviews candidate, reconciles append-only standards and any reviewed current-source verifier pins (historical pins untouched), integrates and owns integrated CI. Candidate is not deployed. AUTH=0, Phase A BLOCKED, observation UNKNOWN, persistence UNPROVEN, ORDINARY, experiments OFF, native/physical NO_GO. No branch, PR, fork, secondary worktree, force, activation, boot, load, swap/device I/O, real pressure, or duplicate kernel build.

See [machine results](agent5-results.json) for exact commands, hashes and first errors.
