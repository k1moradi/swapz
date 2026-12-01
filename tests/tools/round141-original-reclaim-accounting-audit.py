#!/usr/bin/env python3
"""Pinned source-only distinction: eviction, I/O completion and allocator release."""
from __future__ import annotations

import argparse
import hashlib
from pathlib import Path
import runpy
import sys

PRIOR = runpy.run_path(str(Path(__file__).with_name(
    "round047-original-slot-incarnation-source-audit.py")),
    run_name="round047_source_import")
SourceError = PRIOR["OriginalSlotAuditError"]
function_body = PRIOR["function_body"]
in_order = PRIOR["in_order"]
EXTRA_BLOBS = {
    "mm/memcontrol.c": "a05d9a8baa1b6bb9f9d95397543105f781a9f205",
    "mm/list_lru.c": "d1d256822ccc73af59ee5309da5873a3ec8838ae",
    "mm/zsmalloc.c": "7ef80e0da6267661cea4d48a4a615444724782e7",
}

# Only additional accounting boundaries; R047/R048 cover the slot, erase,
# ordinary BIO and completion ownership chain. Each mutation removes one
# actual source anchor, then runs the same function-scoped audit without hashes.
BOUNDARIES = (
    ("mm/zswap.c", "static enum lru_status shrink_memcg_cb(",
     "submission_not_durable", (
         "enum lru_status ret = LRU_REMOVED_RETRY;",
         "spin_unlock(&l->lock);",
         "writeback_result = zswap_writeback_entry(entry, swpentry);",
         "if (writeback_result) {", "ret = LRU_RETRY;",
         "} else {\n\t\tzswap_written_back_pages++;", "return ret;")),
    ("mm/list_lru.c", "__list_lru_walk_one(struct list_lru *lru,",
     "isolated_items_not_pages", (
         "ret = isolate(item, l, cb_arg);", "case LRU_REMOVED_RETRY:",
         "case LRU_REMOVED:", "isolated++;",
         "atomic_long_dec(&nlru->nr_items);", "out:\n\treturn isolated;")),
    ("mm/zsmalloc.c", "void zs_free(struct zs_pool *pool, unsigned long handle)",
     "object_free_not_page_release", (
         "obj_class_get_and_lock(pool, handle, &obj, &zspage, &class);",
         "class_stat_sub(class, ZS_OBJS_INUSE, 1);",
         "obj_free(class->size, obj);", "fullness = fix_fullness_group(class, zspage);",
         "if (fullness == ZS_INUSE_RATIO_0) {", "if (trylock_zspage(zspage)) {",
         "zspage_to_free = zspage;", "} else {\n\t\t\tkick_deferred_free(pool);",
         "spin_unlock(&class->lock);", "if (zspage_to_free) {",
         "__free_zspage_lockless(zspage_to_free);",
         "atomic_long_sub(class->pages_per_zspage, &pool->pages_allocated);",
         "cache_free_handle(handle);")),
    ("mm/zsmalloc.c", "static void async_free_zspage(struct work_struct *work)",
     "deferred_release", (
         "list_splice_init(&class->fullness_list[ZS_INUSE_RATIO_0],",
         "lock_zspage(zspage);", "__free_zspage(pool, class, zspage);")),
    ("mm/zsmalloc.c", "static void __free_zspage(struct zs_pool *pool,",
     "deferred_allocator_delta", (
         "assert_spin_locked(&class->lock);", "__free_zspage_lockless(zspage);",
         "atomic_long_sub(class->pages_per_zspage, &pool->pages_allocated);")),
    ("mm/zsmalloc.c", "unsigned long zs_get_total_pages(struct zs_pool *pool)",
     "allocator_census", ("return atomic_long_read(&pool->pages_allocated);",)),
    ("mm/zswap.c", "unsigned long zswap_total_pages(void)",
     "pool_census_rcu", ("\n\trcu_read_lock();", "xa_for_each(&zswap_pools, id, pool)",
                         "total += zs_get_total_pages(pool->zs_pool);", "rcu_read_unlock();")),
    # MEMCG_ZSWAP_B is charged object length, not allocated zspage bytes.
    # The store/free paths and the exposed cgroup metric must agree on units.
    ("mm/zswap.c", "static bool zswap_store_page(",
     "entry_charge_length", ("obj_cgroup_get(objcg);",
                             "obj_cgroup_charge_zswap(objcg, entry->length);",
                             "atomic_long_inc(&zswap_stored_pages);")),
    ("mm/zswap.c", "static void zswap_entry_free(struct zswap_entry *entry)",
     "entry_uncharge_length", ("zs_free(pool->zs_pool, entry->handle);",
                               "obj_cgroup_uncharge_zswap(entry->objcg, entry->length);",
                               "atomic_long_dec(&zswap_stored_pages);")),
    ("mm/memcontrol.c", "void obj_cgroup_charge_zswap(struct obj_cgroup *objcg, size_t size)",
     "memcg_charge_bytes", ("obj_cgroup_charge(objcg, GFP_KERNEL, size)",
                          "memcg = obj_cgroup_memcg(objcg);",
                          "mod_memcg_state(memcg, MEMCG_ZSWAP_B, size);",
                          "mod_memcg_state(memcg, MEMCG_ZSWAPPED, 1);")),
    ("mm/memcontrol.c", "void obj_cgroup_uncharge_zswap(struct obj_cgroup *objcg, size_t size)",
     "memcg_uncharge_bytes", ("obj_cgroup_uncharge(objcg, size);",
                            "memcg = obj_cgroup_memcg(objcg);",
                            "mod_memcg_state(memcg, MEMCG_ZSWAP_B, -size);",
                            "mod_memcg_state(memcg, MEMCG_ZSWAPPED, -1);")),
    ("mm/memcontrol.c", "static u64 zswap_current_read(",
     "memcg_current_charge", ("mem_cgroup_flush_stats(memcg);",
                            "return memcg_page_state(memcg, MEMCG_ZSWAP_B);")),
    ("mm/zswap.c", "static unsigned long zswap_shrinker_count(",
     "shrinker_estimate_not_receipt", (
         "nr_backing = memcg_page_state(memcg, MEMCG_ZSWAP_B) >> PAGE_SHIFT;",
         "nr_stored = memcg_page_state(memcg, MEMCG_ZSWAPPED);",
         "nr_backing = zswap_total_pages();",
         "nr_stored = atomic_long_read(&zswap_stored_pages);",
         "nr_freeable = list_lru_shrink_count(&zswap_list_lru, sc);",
         "nr_disk_swapins_cur = atomic_long_read(nr_disk_swapins);",
         "nr_freeable -= nr_disk_swapins_cur - nr_remain;",
         "return mult_frac(nr_freeable, nr_backing, nr_stored);")),
    ("mm/zswap.c", "static int zswap_writeback_entry(struct zswap_entry *entry,",
     "vm_event_before_submission", ("count_vm_event(ZSWPWB);",
                                   "count_objcg_events(entry->objcg, ZSWPWB, 1);",
                                   "zswap_entry_free(entry);",
                                   "swap_write_submit(&ctx);\n\n\treturn 0;")),
    ("mm/page_io.c", "void swap_write_submit(struct swap_io_ctx *ctx)",
     "submit_count_not_completion", ("count_vm_events(NRSWPOUT, 1);",
                                    "ctx->sis->ops->submit_write(ctx);",
                                    "ctx->sio = NULL;", "ctx->sis = NULL;")),
    ("mm/page_io.c", "static void swap_write_end(struct swap_iocb *sio, bool failed)",
     "failed_completion_redirties", ("if (failed) {", "folio_mark_dirty(folio);",
                                      "folio_clear_reclaim(folio);", "folio_end_writeback(folio);")),
)


