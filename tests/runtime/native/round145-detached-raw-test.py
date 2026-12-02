#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Offline exact DM RAW copy, submit, callback, finalize and decline regression.

Real engine/authority; synthetic BIO, lower transport, locks, and ACK sink.
No Linux map execution or physical I/O; the kernel-only callback block is absent.
"""
from pathlib import Path
import os
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[3]
SOURCE = (ROOT / 'src/kernel/dm-target.c').read_text()


def extract(start, end):
    return SOURCE[SOURCE.index(start):SOURCE.index(end, SOURCE.index(start))]


HOST = r'''
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#define main existing_lower_main
#include "lower-write-aggregation.c"
#undef main
typedef uint64_t u64;
typedef uint8_t u8;
typedef uint64_t sector_t;
#define SWAPZ_SECTORS 8U
#define SWAPZ_WRITE_PIPELINE_DEPTH 1U
#define REQ_OP_WRITE 1U
#define REQ_SWAP 2U
#define REQ_PREFLUSH 4U
#define REQ_FUA 8U
#define DM_IO_VMA 1U
#define SWAPZ_DM_IO_HAS_UNSUPPORTED_BITS
#define SWAPZ_DM_IO_NOTIFY_PARAMETERS(error, context) unsigned long error, unsigned long unsupported, void *context
#define SWAPZ_DM_IO_MERGE_UNSUPPORTED(error) ((error) |= unsupported)
#define max_t(type, x, y) ((type)(x) > (type)(y) ? (type)(x) : (type)(y))
struct list_head { struct list_head *next, *prev; };
static void init_list(struct list_head *head) { head->next=head; head->prev=head; }
static void list_add(struct list_head *entry, struct list_head *head)
{ entry->next=head->next; entry->prev=head; head->next->prev=entry; head->next=entry; }
static bool list_empty(const struct list_head *head) { return head->next==head; }
struct dm_io_region { void *bdev; sector_t sector, count; };
struct dm_io_request { unsigned bi_opf; struct { unsigned type, offset; union { void *vma; } ptr; } mem;
    struct { void (*fn)(unsigned long,unsigned long,void *); void *context; } notify; void *client; };
struct backing { void *bdev; };
struct swapz_prepared_page { int state; bool zero; u8 raw_bytes[SWAPZ_BLOCK_BYTES]; };
#define SWAPZ_PREPARATION_ERROR (-1)
#define SWAPZ_PREPARATION_READY_COMPRESSED 1
#define SWAPZ_PREPARATION_READY_RAW 2
#define SWAPZ_CLOSE_IDLE 1
#include "window-policy.h"
static void atomic_set(int *value,int replacement) { *value=replacement; }
static void atomic_set_release(int *value,int replacement) { *value=replacement; }
static int atomic_read(const int *value) { return *value; }
static void atomic_inc(int *value) { ++*value; }
static void atomic_dec(int *value) { --*value; }
static u64 atomic64_read(const u64 *value) { return *value; }
#define spin_lock_irqsave(lock, flags) do { if (*(lock)) abort(); *(lock)=1; (flags)=0; } while (0)
#define spin_unlock_irqrestore(lock, flags) do { (void)(flags); if (!*(lock)) abort(); *(lock)=0; } while (0)
static void mutex_unlock(int *lock) { if (!*lock) abort(); *lock=0; }
static void mod_delayed_work(void *queue,int *worker,unsigned delay) { (void)queue;(void)delay; ++*worker; }
static int swapz_preparation_read_state(const int *state) { return *state; }
static void swapz_preparation_release_slot(unsigned *mask,unsigned slot) { *mask |= 1U<<slot; }

#define likely(x) (x)
#define READ_ONCE(x) (x)
#define WRITE_ONCE(x, v) ((x) = (v))
#define smp_load_acquire(p) (*(p))
struct bio_vec { u8 *bv_page; size_t bv_offset, bv_len; };
struct bvec_iter { size_t bi_size, index; };
struct swapz_ack_dwell_batch { u64 delivered_ns; };
struct swapz_bio_ref { u64 published_ns; bool published_deferred;
    struct swapz_ack_dwell_batch *ack_batch;
    struct list_head list; struct bio *bio; struct swapz_prepared_page *prepared_page;
    int preparation_error, preparation_submitter_active; u64 admitted_ns, lane_owned_ns; };
struct bio { struct bvec_iter bi_iter; struct bio_vec vecs[3]; size_t nvec; unsigned bi_opf;
    struct swapz_bio_ref entry; unsigned acks; int status, preparation_error; };
#define bio_iter_iovec(b, it) ((b)->vecs[(it).index])
#define bio_for_each_segment(v, b, it) \
    for ((it).index = 0; (it).index < (b)->nvec && \
         (((v) = (b)->vecs[(it).index]), true); ++(it).index)
static void *kmap_local_page(u8 *p) { return p; }
static void kunmap_local(void *p) { (void)p; }
struct swapz_inflight_write { struct swapz_dm *ctx; struct swapz_io_run run; bool active, lower_done;
    int lower_error; u64 lower_start_ns, lower_end_ns, lane_epoch;
    u64 commit_start_ns, prepare_nonio_ns; bool submitter_dispatched;
    swapz_u8 count, raw[SWAPZ_MAX_RECORDS]; struct bio *bios[SWAPZ_MAX_RECORDS]; };
struct swapz_dm { struct swapz_engine engine; struct swapz_authority authority;
    struct { bool active; } gc_recovery;
    struct swapz_inflight_write inflight_write; unsigned inflight_count;
    bool failed, retained_single_tail_deferred, single_tail_lower_done_seen;
    bool defer_upper_completions; struct list_head incoming, preparation_incoming;
    swapz_u8 batch_count; unsigned preparation_queued;
    bool accepting, async_prepare, singleton_fast_close, pack_close_pending_tail_sample;
    bool submitter_dispatch_active, worker_has_immediate_followup;
    swapz_u8 retain_ms; int next_window_close, ordered_owner, queue_lock, lower_write_active;
    int submitter_preparation_active, submitter_lanes[1], worker;
    unsigned submitter_lane_free_mask, submitter_dispatches, submitter_dispatch_declines;
    void *workqueue, *io_client; struct backing *backing;
    swapz_u32 physical_blocks, data_start_block, *segment_backing_pages;
    u8 *segment_trimmed; unsigned write_fault_nth, write_fault_calls, write_fault_injected;
    u64 lane_profile_epoch, prep_lower_write_samples, prep_lower_write_start_queued;
    u64 prep_lower_write_start_nonempty, prep_lower_write_end_queued, prep_lower_write_end_nonempty;
    u64 lower_write_submitted_bytes, lower_write_submitted_reqs, pipeline_async_runs;
    swapz_u8 pipeline_active_max;
    int last_error; struct bio *deferred;
    u64 pipeline_finalize_waits, pipeline_finalize_wait_wall_ns;
    u64 lower_write_wall_ns, lower_write_service_ewma_ns, lower_write_block_service_ewma_ns;
    u64 physical_write_bytes, physical_write_reqs, write_wait_le_1ms, write_wait_1_to_4ms;
    u64 write_wait_gt_4ms, engine_publish_wall_ns, engine_publish_crc_wall_ns;
    u64 window_commit_wall_ns, window_commit_nonio_wall_ns, pipeline_active_wall_ns;
    u64 pipeline_post_lower_wall_ns, accepted_work_lower_idle_post_lower_ns;
    u64 logical_write_bytes, raw_pages, compressed_pages, pipeline_completed_runs;
    bool lane_published; };
static u64 clock_ns;
static u64 ktime_get_ns(void) { return ++clock_ns; }
static bool completion_done(const bool *done) { return *done; }
static void complete(bool *done) { if (*done) abort(); *done=true; }
static void reinit_completion(bool *done) { *done=false; }
static void wait_for_completion(bool *done) { (void)done; abort(); }
static u64 div_u64(u64 n, unsigned d) { return n/d; }
static void *dm_per_bio_data(struct bio *bio, size_t size) { (void)size; return &bio->entry; }

static void swapz_fail(struct swapz_dm *ctx, int error) { ctx->failed = true; ctx->last_error = error; }
static const char *swapz_failure_category(int error) { (void)error; return "test"; }
static void swapz_fail_at(struct swapz_dm *ctx, int error, const char *op,
                          const char *category, const char *phase)
{ (void)op; (void)category; (void)phase; swapz_fail(ctx,error); }
static void swapz_complete(struct bio *bio, int error)
{ if (bio->acks++) abort(); bio->status = error; }
static void swapz_defer_upper_completion(struct swapz_dm *ctx, struct bio *bio)
{ if (ctx->deferred) abort(); ctx->deferred = bio; }
static void swapz_deliver_upper_completions(struct swapz_dm *ctx)
{ if (ctx->deferred) { swapz_complete(ctx->deferred,0); ctx->deferred=NULL; } }
static void swapz_lane_gap_publish(struct swapz_dm *ctx,u64 a1,u64 a2,u64 a3,u64 a4,bool ok)
{ (void)a1;(void)a2;(void)a3;(void)a4; ctx->lane_published=ok; }
static void swapz_lane_gap_ack_flush(struct swapz_dm *ctx, struct swapz_ack_dwell_batch *batch)
{ (void)ctx; (void)batch; }
/* Deterministic other-producer terminal election while this finalizer waits. */
static struct swapz_dm *independent_failure_during_raw_wait;
static int swapz_wait_raw_selected_preparation(struct bio *bio)
{
    if (independent_failure_during_raw_wait) {
        struct swapz_dm *ctx = independent_failure_during_raw_wait;
        independent_failure_during_raw_wait = NULL;
        swapz_fail(ctx, -EILSEQ);
    }
    return bio->preparation_error;
}
static void swapz_count_verified_zswap_writeback_commit(struct swapz_dm *ctx, struct bio *bio)
{ (void)ctx; (void)bio; }
static struct dm_io_request pending_request;
static struct dm_io_region pending_region;
static bool request_pending;
static int swapz_dm_io(struct dm_io_request *request,struct dm_io_region *region,void *unused)
{
    (void)unused;
    if (request_pending || request->bi_opf != (REQ_OP_WRITE|REQ_SWAP) || !request->notify.fn) abort();
    pending_request=*request; pending_region=*region; request_pending=true;
    return 0; /* No RAM copy or callback until the caller explicitly delivers. */
}
static void swapz_invalidate_read_caches_range(struct swapz_dm *ctx,swapz_u32 block,swapz_u16 blocks)
{ (void)ctx;(void)block;(void)blocks; }
static void swapz_end_accepted_lower_idle(struct swapz_dm *ctx,u64 now) { (void)ctx;(void)now; }
static void swapz_queue_preparation_workers(struct swapz_dm *ctx) { (void)ctx; abort(); }
static void swapz_lane_gap_submit(struct swapz_dm *ctx,u64 epoch,int kind,swapz_u8 count,u64 start,u64 lower)
{ (void)ctx;(void)epoch;(void)kind;(void)count;(void)start;(void)lower; }
static void swapz_submitter_prepare_payload(struct swapz_dm *ctx,struct swapz_bio_ref *entry,int *lane)
{ (void)ctx;(void)entry;(void)lane; }
static void swapz_note_accepted_lower_idle_wake(struct swapz_dm *ctx) { (void)ctx; }
static void swapz_process(struct swapz_dm *ctx,struct bio *bio) { (void)ctx;(void)bio; abort(); }
static void swapz_flush_window(struct swapz_dm *ctx) { (void)ctx; abort(); }
/* EXTRACT */
static struct swapz_dm ctx;
static struct backing fake_backing;
static u8 original[SWAPZ_BLOCK_BYTES], staged[SWAPZ_BLOCK_BYTES], old_bytes[SWAPZ_BLOCK_BYTES];
static int scenario(unsigned fault)
{
    struct bio bio = { .bi_iter = {SWAPZ_BLOCK_BYTES, 0}, .nvec = 2,
        .vecs = {{original,0,1024},{original,1024,3072}} };
    struct swapz_inflight_write *slot = &ctx.inflight_write;
    swapz_u8 prepared = 0;
    struct swapz_tx prior;
    swapz_u32 logical = 0;
    struct swapz_map previous;
    CHECK(setup() == 0);
    memset(&ctx,0,sizeof(ctx));
    ctx.authority = a; ctx.engine = e; ctx.engine.authority = &ctx.authority;
    init_list(&ctx.incoming); init_list(&ctx.preparation_incoming);
    ctx.backing=&fake_backing; ctx.physical_blocks=PHYSICAL;
    ctx.accepting=true; ctx.lane_profile_epoch=1;
    for (size_t i=0;i<sizeof(original);++i) original[i]=(u8)(i*13U+i/17U);
    memset(old_bytes,0x5a,sizeof(old_bytes));
    CHECK(swapz_stage(&ctx.authority,&logical,1,1,&prior)==0);
    memcpy(media+(size_t)prior.start_block*SWAPZ_BLOCK_BYTES,old_bytes,sizeof(old_bytes));
    CHECK(swapz_finish_raw(&ctx.authority,&prior,old_bytes,1,0)==0);
    previous=maps[0];
    CHECK(previous.valid && previous.raw);
    memset(staged,0x99,sizeof(staged));
    if (fault == 1) {
        bio.vecs[1].bv_len = 3073;
        CHECK(swapz_copy_bio(&bio,staged,false) == -EINVAL);
        /* A malformed late segment may no longer partially replace staging. */
        for (size_t byte = 0; byte < sizeof(staged); ++byte)
            CHECK(staged[byte] == 0x99);
        CHECK(!ctx.authority.batch_pending && !memcmp(&previous,&maps[0],sizeof(previous)) && !run_calls);
        puts("scenario 1: PASS partial recopy refused before staging");
        return 0;
    }
    CHECK(swapz_copy_bio(&bio,staged,false) == 0);
    pages[0] = (struct swapz_compressed_page){.logical_page=0,.payload=staged,
        .length=SWAPZ_BLOCK_BYTES,.raw=1};
    slot->run.bytes=bulk; slot->run.txs=bulk_txs;
    CHECK(swapz_engine_prepare_batched_run(&ctx.engine,pages,1,&slot->run,&prepared,0)==0);
    CHECK(prepared==1 && slot->run.blocks==1 && slot->run.raw[0] && !run_calls);
    memset(staged,0,sizeof(staged));
    CHECK(!memcmp(slot->run.bytes,original,sizeof(original)) && !memcmp(&previous,&maps[0],sizeof(previous)));
    slot->ctx=&ctx; slot->count=1; slot->raw[0]=1; slot->bios[0]=&bio;
    slot->submitter_dispatched=true; slot->commit_start_ns=ktime_get_ns();
    CHECK(swapz_submit_inflight_write(&ctx,slot)==0);
    CHECK(request_pending && ctx.inflight_count==1 && ctx.lower_write_active==1);
    CHECK(pending_request.mem.ptr.vma==slot->run.bytes && pending_region.count==SWAPZ_SECTORS);
    CHECK(pending_region.sector==(sector_t)slot->run.start_block*SWAPZ_SECTORS);
    ctx.defer_upper_completions=true;
    CHECK(swapz_finalize_inflight_write(&ctx,false)==0 && !bio.acks && ctx.inflight_count==1);
    CHECK(!memcmp(&previous,&maps[0],sizeof(previous)) && ctx.authority.batch_pending);
    if (fault != 2) memcpy(media+(size_t)slot->run.start_block*SWAPZ_BLOCK_BYTES,pending_request.mem.ptr.vma,sizeof(original));
    request_pending=false;
    pending_request.notify.fn(fault==2 || fault==3, fault==7, pending_request.notify.context);
    CHECK(!ctx.lower_write_active && ctx.worker==1 && slot->lower_done && !bio.acks);
    if (fault==4) slot->lower_end_ns=0;
    if (fault==5) bio.preparation_error=-EINVAL;
    if (fault==6) swapz_fail(&ctx,-ENOSPC);
    if (fault==8) independent_failure_during_raw_wait=&ctx;
    int expected = fault==0 ? 0 : fault==4 ? -EUCLEAN : fault==5 ? -EINVAL : fault==6 ? -ENOSPC : fault==8 ? -EILSEQ : fault==7 ? -EOPNOTSUPP : -EIO;
    CHECK(swapz_finalize_inflight_write(&ctx,false)==expected);
    CHECK(!ctx.inflight_count && !ctx.authority.batch_pending && !ctx.authority.in_flight);
    if (!fault) {
        CHECK(ctx.lane_published);
        CHECK(!bio.acks && ctx.deferred==&bio && maps[0].valid && maps[0].raw && maps[0].generation==previous.generation+1U);
        CHECK(swapz_verify_raw(&ctx.authority,0,media+(size_t)maps[0].start_block*SWAPZ_BLOCK_BYTES)==0);
        CHECK(!memcmp(media+(size_t)maps[0].start_block*SWAPZ_BLOCK_BYTES,original,sizeof(original)));
        swapz_deliver_upper_completions(&ctx);
    } else {
        CHECK(!ctx.deferred && ctx.failed && !ctx.lane_published);
        /* Late codec or independent producer failure is after real authority
         * publication: keep exact bytes and generation, not a false rollback. */
        if (fault==5 || fault==8) {
            CHECK(maps[0].generation == previous.generation+1U);
            CHECK(!memcmp(media+(size_t)maps[0].start_block*SWAPZ_BLOCK_BYTES,
                          original,sizeof(original)));
        }
        else {
            CHECK(!memcmp(&previous,&maps[0],sizeof(previous)));
            CHECK(swapz_verify_raw(&ctx.authority,0,media+(size_t)previous.start_block*SWAPZ_BLOCK_BYTES)==0);
            CHECK(!memcmp(media+(size_t)previous.start_block*SWAPZ_BLOCK_BYTES,old_bytes,sizeof(old_bytes)));
        }
    }
    CHECK(bio.acks==1 && bio.status==expected);
    CHECK(swapz_finalize_inflight_write(&ctx,false)==0);
    swapz_deliver_upper_completions(&ctx);
    CHECK(bio.acks==1);
    printf("scenario %u: PASS status=%d\n",fault,expected);
    return 0;
}
static int requeue(void)
{
    struct bio oldest={0}, younger={0};
    struct swapz_prepared_page prepared={.state=SWAPZ_PREPARATION_READY_RAW};
    CHECK(setup()==0);
    memset(&ctx,0,sizeof(ctx)); ctx.authority=a; ctx.engine=e;
    ctx.engine.authority=&ctx.authority; ctx.accepting=true;
    ctx.retain_ms=1; ctx.singleton_fast_close=true; ctx.ordered_owner=1;
    ctx.submitter_preparation_active=1; oldest.entry.preparation_submitter_active=1;
    oldest.entry.prepared_page=&prepared; oldest.entry.bio=&oldest;
    memset(prepared.raw_bytes,0x2b,sizeof(prepared.raw_bytes));
    init_list(&ctx.incoming); init_list(&ctx.preparation_incoming);
    init_list(&oldest.entry.list); init_list(&younger.entry.list);
    list_add(&younger.entry.list,&ctx.incoming);
    swapz_submitter_dispatch(&ctx,&oldest.entry,0);
    CHECK(ctx.incoming.next==&oldest.entry.list && oldest.entry.list.next==&younger.entry.list);
    CHECK(oldest.entry.prepared_page==&prepared && prepared.state==SWAPZ_PREPARATION_READY_RAW);
    for (size_t i=0;i<sizeof(prepared.raw_bytes);++i) CHECK(prepared.raw_bytes[i]==0x2b);
    CHECK(!oldest.acks && !younger.acks && !ctx.ordered_owner && !ctx.queue_lock);
    CHECK(!oldest.entry.preparation_submitter_active && !ctx.submitter_preparation_active);
    CHECK(ctx.submitter_lane_free_mask==1 && ctx.submitter_dispatch_declines==1 && !ctx.submitter_dispatches);
    CHECK(!request_pending && !ctx.authority.batch_pending && ctx.worker==1);
    puts("requeue: PASS exact dispatcher decline restores untouched oldest RAW snapshot");
    return 0;
}
int main(void) { for (unsigned i=0;i<9;++i) if (scenario(i)) return 1; if (requeue()) return 1; puts("ROUND145_DETACHED_RAW_PASS"); return 0; }
'''


def main():
    copy = extract('static int swapz_copy_bio(struct bio', '/*\n * A normal swap page')
    slots = extract('static bool swapz_has_inflight(const', 'static bool swapz_inflight_lower_pending(')
    finalize = extract('static int swapz_finalize_inflight_write(struct', 'static int swapz_finalize_all_inflight(struct')
    callback = extract('static void swapz_async_lower_write_done(', 'static void swapz_account_accepted_lower_idle_segment(')
    submit = extract('static inline bool swapz_backing_range_valid(', 'static int swapz_finalize_inflight_write(struct')
    flush = extract('async_detach_ready =', 'if (ctx->submitter_dispatch_active && !async_submitted && !error)')
    assert '!needs_fua && ctx->engine.bulk_enabled' in flush
    assert '!ctx->engine.verify_after_write' in flush
    dispatch = extract('static void swapz_submitter_dispatch(struct', '/*\n * Round043:')
    assert 'list_add(&entry->list, &ctx->incoming)' in dispatch
    assert dispatch.index('list_add(&entry->list') < dispatch.index('swapz_process(ctx, bio)')
    with tempfile.TemporaryDirectory(prefix='round145-raw-') as directory:
        source = Path(directory) / 'host.c'
        source.write_text(HOST.replace('/* EXTRACT */', copy + slots + callback + submit + finalize + dispatch))
        for compiler in ('gcc', 'clang'):
            binary = Path(directory) / compiler
            command = [compiler, '-std=gnu11', '-O1', '-g', '-Wall', '-Wextra', '-Werror',
                       '-fsanitize=address,undefined', '-fno-sanitize-recover=all',
                       '-fno-omit-frame-pointer', '-I', str(ROOT/'src/kernel'),
                       '-I', str(ROOT/'tests/runtime/native/io'), str(source),
                       *[str(ROOT/'src/kernel'/f'{name}.c') for name in ('engine','authority','codec')], '-o', str(binary)]
            print(compiler, 'compile', flush=True)
            subprocess.run(command, check=True, timeout=90)
            subprocess.run([str(binary)], check=True, timeout=90, env={**os.environ,
                'ASAN_OPTIONS':'halt_on_error=1:detect_leaks=1','UBSAN_OPTIONS':'halt_on_error=1:print_stacktrace=1'})


if __name__ == '__main__':
    main()
