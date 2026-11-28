#!/usr/bin/env python3
"""Compile the actual changed MM functions; model external kernel/recorder calls only.

Run against the verified R111 staged Linux tree with the R120 patch applied.
Host-only checks: no kernel link, native execution or device access.
"""
import pathlib
import re
import subprocess
import sys
import tempfile

linux = pathlib.Path(sys.argv[1])
source = (linux / 'mm/zswap.c').read_text()
terminal = (linux / 'mm/swapz-trial-terminal.inc').read_text()


def extract(source, start, end):
    begin = source.index(start)
    return source[begin:source.index(end, begin)]


identity = extract(source, 'struct swapz_mm_ordinary_identity {', '\n#endif')
entry = extract(source, 'struct zswap_entry {', '\n\n/*')
helpers = extract(source, 'static bool swapz_mm_ordinary_slot(', '\n#endif\n\nstatic bool swapz_mm_eligible(')
functions = ''.join(extract(source, a, b) for a, b in (
    ('static int zswap_writeback_entry(', '\n/*********************************'),
    ('static enum lru_status shrink_memcg_cb(', '\nstatic unsigned long zswap_shrinker_scan'),
    ('static bool zswap_store_page(', '\nbool zswap_store('),
    ('int zswap_load(', '\nint zswap_swapon('),
))
offline = extract(terminal, 'void swapz_mm_trial_area_offline(', '\n/* Only the successful native swapoff')
# Exact guard-off source comparison with the R111 staged index. All other
# preprocessor branches are preserved, including the original typed path.
def guard_off(text):
    stack = []
    keep = True
    output = []
    for line in text.splitlines():
        if line.startswith('#if'):
            selected = line == '#ifdef SWAPZ_ROUND120_ORDINARY_FACTS_TEST'
            stack.append((selected, keep))
            if selected:
                keep = False
                continue
        elif line.startswith('#else') and stack[-1][0]:
            keep = stack[-1][1]
            continue
        elif line.startswith('#endif'):
            selected, previous = stack.pop()
            if selected:
                keep = previous
                continue
        if keep:
            output.append(line)
    assert not stack
    return re.sub(r'\s+', '', '\n'.join(output))


for name, patched in (('mm/zswap.c', source), ('mm/swapz-trial-terminal.inc', terminal)):
    original = subprocess.check_output(['git', '-C', str(linux), 'show', ':'+name], text=True)
    assert guard_off(patched) == re.sub(r'\s+', '', original), name
print('guard-off source equality: both native files')

# Guard source-only invariants in the actual staged code, not model copies.
assert functions.index('selected = entry->ordinary;') < functions.index('spin_unlock(&l->lock);')
assert functions.index('zswap_decompress(entry, folio)') < functions.index('SWAPZ_ORD_FACT_EVICT_SELECTED') < functions.index('xa_erase(tree, offset)')
store = functions[functions.index('static bool zswap_store_page('):]
assert store.index('old = xa_store(') < store.index('SWAPZ_ORD_FACT_STORED') < store.index('zswap_lru_add(entry)')
assert offline.index('spin_unlock_irqrestore') < offline.index('swapz_ordinary_facts_invalidate()')

