#!/usr/bin/env python3
"""Compile actual patched original functions, with modeled external MM primitives.
Usage: python3 -B SCRIPT PATCHED_ORIGINAL_LINUX_ROOT
Host-only; no kernel build, module load, pressure, or device operation.
"""
import pathlib
import re
import subprocess
import sys
import tempfile

root = pathlib.Path(sys.argv[1])
macro = 'SWAPZ_ROUND152_MM_FIXTURE'

def extract(source, start, end):
    begin = source.index(start)
    return source[begin:source.index(end, begin)]


def guard_off(source):
    result, stack, keep = [], [], True
    for line in source.splitlines():
        if line.startswith('#if'):
            matched = line == '#ifdef ' + macro
            stack.append((matched, keep))
            if matched:
                keep = False
                continue
        elif line.startswith('#else') and stack[-1][0]:
            keep = stack[-1][1]
            continue
        elif line.startswith('#endif'):
            matched, prior = stack.pop()
            if matched:
                keep = prior
                continue
        if keep:
            result.append(line)
    assert not stack
    return re.sub(r'\s+', '', '\n'.join(result))


# The index may already contain the staged successor (hosted --index apply).
# Compare against the exact frozen original objects, never the mutable index.
original_blobs = {
    'zswap': 'ae19e301fced7e357a4c7587dfdd6abb890b9163',
    'zsmalloc': '7ef80e0da6267661cea4d48a4a615444724782e7',
}
mm = {}
for name, original_blob in original_blobs.items():
    path = f'mm/{name}.c'
    mm[name] = (root / path).read_text()
    original = subprocess.check_output(
        ['git', '-C', str(root), 'cat-file', 'blob', original_blob], text=True)
    assert guard_off(mm[name]) == re.sub(r'\s+', '', original), path
print('guard-off token equality: 2/2', flush=True)

zs = mm['zsmalloc']
zswap = mm['zswap']
free_core = extract(zs, '#ifdef '+macro+'\nstatic inline int __free_zspage_lockless(', '\n/* Initialize a newly allocated zspage */')
allocator = extract(zs, 'unsigned long zs_malloc(', '\nstatic void obj_free(')
free_handle = extract(zs, '#ifdef '+macro+'\nvoid swapz_r152_zs_free(', '\nstatic void zs_object_copy(')
worker = extract(zs, 'static void async_free_zspage(', '\nstatic void kick_deferred_free(')
entry = extract(zswap, 'struct zswap_entry {', '\n\n/*')
entry_free = extract(zswap, '#ifdef '+macro+'\nstatic bool zswap_entry_free_selected(', '\n/*********************************')
writeback = extract(zswap, 'static int zswap_writeback_entry(', '\n/*********************************')
shrink = extract(zswap, 'static enum lru_status shrink_memcg_cb(', '\nstatic unsigned long zswap_shrinker_scan(')
store = extract(zswap, 'static bool zswap_store_page(', '\nbool zswap_store(')
assert zs.index('pool->r152_pool = swapz_r152_mint();') < zs.index('zs_register_shrinker(pool);', zs.index('struct zs_pool *zs_create_pool('))
assert shrink.index('selected = entry->r152_store;') < shrink.index('spin_unlock(&l->lock);')
assert writeback.index('zswap_decompress(entry, folio)') < writeback.index('swapz_r152_selected(') < writeback.index('retired = xa_erase(') < writeback.index('zswap_entry_free_selected(') < writeback.index('swapz_r152_retired(') < writeback.index('__swap_writeout(')
assert store.index('old = xa_store(') < store.index('swapz_r152_stored(') < store.index('zswap_lru_add(entry)')

