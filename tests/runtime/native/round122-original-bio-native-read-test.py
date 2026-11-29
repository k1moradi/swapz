#!/usr/bin/env python3
"""Directed host tests of actual staged native C (kernel services modeled).
Usage: python round122-original-bio-native-read-test.py COMPOSED_LINUX [--check-guard-off-index]
The index for guard-off checking must be the exact R121 composed Linux stage.
"""
import pathlib
import re
import subprocess
import sys
import tempfile

root = pathlib.Path(sys.argv[1]).resolve()

def function(path, name):
    source = (root / path).read_text()
    start = re.search(r'(?m)^(?:static )?(?:bool|void|u32|struct dm_io \*)\s*' + name + r'\(', source)
    assert start, name
    opening = source.index('{', start.end())
    depth, end = 1, opening + 1
    while depth:
        depth += (source[end] == '{') - (source[end] == '}')
        end += 1
    return source[start.start():end]

header = (root / 'include/linux/swapz_ordinary_origin.h').read_text()
header = header[header.index('struct dm_target;'):header.rindex('#endif\n#endif')]
fixture = r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stddef.h>
#include <string.h>
#include <stdio.h>
typedef uint64_t u64, sector_t;
typedef uint32_t u32;
#define PAGE_SIZE 4096
#define SECTOR_SHIFT 9
#define MAX_SWAPFILES 32
#define REQ_OP_WRITE 1u
#define REQ_OP_READ 0u
#define REQ_SWAP 8u
#define REQ_PREFLUSH 16u
#define REQ_FUA 32u
#define REQ_NOWAIT 64u
#define REQ_POLLED 128u
#define REQ_ATOMIC 256u
#define REQ_DMABUF 512u
#define BIO_CLONED 1u
#define BIO_CHAIN 2u
#define BIO_REMAPPED 4u
#define DM_TIO_MAGIC 28714
#define DM_IO_MAGIC 19577
#define DM_IO_WAS_SPLIT 1u
#define SWP_BLKDEV 64u
'''+header+r'''
struct block_device { bool partition; } device, other_device;
struct bio_vec { void *bv_page; unsigned bv_offset, bv_len; } foreign_vec;
struct bio {
    struct block_device *bi_bdev;
    unsigned bi_opf, flags, bi_status;
    int __bi_remaining;
    struct { sector_t bi_sector; unsigned bi_size, bi_idx, bi_offset; } bi_iter;
    struct bio_vec *bi_io_vec;
    void *bi_swapz_original;
    void (*bi_end_io)(struct bio *);
    struct swapz_ordinary_origin bi_swapz_ordinary;
    u64 bi_swapz_ordinary_generation;
    bool bi_swapz_ordinary_complete;
};
struct swapz_mm_trial_scope {
    struct block_device *bdev;
    u64 identity, session, table_epoch, target_epoch, area_epoch, registration_epoch;
    sector_t first_sector, sector_count;
    u32 swap_type;
} scope, *swapz_mm_scope, *swapz_mm_capture_scope;
struct target_type { const char *name; } type = { "swapz" };
struct dm_target { struct target_type *type; } target = { &type }, foreign = { &type };
struct dm_table { int dummy; } table;
struct dm_io;
struct dm_target_io { unsigned magic, target_bio_nr; bool normal; struct dm_io *io; struct dm_target *ti; sector_t old_sector; struct bio clone; };
struct dm_io { unsigned magic, flags, status; bool requeue_flush_with_data; int lock; struct bio *orig_bio; struct swapz_ordinary_origin ordinary_origin; u64 ordinary_generation; bool ordinary_note_failed; struct dm_target_io tio; };
struct folio { unsigned order; bool cached, locked, writeback, uptodate; u64 swap; sector_t sector; unsigned char bytes[4096]; } folio;
struct swap_info_struct { unsigned type, flags; const void *ops; struct block_device *bdev; } sis;
static int swap_bdev_ops;
struct swap_iocb { struct bio bio; struct bio_vec bvecs[2]; int nr_bvecs, len; void *original; } sio;
struct swap_io_ctx { struct swap_iocb *sio; struct swap_info_struct *sis; } ctx = { &sio, &sis };
enum swapz_ordinary_fact_stage { SWAPZ_ORD_FACT_STORED=1, SWAPZ_ORD_FACT_EVICT_SELECTED, SWAPZ_ORD_FACT_MAP_PUBLISHED, SWAPZ_ORD_FACT_WRITE_COMPLETE, SWAPZ_ORD_FACT_READ_COMPLETE };
struct swapz_ordinary_fact { u64 area_epoch,target,slot,store,cookie,operation,map_generation; u32 swap_type,generation,stage,status,logical_bytes; } last_fact;
static bool active, route_live, append_ok;
static unsigned losses, appends, maps, unmaps, minted, tests;
static u64 token, epoch;
static unsigned char copied[4096];
#define rcu_read_lock() ((void)0)
#define rcu_read_unlock() ((void)0)
#define rcu_dereference(x) (x)
#define rcu_access_pointer(x) (x)
#define atomic_read(x) (*(x))
#define spin_lock_irqsave(lock, flags) do { (void)(lock); (flags)=0; } while(0)
#define spin_unlock_irqrestore(lock, flags) do { (void)(lock); (void)(flags); } while(0)
static bool swapz_ordinary_facts_active(void) { return active; }
static void swapz_ordinary_facts_invalidate(void) { ++losses; }
static u64 swapz_ordinary_facts_mint(void) { ++minted; return token; }
static bool swapz_ordinary_facts_append(const struct swapz_ordinary_fact *fact, const void *page, size_t len) {
    ++appends; last_fact = *fact;
    if (page) { assert(len == 4096); memcpy(copied, page, len); }
    else assert(len == 0);
    return append_ok;
}
static unsigned bio_op(const struct bio *bio) { return bio->bi_opf & 7u; }
static bool bio_flagged(const struct bio *bio, unsigned f) { return !!(bio->flags & f); }
static u64 swapz_mm_trial_area_epoch(u32 type_) { return type_ == scope.swap_type ? epoch : 0; }
static bool bdev_is_partition(const struct block_device *bdev) { return bdev->partition; }
static struct folio *bvec_folio(struct bio_vec *bv) { return bv->bv_page; }
static unsigned folio_order(struct folio *f) { return f->order; }
static bool folio_test_swapcache(struct folio *f) { return f->cached; }
static bool folio_test_locked(struct folio *f) { return f->locked; }
static bool folio_test_writeback(struct folio *f) { return f->writeback; }
static bool folio_test_uptodate(struct folio *f) { return f->uptodate; }
static u32 swp_type(u64 slot) { return slot >> 32; }
static u64 swp_offset(u64 slot) { return slot & UINT32_MAX; }
static sector_t swap_folio_sector(struct folio *f) { return f->sector; }
static void *kmap_local_page(void *page) { ++maps; return ((struct folio *)page)->bytes; }
static void kunmap_local(void *page) { assert(page == folio.bytes); ++unmaps; }
static bool dm_io_flagged(struct dm_io *io, unsigned flag) { return !!(io->flags & flag); }
static bool dm_tio_is_normal(struct dm_target_io *tio) { return tio->normal; }
static struct dm_target_io *clone_to_tio(struct bio *bio) { return (void *)((char *)bio - offsetof(struct dm_target_io, clone)); }
static void clone_endio(struct bio *bio) { (void)bio; }
static bool dm_swapz_round090_route_live(struct dm_target *ti, struct block_device *bdev, sector_t sector) {
    return route_live && ti == &target && bdev == &device && sector == 8;
}
static struct dm_target *dm_table_find_target(struct dm_table *map, sector_t sector) { return map == &table && sector == 8 ? &target : NULL; }
static sector_t max_io_len(struct dm_target *ti, sector_t sector) { return ti == &target && sector == 8 ? 8 : 0; }
'''
functions = [('mm/swapz-trial-terminal.inc', n) for n in (
    'swapz_mm_ordinary_bio_kind', 'swapz_mm_ordinary_scope_geometry',
    'swapz_mm_ordinary_scope_snapshot', 'swapz_mm_ordinary_scope_matches_saved',
    'swapz_ordinary_bio_reject')]
functions += [('drivers/md/dm.c', n) for n in (
    'dm_swapz_ordinary_clone_owner', 'dm_swapz_ordinary_current',
    'dm_swapz_ordinary_origin_snapshot', 'dm_swapz_ordinary_map_note',
    'dm_swapz_ordinary_preclone', 'dm_swapz_ordinary_final')]
functions += [('mm/page_io.c', n) for n in ('swapz_ordinary_sio_prepare', 'swapz_ordinary_sio_complete')]
checks = r'''
static struct dm_io io;
static void setup(unsigned opf) {
    active=route_live=append_ok=true; token=99; epoch=7; losses=appends=maps=unmaps=minted=0;
    device.partition=false; scope=(struct swapz_mm_trial_scope){.bdev=&device,.identity=1,.session=2,.table_epoch=3,.registration_epoch=4,.target_epoch=5,.area_epoch=7,.first_sector=8,.sector_count=128,.swap_type=2};
    swapz_mm_scope=swapz_mm_capture_scope=&scope;
    sis=(struct swap_info_struct){.type=2,.ops=&swap_bdev_ops,.flags=SWP_BLKDEV,.bdev=&device};
    folio=(struct folio){.cached=true,.locked=true,.writeback=true,.swap=((u64)2<<32)|1,.sector=8};
    memset(folio.bytes, 0xa7, sizeof(folio.bytes));
    sio=(struct swap_iocb){.nr_bvecs=1,.len=4096,.bvecs={{.bv_page=&folio,.bv_len=4096}}};
    sio.bio=(struct bio){.bi_bdev=&device,.bi_opf=opf,.bi_iter={.bi_sector=8,.bi_size=4096},.__bi_remaining=1,.bi_io_vec=sio.bvecs};
    io=(struct dm_io){0};
}
static void core(bool actual_mm, u32 kind) {
    if (actual_mm) swapz_ordinary_sio_prepare(&ctx,kind);
    dm_swapz_ordinary_preclone(&table,&sio.bio);
    io=(struct dm_io){.magic=DM_IO_MAGIC,.orig_bio=&sio.bio,.ordinary_origin=sio.bio.bi_swapz_ordinary};
    io.tio=(struct dm_target_io){.magic=DM_TIO_MAGIC,.normal=true,.io=&io,.ti=&target,.old_sector=8,.clone=sio.bio};
    io.tio.clone.flags|=BIO_CLONED;
    io.tio.clone.bi_swapz_ordinary=(struct swapz_ordinary_origin){0};
    io.tio.clone.bi_end_io=clone_endio;
}
static struct swapz_ordinary_origin note(void) {
    struct swapz_ordinary_origin origin={0};
    assert(dm_swapz_ordinary_origin_snapshot(&target,&io.tio.clone,&origin));
    assert(origin.operation==99 && origin.registration_epoch==4 && origin.slot==1);
    assert(dm_swapz_ordinary_map_note(&target,&io.tio.clone,&origin,123));
    return origin;
}
static void finish(unsigned kind) {
    dm_swapz_ordinary_final(&io,false);
    swapz_ordinary_sio_complete(&sio,kind);
}
#define READ SWAPZ_ORD_ORIGIN_READ
#define WRITE SWAPZ_ORD_ORIGIN_WRITE
#define CASE(name) do { ++tests; puts(name); } while(0)
#define REFUSE() do { struct swapz_ordinary_origin invalid={.operation=4}; assert(!dm_swapz_ordinary_origin_snapshot(&target,&io.tio.clone,&invalid)); assert(!invalid.operation && losses); } while(0)
int main(void) {
    struct swapz_ordinary_origin key;
    setup(REQ_OP_WRITE|REQ_SWAP); core(true,WRITE); note();
    assert(minted==1 && appends==0); dm_swapz_ordinary_final(&io,false); assert(appends==0);
    swapz_ordinary_sio_complete(&sio,WRITE);
    assert(appends==1 && !losses && last_fact.stage==SWAPZ_ORD_FACT_WRITE_COMPLETE && last_fact.map_generation==123 && last_fact.operation==99 && !last_fact.store);
    swapz_ordinary_sio_complete(&sio,WRITE); assert(appends==1); CASE("write original one-shot");
    setup(REQ_OP_READ); core(true,READ); note(); finish(READ);
    assert(sio.bio.bi_opf==REQ_OP_READ && io.tio.clone.bi_opf==REQ_OP_READ && minted==1 && appends==1 && maps==1 && unmaps==1 && !losses && last_fact.stage==SWAPZ_ORD_FACT_READ_COMPLETE && !memcmp(copied,folio.bytes,4096)); CASE("native unflagged READ with MM owner");
    setup(REQ_OP_READ); core(false,READ); REFUSE(); assert(!minted && !appends); CASE("arbitrary unflagged READ refused");
    setup(REQ_OP_READ|REQ_SWAP); core(false,READ); REFUSE(); assert(!minted && !appends); CASE("flagged but unowned READ refused");
    setup(REQ_OP_WRITE); core(true,WRITE); assert(!minted && losses); CASE("WRITE still requires REQ_SWAP");
    setup(REQ_OP_READ); core(true,WRITE); assert(!minted && losses); CASE("wrong native submit direction");
    setup(REQ_OP_READ); core(true,READ); io.tio.clone.bi_opf=REQ_OP_WRITE|REQ_SWAP; REFUSE(); CASE("wrong clone direction");
    setup(REQ_OP_READ); core(true,READ); sio.bio.bi_opf=REQ_OP_WRITE|REQ_SWAP; REFUSE(); CASE("wrong original direction");
    setup(REQ_OP_READ); core(true,READ); io.tio.clone.bi_io_vec=&foreign_vec; REFUSE(); CASE("foreign clone bvec");
    setup(REQ_OP_READ); core(true,READ); io.tio.clone.bi_bdev=&other_device; REFUSE(); CASE("foreign clone device");
    setup(REQ_OP_READ); core(true,READ); sio.bio.bi_swapz_ordinary.operation++; REFUSE(); CASE("changed original identity");
    setup(REQ_OP_READ); core(true,READ); io.tio.clone.bi_iter.bi_size=2048; REFUSE(); CASE("partial clone before map note");
    setup(REQ_OP_READ); core(true,READ); io.tio.clone.bi_iter.bi_offset=1; REFUSE(); CASE("nonzero clone offset");
    setup(REQ_OP_READ); core(true,READ); io.tio.clone.flags|=BIO_CHAIN; REFUSE(); CASE("clone chain refused");
    setup(REQ_OP_READ); core(true,READ); io.tio.clone.flags=0; REFUSE(); CASE("not a real modeled clone");
    setup(REQ_OP_READ); core(true,READ); note(); sio.bio.bi_iter.bi_size=0; sio.bio.bi_iter.bi_sector=16; sio.bio.bi_iter.bi_idx=1; finish(READ);
    assert(appends==1 && maps==1 && unmaps==1 && !losses && last_fact.slot==1 && !memcmp(copied,folio.bytes,4096)); CASE("consumed original iterator preserves SIO ownership");
    setup(REQ_OP_READ); core(true,READ); note(); sio.bvecs[0].bv_len=2048; finish(READ); assert(!appends && !maps && losses); CASE("short original SIO view");
    setup(REQ_OP_READ); core(true,READ); note(); folio.swap++; finish(READ); assert(!appends && !maps && losses); CASE("stale folio slot");
    setup(REQ_OP_READ); folio.cached=false; core(true,READ); assert(!minted && losses); CASE("unsupported non-swapcache read");
    setup(REQ_OP_READ); sis.flags=0; core(true,READ); assert(!minted && losses); CASE("not direct swap area");
    setup(REQ_OP_READ); folio.uptodate=true; core(true,READ); assert(!minted && losses); CASE("not genuine pagein owner");
    setup(REQ_OP_READ); core(true,READ); note(); folio.locked=false; finish(READ); assert(!maps && !appends && losses); CASE("unlocked original page");
    setup(REQ_OP_READ); core(true,READ); key=note(); assert(!dm_swapz_ordinary_map_note(&target,&io.tio.clone,&key,124)); finish(READ); assert(!appends && losses); CASE("duplicate note");
    setup(REQ_OP_READ); core(true,READ); assert(dm_swapz_ordinary_origin_snapshot(&target,&io.tio.clone,&key)); key.registration_epoch++; assert(!dm_swapz_ordinary_map_note(&target,&io.tio.clone,&key,123)); finish(READ); assert(!appends && losses); CASE("stale registration note");
    setup(REQ_OP_READ); core(true,READ); assert(dm_swapz_ordinary_origin_snapshot(&target,&io.tio.clone,&key)); assert(!dm_swapz_ordinary_map_note(&target,&io.tio.clone,&key,0)); finish(READ); assert(!appends && losses); CASE("zero generation");
    setup(REQ_OP_READ); core(true,READ); note(); io.status=1; finish(READ); assert(!appends && losses); CASE("aggregate error");
    setup(REQ_OP_READ); core(true,READ); note(); dm_swapz_ordinary_final(&io,false); sio.bio.bi_status=1; swapz_ordinary_sio_complete(&sio,READ); assert(!appends && losses); CASE("actual original error after core final");
    setup(REQ_OP_READ); core(true,READ); note(); io.flags=DM_IO_WAS_SPLIT; finish(READ); assert(!appends && losses); CASE("split aggregate");
    setup(REQ_OP_READ); core(true,READ); note(); dm_swapz_ordinary_final(&io,true); swapz_ordinary_sio_complete(&sio,READ); assert(!appends && losses); CASE("requeue or first stage");
    setup(REQ_OP_READ); core(true,READ); note(); sio.bio.flags|=BIO_CHAIN; finish(READ); assert(!appends && losses); CASE("chained original");
    setup(REQ_OP_READ); core(true,READ); note(); epoch++; finish(READ); assert(!appends && losses); CASE("late area retirement");
    setup(REQ_OP_READ); core(true,READ); note(); swapz_mm_capture_scope=NULL; finish(READ); assert(!appends && losses); CASE("scope withdrawn");
    setup(REQ_OP_READ); core(true,READ); note(); swapz_ordinary_bio_reject(&sio.bio); dm_swapz_ordinary_preclone(&table,&sio.bio); finish(READ); assert(!appends && minted==1 && losses); CASE("reissue clears provenance");
    setup(REQ_OP_READ); token=0; core(true,READ); assert(!sio.bio.bi_swapz_ordinary.scope_identity && losses && minted==1); CASE("zero mint");
    setup(REQ_OP_READ); sio.nr_bvecs=2; core(true,READ); assert(!minted && losses); CASE("merged SIO");
    setup(REQ_OP_READ); sio.original=&sio; core(true,READ); assert(!minted && losses); CASE("typed carrier refused");
    for (unsigned flag=REQ_PREFLUSH;flag<=REQ_DMABUF;flag<<=1) { setup(REQ_OP_READ|flag); core(true,READ); assert(!minted && losses && sio.bio.bi_opf==(REQ_OP_READ|flag)); }
    CASE("unsupported flags preserved and refused");
    setup(REQ_OP_READ); route_live=false; core(true,READ); assert(!minted && losses); CASE("route not live");
    setup(REQ_OP_READ); active=false; core(true,READ); assert(!losses && !minted && !appends); CASE("inactive guard");
    setup(REQ_OP_READ); core(true,READ); note(); append_ok=false; finish(READ); assert(appends==1 && maps==1 && unmaps==1 && losses); CASE("append refusal releases view");
    setup(REQ_OP_READ); core(true,READ); note(); swapz_ordinary_sio_complete(&sio,READ); assert(!appends && losses); CASE("note alone is not original completion");
    setup(REQ_OP_READ); core(true,READ); finish(READ); assert(!appends && losses); CASE("no note: partial or failed target copy");
    printf("PASS %u actual-source directed cases\n",tests);
}
'''
with tempfile.TemporaryDirectory() as directory:
    source = pathlib.Path(directory) / 'test.c'
    binary = pathlib.Path(directory) / 'test'
    source.write_text(fixture + '\n'.join(function(p,n) for p,n in functions) + checks)
    subprocess.run(['gcc','-std=gnu2x','-Wall','-Wextra','-Werror','-fsanitize=undefined','-fno-sanitize-recover=all',str(source),'-o',str(binary)],check=True)
    subprocess.run([str(binary)],check=True)

# Assert real native submit/callback placement and unchanged native READ flags.
read_submit = function('mm/page_io.c', 'swap_bdev_submit_read')
write_submit = function('mm/page_io.c', 'swap_bdev_submit_write')
assert re.search(r'bio_init\(bio,.*?REQ_OP_READ\);',read_submit,re.S)
assert 'REQ_SWAP' not in read_submit
assert 'REQ_OP_WRITE | REQ_SWAP' in write_submit
assert read_submit.index('swapz_ordinary_sio_prepare(ctx, SWAPZ_ORD_ORIGIN_READ)') < read_submit.index('submit_bio_wait(bio)')
for callback, kind in [('swap_bio_read_end_io','READ'),('end_swap_bio_write','WRITE')]:
    text = function('mm/page_io.c', callback)
    assert text.index('swapz_ordinary_sio_complete(sio, SWAPZ_ORD_ORIGIN_'+kind+')') < text.index('bio_uninit(bio)')
assert 'swapz_ordinary_facts_append' not in function('drivers/md/dm.c','dm_swapz_ordinary_final')
print('PASS actual submit and original callback anchors')

if '--check-guard-off-index' in sys.argv[2:]:
    def strip_guard(text):
        result, depth = [], 0
        for line in text.splitlines(keepends=True):
            directive = line.lstrip()
            if depth:
                if re.match(r'#\s*if(?:def|ndef)?\b', directive): depth += 1
                elif re.match(r'#\s*endif\b', directive): depth -= 1
            elif directive == '#ifdef SWAPZ_ROUND121_ORDINARY_ORIGIN_TEST\n': depth = 1
            else: result.append(line)
        assert not depth
        return ''.join(result)
    for path in ('drivers/md/dm.c','include/linux/swapz_ordinary_origin.h','mm/page_io.c','mm/swapz-trial-terminal.inc'):
        original = subprocess.check_output(['git','-C',str(root),'show',':'+path],text=True)
        assert strip_guard((root / path).read_text()) == strip_guard(original), path
    print('PASS exact guard-off source equivalence (4 files)')
