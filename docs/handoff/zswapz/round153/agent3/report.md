# R153 Agent 3 — guarded per-backing-page lifetime and actual migration

BLOCKED (native qualification); guarded implementation and directed host execution complete. Frozen engineering parent cfc003b6b6c2fec427455ff83b770b8eccd927ad/tree ec76aad61d952264a4bc46f11ee1ee6817bea238. Task a1cf3862346b7c6a90a2bd11b7c5b5f5c9e76640. New completed product pack 47139696312 independently verified 16/16, strict index-pack and full strict fsck completed; clean main 09b3e9ee99858f94695487feee770f6a1b8cf920, 59850 objects. Frozen parent lookup exit 128, exact delta 198b015a493f5102f54ec9541f49283be59d19d3 reviewed, relevant R152 overlay exact verified 1eb22d9d315bc1f0ccfa8941b33f098ff5641d76. Scoped projection only. Original Linux 18/18, strict index-pack succeeded, original two-file blobs verified, combined restore command timed out during full Linux fsck (no full Linux fsck claim).

Candidate additions (mode 100644): tests/tools/round153-original-mm-page-lifetimes.patch 850fe4b53ccaf87277377b58de4181eb6ec830ad; tests/runtime/native/round153-mm-page-lifetimes-test.py 1fed6b77ef4397d2c7ca5622585b9bdffd939687. R152 zsmalloc 204cdf457114e83aa31d436f06eea5be0fd34307 -> R153 e58d7dca40ec63676c68221dafcbaa6d412ad8fa; R152 zswap af8fab6e04d9aed817c2e1be03101a544236bf3b unchanged. New per-page lifetime tokens, exact reference-transfer receipt after actual migration, terminal page receipt after allocator reference release and accounting. R152 migrated marker and sticky loss retained; no selected-store migration relief. Actual source retirement join before ordinary submission, not ACK. No active product source, scheduler, historical pin or route changes.

Rootless GCC/Clang ASan/UBSan 10/10 each, guard-off 2/2 (whitespace-normalized original), forward/reverse Linux and product patches and diff-check PASS. Actual extracted migration, chain replacement, allocation/free, deferred worker and zswap retirement functions; external locks/refcounts/object storage/folio/XArray/codec/I/O modeled; no native callback owner installed or concurrent/native proof. Whole compaction not executed (wrapper only), no native build/link PASS (flex/bison command lookup exit 1 each, no repeated defconfig), no loaded or physical work. No net RAM/physical savings claim.

## Exact artifact archive

The six ordered parts contain the exact reversible product and Linux overlay patches, source identities, inert test source, detailed report, standards delta, commands, raw stdout/stderr/exit receipts, first failures, restore script and internal SHA256 manifest. No owner-mediated transfer. Immutable unreferenced handoff commit; no remote-main integration.

Verify parts using sha256sum -c SHA256SUMS.txt. Reconstruct:

```sh
cat raw-evidence.tar.xz.base64.part*.txt | base64 -d > raw-evidence.tar.xz
sha256sum raw-evidence.tar.xz
mkdir evidence
tar -xJf raw-evidence.tar.xz -C evidence
(cd evidence && sha256sum -c SHA256SUMS.txt)
```

Archive 20660 bytes, SHA256 7dfd6b66106f92d22409fa95c7e27c394fa5f306aa4274b688bc0994f6775c8f. Local decoded archive member manifest verified. Detailed report in archive is authoritative for scope and receipts.

AUTH=0; Phase A BLOCKED; observation UNKNOWN; persistence UNPROVEN; ORDINARY; experiments OFF; native/physical NO_GO; unchanged 90-second watchdog.
