#!/usr/bin/env python3
"""R152 actual-source host composition; external kernel services modeled.
Usage: python round152-ordinary-lower-test.py STAGED_LINUX [gcc|clang]
No native activation or native PASS is implied by these tests.
"""
import ast
import hashlib
import pathlib
import re
import subprocess
import sys
import tempfile

root = pathlib.Path(sys.argv[1]).resolve()
compiler = sys.argv[2] if len(sys.argv) > 2 else 'gcc'
base = pathlib.Path(__file__).with_name('round122-original-bio-native-read-test.py')
base_bytes = base.read_bytes()
assert hashlib.sha256(base_bytes).hexdigest() == '812f38a869f21734c29fb8d8c65422303b7b13f022608516a679230c69bd202c'
assignments = {node.targets[0].id: node.value for node in ast.parse(base_bytes).body
               if isinstance(node, ast.Assign) and len(node.targets) == 1
               and isinstance(node.targets[0], ast.Name)}
header = (root / 'include/linux/swapz_ordinary_origin.h').read_text()
header = header[header.index('struct dm_target;'):header.rindex('#endif\n#endif')]


def literal_fixture(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Name) and node.id == 'header':
        return header
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return literal_fixture(node.left) + literal_fixture(node.right)
    raise ValueError('unexpected frozen fixture expression')


def replace_once(text, old, new):
    assert text.count(old) == 1, old
    return text.replace(old, new, 1)


def function(path, name):
    source = (root / path).read_text()
    # The successor's receipt-aware function has a historical #else signature.
    source = re.sub(r'(#ifdef SWAPZ_ROUND152_ORDINARY_LOWER_TEST\nstatic bool dm_swapz_ordinary_map_note_receipt[^#]+)#else\n[^#]+#endif\n', r'\1', source)
    start = re.search(r'(?m)^(?:static )?(?:inline )?(?:bool|void|u32|struct dm_io \*|int)\s*' + name + r'\(', source)
    assert start, name
    opening = source.index('{', start.end())
    depth, end = 1, opening + 1
    while depth:
        depth += (source[end] == '{') - (source[end] == '}')
        end += 1
    return source[start.start():end]


fixture = '#define SWAPZ_ROUND152_ORDINARY_LOWER_TEST\n#define SWAPZ_ROUND121_ORDINARY_ORIGIN_TEST\n' + literal_fixture(assignments['fixture'])
for old, new in (
    ('bool partition; } device', 'bool partition; unsigned bd_dev; } device'),
    ('unsigned bi_opf, flags, bi_status;', 'unsigned bi_opf, flags, bi_status, bi_vcnt; void *bi_private;'),
    ('bool bi_swapz_ordinary_complete;', 'bool bi_swapz_ordinary_complete, bi_swapz_r152_child, bi_swapz_r152_invalid; struct swapz_r152_lower_receipt bi_swapz_r152_read;'),
    ('bool ordinary_note_failed; struct dm_target_io tio;', 'bool ordinary_note_failed; struct swapz_r152_lower_receipt ordinary_lower; struct mapped_device *md; struct dm_target_io tio;'),
    ('return token; }', 'return token ? token++ : 0; }'),
):
    fixture = replace_once(fixture, old, new)