prefix = r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stddef.h>
#include <errno.h>
#include <string.h>
#include <stdio.h>
typedef uint64_t u64, sector_t;
typedef uint32_t u32;
typedef uint8_t u8;
typedef unsigned long pgoff_t;
typedef struct { unsigned long val; } swp_entry_t;
#define PAGE_SIZE 4096
#define MAX_SWAPFILES 4
#define U32_MAX UINT32_MAX
#define GFP_KERNEL 0
#define BIT(x) (1U << (x))
#define NO_INTERLEAVE_INDEX 0
#define ZSWPWB 0
#define ZSWPIN 0
#define container_of(p,t,m) ((t *)((char *)(p)-offsetof(t,m)))
#define WARN_ONCE(c,...) assert(!(c))
#define WARN_ON_ONCE(c) (c)
#define VM_WARN_ON_ONCE(c) assert(!(c))
#define IS_ERR(p) ((void *)(p)==(void *)-1)
#define IS_ERR_OR_NULL(p) (!(p)||IS_ERR(p))
#define PTR_ERR(p) (-EEXIST)
#define xa_is_err(p) IS_ERR(p)
#define xa_err(p) (-ENOMEM)
#define INIT_LIST_HEAD(p) ((void)(p))
#define atomic_long_inc(p) (++*(p))
#define atomic64_read(p) (*(p))
#define atomic64_set(p,v) (*(p)=(v))
#define rcu_dereference(p) (p)
#define rcu_access_pointer(p) (p)
#define rcu_assign_pointer(p,v) ((p)=(v))
#define spin_lock_irqsave(p,f) ((void)(p),(f)=0)
#define spin_unlock_irqrestore(p,f) ((void)(p),(void)(f))
struct list_head { int unused; };
struct list_lru_one { struct list_head list; int lock; };
struct obj_cgroup { int unused; };
struct zswap_pool { u8 idx; int zs_pool; };
struct block_device { bool partition; };
struct folio { swp_entry_t swap; bool locked, cache; unsigned order; sector_t sector; };
struct swap_info_struct { const int *ops; struct block_device *bdev; };
struct swapz_mm_trial_scope { struct block_device *bdev; u64 identity, target_epoch, area_epoch; sector_t first_sector, sector_count; u32 swap_type; };
#include "native-ordinary-facts.h"
static swp_entry_t swp_entry(unsigned type, pgoff_t offset) { return (swp_entry_t){offset*MAX_SWAPFILES+type}; }
static unsigned swp_type(swp_entry_t s) { return s.val%MAX_SWAPFILES; }
static pgoff_t swp_offset(swp_entry_t s) { return s.val/MAX_SWAPFILES; }
static struct block_device device;
static const int swap_bdev_ops;
static struct swap_info_struct info = {&swap_bdev_ops,&device};
static struct swapz_mm_trial_scope swapz_mm_scope_storage;
static const struct swapz_mm_trial_scope *swapz_mm_scope,*swapz_mm_capture_scope;
static u64 swapz_mm_area_epochs[MAX_SWAPFILES];
static int swapz_mm_terminal_gate;
static bool swapz_mm_area_invalidated;
static bool active, refusal, bad_decode, bad_compress, bad_alloc, bad_xa, hot, stale, aba;
static unsigned loss, records, mints, rcu_depth, freed, writes, submits, lru_added, decoded;
static u64 next_token;
static unsigned mint_fail;
static struct swapz_ordinary_fact facts[32];
bool swapz_ordinary_facts_active(void) { return active; }
u64 swapz_ordinary_facts_mint(void) { ++mints; return mints==mint_fail?0:++next_token; }
void swapz_ordinary_facts_invalidate(void) { if(active) ++loss; }
static void rcu_read_lock(void) { ++rcu_depth; }
static void rcu_read_unlock(void) { assert(rcu_depth); --rcu_depth; }
static bool folio_test_locked(struct folio *f) { return f->locked; }
static bool folio_test_swapcache(struct folio *f) { return f->cache; }
static unsigned folio_order(struct folio *f) { return f->order; }
static bool folio_test_large(struct folio *f) { return f->order!=0; }
static unsigned folio_nr_pages(struct folio *f) { return 1U<<f->order; }
static sector_t swap_folio_sector(struct folio *f) { return f->sector; }
static bool bdev_is_partition(struct block_device *d) { return d->partition; }
static struct swap_info_struct *__swap_entry_to_info(swp_entry_t s) { (void)s; return &info; }
'''
model = r'''
static struct zswap_entry entries[2];
struct xarray { struct zswap_entry *entry; };
static struct xarray tree;
static struct folio folio;
static struct zswap_pool pool;
static int zswap_reject_kmemcache_fail, zswap_reject_alloc_fail, zswap_stored_pages, zswap_stored_incompressible_pages, zswap_reject_reclaim_fail, zswap_written_back_pages;
bool swapz_ordinary_facts_append(const struct swapz_ordinary_fact *f,const void *p,size_t n) {
    assert(rcu_depth && !p && !n && tree.entry && !f->operation && !f->map_generation && !f->status);
    if(refusal) return false;
    assert(records<32);
    if(f->stage==SWAPZ_ORD_FACT_STORED) assert(lru_added==writes);
    else assert(decoded>writes && writes==submits);
    facts[records++]=*f; return true;
}
static struct zswap_entry *zswap_entry_cache_alloc(int g,int nid) { (void)g;(void)nid; return bad_alloc?NULL:&entries[tree.entry==entries]; }
static void zswap_entry_cache_free(struct zswap_entry *e) { (void)e; ++freed; }
static void zswap_entry_free(struct zswap_entry *e) { assert(e); ++freed; }
static bool zswap_compress(struct folio *f,long i,struct zswap_entry *e,struct zswap_pool *p) { (void)f;(void)i;(void)p; e->length=PAGE_SIZE; return !bad_compress; }
static bool zswap_decompress(struct zswap_entry *e,struct folio *f) { assert(e==tree.entry);(void)f;++decoded;return !bad_decode; }
static struct xarray *swap_zswap_tree(swp_entry_t s) { (void)s; return &tree; }
static struct xarray *zswap_tree(int t,pgoff_t o) { (void)t;(void)o; return &tree; }
static struct zswap_entry *xa_store(struct xarray *x,pgoff_t o,struct zswap_entry *e,int g) { (void)o;(void)g;if(bad_xa)return (void *)-1;struct zswap_entry *old=x->entry;x->entry=e;return old; }
static struct zswap_entry *xa_load(struct xarray *x,pgoff_t o) { (void)o;return x->entry; }
static struct zswap_entry *xa_erase(struct xarray *x,pgoff_t o) { (void)o;struct zswap_entry *old=x->entry;x->entry=NULL;return old; }
static bool xa_empty(struct xarray *x) { return !x->entry; }
static swp_entry_t folio_swap_entry(struct folio *f,long i) { return swp_entry(swp_type(f->swap),swp_offset(f->swap)+i); }
#define folio_nid(f) 0
#define zswap_pool_get(p) ((void)(p))
#define obj_cgroup_get(o) ((void)(o))
#define obj_cgroup_charge_zswap(o,l) ((void)(o),(void)(l))
#define zs_free(p,h) ((void)(p),(void)(h))
#define count_vm_event(e) ((void)(e))
#define count_objcg_events(o,e,n) ((void)(o),(void)(e),(void)(n))
#define folio_clear_active(f) ((void)(f))
#define folio_mark_uptodate(f) ((void)(f))
#define folio_set_dropbehind(f) ((void)(f))
#define folio_mark_dirty(f) ((void)(f))
#define folio_put(f) ((void)(f))
#define folio_unlock(f) ((f)->locked=false)
#define swap_cache_del_folio(f) ((void)(f))
#define put_swap_device(s) ((void)(s))
#define get_task_policy(c) NULL
#define zswap_never_enabled() false
#define zswap_is_present(s,n) ((void)(s),(void)(n),false)
#define list_move_tail(i,l) ((void)(i),(void)(l))
static void zswap_lru_add(struct zswap_entry *e) { assert(e==tree.entry);++lru_added; }
static struct swap_info_struct *get_swap_device(swp_entry_t s) { (void)s;return &info; }
static struct folio *__swap_cache_alloc_folio(swp_entry_t s,int g,unsigned b,void *n,void *m,int i) { (void)s;(void)g;(void)b;(void)n;(void)m;(void)i;return hot?(void *)-1:&folio; }
static void spin_unlock(int *lock) { (void)lock;if(stale)tree.entry=&entries[1];
#ifdef SWAPZ_ROUND120_ORDINARY_FACTS_TEST
    if(aba)++tree.entry->ordinary.cookie;
#endif
}
struct swap_io_ctx { int dummy; };
struct mempolicy;
static void __swap_writeout(struct swap_io_ctx *c,struct folio *f) { (void)c;(void)f;assert(!tree.entry && freed);++writes; }
static void swap_write_submit(struct swap_io_ctx *c) { (void)c;assert(writes);++submits; }
enum lru_status { LRU_REMOVED_RETRY,LRU_ROTATE,LRU_RETRY,LRU_STOP };
'''
checks = r'''
static void reset(void) {
    memset(entries,0,sizeof entries);tree.entry=NULL;
    folio=(struct folio){swp_entry(1,2),true,true,0,16};
    swapz_mm_scope_storage=(struct swapz_mm_trial_scope){&device,5,6,7,16,128,1};
    swapz_mm_scope=swapz_mm_capture_scope=&swapz_mm_scope_storage;swapz_mm_area_epochs[1]=7;
    active=true;refusal=bad_decode=bad_compress=bad_alloc=bad_xa=hot=stale=aba=false;
    loss=records=mints=rcu_depth=freed=writes=submits=lru_added=decoded=mint_fail=0;next_token=0;
    swapz_mm_area_invalidated=false;device.partition=false;
}
static bool store(void) { return zswap_store_page(&folio,0,NULL,&pool); }
static enum lru_status select_entry(void) { struct list_lru_one l={};bool hit=false; assert(shrink_memcg_cb(&tree.entry->lru,&l,&hit)==LRU_ROTATE);return shrink_memcg_cb(&tree.entry->lru,&l,&hit); }
#define CASE(name) do { ++cases; puts(name); } while(0)
int main(void) {
    unsigned cases=0;
    reset();assert(store());assert(select_entry()==LRU_REMOVED_RETRY && writes==1 && submits==1 && freed==1 && !rcu_depth);
#ifdef SWAPZ_ROUND120_ORDINARY_FACTS_TEST
    assert(records==2 && !loss && facts[0].stage==1 && facts[1].stage==2 && facts[0].store==facts[1].store && facts[0].cookie==facts[1].cookie && facts[0].generation==facts[1].generation && facts[0].slot==2 && facts[0].target==6 && facts[0].area_epoch==7 && facts[0].logical_bytes==4096);
    CASE("native store and natural selection");
    reset();bad_compress=true;assert(!store() && !records && loss && !mints && freed==1);CASE("compress failure");
    reset();bad_alloc=true;assert(!store() && !records && loss && !mints);CASE("allocation failure");
    reset();bad_xa=true;assert(!store() && !records && loss && !mints && freed==1);CASE("XArray failure");
    reset();assert(store());assert(store() && records==1 && loss && mints==2 && !tree.entry->ordinary.cookie);CASE("replacement");
    reset();assert(store());stale=true;assert(select_entry()==LRU_RETRY && loss && records==1 && !writes && !decoded);CASE("stale XArray");
    reset();assert(store());aba=true;assert(select_entry()==LRU_REMOVED_RETRY && loss && records==1 && writes==1 && freed==1);CASE("same-address ABA");
    reset();assert(store());bad_decode=true;assert(select_entry()==LRU_RETRY && loss && records==1 && !writes);CASE("decode failure");
    reset();assert(store());hot=true;assert(select_entry()==LRU_STOP && loss && records==1 && !writes);CASE("hot swapcache");
    reset();mint_fail=1;assert(store() && !records && loss && !tree.entry->ordinary.cookie);assert(select_entry()==LRU_REMOVED_RETRY && writes==1);CASE("zero store mint");
    reset();mint_fail=2;assert(store() && !records && loss && !tree.entry->ordinary.cookie);CASE("zero cookie mint");
    reset();next_token=UINT32_MAX;assert(store() && !records && loss && mints==1);CASE("generation overflow");
    reset();refusal=true;assert(store() && !records && loss && !tree.entry->ordinary.cookie);assert(select_entry()==LRU_REMOVED_RETRY && writes==1);CASE("append refusal preserves progress");
    reset();assert(store());refusal=true;assert(select_entry()==LRU_REMOVED_RETRY && records==1 && loss && writes==1 && freed==1);CASE("selection refusal preserves progress");
    reset();folio.order=1;assert(store() && !records && loss && !mints);CASE("multi-page refusal");
    reset();folio.sector=17;assert(store() && !records && loss);CASE("bad geometry");
    reset();swapz_mm_scope=NULL;assert(store() && !records && loss);CASE("missing scope");
    reset();folio.swap=swp_entry(1,18);folio.sector=144;assert(store() && !records && !loss && !mints);CASE("outside range");
    reset();assert(store());swapz_mm_area_epochs[1]=8;assert(select_entry()==LRU_REMOVED_RETRY && records==1 && loss && writes==1);CASE("epoch reuse");
    reset();assert(store());assert(zswap_load(&folio)==0 && records==1 && loss && freed==1 && !writes);CASE("load retirement");
    reset();assert(store());zswap_invalidate(1,2,1);assert(records==1 && loss && freed==1 && !writes);CASE("invalidation retirement");
    reset();assert(store());swapz_mm_trial_area_offline(1);assert(loss && !swapz_mm_area_epochs[1] && !swapz_mm_capture_scope);CASE("actual offline hook");
    reset();for(unsigned i=0;i<16;++i) { folio.swap=swp_entry(1,2+i);folio.sector=16+8*i;assert(store());assert(select_entry()==LRU_REMOVED_RETRY);assert(facts[2*i].store==2*i+1 && facts[2*i+1].cookie==2*i+2 && !tree.entry); } assert(records==32 && freed==16 && writes==16 && submits==16 && !loss && !rcu_depth);CASE("bounded 16-slot lifetime and nonreused tokens");
    reset();active=false;assert(store() && !mints && !records && !loss);assert(select_entry()==LRU_REMOVED_RETRY && writes==1 && !records && !loss);CASE("inactive native progress");
#else
    assert(!records && !mints && !loss);CASE("guard-off native progress");
    reset();bad_xa=true;assert(!store() && !records && !mints && !loss && freed==1);CASE("guard-off store failure");
    reset();assert(store());bad_decode=true;assert(select_entry()==LRU_RETRY && !writes && !records);CASE("guard-off decode failure");
#endif
    printf("%u host cases passed\n",cases);return 0;
}
'''
# Exact independent declaration reference from R120 ordinary-facts-contract.md.
contract = r'''
/* Linux types; only in explicit development guard. */
enum swapz_ordinary_fact_stage {
    SWAPZ_ORD_FACT_STORED = 1,
    SWAPZ_ORD_FACT_EVICT_SELECTED,
    SWAPZ_ORD_FACT_MAP_PUBLISHED,
    SWAPZ_ORD_FACT_WRITE_COMPLETE,
    SWAPZ_ORD_FACT_READ_COMPLETE
};
struct swapz_ordinary_fact {
    u64 area_epoch, target, slot, store, cookie, operation, map_generation;
    u32 swap_type, generation, stage, status, logical_bytes;
};
bool swapz_ordinary_facts_active(void);
u64 swapz_ordinary_facts_mint(void);
bool swapz_ordinary_facts_append(const struct swapz_ordinary_fact *fact,
                                const void *page, size_t length);
void swapz_ordinary_facts_invalidate(void);
'''
with tempfile.TemporaryDirectory() as tmp:
    root = pathlib.Path(tmp)
    (root / "native-ordinary-facts.h").write_text(contract)
    for enabled in (True, False):
        c = root / 'actual.c'
        c.write_text(prefix + '\n#ifdef SWAPZ_ROUND120_ORDINARY_FACTS_TEST\n' + identity + '\n#endif\n' + entry + model + '\n#ifdef SWAPZ_ROUND120_ORDINARY_FACTS_TEST\n' + helpers + '\n#endif\n' + functions + offline + checks)
        cmd = ['gcc', '-std=gnu2x', '-Wall', '-Wextra', '-Werror', '-Wno-unused-function', '-Wno-unused-variable', '-fsanitize=undefined', '-fno-sanitize-recover=all', '-o', str(root/'actual'), str(c)]
        if enabled:
            cmd.insert(1, '-DSWAPZ_ROUND120_ORDINARY_FACTS_TEST')
        subprocess.run(cmd, check=True)
        subprocess.run([str(root/'actual')], check=True)