prefix = r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stddef.h>
#include <stdio.h>
#include <string.h>
#include <errno.h>
typedef uint64_t u64;
typedef unsigned char u8;
typedef unsigned long pgoff_t;
typedef int gfp_t;
typedef struct { unsigned long val; } swp_entry_t;
#define PAGE_SIZE 4096
#define ZS_MAX_ALLOC_SIZE 4096
#define ZS_SIZE_CLASSES 2
#define ZS_INUSE_RATIO_0 0
#define ZS_OBJS_ALLOCATED 1
#define ZS_OBJS_INUSE 2
#define EXPORT_SYMBOL_GPL(x)
#define VM_BUG_ON(x) assert(!(x))
#define VM_BUG_ON_PAGE(x,p) do { (void)(p); assert(!(x)); } while (0)
#define ERR_PTR(x) ((void *)(intptr_t)(x))
#define IS_ERR(p) ((uintptr_t)(p) >= (uintptr_t)-4095)
#define IS_ERR_OR_NULL(p) (!(p) || IS_ERR(p))
#define unlikely(x) (x)
#define likely(x) (x)
#define container_of(p,t,m) ((t *)((char *)(p)-offsetof(t,m)))
#define atomic_long_add(n,p) (*(p)+=(n))
#define atomic_long_sub(n,p) (*(p)-=(n))
#define atomic_long_dec(p) (--*(p))
#define atomic_long_inc(p) (++*(p))
struct list_head { void *first; };
struct list_lru_one { struct list_head list; int lock; };
struct work_struct { int unused; };
struct zpdesc { struct zpdesc *next; bool locked, reset, put; };
struct zspage { u64 r152_chain; bool r152_migrated; unsigned inuse; int fullness; struct list_head list; struct zpdesc *first; struct size_class *class; bool dead; };
struct size_class { int index, size, pages_per_zspage, objs_per_zspage, lock; struct list_head fullness_list[1]; struct zspage *current; };
struct zs_pool { u64 r152_pool; long pages_allocated; struct size_class *size_class[ZS_SIZE_CLASSES]; struct work_struct free_work; };
struct event { u64 ordinal, pool, chain, store; unsigned pages, reason; unsigned long slot; };
static struct event events[64];
static unsigned event_count, loss, ref_puts, zone_decrements, handles_freed, entries_freed, writes, submits;
static u64 next_token;
static bool deny_lock, bad_decode, bad_xa, stale, aba;
static struct zs_pool allocator_pool;
static struct size_class classes[2];
static struct zspage chains[8];
static struct zpdesc pages[8][2];
static struct zspage *handles[16];
static unsigned next_chain, next_handle;
static u64 swapz_r152_mint(void) { assert(next_token < UINT64_MAX); return ++next_token; }
static void swapz_r152_loss(void) { ++loss; }
static void append(struct event e) { assert(event_count<64); e.ordinal=event_count+1; events[event_count++]=e; }
static void swapz_r152_backing(u64 pool,u64 chain,unsigned count,unsigned reason,u64 store) {
    assert(pool && chain && count && reason<=3);
    if(reason) {
        unsigned matches=0;
        for(unsigned i=0;i<event_count;i++) {
            if(events[i].pool==pool && events[i].chain==chain) {
                assert(events[i].reason==0 && events[i].pages==count);
                ++matches;
            }
        }
        assert(matches==1 && ref_puts==zone_decrements);
        assert(allocator_pool.pages_allocated>=0);
    } else assert(!store && allocator_pool.pages_allocated>0);
    append((struct event){.pool=pool,.chain=chain,.store=store,.pages=count,.reason=reason});
}
static void swapz_r152_stored(u64 store,unsigned long slot) { assert(store); append((struct event){.store=store,.slot=slot,.reason=4}); }
static void swapz_r152_selected(u64 store,unsigned long slot) { assert(store); append((struct event){.store=store,.slot=slot,.reason=5}); }
static void swapz_r152_retired(u64 store,unsigned long slot) { assert(store && entries_freed && !writes); append((struct event){.store=store,.slot=slot,.reason=6}); }
static void spin_lock(int *lock) { assert(!*lock);*lock=1; }
static void spin_unlock(int *lock) { assert(*lock);*lock=0; }
#define assert_spin_locked(p) assert(*(p))
#define list_empty(p) (!(p)->first)
#define class_stat_sub(c,k,n) do { (void)(c);(void)(k);(void)(n); } while(0)
#define class_stat_add(c,k,n) class_stat_sub(c,k,n)
static unsigned get_zspage_inuse(struct zspage *z) { return z->inuse; }
static struct zpdesc *get_first_zpdesc(struct zspage *z) { return z->first; }
static struct zpdesc *get_next_zpdesc(struct zpdesc *p) { return p->next; }
static bool zpdesc_is_locked(struct zpdesc *p) { return p->locked; }
#define zpdesc_page(p) (p)
static void reset_zpdesc(struct zpdesc *p) { assert(!p->reset);p->reset=true; }
static void zpdesc_unlock(struct zpdesc *p) { assert(p->locked);p->locked=false; }
static void zpdesc_dec_zone_page_state(struct zpdesc *p) { assert(p->reset && !p->locked); ++zone_decrements; }
static void zpdesc_put(struct zpdesc *p) { assert(p->reset && !p->locked && !p->put);p->put=true;++ref_puts; }
static void cache_free_zspage(struct zspage *z) { assert(!z->dead && !z->inuse);z->dead=true; }
static bool trylock_zspage(struct zspage *z) { if(deny_lock)return false;for(struct zpdesc *p=z->first;p;p=p->next)p->locked=true;return true; }
static void lock_zspage(struct zspage *z) { assert(trylock_zspage(z)); }
static void kick_deferred_free(struct zs_pool *p) { (void)p; }
static void remove_zspage(struct size_class *c,struct zspage *z) { assert(c->current==z);c->current=NULL; c->fullness_list[0].first=NULL;z->list.first=NULL; }
static unsigned long cache_alloc_handle(gfp_t g) { (void)g;assert(next_handle+1<16);return ++next_handle; }
static void cache_free_handle(unsigned long h) { assert(h && handles[h]);handles[h]=NULL;++handles_freed; }
static struct size_class *lookup_size_class(struct zs_pool *p,size_t size) { return p->size_class[size==4096?1:0]; }
static struct zspage *find_get_zspage(struct size_class *c) { return c->current && c->current->inuse<(unsigned)c->objs_per_zspage?c->current:NULL; }
static struct zspage *alloc_zspage(struct zs_pool *p,struct size_class *c,gfp_t g,int nid) {
    (void)p;(void)g;(void)nid;assert(!c->lock && next_chain<8);
    unsigned i=next_chain++;struct zspage *z=&chains[i];z->first=&pages[i][0];z->class=c;
    for(int j=0;j<c->pages_per_zspage-1;j++)pages[i][j].next=&pages[i][j+1];
    return z;
}
static void obj_malloc(struct zs_pool *p,struct zspage *z,unsigned long h) { (void)p;assert(z->class->lock);++z->inuse;handles[h]=z; }
static int get_fullness_group(struct size_class *c,struct zspage *z) { (void)c;return !!z->inuse; }
static int fix_fullness_group(struct size_class *c,struct zspage *z) { z->fullness=get_fullness_group(c,z);if(!z->inuse)c->fullness_list[0].first=z;return z->fullness; }
static void insert_zspage(struct size_class *c,struct zspage *z,int fg) { c->current=z;z->fullness=fg;z->list.first=z; }
#define SetZsPageMovable(p,z) do { (void)(p);(void)(z); } while(0)
static void obj_class_get_and_lock(struct zs_pool *p,unsigned long h,unsigned long *obj,struct zspage **z,struct size_class **c) { (void)p;assert(handles[h]);*z=handles[h];*c=(*z)->class;*obj=h;spin_lock(&(*c)->lock); }
static void obj_free(int size,unsigned long obj) { (void)size;assert(handles[obj]->inuse);--handles[obj]->inuse; }
static struct size_class *zspage_class(struct zs_pool *p,struct zspage *z) { (void)p;return z->class; }
#define LIST_HEAD(n) struct list_head n={0}
static void list_splice_init(struct list_head *from,struct list_head *to) { if(from->first){assert(!to->first);to->first=from->first;struct zspage *z=from->first;z->class->current=NULL;from->first=NULL;} }
#define list_for_each_entry_safe(z,tmp,head,member) for((z)=(head)->first,(tmp)=NULL;(z);(z)=(tmp))
#define list_del(p) ((p)->first=NULL)
struct obj_cgroup { int unused; };
struct zswap_pool { u8 idx; struct zs_pool *zs_pool; };
struct folio { swp_entry_t swap; bool locked; };
struct xarray;
struct swap_info_struct { int unused; };
struct swap_io_ctx { int unused; };
struct mempolicy;
#define GFP_KERNEL 0
#define BIT(x) (1U<<(x))
#define NO_INTERLEAVE_INDEX 0
#define ZSWPWB 0
#define WARN_ON_ONCE(x) (x)
#define WARN_ONCE(x,...) assert(!(x))
#define xa_is_err(p) IS_ERR(p)
#define xa_err(p) (-ENOMEM)
#define INIT_LIST_HEAD(p) ((p)->first=NULL)
#define PTR_ERR(p) (-EEXIST)
#define count_vm_event(e) ((void)(e))
#define count_objcg_events(o,e,n) ((void)(o),(void)(e),(void)(n))
#define folio_clear_active(f) ((void)(f))
#define folio_mark_uptodate(f) ((void)(f))
#define folio_set_dropbehind(f) ((void)(f))
#define folio_put(f) ((void)(f))
#define folio_unlock(f) ((f)->locked=false)
#define swap_cache_del_folio(f) ((void)(f))
#define put_swap_device(s) ((void)(s))
#define get_task_policy(c) NULL
#define list_move_tail(i,l) ((void)(i),(void)(l))
#define folio_nid(f) 0
#define zswap_pool_get(p) ((void)(p))
#define zswap_pool_put(p) ((void)(p))
#define obj_cgroup_get(o) ((void)(o))
#define obj_cgroup_put(o) ((void)(o))
#define obj_cgroup_charge_zswap(o,l) ((void)(o),(void)(l))
#define obj_cgroup_uncharge_zswap(o,l) ((void)(o),(void)(l))
enum lru_status { LRU_REMOVED_RETRY,LRU_ROTATE,LRU_RETRY,LRU_STOP };
'''
mm_model = r'''
static struct zswap_entry entries[2];
struct xarray { struct zswap_entry *entry; };
static struct xarray tree;
static struct folio folio;
static struct zswap_pool pool;
static struct swap_info_struct info;
static int zswap_reject_kmemcache_fail,zswap_reject_alloc_fail,zswap_stored_pages,zswap_stored_incompressible_pages,zswap_reject_reclaim_fail,zswap_written_back_pages;
static struct zswap_pool *zswap_entry_pool(struct zswap_entry *e) { assert(e->pool_idx==pool.idx);return &pool; }
static void zswap_lru_del(struct zswap_entry *e) { (void)e; }
static struct zswap_entry *zswap_entry_cache_alloc(int g,int nid) { (void)g;(void)nid;return &entries[tree.entry==entries]; }
static void zswap_entry_cache_free(struct zswap_entry *e) { assert(e);++entries_freed; }
static bool zswap_compress(struct folio *f,long i,struct zswap_entry *e,struct zswap_pool *p) { (void)f;(void)i;e->length=PAGE_SIZE;e->handle=zs_malloc(p->zs_pool,4096,0,0);return !IS_ERR((void *)e->handle); }
static bool zswap_decompress(struct zswap_entry *e,struct folio *f) { assert(e==tree.entry && f->locked);if(aba)++e->r152_store;return !bad_decode; }
static pgoff_t swp_offset(swp_entry_t s) { return s.val; }
static struct xarray *swap_zswap_tree(swp_entry_t s) { (void)s;return &tree; }
static struct zswap_entry *xa_store(struct xarray *x,pgoff_t o,struct zswap_entry *e,int g) { (void)o;(void)g;if(bad_xa)return ERR_PTR(-ENOMEM);struct zswap_entry *old=x->entry;x->entry=e;return old; }
static struct zswap_entry *xa_load(struct xarray *x,pgoff_t o) { (void)o;return stale?&entries[1]:x->entry; }
static struct zswap_entry *xa_erase(struct xarray *x,pgoff_t o) { (void)o;struct zswap_entry *old=x->entry;x->entry=NULL;return old; }
static swp_entry_t folio_swap_entry(struct folio *f,long i) { return (swp_entry_t){f->swap.val+(unsigned long)i}; }
static void zswap_lru_add(struct zswap_entry *e) { assert(e==tree.entry); }
static struct swap_info_struct *get_swap_device(swp_entry_t s) { (void)s;return &info; }
static struct folio *__swap_cache_alloc_folio(swp_entry_t s,int g,unsigned b,void *n,void *m,int i) { (void)s;(void)g;(void)b;(void)n;(void)m;(void)i;return &folio; }
static void __swap_writeout(struct swap_io_ctx *c,struct folio *f) { (void)c;(void)f;assert(!tree.entry && entries_freed);++writes; }
static void swap_write_submit(struct swap_io_ctx *c) { (void)c;assert(writes);++submits; }
'''
checks = r'''
static void reset(void) {
    memset(events,0,sizeof events);memset(chains,0,sizeof chains);memset(pages,0,sizeof pages);memset(handles,0,sizeof handles);memset(entries,0,sizeof entries);memset(classes,0,sizeof classes);
    next_token=0;event_count=loss=ref_puts=zone_decrements=handles_freed=entries_freed=writes=submits=next_chain=next_handle=0;
    deny_lock=bad_decode=bad_xa=stale=aba=false;
    classes[0]=(struct size_class){.index=0,.size=1024,.pages_per_zspage=2,.objs_per_zspage=2};
    classes[1]=(struct size_class){.index=1,.size=4096,.pages_per_zspage=1,.objs_per_zspage=1};
    allocator_pool=(struct zs_pool){.r152_pool=swapz_r152_mint(),.size_class={&classes[0],&classes[1]}};
    pool=(struct zswap_pool){.idx=1,.zs_pool=&allocator_pool};tree.entry=NULL;folio=(struct folio){.swap={17},.locked=true};zswap_stored_pages=zswap_stored_incompressible_pages=0;
}
static enum lru_status select_entry(void) { struct list_lru_one l={.lock=1};bool hit=false;assert(shrink_memcg_cb(&tree.entry->lru,&l,&hit)==LRU_ROTATE);return shrink_memcg_cb(&tree.entry->lru,&l,&hit); }
int main(void) {
    unsigned long a,b;
    reset();a=zs_malloc(&allocator_pool,1024,0,0);b=zs_malloc(&allocator_pool,1024,0,0);assert(event_count==1 && allocator_pool.pages_allocated==2);swapz_r152_zs_free(&allocator_pool,a,31);assert(event_count==1 && ref_puts==0);swapz_r152_zs_free(&allocator_pool,b,32);assert(event_count==2 && events[1].reason==1 && events[1].pages==2 && !events[1].store && ref_puts==2 && allocator_pool.pages_allocated==0);puts("PASS shared handle/no backing; last shared object unknown attribution");
    reset();assert(zswap_store_page(&folio,0,NULL,&pool));u64 selected=tree.entry->r152_store;assert(select_entry()==LRU_REMOVED_RETRY);assert(event_count==5 && events[1].reason==4 && events[2].reason==5 && events[3].reason==1 && events[3].store==selected && events[4].reason==6 && events[4].store==selected && events[4].slot==17 && writes==1 && submits==1 && !loss && allocator_pool.pages_allocated==0);puts("PASS real store/LRU/erase/free/retirement before ordinary submission; exclusive release");
    reset();a=zs_malloc(&allocator_pool,4096,0,0);deny_lock=true;swapz_r152_zs_free(&allocator_pool,a,44);assert(event_count==1 && ref_puts==0 && allocator_pool.pages_allocated==1);deny_lock=false;async_free_zspage(&allocator_pool.free_work);assert(event_count==2 && events[1].reason==2 && !events[1].store && ref_puts==1 && allocator_pool.pages_allocated==0);puts("PASS deferred free actual worker, no selected credit");
    reset();a=zs_malloc(&allocator_pool,4096,0,0);deny_lock=true;zs_free(&allocator_pool,a);deny_lock=false;spin_lock(&classes[1].lock);free_zspage(&allocator_pool,&classes[1],classes[1].current);spin_unlock(&classes[1].lock);assert(event_count==2 && events[1].reason==3 && !events[1].store && ref_puts==1);puts("PASS compaction wrapper release distinct, no credit");
    reset();a=zs_malloc(&allocator_pool,4096,0,0);handles[a]->r152_migrated=true;swapz_r152_zs_free(&allocator_pool,a,56);assert(event_count==2 && !events[1].store && events[1].pages==1);puts("PASS migrated marker refuses attribution (marker injected, migration unexecuted)");
    reset();a=zs_malloc(&allocator_pool,4096,0,0);b=zs_malloc(&allocator_pool,1024,0,0);swapz_r152_zs_free(&allocator_pool,a,55);assert(event_count==3 && events[2].store==55 && events[2].pages==1 && allocator_pool.pages_allocated==2);zs_free(&allocator_pool,b);assert(event_count==4 && !events[3].store && allocator_pool.pages_allocated==0);puts("PASS unrelated allocation/release distinct; not net counter delta");
    reset();assert(zswap_store_page(&folio,0,NULL,&pool));bad_decode=true;assert(select_entry()==LRU_RETRY && event_count==2 && loss==1 && !writes && tree.entry);puts("PASS decode failure no retirement");
    reset();assert(zswap_store_page(&folio,0,NULL,&pool));stale=true;assert(select_entry()==LRU_RETRY && event_count==2 && loss==1 && !writes);puts("PASS stale entry no retirement");
    reset();assert(zswap_store_page(&folio,0,NULL,&pool));aba=true;assert(select_entry()==LRU_REMOVED_RETRY && event_count==3 && !events[2].store && loss==1 && writes==1);puts("PASS ABA refused; ordinary submission unchanged");
    reset();bad_xa=true;assert(!zswap_store_page(&folio,0,NULL,&pool) && event_count==2 && !events[1].store && !writes && !tree.entry);puts("PASS failed XArray store no selected or retirement credit");
    return 0;
}
'''
with tempfile.TemporaryDirectory() as tmp:
    tmp = pathlib.Path(tmp)
    c = tmp / 'source-composed.c'
    c.write_text(prefix + free_core + allocator + free_handle + worker + entry + mm_model + entry_free + writeback + shrink + store + checks)
    for compiler in ('gcc', 'clang'):
        cmd = [compiler, '-std=gnu11', '-O1', '-g', '-Wall', '-Wextra', '-Werror', '-fsanitize=address,undefined', '-fno-omit-frame-pointer', '-D'+macro, str(c), '-o', str(tmp/'test')]
        print('COMMAND', ' '.join(cmd), flush=True)
        subprocess.run(cmd, check=True, timeout=90)
        print('compile exit=0', flush=True)
        subprocess.run([str(tmp/'test')], check=True, timeout=90)
        print('execution exit=0', flush=True)