debt_header = (root / 'include/linux/swapz_trial_debt.h').read_text()
fixture += '\n#define SWAPZ_ROUND104_INTEGRATION_TEST\n' + debt_header[debt_header.index('struct bio;'):debt_header.rindex('#endif')]
fixture += r'''
static struct swapz_trial_debt swapz_mm_terminal_debt;
static bool swapz_mm_terminal_closed;
static int swapz_mm_terminal_gate;
#define REQ_SYNC 1024u
#define READ_ONCE(x) (x)
#define WRITE_ONCE(x,v) ((x)=(v))
#define READ 0u
#define EXPORT_SYMBOL_GPL(x)
#define BLK_STS_NOTSUPP 2u
#define BLK_STS_INVAL 3u
#define BLK_STS_DM_REQUEUE 4u
#define BLK_STS_AGAIN 5u
#define DM_IO_ACCOUNTED 2u
#define unlikely(x) (x)
#define set_bit(n,p) (*(p)|=1ul<<(n))
#define atomic_dec_and_test(x) (!--*(x))
#define container_of(p,t,m) ((t *)((char *)(p)-offsetof(t,m)))
#define pr_alert_ratelimited(...) ((void)0)
#define smp_wmb() ((void)0)
#define this_cpu_dec(x) (--(x))
#define ARRAY_SIZE(x) (sizeof(x)/sizeof((x)[0]))
#define SWP_SYNCHRONOUS_IO 128u
#define current NULL
#define get_task_struct(x) ((void)(x))
#define put_task_struct(x) ((void)(x))
typedef unsigned blk_status_t;
typedef void (*io_notify_fn)(unsigned long,unsigned long,void *);
struct io_client { int pool; } lower_client;
struct io { struct swapz_r152_lower_receipt *ordinary_read; struct bio *ordinary_child;
    int ordinary_lock, count; unsigned long error_bits, unsup_bits;
    struct io_client *client; io_notify_fn callback; void *context;
    size_t vma_invalidate_size; void *vma_invalidate_address; };
struct mapped_device { int *pending_io, wait; };
static int pending_io;
static struct mapped_device md = { &pending_io, 0 };
static unsigned child_frees, io_frees, lower_callbacks, upper_frees, native_uninit, native_end;
static void swap_bio_read_end_io(struct bio *bio);
static void swapz_mm_trial_dm_endio(struct bio *bio) { swap_bio_read_end_io(bio); }
static void native_endio(struct bio *bio) { (void)bio; }
static void retrieve_io_and_region_from_bio(struct bio *bio, struct io **io, unsigned int *region) { *io=bio->bi_private; *region=0; }
static unsigned bio_data_dir(const struct bio *bio) { return bio_op(bio); }
static void zero_fill_bio(struct bio *bio) { (void)bio; }
static void bio_put(struct bio *bio) { assert(bio->bi_private); ++child_frees; }
static void invalidate_kernel_vmap_range(void *address, size_t size) { (void)address; (void)size; }
static void mempool_free(void *ptr, int *pool) { assert(ptr && pool==&lower_client.pool && child_frees); ++io_frees; }
static void lower_callback(unsigned long error, unsigned long unsupported, void *context) { (void)error; (void)unsupported; assert(context && io_frees); ++lower_callbacks; }
static bool dm_handle_requeue(struct dm_io *io, bool first) { (void)first; return io->status==BLK_STS_DM_REQUEUE; }
static void dm_end_io_acct(struct dm_io *io) { (void)io; }
static void __dm_start_io_acct(struct dm_io *io) { (void)io; }
static void free_io(struct dm_io *io) { assert(io); ++upper_frees; }
static bool wq_has_sleeper(int *wait) { (void)wait; return false; }
static void wake_up(int *wait) { (void)wait; }
static void queue_io(struct mapped_device *d, struct bio *bio) { (void)d; (void)bio; }
static void bio_endio(struct bio *bio) { assert(upper_frees); bio->bi_end_io(bio); }
static void bio_uninit(struct bio *bio) { assert(bio==&sio.bio && folio.locked); ++native_uninit; }
static void swap_read_end(struct swap_iocb *owner, bool failed) { assert(owner==&sio && native_uninit==1); (void)failed; ++native_end; folio.locked=false; }
static void bio_init(struct bio *bio, struct block_device *dev, struct bio_vec *vec, size_t count, unsigned opf) { (void)count; *bio=(struct bio){.bi_bdev=dev,.bi_opf=opf,.__bi_remaining=1,.bi_io_vec=vec}; }
static struct folio *bio_first_folio_all(struct bio *bio) { return bvec_folio(bio->bi_io_vec); }
static void submit_bio(struct bio *bio);
static void submit_bio_wait(struct bio *bio);
'''
functions = [('mm/swapz-trial-terminal.inc', n) for n in (
    'swapz_mm_ordinary_bio_kind', 'swapz_mm_ordinary_scope_geometry',
    'swapz_mm_ordinary_scope_snapshot', 'swapz_mm_ordinary_scope_matches_saved',
    'swapz_ordinary_bio_reject', 'swapz_mm_ordinary_debt_retained',
    'swapz_mm_ordinary_sio_retained', 'swapz_mm_ordinary_dm_retained')]