def audit(sources: dict[str, str]) -> None:
    for path, signature, label, tokens in BOUNDARIES:
        in_order(function_body(sources[path], signature), label, *tokens)


def load(root: Path) -> dict[str, str]:
    sources = PRIOR["load_original"](root)
    for name, expected in EXTRA_BLOBS.items():
        path = root / name
        if path.is_symlink() or not path.is_file() or not 0 < path.stat().st_size < 200_000:
            raise SourceError("missing_or_oversized_original:" + name)
        data = path.read_bytes()
        header = b"blob " + str(len(data)).encode("ascii") + b"\0"
        if hashlib.sha1(header + data).hexdigest() != expected:
            raise SourceError("wrong_original_blob:" + name)
        sources[name] = data.decode("utf-8")
    return sources


def hostile(sources: dict[str, str]) -> int:
    count = 0
    for path, signature, label, tokens in BOUNDARIES:
        body = function_body(sources[path], signature)
        for token in tokens:
            if body.count(token) != 1:
                raise SourceError("ambiguous_mutation:" + label + ":" + token)
            changed = dict(sources)
            changed[path] = sources[path].replace(body, body.replace(token, "/* omitted */", 1), 1)
            try:
                audit(changed)
            except SourceError as error:
                if not str(error).startswith("original_boundary:" + label + ":"):
                    raise
                count += 1
            else:
                raise SourceError("surviving_mutation:" + label + ":" + token)
    return count


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--linux-root", type=Path, required=True)
    arguments = parser.parse_args()
    try:
        sources = load(arguments.linux_root)
        audit(sources)
        count = hostile(sources)
    except (SourceError, OSError, UnicodeError) as error:
        print("ROUND141_RECLAIM_ACCOUNTING_FIRST_ERROR " + str(error).splitlines()[0][:240],
              file=sys.stderr)
        return 1
    print(f"PASS original_accounting_boundaries={len(BOUNDARIES)} hostile_source_mutants={count} "
          "SOURCE_ONLY AUTH=0 PHASE_A=BLOCKED actual_allocator_release=UNMEASURED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
