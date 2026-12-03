# Round154 Agent3 — BLOCKED native; combined guarded implementation and host PASS

Engineering parent fa53d5c72253ed779a6aa31b3d752fc4564cb008; task 1c1b1ee4d187f6f834429624f2fd8325eff3380a. [STARTED](https://github.com/k1moradi/swapz/issues/272#issuecomment-7391911976). Source candidates, combined test, raw logs, numeric results, first failures and SHA256 manifest are all in the verified archive below. No owner transfer needed. A1 alone integrates active source.

## Implementation and evidence

- Restored frozen Linux c339f4010dea8b0d754f84ace70cd1b089878ef8 and product source-pack 09b3e9ee99858f94695487feee770f6a1b8cf920 via completed transports. Strict index-pack/fsck, exact trees, sole local main, pack hashes. R153 recovery artifact 15771935151 and A3/A7 manifests verified. Exact R152 MM, R153 page-lifetimes and scheduler overlays composed; exact combined product authority.c/h, policy, credits and required ordinary engine dependencies verified. This is a scoped projection, not full frozen parent or every combined path. R126 overlap not independently verified/composed.
- Guarded native worker: count returned memcg entries, offline/empty possible NUMA IDs and visited LRU candidates together (32-visit maximum), rotate foreign entries without clearing their reference bit, retain worker-owned NUMA cursor, one cold attempt per scan, K=1 outstanding. Guard-off token equality 2/2. Native live swap-device reference retained until verified slot/store/locked-folio binding before source erase. No active routing changes or second reclaimer.
- Owner gate: exact target/area epoch/incarnation/swap type, generation, slot/store/folio; reserve via callback, bind once, independent terminal OK/error AND walk-return before credit release, or proven unbound rollback. Handoff is not definitive lower submission. Allocator snapshot validates geometry, nonzero unique full chain before publishing backing release receipts; no inferred net RAM.
- New combined source test extracts actual composed MM worker/writeback/allocator functions, links real portable authority/engine/codec/predictor with fixture primitives and RAM lower. GCC 14.2 and Clang 17 warning-as-error (unused function/parameter fixture exclusions), ASan/UBSan, 90 seconds per subprocess. Both compilers pass initial corrected run and uid nobody rerun. Per compiler: 13 claims, 13 releases, 3 bindings, 3 terminals (2 OK/1 error), 3 ordinary writes, 6 byte-exact 4096-byte reads; actual source retirement and allocator reference/accounting release, foreign/hot/cold+disabled memcg, 48 offline memcgs, 48 offline/empty NUMA, 40 foreign prefix; ordinary preparation and foreground read while optional debt held. First compile exit 1 signedness warnings corrected; first unprivileged attempt Git safe-directory refusal (128 from Git), corrected using invocation-local exact path config. No persistent Git configuration change.
- Reverse/forward patch application and whitespace error checks pass. Four source paths (all mode 100644): Linux mm/zswap.c cbebd46f881186a9955152342475942977b395ec -> cf33292764a018cfd436504f4d2f3859a0be0699; mm/zsmalloc.c e58d7dca40ec63676c68221dafcbaa6d412ad8fa -> edb9afeffc623d812a4bcf33c53180a317743d10; product src/kernel/zswap-reclaim-credits.h 899054cff90b617b690d3e9a073fe5a6d62d4b9b -> 732976e932ba90c5ed1ba84156073aa9ee9ba694; new tests/tools/round154-cooperative-mm-test.py 2cb365f5d23bf094cd25bf56e92f3b48023c63a0.

## Exact artifact recovery

Six ordered inert base64 text parts, verified remote readback at immutable archive commit 2ad1d42b9b9be48f8eaed7c1b6b9cd4f95234307. All six blob IDs match local; decoded length 22436 bytes, SHA256 51034fbfd09fc0f60410ee1cb722f09973b8abd4e40256c4c14ac066ed1ccb2f recomputed directly from remote bytes. Local archive extraction and all 21 internal manifest files verified. Parts:

- [part-00.txt](https://github.com/k1moradi/swapz/blob/2ad1d42b9b9be48f8eaed7c1b6b9cd4f95234307/docs/handoff/zswapz/round154/agent3/part-00.txt) — Git blob 33e861e496ae8f6a014d2d6f8e42371ce83cce48
- [part-01.txt](https://github.com/k1moradi/swapz/blob/2ad1d42b9b9be48f8eaed7c1b6b9cd4f95234307/docs/handoff/zswapz/round154/agent3/part-01.txt) — Git blob d0ae2e4dfa7bf51622e7d8050a110c3951db9472
- [part-02.txt](https://github.com/k1moradi/swapz/blob/2ad1d42b9b9be48f8eaed7c1b6b9cd4f95234307/docs/handoff/zswapz/round154/agent3/part-02.txt) — Git blob 5707e2d648241486b7e7762defd60a7d303f3419
- [part-03.txt](https://github.com/k1moradi/swapz/blob/2ad1d42b9b9be48f8eaed7c1b6b9cd4f95234307/docs/handoff/zswapz/round154/agent3/part-03.txt) — Git blob 47e224b8fda82b2a10b96c8a24bf0a076f7b876c
- [part-04.txt](https://github.com/k1moradi/swapz/blob/2ad1d42b9b9be48f8eaed7c1b6b9cd4f95234307/docs/handoff/zswapz/round154/agent3/part-04.txt) — Git blob 1919bf733488ce231aa39209fb2d7ed08aad227c
- [part-05.txt](https://github.com/k1moradi/swapz/blob/2ad1d42b9b9be48f8eaed7c1b6b9cd4f95234307/docs/handoff/zswapz/round154/agent3/part-05.txt) — Git blob 1b0d8f33cdc3b251a3eacb5eecac1013b273c855

From the artifact directory, concatenate in exact order and verify:

```sh
cat part-00.txt part-01.txt part-02.txt part-03.txt part-04.txt part-05.txt | base64 -d > evidence.tar.xz
printf '%s\n' '51034fbfd09fc0f60410ee1cb722f09973b8abd4e40256c4c14ac066ed1ccb2f  evidence.tar.xz' | sha256sum -c -
tar -xJf evidence.tar.xz
(cd evidence && sha256sum -c SHA256SUMS.txt)
```

Archive includes linux-successor.patch, product-successor.patch (new combined test included), r152-authority.patch, report.md (detailed limitations and proposed standards delta), results.json, restore.py/log, original R153 manifest checks, reversibility.log, native prerequisite evidence, raw initial/final stdout/stderr and numeric exits. Patch SHA256: linux 88f1c10b82690d2ad29a62d15e41531f62ed09ce8c2d89fe0f1d15d1c988c8db; product 5b53de9d785ee6980e27e8eab58b1c9f0ffdd6563ed9dcce802bb44368cce692.

## BLOCKED / limits

Native Linux 7.3 compile/link unavailable (flex/bison absent, installed headers 6.12 incompatible). No native compile PASS, loaded or physical run. Owner begin/bind/end and terminal provider are fixture-local; actual ordered owner/area and native operation/folio terminal association need integration. MM primitive model is not native execution or actual anon/shmem/rejected association. Returned-item visit bound does not bound internal memcg iterator or reparenting costs; persistent offline prefix/topology fairness remains unproven. Foreign rotation intentionally changes only guarded list ordering, not referenced bit. No claim of net RAM relief, native progress or physical savings. No active source commits, branch/PR/fork/force/secondary worktree. No change to historical route or gates.

AUTH=0; Phase A BLOCKED; observation UNKNOWN; persistence UNPROVEN; ORDINARY; experiments OFF; native/physical NO_GO; unchanged 90-second watchdog.