functions += [('drivers/md/dm.c', n) for n in (
    'dm_swapz_ordinary_clone_owner', 'dm_swapz_ordinary_current',
    'dm_swapz_ordinary_origin_snapshot', 'dm_swapz_ordinary_map_note_receipt',
    'dm_swapz_ordinary_map_note', 'dm_swapz_r152_read_note',
    'dm_swapz_ordinary_preclone', 'dm_swapz_ordinary_final', '__dm_io_complete')]
functions += [('mm/page_io.c', n) for n in ('swapz_ordinary_sio_prepare', 'swapz_ordinary_sio_complete', 'swap_bio_read_end_io', 'swap_bdev_submit_read')]
functions += [('drivers/md/dm-io.c', n) for n in ('dm_swapz_r152_lower_submit', 'dm_swapz_r152_lower_endio', 'dm_swapz_r152_lower_join', 'complete_io', 'dec_count', 'endio')]
checks = ast.literal_eval(assignments['checks'])
setup = checks[checks.index('static struct dm_io io;'):checks.index('static struct swapz_ordinary_origin note(')]
setup = replace_once(setup, '    io=(struct dm_io){0};', '''    io=(struct dm_io){0};
    swapz_mm_terminal_debt=(struct swapz_trial_debt){0};
    swapz_mm_terminal_closed=false;
    device.bd_dev=42; pending_io=1;
    child_frees=io_frees=lower_callbacks=upper_frees=native_uninit=native_end=0;
    assert(swapz_trial_debt_retain(&swapz_mm_terminal_debt,&sio,SWAPZ_TRIAL_MM,NULL));''')
setup = replace_once(setup, '    dm_swapz_ordinary_preclone(&table,&sio.bio);', '''    assert(swapz_trial_debt_retain(&swapz_mm_terminal_debt,&sio.bio,SWAPZ_TRIAL_DM,native_endio));
    sio.bio.bi_end_io=swapz_mm_trial_dm_endio;
    dm_swapz_ordinary_preclone(&table,&sio.bio);''')
