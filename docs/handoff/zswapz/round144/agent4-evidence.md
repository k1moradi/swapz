# Round 144 — Agent 4 evidence: original compressed zswap transfer ownership and failure atomicity

**Disposition: REPORT_READY for the source audit and scoped rootless host qualification; full engineering checkout/replay qualification BLOCKED.** See section 15 for the continuation and corrections. This report completes the source investigation left preliminary in Round 143. It does not authorize a native producer, typed transfer, module, swap, device, or physical experiment.

**Safety state:** AUTH=0; Phase A=BLOCKED; observation=UNKNOWN; persistence=UNPROVEN; route=ORDINARY; production experiments=OFF; native/physical=NO_GO.

## 1. Scope and exact source identities

- Round 144 authority: [README at 7d4b0700ef967cfc6b5ed689c922fdacd2f1f3f1](https://github.com/k1moradi/swapz/blob/7d4b0700ef967cfc6b5ed689c922fdacd2f1f3f1/docs/handoff/zswapz/round144/README.md), blob SHA **b0231b8f996676e36491836d0110de49f27a866b**.
- Linux source: commit **c339f4010dea8b0d754f84ace70cd1b089878ef8**, tree **7494ea078a05b0b824c3f263260e45c1f78bcfd3**.
- swapz engineering source: commit **e5c724e63b53c69ca877535eef9344edc0a0e4dd**, tree **d438708bd2bdba6a2a228baba00cd9a51c31800c**.
- Current main when this report was prepared: **b43adbca69ce3d4c5419504599c159604e60dc73**, tree **8f109091ca757fbb0f570f28519117ccbad61bb0**.

The exact compare from the engineering baseline to current main is 10 commits ahead, zero behind, and 14 changed paths. The changed paths are documentation and the separately classified Round 143 RAM harness; no production kernel C/H or media-format source changed. The source files audited below therefore remain the engineering-baseline files.

Round 143's final Agent 4 artifact is still absent: agent4-evidence.md at current main returns 404. The archived [Round 143 preliminary report](https://github.com/k1moradi/swapz/blob/d5df2f9d2d5276f23ba6e47548dc59742abd4b27/docs/handoff/zswapz/round143/agent4-preliminary-evidence.md) remains preliminary. The earlier [Round 141 Agent 4 source report](https://github.com/k1moradi/swapz/blob/817d3ced0379f91e085ef1404503d0a8de02950f/docs/handoff/zswapz/round141/agent4-evidence.md) and [Round 142 Agent 4 report](https://github.com/k1moradi/swapz/blob/e5c724e63b53c69ca877535eef9344edc0a0e4dd/docs/handoff/zswapz/round142/agent4-evidence.md) provide prior source-bound evidence; this report extends them through the codec matrix, production/test-only census, and explicit failure state machine.

## 2. Local qualification boundary and first failure

I attempted the required local-main access. The first failure was:

- Command: git ls-remote https://github.com/k1moradi/swapz.git refs/heads/main
- Exit: **128**
- Result: fatal: unable to access; Could not resolve host: github.com

A local checkout scan under /mnt/data, /workspace, /workspaces, and /root found no swapz checkout. GitHub connector reads of the exact immutable commits succeeded, so the source review below is exact-commit source review, not a full local reconstruction.

Qualification disposition:
- Exact pinned-source review: **COMPLETE**.
- Local main checkout / full target-tree fsck: **BLOCKED / NOT_RUN**.
- Local source-contract suite, host decoder tests, replay tests, and repeated timing: **NOT_RUN**.
- Compiler build, kernel build/boot, module load: **NOT_RUN** (not required and not authorized in this round).
- Native MM, swap, tmpfs pressure, block-device, and physical allocation experiments: **OFF / NOT_RUN**.
- Corpus seed and raw-data hashes: **NOT_APPLICABLE**; no corpus or benchmark was run.
- Compiler/ISA and CPU affinity: **NOT_RUN**.
- No production C/H, Kbuild, SWAPSPACE2 header/UUID, payload extent, or on-media format was changed.

The immutable evidence candidate is based on current main b43adbca...; it is an unreferenced commit object only. No branch, PR, fork, force push, or remote ref update is made. Agent 1 retains sole integration authority.

## 3. Linux source chain: admission, pool, entry, and codec ownership

### 3.1 Store/admission is not a transfer request

swap_writeout() first attempts zswap_store(folio). If storage succeeds, the folio is unlocked and no lower swap BIO is issued. If storage fails, the ordinary path checks the memcg writeback permission: with writeback disabled it redirties/reactivates the folio; otherwise it calls __swap_writeout() for the full page. This is the **new-page fallback** route that can later reach swapz as an ordinary 4096-byte page. It is not a handoff of an already stored compressed zswap object. See [page_io.c:204-255](https://github.com/torvalds/linux/blob/c339f4010dea8b0d754f84ace70cd1b089878ef8/mm/page_io.c#L204-L255).

zswap_store() checks whether zswap is enabled, the objcg's ancestor limits allow storage, the global pool limit is not reached, and a current pool exists. If the memcg limit is already reached it calls shrink_memcg() before attempting the new store. A successful zswap_store_page() publishes an entry in the swap-type/offset xarray and takes a pool reference and objcg charge. On failure, stale entries for the range are invalidated. See [zswap.c:1430-1605](https://github.com/torvalds/linux/blob/c339f4010dea8b0d754f84ace70cd1b089878ef8/mm/zswap.c#L1430-L1605) and [memcontrol.c:6270-6405](https://github.com/torvalds/linux/blob/c339f4010dea8b0d754f84ace70cd1b089878ef8/mm/memcontrol.c#L6270-L6405).

### 3.2 Entry and pool ownership

The zswap entry carries a zsmalloc handle, stored length, swap entry, pool index, objcg, reference bit, and LRU link. The pool owns its zsmalloc pool, per-CPU acomp contexts, crypto transforms, and exact tfm_name. Each stored entry takes a pool ref; zswap_entry_free() removes the entry from the LRU, calls zs_free(), drops the pool ref, uncharges/puts objcg, decrements stored counters, and frees the entry object. See [zswap.c:190-230](https://github.com/torvalds/linux/blob/c339f4010dea8b0d754f84ace70cd1b089878ef8/mm/zswap.c#L190-L230) and [zswap.c:766-793](https://github.com/torvalds/linux/blob/c339f4010dea8b0d754f84ace70cd1b089878ef8/mm/zswap.c#L766-L793).

The pool's tfm_name is copied from the selected compressor. Per-CPU acomp contexts are created for that pool. Compressor changes create/find another pool and switch zswap_current_pool; the old pool is killed only after it is no longer current, and entry-held refs keep it alive. When the last ref drops, the pool is erased from the pool xarray, RCU work runs, and zswap_pool_destroy() frees the per-CPU crypto contexts and zsmalloc pool. Therefore the current global zswap.compressor setting is **not** sufficient to identify an older entry's decoder: resolve the entry's actual pool and snapshot its profile while it is alive. See [zswap.c:320-470](https://github.com/torvalds/linux/blob/c339f4010dea8b0d754f84ace70cd1b089878ef8/mm/zswap.c#L320-L470) and [zswap.c:566-635](https://github.com/torvalds/linux/blob/c339f4010dea8b0d754f84ace70cd1b089878ef8/mm/zswap.c#L566-L635).

The zswap compressor uses the pool's acomp transform and stores the exact compressed length. If compression fails or produces a length at least PAGE_SIZE, and memcg writeback is permitted, zswap stores the original page bytes as a PAGE_SIZE object. zswap_decompress() recognizes this case and copies the page rather than invoking a codec. These incompressible entries are not compressed-stream records and must not be labelled as original compressed imports. See [zswap.c:870-1005](https://github.com/torvalds/linux/blob/c339f4010dea8b0d754f84ace70cd1b089878ef8/mm/zswap.c#L870-L1005).

zs_obj_read_sg_begin() / zs_obj_read_sg_end() protect the zsmalloc object's read view during decompression. A source capture must copy exactly entry->length bytes while this read view and the validated entry/pool are still alive; it must not retain the zsmalloc handle or scatterlist after zs_obj_read_sg_end() or entry retirement.

## 4. Native cold-entry selection and reclaim accounting

The native zswap shrinker is the selector. Its per-memcg list-LRU callback implements second chance: a referenced entry has the bit cleared and is rotated; an unreferenced entry is rotated before the LRU lock is dropped, its swap entry is copied to the stack, and only then is zswap_writeback_entry() called. The code explicitly anticipates that the entry may be invalidated after dropping the LRU lock; zswap_writeback_entry() validates the exact xarray pointer before dereferencing. A writeback failure is retried; an entry already in swapcache terminates dynamic shrinking because it indicates the scan has reached a warmer region. See [zswap.c:1110-1210](https://github.com/torvalds/linux/blob/c339f4010dea8b0d754f84ace70cd1b089878ef8/mm/zswap.c#L1110-L1210).

The shrinker is memcg-aware and NUMA-aware. It refuses scans when writeback is disabled or the GFP mask cannot enter I/O/filesystem. It uses memcg-wide zswap backing/stored counts, counts list-LRU candidates, subtracts recent disk swapins/refaults, and scales freeable entries by the measured zswap memory-saving factor. The global shrink worker advances through online memcgs round-robin. mem_cgroup_zswap_writeback_enabled() checks the memcg hierarchy; a disabled ancestor blocks writeback. See [zswap.c:1110-1360](https://github.com/torvalds/linux/blob/c339f4010dea8b0d754f84ace70cd1b089878ef8/mm/zswap.c#L1110-L1360), [memcontrol.c:6370-6405](https://github.com/torvalds/linux/blob/c339f4010dea8b0d754f84ace70cd1b089878ef8/mm/memcontrol.c#L6370-L6405), and [list_lru.c:330-400](https://github.com/torvalds/linux/blob/c339f4010dea8b0d754f84ace70cd1b089878ef8/mm/list_lru.c#L330-L400).

Important accounting distinction: list-LRU isolated counts are entry counts; memcg ZSWAP_B is compressed object charge; ZSWPWB is a writeback event; NRSWPOUT is incremented on submission. None proves a zsmalloc backing page was physically released or that lower I/O completed successfully.

zs_free() decrements the object's in-use count. If the zspage becomes empty and the zspage lock is immediately available, it frees that zspage and subtracts pages_per_zspage; otherwise it schedules deferred free work. If other objects remain, the backing pages remain allocated. Consequently zs_free(), objcg uncharge, entry counts, and shrinker counts are not physical allocation receipts. See [zsmalloc.c:1440-1500](https://github.com/torvalds/linux/blob/c339f4010dea8b0d754f84ace70cd1b089878ef8/mm/zsmalloc.c#L1440-L1500), [zsmalloc.c:1850-1920](https://github.com/torvalds/linux/blob/c339f4010dea8b0d754f84ace70cd1b089878ef8/mm/zsmalloc.c#L1850-L1920), and [zsmalloc.c:900-925](https://github.com/torvalds/linux/blob/c339f4010dea8b0d754f84ace70cd1b089878ef8/mm/zsmalloc.c#L900-L925).

## 5. The decisive writeback order and lower failure

The pinned zswap_writeback_entry() sequence is:

1. Get a swap-device area reference and allocate a locked swap-cache folio; the short-lived area reference is then put.
2. With the folio locked and in swapcache, validate entry == xa_load(tree, offset). The source comment says this secures the slot against concurrent swapping and swapoff and is the point after which the entry may safely be dereferenced.
3. Decompress the zswap object into the folio. On decompression failure it follows the error path before xarray erase/free.
4. On success, xa_erase() the entry, account ZSWPWB, and call zswap_entry_free().
5. Only after source retirement, mark the folio up-to-date, drop the extra folio ref, call __swap_writeout(), then swap_write_submit().

Exact source: [zswap.c:1005-1094](https://github.com/torvalds/linux/blob/c339f4010dea8b0d754f84ace70cd1b089878ef8/mm/zswap.c#L1005-L1094).

swap_write_submit() increments NRSWPOUT and invokes the swap backend's submit callback; it then clears its context and returns. For block-backed swap, swap_bdev_submit_write() submits a REQ_OP_WRITE | REQ_SWAP BIO. The completion callback observes bio->bi_status; on failure swap_write_end() marks the folio dirty and clears reclaim before ending writeback. It does not reconstruct the retired zswap entry or return a lower-write error to zswap_writeback_entry(). Synchronous-I/O swap still calls the completion callback before returning from submit, but the zswap entry has already been erased/freed and the callback still only redirties the folio. Asynchronous-I/O completion can occur later. See [page_io.c:490-630](https://github.com/torvalds/linux/blob/c339f4010dea8b0d754f84ace70cd1b089878ef8/mm/page_io.c#L490-L630) and [page_io.c:699-712](https://github.com/torvalds/linux/blob/c339f4010dea8b0d754f84ace70cd1b089878ef8/mm/page_io.c#L699-L712).

**Conclusion:** ordinary zswap writeback does not preserve the original compressed entry across lower failure. The recoverable source after a failed ordinary write is the decompressed, dirty swap-cache folio, not the original compressed zswap object. A typed transfer cannot be bolted on after ordinary writeback returns; it must capture and retain the original representation before the xarray erase/free point and must own its own completion result.

## 6. Earliest safe source-capture point

The earliest source-proven point is **inside zswap_writeback_entry(), after the locked swap-cache folio has been allocated and the exact xarray pointer check succeeds, but before zswap_decompress(), xa_erase(), and zswap_entry_free()**.

At that point:
- the exact current source entry has been authenticated by pointer equality against the swap-type/offset xarray;
- the folio lock/swapcache state protects the slot while this synchronous source operation proceeds;
- the zsmalloc handle and its pool ref are still live;
- entry->length, entry->pool_idx, and the resolved pool's tfm_name can still be read;
- the compressed bytes can be copied from the zsmalloc SG view into independently owned bounded staging.

Required capture transaction (proposal only):
1. Resolve the actual entry pool from pool_idx; take a temporary pool ref before dereferencing pool metadata.
2. Acquire a **decoder lease independent of the zswap pool** for the exact codec/profile before source retirement. A pool ref alone keeps the source pool alive but is not pool-independent.
3. Begin zsmalloc object read, copy exactly entry->length bytes into private immutable staging, then end the object read.
4. Snapshot exact source entry identity/store generation, swap type+offset, codec name/profile/version, pool identity/generation, compressed length and integrity digest. The current Linux entry does not carry all these as a self-contained descriptor.
5. Before any asynchronous lower I/O, obtain a counted slot-incarnation reference and retain a swap-area lifetime reference for the transfer's full lifetime. The short get_swap_device() reference in ordinary writeback is put before write submission and is not a worker lease.
6. Keep the original xarray entry authoritative until the destination lower write has completed definitively and destination publication can be committed. If the source is consumed/replaced by swapin, invalidation, overwrite, or swapoff, the transfer must detect the changed source identity and abort without publishing a stale destination.

The first four operations can be bounded capture work while the source is known live. No lower I/O, waiting, GC, or unbounded allocation belongs under MM serialization. The actual asynchronous handoff still needs a source state/pin and a non-sleeping, source-serialized final commit; the current Linux code has no such transaction.

## 7. Codec profile matrix and cross-ABI constraints

The zswap pool stores its exact compressor string in pool->tfm_name; the entry stores a pool index, not a self-describing codec/version. The default Kconfig choice names six profiles, and the runtime compressor setter accepts any available crypto_acomp algorithm (crypto_has_acomp()), so the actual runtime set is open-ended and must be read from the originating pool/configuration rather than guessed. Old and new pools can coexist while entries pin them.

| Possible originating profile | Pinned source profile | Current swapz typed-import support |
|---|---|---|
| deflate | crypto deflate acomp stream | Unsupported |
| lzo | lzo1x_1_compress_safe; unversioned LZO1X byte stream | Supported only as import codec tag 2 / import-profile version 1, with the original unversioned stream check |
| lzo-rle | lzorle1x_1_compress_safe; emits prefix 17 plus a version byte | Explicitly rejected by current LZO importer |
| 842 | sw842_compress / 842 stream | Unsupported |
| lz4 | LZ4_compress_default; raw LZ4 block, not a framed stream | Supported as import codec tag 1 / version 1 |
| lz4hc | LZ4_compress_HC; raw LZ4 block and Linux decoder uses LZ4_decompress_safe | Byte-format compatible with LZ4 at this pinned implementation, but no distinct lz4hc source profile/tag is admitted; do not silently collapse without exact source-profile attestation |
| zstd | zstd acomp stream | Unsupported by the import decoder bridge; a ZSTD tag in the separate direct-handoff header is not a live decoder |
| other registered acomp providers | Runtime-selectable if crypto_has_acomp() accepts the exact name | Unsupported unless separately identified and version-qualified |

Sources: [mm/Kconfig:55-125](https://github.com/torvalds/linux/blob/c339f4010dea8b0d754f84ace70cd1b089878ef8/mm/Kconfig), [crypto/Makefile](https://github.com/torvalds/linux/blob/c339f4010dea8b0d754f84ace70cd1b089878ef8/crypto/Makefile), [lzo.c](https://github.com/torvalds/linux/blob/c339f4010dea8b0d754f84ace70cd1b089878ef8/crypto/lzo.c), [lzo-rle.c](https://github.com/torvalds/linux/blob/c339f4010dea8b0d754f84ace70cd1b089878ef8/crypto/lzo-rle.c), [lz4.c](https://github.com/torvalds/linux/blob/c339f4010dea8b0d754f84ace70cd1b089878ef8/crypto/lz4.c), [lz4hc.c](https://github.com/torvalds/linux/blob/c339f4010dea8b0d754f84ace70cd1b089878ef8/crypto/lz4hc.c), [zstd.c](https://github.com/torvalds/linux/blob/c339f4010dea8b0d754f84ace70cd1b089878ef8/crypto/zstd.c), [842.c](https://github.com/torvalds/linux/blob/c339f4010dea8b0d754f84ace70cd1b089878ef8/crypto/842.c), [deflate.c](https://github.com/torvalds/linux/blob/c339f4010dea8b0d754f84ace70cd1b089878ef8/crypto/deflate.c).

Important version distinctions:
- The swapz import API's version 1 is a **descriptor/profile API version**. Its LZO1X profile version 1 deliberately names the unversioned LZO1X bitstream v0, not the versioned LZO-RLE bitstream.
- The import code explicitly rejects the LZO-RLE prefix (17 plus version byte).
- The import codec tags are LZ4=1 and LZO1X=2. The separate direct-handoff enum uses LZ4=1 and ZSTD=2. These are different enum domains; numeric tag 2 must never be interpreted across them.
- The direct-handoff descriptor also requires pool identity, dictionary identity and codec generation. Those are useful requirements, but that header is disabled and is not proof of a live producer.

Cross-ABI requirements:
- Do not export zswap_entry pointers, zsmalloc handles, pool_idx, crypto transform pointers, swp_entry_t as a permanent identity, or kernel structure layouts. They are kernel-local and lifetime-bound.
- Export only copied bytes plus explicit representation, exact algorithm/profile name, codec/profile version, dictionary/parameter identity, decoded length, compressed length, source pool identity/generation, source entry identity/store generation, and integrity metadata.
- The tfm_name identifies the crypto algorithm name, not necessarily the concrete crypto driver/version or every implementation parameter. The actual runtime algorithm registry and kernel build are not included in this evidence, so universal runtime codec coverage or cross-kernel ABI compatibility is **not established**.
- The typed importer is limited to dictionary-free LZ4/LZO1X profiles. Never decode an original zswap stream using swapz RAW LZ4, delta64, or DELTA64_SHUF8 just because a name sounds similar. Never recompress an already-compressed zswap stream as though it were a full page.
- A PAGE_SIZE zswap object is an uncompressed stored page, not a compressed codec profile. The typed compressed importer caps compressed payload length below a page and does not cover this raw zswap case.

## 8. Existing swapz typed-original paths: production status

| Path | Source status | Evidence / consequence |
|---|---|---|
| Import codec | Disabled | SWAPZ_ZSWAP_IMPORT_ACTIVE=0; only LZ4 and LZO1X profile validators/decoders are defined. |
| Import admission | Disabled | SWAPZ_ZSWAP_IMPORT_ADMISSION_ACTIVE=0; swapz_zswap_admission_try_live() unconditionally returns -EOPNOTSUPP. Host-test fixtures do not grant live admission. |
| Original storage | Test-only | SWAPZ_ORIGINAL_STORAGE_ACTIVE=0; implementation is under SWAPZ_ORIGINAL_STORAGE_TEST; shared path additionally requires SWAPZ_SHARED_ORIGINAL_TEST. |
| Original decoder bridge | Test-only | SWAPZ_ORIGINAL_DECODER_BRIDGE_ACTIVE=0; bridge and decoder-owner sources are macro-gated and not in production Kbuild. |
| Shared decoder/storage | Test-only | SWAPZ_SHARED_STORAGE_DECODER_TEST / SWAPZ_ORIGINAL_DECODER_SHARED_TEST gates; no production provider binding. |
| Direct handoff | Disabled | SWAPZ_DIRECT_HANDOFF_PRODUCTION_ENABLED=0; descriptor validation is not a producer, lower writer, or committed map. |
| Production Kbuild | No typed-original objects | dm-swapz-y contains only dm-target.o, codec.o, authority.o, engine.o, predictor.o, plus architecture-specific predictor objects. The original storage/decoder C files are not linked. |
| DM ordinary map | Ordinary full-page path | Optional BIO origin metadata can label a 4096-byte REQ_SWAP write as zswap writeback; it carries no original compressed bytes, codec, pool lease, or source slot generation. |

Exact swapz sources: [Makefile](https://github.com/k1moradi/swapz/blob/e5c724e63b53c69ca877535eef9344edc0a0e4dd/src/kernel/Makefile#L1-L28), [dm-target.c includes and Kbuild probe](https://github.com/k1moradi/swapz/blob/e5c724e63b53c69ca877535eef9344edc0a0e4dd/src/kernel/dm-target.c#L60-L78), [dm-target.c import probe](https://github.com/k1moradi/swapz/blob/e5c724e63b53c69ca877535eef9344edc0a0e4dd/src/kernel/dm-target.c#L502-L535), [dm-target.c ordinary origin/map path](https://github.com/k1moradi/swapz/blob/e5c724e63b53c69ca877535eef9344edc0a0e4dd/src/kernel/dm-target.c#L17435-L17708), [import codec](https://github.com/k1moradi/swapz/blob/e5c724e63b53c69ca877535eef9344edc0a0e4dd/src/kernel/zswap-import-codec.h), [admission](https://github.com/k1moradi/swapz/blob/e5c724e63b53c69ca877535eef9344edc0a0e4dd/src/kernel/zswap-import-admission.h), [original storage](https://github.com/k1moradi/swapz/blob/e5c724e63b53c69ca877535eef9344edc0a0e4dd/src/kernel/zswap-original-storage.c), [original storage header](https://github.com/k1moradi/swapz/blob/e5c724e63b53c69ca877535eef9344edc0a0e4dd/src/kernel/zswap-original-storage.h), [decoder bridge](https://github.com/k1moradi/swapz/blob/e5c724e63b53c69ca877535eef9344edc0a0e4dd/src/kernel/zswap-original-decoder-bridge.c), [decoder owner](https://github.com/k1moradi/swapz/blob/e5c724e63b53c69ca877535eef9344edc0a0e4dd/src/kernel/zswap-import-decoder-owner.c), [direct handoff](https://github.com/k1moradi/swapz/blob/e5c724e63b53c69ca877535eef9344edc0a0e4dd/src/kernel/zswap-direct-handoff.h).

The optional DM origin bit is not a compressed carrier. In the ordinary map path it is consulted only for a full 4096-byte REQ_SWAP write under the optional BIO origin API guard. The comment in the DM source explicitly says ordinary REQ_SWAP and the origin scalar identify an already-decompressed original page and are never a compression-aware byte carrier.

The source-only shared-storage model is useful but does not close the Linux producer boundary. It copies the caller-supplied compressed bytes into a sealed 4096-byte payload image, acquires a decoder lease, performs a full lower write and flush, and only then calls the shared-original finish path that publishes a typed authority map. Failed write/short write/flush does not publish the map and releases the pending decoder lease. Successful records retain their decoder lease; pins keep retired records alive until the final put; overwrite retires the old record but preserves pinned readers; GC relocation reads a pinned old record and writes a new generation/epoch; close/detach refuses outstanding records or pins. This is a valuable offline ownership model, not a live zswap source adapter or real lower-BIO completion path. See [storage implementation](https://github.com/k1moradi/swapz/blob/e5c724e63b53c69ca877535eef9344edc0a0e4dd/src/kernel/zswap-original-storage.c) and [shared original authority](https://github.com/k1moradi/swapz/blob/e5c724e63b53c69ca877535eef9344edc0a0e4dd/src/kernel/authority.c).

## 9. Required state machine and authority handoff

| State | Authoritative owner | Required retained objects | Permitted transition |
|---|---|---|---|
| S0 NATIVE_CURRENT | zswap xarray entry | zsmalloc handle, pool ref, objcg charge, exact swap-slot incarnation | Native MM selects it; no independent swapz scan |
| S1 CAPTURED | Still zswap | Private immutable compressed-byte copy, exact source identity/profile, independent decoder lease, counted slot lease, swap-area ref | Capture succeeds before xarray erase; source remains readable/authoritative |
| S2 DEST_RESERVED | Still zswap | S1 leases plus unique destination reservation/generation | Reservation may be cancelled before lower issue; no map published |
| S3 LOWER_IN_FLIGHT | Still zswap | S1/S2 leases and completion token | Full lower completion and required flush only; no MM lock held while waiting |
| S4 LOWER_CONFIRMED | Still zswap | Same leases; complete byte count/status and flush result recorded | Revalidate exact source pointer/generation/slot and destination generation |
| S5 COMMITTING | One serialized cross-owner transaction required | Source entry pin, slot lease, decoder lease, destination reservation, non-sleeping publish capability | Publish destination and retire source as one logically atomic transition |
| S6 DESTINATION_CURRENT | swapz typed map | Immutable payload extent, decoder lease, map generation; per-read/GC pins | Read, overwrite, or GC relocation under exact generation |
| S7 RETIRED | No current mapping | Decoder lease remains only while readers/GC pins remain | Final pin put releases decoder; close after all work and pins drain |

**Unresolved atomicity boundary:** the current source-only swapz storage model can publish a destination map after lower write+flush, but it has no live transaction that atomically couples that publication to removal of the exact Linux zswap xarray entry and its swap-slot incarnation. Publishing first creates a dual-authority interval; erasing first recreates the current failure bug. A source-side transfer state/pin plus a source-serialized final commit (or an equally strong protocol with explicit read precedence and rollback) is required. It must not sleep, issue I/O, or run GC while holding MM/xarray/folio serialization. This is not implemented or qualified.

### Lifetime and ownership table

| Object | Current owner | Must survive until | Release rule |
|---|---|---|---|
| zswap entry and zsmalloc handle | zswap xarray / zswap pool | Native load/invalidate or successful typed commit | zswap_entry_free() only after source authority is safely retired |
| zswap pool and crypto acomp | pool ref; each entry pins pool | Last entry/temporary pool user | Pool xarray removal + RCU work + crypto_free_acomp only after refs drain |
| Captured compressed bytes | transfer staging owner | Lower completion, commit/abort, and any retry decision | Free only after source/destination authority outcome is final |
| Independent decoder lease | typed record / transfer | All read, verify, and GC pins drain | Put on abort or after record retired and last pin released |
| Swap area reference | transfer owner | Transfer cancellation/commit and all swap-device access | put_swap_device(); do not wait on swapoff while holding a dependency that swapoff needs |
| Counted swap-slot lease | transfer owner | Source identity cannot be reused | Release after commit/abort and no transfer callback can touch the slot |
| Destination extent reservation | swapz ordered storage owner | Full lower result and map publication/abort | Commit only after definitive lower success; uncertain/partial extents are quarantined, not published |
| Destination map/record | swapz authority | Overwrite/GC retirement and all readers | Retire old record; decoder put only after pins drain |
| Upper completion token | one transfer owner | Exactly one terminal result | Complete once, after the chosen source/destination authority is settled |

## 10. Race and failure matrix

| Race/failure | Required safe result | Current source status |
|---|---|---|
| Capture allocation or decoder lookup fails | Decline typed path before source retirement; native ordinary writeback remains available | No live typed path |
| Unsupported compressor/profile | No guess or fallback decoder; use ordinary path | Current importer supports only LZ4/LZO1X v1 |
| zsmalloc read/copy fails | Do not erase source; release temporary lease/buffer | Not implemented in native producer |
| Lower short write, I/O error, or flush error | No destination map; quarantine uncertain destination; retain original zswap entry or recoverable decoded folio; no success ACK | Current ordinary path frees compressed entry before lower result |
| Source swapin during lower I/O | zswap_load() may consume source; final identity check must fail and destination must not publish | No source transfer pin/transaction |
| Source invalidation or overwrite | Exact pointer + store generation mismatch aborts; never publish stale bytes to reused slot | Native zswap_invalidate() / xa_store() can erase/replace |
| Swap-slot reuse | Counted slot lease and generation prevent ABA; bare type+offset is insufficient | No native transfer lease or generation adapter |
| Concurrent LRU writeback | Capture only after xarray pointer validation; never dereference entry after dropping LRU lock without revalidation | Native shrinker already uses pointer validation for ordinary writeback |
| Pool switch / pool destruction | Independent decoder lease survives pool destruction; otherwise explicitly retain pool ref until all work ends | Native pool ref protects ordinary entries; swapz bridge is test-only |
| Decoder close with active read | Return busy or join/drain outside MM locks; do not free decoder under readers | Test-only bridge/shared owner has close/drain behavior |
| Destination map publish fails after lower success | Keep source current; destination bytes become unreferenced/quarantined; no ACK | Source-only storage model handles map failure, no Linux source coupling |
| Source retirement fails after destination publish | Do not ACK; reconcile to exactly one authority before exposing completion | No cross-owner atomic commit |
| Read/decode/CRC/SHA failure | Do not copy unverified output; retain pin until safe release; report read failure without corrupting source | Source-only decoder model validates private output |
| GC read/write/flush failure | Old record remains current; no old retirement; new extent not published | Test-only shared storage has pinned COW relocation model |
| Overwrite while readers hold old record | New generation becomes current; old record/decoder stays until last old pin | Test-only shared authority supports retire-with-pins |
| swapoff | Cancel or drain transfers before slot/device/target teardown; release area/count refs; no wait under MM locks | Native swapoff runs try_to_unuse(), then kills/waits si->users, drains work, and calls zswap_swapoff(); no typed transfer join exists |
| tmpfs page ineligible | Native shmem redirties/reactivates; do not force swap or independently scan tmpfs | Native shmem eligibility is explicit |
| PAGE_SIZE zswap object | Treat as uncompressed page, not compressed original stream | Import format is compressed-only and rejects page-sized payload |
| deferred zsmalloc free | No physical saving credit until actual zspage pages are released and attributed | Current counters/zs_free() are not release receipts |

## 11. Swap-slot incarnation, swapin, swapoff, and tmpfs

get_swap_device() protects the swap-area structure against swapoff only until put_swap_device(). The pinned comment explicitly warns that swapoff or swapoff+swapon can happen before the get or after the put if no other reference exists. This is not a permanent slot-incarnation lease. folio_dup_swap() can increase the slot's counted reference while the folio is locked and in swapcache; swap_dup_entry_direct() requires an existing count and correct reference-owner serialization (for example the PTE lock). Swap slots are freed after their last count and swapcache pin are gone. See [swapfile.c:1591-1665](https://github.com/torvalds/linux/blob/c339f4010dea8b0d754f84ace70cd1b089878ef8/mm/swapfile.c#L1591-L1665), [swapfile.c:1801-1830](https://github.com/torvalds/linux/blob/c339f4010dea8b0d754f84ace70cd1b089878ef8/mm/swapfile.c#L1801-L1830), [swapfile.c:1876-1920](https://github.com/torvalds/linux/blob/c339f4010dea8b0d754f84ace70cd1b089878ef8/mm/swapfile.c#L1876-L1920), and [swapfile.c:1934-1970](https://github.com/torvalds/linux/blob/c339f4010dea8b0d754f84ace70cd1b089878ef8/mm/swapfile.c#L1934-L1970).

zswap_load() runs with a locked swapcache folio. On success it decompresses, marks the folio uptodate/dirty, erases the xarray entry, and frees the zswap object because the swapcache folio is now authoritative. On decompression failure it unlocks and returns -EIO; it does not fall back to disk for that present-but-undecodable zswap entry. zswap_invalidate() can erase and free entries when slots are invalidated. A transfer must therefore detect swapin/invalidation/overwrite and cancel if the exact source identity is no longer current. See [zswap.c:1635-1720](https://github.com/torvalds/linux/blob/c339f4010dea8b0d754f84ace70cd1b089878ef8/mm/zswap.c#L1635-L1720).

Swapoff first runs try_to_unuse() (which starts with shmem_unuse() and walks address spaces/swapcache), then kills the swap area's users ref, synchronizes RCU, waits for the ref completion, flushes swap work, destroys extents, and calls zswap_swapoff(). An asynchronous transfer must join/cancel before its area/slot references can be released; it must not depend on swapoff completing while holding a reference that swapoff is waiting for. See [swapfile.c:2825-2910](https://github.com/torvalds/linux/blob/c339f4010dea8b0d754f84ace70cd1b089878ef8/mm/swapfile.c#L2825-L2910) and [swapfile.c:3181-3345](https://github.com/torvalds/linux/blob/c339f4010dea8b0d754f84ace70cd1b089878ef8/mm/swapfile.c#L3181-L3345).

Shmem/tmpfs is not a separate swapz scan target. Native MM selects folios; shmem_writeout() refuses locked shmem or a noswap superblock and refuses when no swap is available. It handles THP splitting, fallocate-in-progress pages, zeroing of non-uptodate pages, swap allocation and folio_dup_swap(). It removes the folio from page cache before calling swap_writeout(); on activation/failure it restores page-cache membership and drops the swap count. Only eligible native shmem swapout pages can enter the zswap path. See [shmem.c:1807-1938](https://github.com/torvalds/linux/blob/c339f4010dea8b0d754f84ace70cd1b089878ef8/mm/shmem.c#L1807-L1938). Pinned/locked/unevictable/noswap or otherwise unselected tmpfs pages are not transfer candidates.

## 12. Read, GC, overwrite, and recovery contract

- **Read:** resolve the current typed map and generation; pin the record; read the exact lower extent; validate compressed CRC and deterministic zero suffix; decode using the record's retained decoder lease into private scratch; verify the original page digest and exact 4096-byte output; only then copy to the caller. Keep the pin through the final copy. Never use an ordinary RAW cache or a codec guessed from current zswap settings.
- **GC:** pin the old record; read and verify its compressed bytes; reserve a new extent/generation/GC epoch; write the unchanged compressed bytes; wait for full lower completion and required flush; publish the new map; retire the old record only after the new map is current. Existing shared-storage code has a source-only pinned copy-on-write model; this is not live GC integration.
- **Overwrite:** publish a new generation only after the new lower extent is complete. Mark the old record non-current, but retain its decoder lease while any old read/GC pin remains. The last pin put releases the retired decoder.
- **swapoff:** cancel/drain every in-flight transfer and all slot/area/decoder pins before target teardown and source-pool release. A held area ref must not deadlock swapoff; the lifecycle owner must explicitly join it.
- **Recovery:** current swapz authority/typed-original maps and decoder leases are volatile kernel state. No typed original descriptor is persisted in the payload-only extent format. SWAPSPACE2 header/UUID and existing on-media layout remain unchanged. After reboot or loss of volatile authority, this evidence does not establish how to identify/decode original compressed extents. Persistence and crash recovery remain **UNPROVEN**; no on-media format change is proposed.

## 13. Minimum additional evidence before any future activation

1. Exact runtime kernel build/config and crypto registry; actual source pool identity, tfm_name, codec/driver/profile, dictionary/parameters, and module lifetime.
2. A native producer-side capture at the validated xarray point, exact immutable byte copy, independently retained decoder lease, counted slot-incarnation reference, and swap-area ref.
3. Source-side pin/state and race evidence for swapin, invalidation, overwrite, pool switch, slot reuse, swapoff, and target teardown.
4. A single cross-owner commit protocol proving lower full completion + required flush before destination map publication and source retirement, with no dual-authority window, exactly one upper completion, and recoverable source on every pre-commit failure.
5. Native readback, GC relocation, overwrite, decoder close/drain, shmem eligibility, and actual deferred zsmalloc page-release attribution.
6. Separate physical accounting demonstrating actual lower/allocator block reduction with strict M<N, including tail holes and GC/abandoned extents. zs_free(), objcg charge, ZSWPWB, NRSWPOUT, compressed byte count, and shrinker isolated entries are not physical savings.
7. Only separately authorized native/physical phases can provide those observations. No Phase A authority or production experiment is inferred here.

## 14. Final disposition

The Round 143 preliminary finding is confirmed and the requested Round 144 source audit is complete. The decisive bug boundary is unchanged: ordinary zswap erases/frees its compressed entry before lower BIO completion. The earliest safe capture point is after the locked swapcache folio and exact xarray pointer check, before decompression and xarray retirement. A correct transfer needs immutable copied bytes, an independent decoder lease, a counted slot/area lease, and a cross-owner commit that publishes only after definitive lower success while preserving the source on failure.

The typed-original implementation currently exists only as disabled/test-only source and is not linked into the production DM module. The production DM origin marker is only provenance on a normal full-page BIO. Runtime codec coverage is broader than the two currently imported profiles, and exact runtime algorithm/driver identity is not available in this source-only environment.

No production or on-media changes; no native or physical tests; no physical allocation credit. Local checkout remains BLOCKED by DNS; all local tests and builds are NOT_RUN. Agent 1 retains exclusive remote-main integration authority.

AUTH=0; Phase A BLOCKED; observation UNKNOWN; persistence UNPROVEN; ORDINARY; production experiments OFF; native/physical NO_GO.


## 15. Continued qualification — local source recovery and actual rootless tests

This section supersedes the initial local-checkout and NOT_RUN disposition in sections 2 and 14. Initial source audit candidate a6125f285bde5cb9c885f66137d24347283d81de is retained as historical evidence. Direct Git DNS still fails (exit 128); authorized frozen workflow-artifact transfer now succeeds. The full engineering checkout is still BLOCKED; scoped tests below actually ran. No other agent's local checkout or pending CI was used.

### Verified transport and local scope

- Swapz manifest artifact 15445801444, workflow run 46560480336: exact manifest ZIP SHA-256 3fa1f2a502f62bda62496c08ff31dfb80f305ee1f3ae0b4b2c5d186ccf54082f. All 16 ordered chunk members, ZIP CRC, declared sizes and SHA-256 verified. Reassembled 254101159 bytes, SHA-256 479d92da94e58e81affefdbfe743c483e7537a4af97d39805c5034b0968f6b11. Strict index-pack and full strict fsck exit 0. Local main is the frozen base d2f4d994a306cd4190c8f3dd9be4f9a1e5f00f05 / tree 8092d3acd1e7c36c23ba2b4bb75da6a46f4f68d6. Target commit object is absent; git cat-file -t e5c724e63b53c69ca877535eef9344edc0a0e4dd exits 128.
- Linux manifest artifact 15272669102, workflow run 46170807374: manifest ZIP SHA-256 cdd57dc7e55312c00f0b06859dde464e0227d8b457744a3c3f7baedefd3ff4e9. All 18 ordered chunks verified using the same checks. Reassembled 300837789 bytes, SHA-256 4fc2d4dd45fb0a95f95a1b39c8c005b60fc6b1c98fb0d177365a74d42cdf55c5. Initial strict index-pack failed exit 128 (missing parent 9d3475065167197742b0882aff21cf8e78393277). Installed the exact manifest-declared shallow boundary before retry; strict index-pack and full strict fsck then exited 0. Exact HEAD c339f4010dea8b0d754f84ace70cd1b089878ef8 / tree 7494ea078a05b0b824c3f263260e45c1f78bcfd3, 97310 tracked entries, 102990 packed objects. Sparse working tree contains the required original MM, crypto and DM files; 12 manifest source sizes and SHA-256 values independently verified. No Linux build or source modification. Failed initial index-pack left one temporary pack in object storage; this was not used as an indexed object and is not a successful transport receipt.
- GitHub immutable comparison d2f4d994..e5c724e63: ahead 30, behind 0, 69 changed paths, zero under src/kernel, zero changes to the R047/R048/R049/R085/R095/R096/R129 fixture and helper implementations exercised below (the complete changed non-doc list is recorded in JSON). The local kernel subtree is c2d5e5ecde65ae73c75d8e1d55d17fe5961f939f. No claim of full target materialization, target HEAD, integrated standards/policy enforcement, 185-test suite, replay timing, or full target fsck.
- Tests ran as UID 1000 in the restored local swapz main and pinned Linux source, with private temporary evidence. GCC 14.2.0, Clang 17.0.0, Python 3.13.5, x86_64, observed shell affinity CPUs 0-4 and cgroup cpu.max 400000/100000. These are host characteristics, not performance measurements. No workload corpus or physical measurement; existing deterministic fixture inputs only. Both source worktrees were clean after completed tests. GITHUB_SHA passed to historical rootless harnesses is the actual local base SHA, not the missing engineering target.

### Actual execution receipts

| Command (from restored swapz main; Linux sibling ../linux) | Outcome |
|---|---|
| python3 -B tests/tools/round047-original-slot-incarnation-source-audit.py --linux-root ../linux --self-test | exit 0; 2/2 tests, 18 source-hostile mutations rejected; NO_TRANSFERABLE_SLOT_LEASE=TRUE |
| python3 -B tests/tools/round048-dm-live-table-source-audit.py --kernel-root ../linux | exit 0; 18 source-hostile mutations plus fake-export rejection; no retained external table export |
| python3 -B tests/tools/round049-dm-target-owned-intake-audit.py --kernel-root ../linux | exit 0; 26 source-hostile mutations rejected; original source-to-current-DM owner not acquired |
| python3 -B tests/tools/round080-original-lzo1x-independent-decoder-verify.py --linux-root ../linux --json ../round080-results.json | exit 1, historical product blob mismatch (expected 0d888fe4c74115ab2388f1df1dc0b86ae4b9b6c6 for zswap-import-codec.h, actual current 5620e090815943407e863fd8888e390f1cd00c2f). Refusal retained, no pin bypass. |
| GITHUB_SHA=d2f4d994a306cd4190c8f3dd9be4f9a1e5f00f05 python3 -B tests/tools/round095-decoder-shared-lifetime-verify.py --linux-root ../linux --evidence-dir ../r095 | exit 0, PASS_ACTUAL_SHARED_PROVIDER_LIFETIME_HOST_ONLY. GCC and Clang C23 each passed, 5/5 compiled/executed semantic mutants each: copy_count, epoch_match, burned_session, entrant_fence, close_preflight. |
| GITHUB_SHA=d2f4d994a306cd4190c8f3dd9be4f9a1e5f00f05 python3 -B tests/tools/round085-original-decode-verify.py --linux-root ../linux --evidence-dir ../r085 | outer execution interruption at 20 seconds during Clang mutant 10/19; no full result claimed. |
| Same R085 command, fresh evidence directory ../r085-complete | exit 0, PASS_STAGED_HOST_ONLY_THREE_HISTORICAL_CLANG_FAILURES. Both compilers baseline PASS; 19 compiled/executed/semantic-killed mutants per compiler, 38 total. Exact existing historical controls retained; current-source qualification. Only the outer tool execution allowance changed, no test timeout or watchdog changed. |
| GITHUB_SHA=d2f4d994a306cd4190c8f3dd9be4f9a1e5f00f05 python3 -B tests/tools/round096-shared-storage-gated-decoder-verify.py ../linux ../r096 | exit 1, invalid actual push before. Historical push-binding preflight not bypassed; no C qualification claimed. |
| python3 -B tests/tools/round129-packed-authority-verify.py --self-test | 27 verifier controls PASS, not C qualification. |
| python3 -B tests/tools/round129-packed-authority-verify.py | outer tool interrupted at 60 seconds; GCC baseline 8549 packed checks, 66 bounds checks, 132 transitions checks, RAW guard-off and first semantic mutation passed; remaining mutant/Clang qualification INCOMPLETE. No overall PASS. No child process remained at final check. |

Evidence digests (local bytes, not native evidence): R095 results.json SHA-256 f9443a58883044d2e566bd27f56546c490e2481a99e7cfc88d24bf51397db801; completed R085 combined log SHA-256 378eb4c9a3ae7548bc720c1c40d0f817751ced73002e1b45c9467e7ebdd8245c; interrupted packed log SHA-256 6c6109ca1e4321c7ac4eb2804504ae688258f0d202265e10844c6e13a7f08fc2; R096 refusal log SHA-256 ecb28df37f318a0cc7fc39bdf8e70226574ef8ba8b5b750dc1ba5fb4f36b3bae. Raw logs remain in the local temporary workspace; these hashes bind the observed receipts, not a promise of remote log storage.

### Source-audit precision corrections and explicit design gates

- Section 4's GFP restriction is implemented in zswap_shrinker_count(), not an independent GFP test in zswap_shrinker_scan(). The scan callback separately checks shrinker enable and hierarchical writeback permission. The per-cgroup/global worker is a distinct native path, not a new swapz selector. Do not infer actual free pages from the LRU walker return.
- The decoder-owner C implementation has host/kernel conditional implementations, rather than its entire translation unit being macro-gated. It is excluded by the current production object list. The original-storage/bridge/shared-storage paths are independently test-gated. Neither a successful host compile nor a source gate constitutes activation.
- The safe synchronous source inspection point is after native folio/xarray validation. It is not a proof that acquiring a new provider, copying, or hashing is safe under every MM lock. A bounded candidate requires preallocated staging, already prepared provider references or fail-fast admission, source-view lifetime, and a validated lock order. Pool_idx and pool name alone cannot establish the concrete emitting crypto driver. Per-CPU crypto context identity and concrete bitstream compatibility must be proven at source; a retained decoder must own its actual provider/module lifetime and usable workspace, not merely a numeric tag. These are prerequisites, not new ABI fields enabled by this report.
- Keep the source available through successful lower completion and the serialized commit. The proposed counted slot lease is a separate lifetime from swap-area reference and source generation. It must be joined/cancelled before native swapoff's try_to_unuse loop can be blocked by the extra slot count, not merely before the later percpu_ref drain. Do not hold the folio lock across lower I/O; define cancellation or read precedence for a raced swapin, and revalidate generation after the sleepable phase. An extra count cannot simply be installed and forgotten. No current native transfer lease is proven.
- Map visibility is not a substitute for logical authority. An internal prepared destination may exist before handoff, but it must not become a readable current mapping of the wrong source generation. A future commit needs one linearization point governing ordinary reads, typed reads, overwrite/invalidation and completion, with source kept recoverable before that point. If an unexpected invariant fails after lower submission, fence the transfer rather than silently switch to ordinary fallback; never issue a second ACK. Native failure redirty is ordinary recovery, not preservation of original compressed bytes.
- The read contract distinguishes layouts: dedicated original extent verifies zero suffix; packed original extent verifies the stored member range/CRC and deterministic zero prefix with authoritative range identity. Packed relocation currently returns -EOPNOTSUPP in shared storage. Dedicated COW relocation is the supported test model; no live GC implementation or general packed relocation is proven. Retain record pins through scratch decode and publication to the caller.
- A one-record typed extent consumes one 4096-byte physical allocation: M=N=1 even if compressed payload is only 91 or 110 bytes. It must not be credited as a storage saving. A packed record group can theoretically have M<N, but the dormant packed model limits geometry and rejects reuse/GC sidecars; the baseline RAM test is not evidence of real allocator-tail-aware savings. Physical M<N and disjoint actual zsmalloc RAM-page release remain separately unmeasured. A preflight decline stays on native ordinary writeback, with no competing shrinker.
- Offline evidence now covers current dormant decoder validation/lifetime, source slot/table/clone/GC/dtr boundary refusal, and partial RAM packed map tests. Native proof is still required for source capture under real MM serialization, actual per-entry provider compatibility, cancellation/teardown, lower endio and atomic authority publication, real swapin and GC, allocator-page attribution, and recovery. No physical or native authorization was acquired.

### Revised disposition

REPORT_READY for the source audit and the newly completed scoped rootless host results. Full engineering checkout, complete packed mutant qualification, integrated source-contract/replay and native/physical qualification remain BLOCKED or NOT_RUN. The current source commit contains the disabled typed paths; no production code, on-media layout, SWAPSPACE2, watchdog or activation change was made. This superseding evidence-only candidate changes exactly the two Agent 4 report files and moves no remote ref. Agent 1 retains integration authority.