setup = replace_once(setup, '.magic=DM_IO_MAGIC,.orig_bio=', '.magic=DM_IO_MAGIC,.md=&md,.orig_bio=')
cases = r'''
enum scenario { GOOD, SHORT, LOWER_ERROR, INVALID_CHILD, REMAPPED_CHILD, WRONG_DEVICE, PARTIAL_TERMINAL, DOUBLE_CHILD, WRONG_GENERATION, STALE, SPLIT, REQUEUE, NO_NOTE, DUPLICATE_NOTE, LOOKALIKE, WRONG_OPF, MISSING_MM, SHORT_ORIGINAL, WRITE_OK, BAD_WRITE };
static enum scenario mode;
static struct swapz_r152_lower_receipt run_lower(void) {
    struct swapz_r152_lower_receipt receipt={.operation=io.ordinary_origin.operation,.generation=123};
    struct bio child={.bi_bdev=&device,.bi_opf=REQ_OP_READ,.bi_iter={.bi_size=4096,.bi_sector=40},.bi_vcnt=1,.__bi_remaining=1,.bi_io_vec=sio.bvecs};
    struct io lower={.ordinary_read=&receipt,.count=2,.client=&lower_client,.callback=lower_callback,.context=&receipt};
    child.bi_private=&lower;
    if (mode==SHORT) child.bi_iter.bi_size=2048;
    dm_swapz_r152_lower_submit(&lower,&child,0);
    if (mode==DOUBLE_CHILD) dm_swapz_r152_lower_submit(&lower,&child,0);
    if (mode==INVALID_CHILD) child.bi_swapz_r152_invalid=true;
    if (mode==LOWER_ERROR) child.bi_status=1;
    if (mode==REMAPPED_CHILD) child.flags|=BIO_REMAPPED;
    if (mode==WRONG_DEVICE) child.bi_bdev=&other_device;
    if (mode==PARTIAL_TERMINAL) child.bi_iter.bi_size=2048;
    endio(&child);
    assert(child_frees==1 && !io_frees && !lower_callbacks);
    dec_count(&lower,0,0);
    assert(io_frees==1 && lower_callbacks==1);
    return receipt;
}
static void execute_original(struct bio *bio) {
    assert(bio==&sio.bio);
    core(false,SWAPZ_ORD_ORIGIN_READ);
    struct swapz_ordinary_origin key={0};
    if (dm_swapz_ordinary_origin_snapshot(&target,&io.tio.clone,&key)) {
        struct swapz_r152_lower_receipt receipt=run_lower();
        if (mode==WRONG_GENERATION) ++receipt.generation;
        if (mode==NO_NOTE) assert(!dm_swapz_ordinary_map_note(&target,&io.tio.clone,&key,123));
        else {
            bool expected=!(mode==SHORT || mode==LOWER_ERROR || mode==INVALID_CHILD || mode==REMAPPED_CHILD || mode==WRONG_DEVICE || mode==PARTIAL_TERMINAL || mode==DOUBLE_CHILD || mode==WRONG_GENERATION);
            assert(dm_swapz_r152_read_note(&target,&io.tio.clone,&key,123,&receipt)==expected);
            if (mode==DUPLICATE_NOTE) assert(!dm_swapz_r152_read_note(&target,&io.tio.clone,&key,123,&receipt));
            if (mode==GOOD) assert(receipt.lower==100 && receipt.terminal==101 && receipt.submitted==4096 && receipt.completed==4096 && receipt.device==42 && receipt.sector==40);
        }
        if (mode==STALE) ++epoch;
        if (mode==SPLIT) io.flags=DM_IO_WAS_SPLIT;
        if (mode==REQUEUE) io.status=BLK_STS_DM_REQUEUE;
        if (mode==SHORT_ORIGINAL) sio.bvecs[0].bv_len=2048;
    }
    assert(!appends);
    __dm_io_complete(&io,false);
}
static void submit_bio(struct bio *bio) { execute_original(bio); }
static void submit_bio_wait(struct bio *bio) { (void)bio; assert(false); }
static void read_case(enum scenario value, const char *description) {
    mode=value; setup(REQ_OP_READ);
    if (value==MISSING_MM) swapz_mm_terminal_debt=(struct swapz_trial_debt){0};
    if (value==LOOKALIKE) { execute_original(&sio.bio); }
    else if (value==WRONG_OPF) { sio.bio.bi_opf=REQ_OP_READ|REQ_SWAP; core(true,SWAPZ_ORD_ORIGIN_READ); assert(!minted); }
    else swap_bdev_submit_read(&ctx);
    assert(sio.bio.bi_opf==(value==WRONG_OPF ? REQ_OP_READ|REQ_SWAP : REQ_OP_READ));
    if (value==GOOD) {
        assert(appends==1 && !losses && maps==1 && unmaps==1 && native_uninit==1 && native_end==1 && upper_frees==1);
        assert(last_fact.stage==SWAPZ_ORD_FACT_READ_COMPLETE && last_fact.operation==99 && last_fact.map_generation==123 && last_fact.slot==1 && !memcmp(copied,folio.bytes,4096));
        swapz_ordinary_sio_complete(&sio,SWAPZ_ORD_ORIGIN_READ); assert(appends==1);
        u64 ticket=swapz_trial_debt_take(&swapz_mm_terminal_debt,&sio,SWAPZ_TRIAL_MM,NULL);
        assert(ticket && swapz_trial_debt_put(&swapz_mm_terminal_debt,ticket,SWAPZ_TRIAL_MM));
    } else assert(!appends && !maps && (losses || value==LOOKALIKE));
    ++tests; puts(description);
}
int main(void) {
    setup(REQ_OP_READ); frozen_r121_prepare(&ctx);
    assert(!sio.bio.bi_swapz_ordinary.scope_identity && losses && !appends);
    ++tests; puts("frozen R121 SIO prepare refuses unchanged native READ");
    read_case(GOOD,"native READ actual submit -> lower endio/join -> aggregate -> SIO: 4096 bytes; one-shot");
    read_case(SHORT,"short lower submission refused");
    read_case(LOWER_ERROR,"lower terminal error refused");
    read_case(INVALID_CHILD,"invalidated lower child refused");
    read_case(REMAPPED_CHILD,"remapped terminal lower child refused");
    read_case(WRONG_DEVICE,"changed lower device refused");
    read_case(PARTIAL_TERMINAL,"partial terminal residual refused");
    read_case(DOUBLE_CHILD,"multiple lower submissions refused");
    read_case(WRONG_GENERATION,"lower generation mismatch refused");
    read_case(STALE,"retired area epoch refused");
    read_case(SPLIT,"split original aggregate refused");
    read_case(REQUEUE,"requeue refused before ownership transfer");
    read_case(NO_NOTE,"historical map-only READ note refused");
    read_case(DUPLICATE_NOTE,"repeated receipt refused");
    read_case(LOOKALIKE,"non-SIO lookalike refused");
    read_case(WRONG_OPF,"artificial REQ_SWAP READ refused");
    read_case(MISSING_MM,"missing native SIO ownership refused");
    read_case(SHORT_ORIGINAL,"short original refused before mapping");
    setup(REQ_OP_WRITE|REQ_SWAP); core(true,SWAPZ_ORD_ORIGIN_WRITE);
    struct swapz_ordinary_origin key={0}; assert(dm_swapz_ordinary_origin_snapshot(&target,&io.tio.clone,&key));
    assert(dm_swapz_ordinary_map_note(&target,&io.tio.clone,&key,123));
    dm_swapz_ordinary_final(&io,false); swapz_ordinary_sio_complete(&sio,SWAPZ_ORD_ORIGIN_WRITE);
    assert(appends==1 && !losses && sio.bio.bi_opf==(REQ_OP_WRITE|REQ_SWAP)); ++tests; puts("native WRITE retains historical REQ_SWAP semantics");
    setup(REQ_OP_WRITE); core(true,SWAPZ_ORD_ORIGIN_WRITE); assert(!minted && !appends && losses); ++tests; puts("WRITE without REQ_SWAP refused");
    printf("PASS %u actual-source directed cases\n",tests);
}
'''
# Execute the actual historical R121 prepare body, not the retired suite.
patch = base.parent.parent.parent / 'tools/round121-original-bio-ordinary-facts.patch'
patch = patch.read_text()
start = patch.index('+static void swapz_ordinary_sio_prepare(')
end = patch.index('\n+}', start) + 3
historical = '\n'.join(line[1:] for line in patch[start:end].splitlines())
historical = historical.replace('swapz_ordinary_sio_prepare(', 'frozen_r121_prepare(', 1)
with tempfile.TemporaryDirectory() as directory:
    source = pathlib.Path(directory) / 'test.c'
    binary = pathlib.Path(directory) / 'test'
    source.write_text(fixture + '\n'.join(function(p,n) for p,n in functions) + historical + "\n" + setup + cases)
    command = [compiler,'-std=gnu2x','-Wall','-Wextra','-Werror','-fsanitize=address,undefined', '-fno-sanitize-recover=all','-fno-pie','-no-pie',str(source),'-o',str(binary)]
    print('compile:', ' '.join(command), flush=True)
    subprocess.run(command,check=True,timeout=90)
    subprocess.run([str(binary)],check=True,timeout=90)
# Actual call placement (the surrounding native dispatch is not executed here).
for path, name, first, second in (
    ('drivers/md/dm-io.c','do_region','dm_swapz_r152_lower_submit','submit_bio(bio)'),
    ('drivers/md/dm-io.c','endio','dm_swapz_r152_lower_endio','bio_put(bio)'),
    ('drivers/md/dm-io.c','complete_io','dm_swapz_r152_lower_join','mempool_free(io'),
    ('drivers/md/dm.c','__dm_io_complete','dm_swapz_ordinary_final','free_io(io)'),
    ('mm/page_io.c','swap_bio_read_end_io','swapz_ordinary_sio_complete','bio_uninit(bio)'),
):
    text=function(path,name)
    assert text.index(first)<text.index(second),name
print('PASS actual native call placement')
