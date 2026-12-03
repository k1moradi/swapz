#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Offline DM ordered window/ownership composition, with fixed R147 LZ4 input.

Use the R145 RAM transport shim, actual DM accept/process/flush/slot ownership,
actual engine/authority/codec, and host-only deterministic kernel primitives.
No alternate production policy, device, kernel module load, or native claim.
"""
from pathlib import Path
import os
import re
import runpy
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[3]
BASE = runpy.run_path(str(Path(__file__).with_name('round145-detached-raw-test.py')))
SOURCE = BASE['SOURCE']


def extract(signature):
    start = SOURCE.index(signature)
    opening = SOURCE.index('{', start)
    depth = 1
    for end in range(opening + 1, len(SOURCE)):
        if SOURCE[end] == '{':
            depth += 1
        elif SOURCE[end] == '}':
            depth -= 1
            if not depth:
                return SOURCE[start:end + 1] + '\n'
    raise AssertionError(signature)


def replace_exact(text, old, new):
    assert text.count(old) == 1, old
    return text.replace(old, new, 1)


def compose():
    host = BASE['HOST'].split('/* EXTRACT */')[0]
    # Reuse R145 transport and timing shims; widen only the host context.
    host = replace_exact(host, '#define SWAPZ_CLOSE_IDLE 1',
                         SOURCE[SOURCE.index('enum swapz_window_close_reason {'):SOURCE.index('/*\n * Owned only by the serialized DM worker.')])
    host = replace_exact(host, '#define SWAPZ_PREPARATION_ERROR (-1)\n#define SWAPZ_PREPARATION_READY_COMPRESSED 1\n#define SWAPZ_PREPARATION_READY_RAW 2',
                         '#define SWAPZ_PREPARATION_EMPTY 0\n#define SWAPZ_PREPARATION_PREPARING 1\n#define SWAPZ_PREPARATION_READY_COMPRESSED 2\n#define SWAPZ_PREPARATION_READY_RAW 3\n#define SWAPZ_PREPARATION_RAW_SELECTED 4\n#define SWAPZ_PREPARATION_ERROR 5\n#define SWAPZ_PREPARATION_CANCELLED 6\n#define SWAPZ_PREPARATION_CONSUMED 7')
    host = replace_exact(host, 'struct swapz_prepared_page { int state; bool zero; u8 raw_bytes[SWAPZ_BLOCK_BYTES]; };',
                         'struct swapz_prepared_page { int state, refs, length; bool zero, result_ready, payload_crc32c_valid; swapz_u32 payload_crc32c; swapz_u8 encoding; u8 raw_bytes[SWAPZ_BLOCK_BYTES], bytes[SWAPZ_BLOCK_BYTES]; };')
    host = replace_exact(host, 'struct bvec_iter { size_t bi_size, index; };', 'struct bvec_iter { size_t bi_size, index; sector_t bi_sector; };')
    host = replace_exact(host, 'int preparation_error, preparation_submitter_active;', 'struct swapz_dm *preparation_ctx; bool preparation_inline, preparation_force_raw; int preparation_error, preparation_submitter_active;')
    host = replace_exact(host, 'unsigned acks; int status, preparation_error;', 'unsigned acks; int status, preparation_error, bi_status;')
    host = replace_exact(host, 'bool lane_published; };', '''bool lane_published;
    struct swapz_pending_bio batch[SWAPZ_MAX_RECORDS];
    struct swapz_compressed_page planned[SWAPZ_MAX_RECORDS];
    u8 planned_to_batch[SWAPZ_MAX_RECORDS], used[SWAPZ_MAX_RECORDS], max_window;
    u8 batch_storage[SWAPZ_MAX_RECORDS * SWAPZ_BLOCK_BYTES], scratch_page[SWAPZ_BLOCK_BYTES];
    u8 *batch_bytes, *input_page, *predictor_page, *delta64_candidate_page;
    struct swapz_map *maps;
    swapz_u32 *segment_mapped_pages;
    struct swapz_prepared_page *preparation_pages;
    int preparation_slots_in_use, preparation_ready_current, preparation_tail_credit;
    uint64_t preparation_free_mask;
    int retention_timer, ordered_delta64;
    void *lz4_workmem;
    enum swapz_burst_close_site next_burst_close_site;
    enum swapz_pack_close_cause next_pack_close_cause;
    u8 next_burst_close_target, retained_tail_target, retained_chain_completed;
    u8 retained_window_read_bypasses, singleton_deadline_streak;
    bool accepted_burst_pack_ready, retained_post_pack_read_boundary, retained_wave_interrupted;
    bool retained_wave_read_seen, single_pack_deferred, work_conserving_window, prepublication_fua;
    bool invalidate_cache_on_write_admit;
    u64 window_bins[6], window_size_counts[SWAPZ_MAX_RECORDS + 1];
    u64 window_close_reasons[SWAPZ_CLOSE_REASON_COUNT], one_page_close_reasons[SWAPZ_CLOSE_REASON_COUNT];
    u64 lz4_size_bins[6], upper_write_completed_err, upper_write_completed_ok;
    u64 io_failures;
    u64 accepted_burst_read_caps, engine_pack_wall_ns, engine_plan_wall_ns, k1_ready_wait_deadline,
        k1_ready_wait_fence, k1_ready_wait_full, k1_ready_wait_max_records, k1_ready_wait_other,
        k1_ready_wait_pack_ready, k1_ready_wait_records, k1_ready_wait_wall_ns, k1_ready_wait_windows,
        lz4_accepted_bytes, lz4_attempts, lz4_wall_ns, one_page_windows, ordered_copy_fallback_pages,
        ordered_crc_wall_ns, ordered_direct_lz4_pages, ordered_lz4_page_ewma_ns, ordered_write_copy_bytes,
        ordered_write_copy_wall_ns, pack_close_burst_admission, pack_close_burst_count_17_64,
        pack_close_burst_count_5_8, pack_close_burst_count_9_16, pack_close_burst_count_le4,
        pack_close_burst_overshoot, pack_close_burst_target, pack_close_burst_target_17_64,
        pack_close_burst_target_5_8, pack_close_burst_target_9_16, pack_close_burst_target_le4,
        pack_close_burst_worker, pack_close_service_dry, pack_close_tail_target, pack_close_tail_target_2,
        pack_close_tail_target_3, pack_close_tail_target_4, pack_close_tail_target_le4,
        pipeline_collected_pages, pipeline_read_bypass_skips, single_tail_other_clears,
        sync4_last_done_ns, sync4_lower_write_ns, sync4_nonio_ns, sync4_reissue_gap_ns,
        sync4_reissue_samples, sync4_wall_ns, sync4_windows, win1_deadline_deferred_tail,
        win1_idle_deferred_tail, win1_pack_read_bypass, win1_pack_tail_target,
        win1_pack_wave_interrupted, window_age_101_1000us, window_age_gt_1000us,
        window_age_le_100us, window_age_max_ns, window_age_sum_ns, window_first_ns,
        window_gc_pressure, window_records_total, window_sort_wall_ns, windows,
        work_conserving_compressed_ready, work_conserving_raw_not_ready, work_conserving_raw_ready,
        zero_elided_pages, reordered_records, deadline_after_read, deadline_before_bio,
        lower_read_submitted_reqs, retained_read_bypasses;
    };''')
    # Remove R145's scenario-specific mocks; use the actual DM bodies below.
    for start, end in (
        ('static void swapz_fail(struct', 'static void swapz_defer_upper_completion('),
        ('/* Deterministic other-producer', 'static void swapz_count_verified_zswap_writeback_commit('),
        ('static void swapz_process(struct', None),
    ):
        begin = host.index(start)
        finish = host.index(end, begin) if end else len(host)
        host = host[:begin] + host[finish:]
    host = replace_exact(host, 'static void swapz_defer_upper_completion(', 'static void swapz_complete(struct bio *, int);\nstatic void swapz_defer_upper_completion(')
    host = replace_exact(host, 'static void *dm_per_bio_data(struct bio *bio, size_t size) { (void)size; return &bio->entry; }',
                         'static void *dm_per_bio_data(struct bio *bio, size_t size) { assert(size == sizeof(bio->entry) && !bio->acks); return &bio->entry; }')
    host = replace_exact(host, 'static void swapz_preparation_release_slot(unsigned *mask,unsigned slot) { *mask |= 1U<<slot; }',
                         'static void swapz_preparation_release_slot(uint64_t *mask,unsigned slot) { assert(slot < 64); *mask |= UINT64_C(1)<<slot; }')
    host = replace_exact(host, 'static void wait_for_completion(bool *done) { (void)done; abort(); }', 'static void wait_for_completion(bool *done);')
    host = replace_exact(host, '#include <stdbool.h>', '#include <assert.h>\n#include <limits.h>\n#include <lz4.h>\n#include <stdbool.h>')
    for signature in ('static void list_add(', 'static void atomic_set_release(',
                      'static int atomic_read(', 'static void mutex_unlock(',
                      'static void swapz_submitter_prepare_payload(',
                      'static void swapz_note_accepted_lower_idle_wake('):
        start = host.index(signature)
        end = host.index('}', host.index('{', start)) + 1
        host = host[:start] + host[end:]
    # Preserve the exact R145 callback and submit functions. No production
    # function body is modified by this composer.
    names = (
        'static void swapz_prepared_put(', 'static void swapz_release_prepared(',
        'static int swapz_wait_raw_selected_preparation(', 'static void swapz_fail_at(',
        'static void swapz_fail(struct', 'static void swapz_complete(struct',
        'static int swapz_copy_bio(struct', 'static const u8 *swapz_map_single_bio_input(',
        'static int swapz_copy_bio_accounted(', 'static void swapz_memcpy_accounted(',
        'static bool swapz_has_inflight(', 'static struct swapz_inflight_write *swapz_inflight_head_slot(',
        'static struct swapz_inflight_write *swapz_inflight_tail_slot(',
        'static bool swapz_inflight_run_touches_logical(', 'static void swapz_async_lower_write_done(',
        'static void swapz_mark_segments_dirty(', 'static inline bool swapz_backing_range_valid(',
        'static inline sector_t swapz_backing_data_sector(', 'static int swapz_submit_inflight_write(',
        'static int swapz_finalize_inflight_write(', 'static int swapz_finalize_all_inflight(',
        'static void swapz_order_window_greedy(', 'static void swapz_order_window(',
        'static int swapz_flush_window(', 'static bool swapz_map_extent_bounds_valid(',
        'static int swapz_accept_write(', 'static bool swapz_read_is_independent(', 'static void swapz_process(',
    )
    return host + SHIMS + '\n'.join(extract(name) for name in names) + MAIN


SHIMS = r'''
#define unlikely(x) (x)
#define min_t(type, x, y) ((type)(x) < (type)(y) ? (type)(x) : (type)(y))
#define WARN_ON_ONCE(x) assert(!(x))
#define smp_store_release(p, v) (*(p) = (v))
#define DMERR(...) ((void)sizeof(snprintf(NULL, 0, __VA_ARGS__)))
#define SWAPZ_CODEC_FAULT_INLINE 3
#define u32 uint32_t
#define REQ_OP_READ 16U
#define REQ_OP_DISCARD 32U
/* Preserve the actual production enum type for process(). */
enum req_op { FAKE_OP_UNUSED = 0, FAKE_WRITE = REQ_OP_WRITE, FAKE_READ = REQ_OP_READ, FAKE_DISCARD = REQ_OP_DISCARD };
static enum req_op bio_op(const struct bio *bio) { return (enum req_op)(bio->bi_opf & (REQ_OP_WRITE | REQ_OP_READ | REQ_OP_DISCARD)); }
static size_t bio_sectors(const struct bio *bio) { return bio->bi_iter.bi_size / 512U; }
static int errno_to_blk_status(int error) { return error; }
static void atomic64_inc(u64 *counter) { ++*counter; }
static bool refcount_dec_and_test(int *refs) { assert(*refs > 0); return --*refs == 0; }
static int swapz_preparation_consume_ready(int *state) {
    int old = *state;
    if (old == SWAPZ_PREPARATION_READY_COMPRESSED || old == SWAPZ_PREPARATION_READY_RAW) *state = SWAPZ_PREPARATION_CONSUMED;
    return old;
}
static int swapz_preparation_select_raw(int *state) { if (*state == SWAPZ_PREPARATION_PREPARING) *state = SWAPZ_PREPARATION_RAW_SELECTED; return *state; }
static int swapz_preparation_retire(int *state) { if (*state == SWAPZ_PREPARATION_PREPARING) return *state = SWAPZ_PREPARATION_CANCELLED; return swapz_preparation_consume_ready(state); }
static void swapz_lane_gap_ack(struct swapz_dm *ctx, struct swapz_bio_ref *entry) { (void)ctx; (void)entry; }
static const char *swapz_failure_category(int error) { (void)error; return "fixture"; }
static void bio_endio(struct bio *bio) { assert(!bio->acks++); bio->status = bio->bi_status; }
static void hrtimer_cancel(int *timer) { (void)timer; }
static void swapz_account_single_tail_terminal(struct swapz_dm *ctx, bool one, bool two) { (void)ctx;(void)one;(void)two; }
static void swapz_lane_gap_sync_window_begin(struct swapz_dm *ctx, unsigned count, u64 time) { (void)ctx;(void)count;(void)time; }
static void swapz_lane_gap_sync_sealed(struct swapz_dm *ctx, unsigned count) { (void)ctx;(void)count; }
static void swapz_lane_gap_sync_published(struct swapz_dm *ctx, unsigned count) { (void)ctx;(void)count; }
static void swapz_lane_gap_sync_window_end(struct swapz_dm *ctx, int error) { (void)ctx;(void)error; }
static void swapz_fail_at(struct swapz_dm *, int, const char *, const char *, const char *);
static void swapz_fail(struct swapz_dm *, int);
static unsigned fail_request, write_requests, write_blocks, flushes, gc_calls, read_block_count;
static int capacity_error;
static unsigned first_ack_during_io;
static struct bio *tracked_bios;
static unsigned tracked_count;
static void inspect_unacked(void) {
    for (unsigned index = 0; index < tracked_count; ++index)
        first_ack_during_io += tracked_bios[index].acks;
}
static int ram_write(void *opaque, swapz_u32 block, swapz_u16 blocks, const swapz_u8 *source, swapz_u16 *done) {
    struct swapz_dm *ctx = opaque;
    *done = 0;
    inspect_unacked();
    ++write_requests;
    if (write_requests == fail_request) {
        swapz_fail_at(ctx, -EIO, "write", "fixture", "lower");
        return -EIO;
    }
    assert(blocks && block + blocks <= PHYSICAL);
    memcpy(media + (size_t)block * SWAPZ_BLOCK_BYTES, source, (size_t)blocks * SWAPZ_BLOCK_BYTES);
    *done = blocks; write_blocks += blocks;
    if (ctx->prepublication_fua) ++flushes;
    return 0;
}
static int ram_extent(void *opaque, swapz_u32 block, swapz_u8 blocks, const swapz_u8 *source, swapz_u8 *done) {
    swapz_u16 completed = 0;
    int error = ram_write(opaque, block, blocks, source, &completed);
    *done = (swapz_u8)completed;
    return error;
}
static int swapz_lower_write_run(struct swapz_dm *ctx, swapz_u32 block, swapz_u16 blocks, const swapz_u8 *source, swapz_u16 *done) { return ram_write(ctx, block, blocks, source, done); }
static int ram_read(void *opaque, swapz_u32 block, swapz_u8 blocks, swapz_u8 *out) { read_block_count += blocks; return read_blocks(opaque, block, blocks, out); }
static void deliver_lower(unsigned long error, unsigned long unsupported) {
    assert(request_pending);
    inspect_unacked();
    if (!error && !unsupported) {
        size_t bytes = (size_t)pending_region.count * 512U;
        memcpy(media + (size_t)pending_region.sector * 512U, pending_request.mem.ptr.vma, bytes);
        write_blocks += (unsigned)(bytes / SWAPZ_BLOCK_BYTES);
    }
    ++write_requests;
    request_pending = false;
    pending_request.notify.fn(error, unsupported, pending_request.notify.context);
}
static void wait_for_completion(bool *done) { if (!*done && request_pending) deliver_lower(0, 0); assert(*done); }
static int swapz_gc_compact_one(struct swapz_dm *ctx) { (void)ctx; ++gc_calls; return capacity_error ? capacity_error : -ENOSPC; }
#include "gc-recovery-policy.h"
static void swapz_observe_prepared_lz4_cost(struct swapz_dm *ctx, struct swapz_prepared_page *p, int state) { (void)ctx;(void)p;(void)state; }
static int swapz_maybe_inject_codec_fault(struct swapz_dm *ctx, int where) { (void)ctx;(void)where; return 0; }
static int swapz_compress_page(struct swapz_dm *ctx, const u8 *input, u8 *out, u8 *predictor, u8 *candidate, void *work, u64 *time, u8 *encoding, int *stats, bool *zero) {
    (void)ctx;(void)predictor;(void)candidate;(void)work;(void)time;(void)stats;
    *encoding = SWAPZ_ENCODING_LZ4;
    *zero = true;
    for (unsigned i = 0; i < SWAPZ_BLOCK_BYTES; ++i) if (input[i]) { *zero = false; break; }
    return LZ4_compress_default((const char *)input, (char *)out, SWAPZ_BLOCK_BYTES, SWAPZ_MAX_COMPRESSED);
}
static void swapz_window_admit_clock(struct swapz_dm *ctx) { if (!ctx->batch_count) ctx->window_first_ns = ktime_get_ns(); }
static void swapz_record_pack_geometry(struct swapz_dm *ctx) { (void)ctx; }
static void swapz_resolve_single_tail_companion(struct swapz_dm *ctx) { (void)ctx; }
static void swapz_refresh_accepted_followup(struct swapz_dm *ctx) { (void)ctx; }
static int swapz_issue_flush(struct swapz_dm *ctx) { (void)ctx; ++flushes; return 0; }
static int swapz_discard_dead_segment(struct swapz_dm *ctx, swapz_u32 segment) { (void)ctx;(void)segment; return 0; }
static int swapz_raw_write(struct swapz_dm *ctx, struct bio *bio, swapz_u32 logical) { (void)ctx;(void)bio;(void)logical; abort(); }
static void swapz_invalidate_read_caches(struct swapz_dm *ctx) { swapz_engine_invalidate_read_cache(&ctx->engine); }
static int swapz_gc_require_foreground(struct swapz_dm *ctx) { (void)ctx; abort(); }
static u64 swapz_first_record_deadline_ns(struct swapz_dm *ctx) { (void)ctx; return UINT64_MAX; }
static bool swapz_retention_expired(struct swapz_dm *ctx) { (void)ctx; return false; }
static void swapz_note_post_pack_read_boundary(struct swapz_dm *ctx) { (void)ctx; }
static void swapz_note_single_tail_read_bypass(struct swapz_dm *ctx) { (void)ctx; }
static int swapz_copy_bio(struct bio *, void *, bool);
static int swapz_read(struct swapz_dm *ctx, struct bio *bio) {
    swapz_u32 logical = (swapz_u32)(bio->bi_iter.bi_sector / SWAPZ_SECTORS);
    const struct swapz_map *map = &maps[logical];
    u8 decoded[SWAPZ_BLOCK_BYTES], compressed[SWAPZ_BLOCK_BYTES];
    swapz_u16 length = 0;
    if (!map->valid) memset(decoded, 0, sizeof(decoded));
    else if (map->raw) {
        int error = ram_read(ctx, map->start_block, 1, decoded);
        if (error) return error;
        error = swapz_verify_raw(&ctx->authority, logical, decoded);
        if (error) return error;
    } else {
        int error = swapz_engine_read_page(&ctx->engine, logical, compressed, sizeof(compressed), &length);
        if (error) return error;
        if (LZ4_decompress_safe((const char *)compressed, (char *)decoded, length, SWAPZ_BLOCK_BYTES) != SWAPZ_BLOCK_BYTES) return -EILSEQ;
    }
    return swapz_copy_bio(bio, decoded, true);
}
static int swapz_discard(struct swapz_dm *ctx, struct bio *bio) { return swapz_discard_page(&ctx->authority, (swapz_u32)(bio->bi_iter.bi_sector / SWAPZ_SECTORS)); }
'''

MAIN = r'''
#include <sanitizer/asan_interface.h>
static struct swapz_dm context;
static struct backing backing;
static struct swapz_prepared_page preparation[16];
static u8 originals[16][SWAPZ_BLOCK_BYTES];
static u8 compressed[16][SWAPZ_MAX_COMPRESSED];
static struct bio bios[16];
static int start_fixture(unsigned cursor) {
    CHECK(setup() == 0);
    memset(&context, 0, sizeof(context));
    memset(preparation, 0, sizeof(preparation));
    context.authority = a; context.engine = e; context.engine.authority = &context.authority;
    context.engine.io.opaque = &context;
    context.engine.io.write_run = ram_write; context.engine.io.write_extent = ram_extent; context.engine.io.read_blocks = ram_read;
    context.engine.io.write_sealed = NULL; context.engine.io.write_published = NULL;
    context.engine.bulk_enabled = 2; context.engine.max_read_blocks_per_record = 2;
    context.accepting = true; context.max_window = SWAPZ_MAX_RECORDS;
    context.batch_bytes = context.batch_storage; context.input_page = context.scratch_page;
    context.maps = maps; context.preparation_pages = preparation;
    context.backing = &backing; context.physical_blocks = PHYSICAL; context.lane_profile_epoch = 1;
    context.inflight_write.ctx = &context; context.inflight_write.run.bytes = bulk;
    context.inflight_write.run.txs = bulk_txs;
    init_list(&context.incoming); init_list(&context.preparation_incoming);
    for (unsigned index = 0; index < cursor; ++index) {
        struct swapz_tx tx; swapz_u32 logical = 127;
        CHECK(swapz_stage(&context.authority, &logical, 1, 1, &tx) == 0);
        CHECK(swapz_finish_raw(&context.authority, &tx, media, 1, 0) == 0);
    }
    CHECK(context.authority.next_block == cursor);
    write_requests = write_blocks = read_block_count = flushes = gc_calls = fail_request = first_ack_during_io = 0;
    capacity_error = 0; tracked_count = 0; tracked_bios = NULL;
    CHECK(!request_pending);
    return 0;
}
static void init_bio(struct bio *bio, unsigned logical, unsigned flags, u8 *bytes) {
    memset(bio, 0, sizeof(*bio)); bio->bi_opf = flags;
    bio->bi_iter.bi_size = SWAPZ_BLOCK_BYTES; bio->bi_iter.bi_sector = logical * SWAPZ_SECTORS;
    bio->nvec = 2; bio->vecs[0] = (struct bio_vec){bytes, 0, 1024};
    bio->vecs[1] = (struct bio_vec){bytes, 1024, 3072};
    bio->entry.preparation_ctx = &context;
}
static void seed_trial(uint32_t *state, unsigned trial) {
    static const unsigned lengths[16] = {3238,2429,2393,1374,370,3472,724,454,2188,279,2421,2164,619,1902,1447,1689};
    for (unsigned index = 0; index < 16; ++index) {
        unsigned entropy = lengths[index] - 25U;
        if (trial) entropy = 128U + (lengths[index] + 37U * trial + 97U * index) % 3200U;
        memset(originals[index], 0, SWAPZ_BLOCK_BYTES);
        for (unsigned byte = 0; byte < entropy; ++byte) {
            *state ^= *state << 13; *state ^= *state >> 17; *state ^= *state << 5;
            originals[index][byte] = (u8)*state;
        }
        int length = LZ4_compress_default((const char *)originals[index], (char *)compressed[index], SWAPZ_BLOCK_BYTES, SWAPZ_MAX_COMPRESSED);
        assert(length > 0);
        pages[index] = (struct swapz_compressed_page){.logical_page=index, .payload=compressed[index], .length=(swapz_u16)length, .encoding=SWAPZ_ENCODING_LZ4};
    }
}
static int check_reads(unsigned count) {
    for (unsigned index = 0; index < count; ++index) {
        struct bio read_bio; u8 decoded[SWAPZ_BLOCK_BYTES];
        init_bio(&read_bio, index, REQ_OP_READ, decoded);
        swapz_engine_invalidate_read_cache(&context.engine);
        CHECK(swapz_read(&context, &read_bio) == 0);
        CHECK(!memcmp(decoded, originals[index], sizeof(decoded)));
    }
    return 0;
}
static int find_witness(unsigned *witness) {
    uint32_t state = 0x147a5001U;
    for (unsigned trial = 0; trial < 1; ++trial) {
        swapz_u8 count; unsigned baseline, alternative, baseline_blocks, baseline_requests, baseline_reads;
        CHECK(start_fixture(251) == 0); seed_trial(&state, trial);
        CHECK(swapz_engine_write_window_batched_read_cap(&context.engine, pages, 16, &count, 2) == 0 && count == 16);
        baseline_blocks = write_blocks; baseline_requests = write_requests;
        baseline = write_blocks + (unsigned)context.authority.alignment_hole_blocks_foreground;
        CHECK(check_reads(16) == 0); baseline_reads = read_block_count;
        /* setup() overwrites pages: retain fixed LZ4 payload descriptors across resets. */
        struct swapz_compressed_page saved[16]; memcpy(saved, pages, sizeof(saved));
        CHECK(start_fixture(251) == 0); memcpy(pages, saved, sizeof(saved));
        CHECK(swapz_engine_write_window_batched_read_cap(&context.engine, pages, 11, &count, 2) == 0 && count == 11);
        CHECK(swapz_engine_write_window_batched_read_cap(&context.engine, pages + 11, 5, &count, 2) == 0 && count == 5);
        alternative = write_blocks + (unsigned)context.authority.alignment_hole_blocks_foreground;
        CHECK(check_reads(16) == 0);
        if (baseline == 10 && alternative == 7 && baseline_blocks == 7 && write_blocks == 7 && baseline_requests == write_requests && baseline_reads == read_block_count) {
            printf("R147_FIXED_WITNESS trial=%u M=%u C=%u->%u requests=%u cold=%u\n", trial, write_blocks, baseline, alternative, write_requests, read_block_count);
            *witness = trial; return 0;
        }
    }
    CHECK(0); return 1;
}
static void populate(unsigned witness) {
    uint32_t state = 0x147a5001U;
    for (unsigned trial = 0; trial <= witness; ++trial) seed_trial(&state, trial);
}
static int admit_range(unsigned begin, unsigned end) {
    context.async_prepare = true;
    for (unsigned index = begin; index < end; ++index) {
        struct swapz_prepared_page *slot = &preparation[index];
        init_bio(&bios[index], index, REQ_OP_WRITE, originals[index]);
        slot->state = SWAPZ_PREPARATION_READY_COMPRESSED; slot->refs = 1;
        slot->length = pages[index].length; slot->encoding = SWAPZ_ENCODING_LZ4;
        memcpy(slot->bytes, pages[index].payload, (size_t)slot->length);
        memcpy(slot->raw_bytes, originals[index], SWAPZ_BLOCK_BYTES);
        bios[index].entry.prepared_page = slot;
        ++context.preparation_slots_in_use; ++context.preparation_ready_current;
        CHECK(swapz_accept_write(&context, &bios[index]) == 0);
        CHECK(!bios[index].acks && !bios[index].entry.prepared_page && !slot->refs);
        CHECK(context.preparation_free_mask & (UINT64_C(1) << index));
        memset(slot->raw_bytes, 0xec, SWAPZ_BLOCK_BYTES); memset(slot->bytes, 0xec, SWAPZ_BLOCK_BYTES);
        CHECK(!context.preparation_slots_in_use && !context.preparation_ready_current);
        CHECK(!swapz_copy_bio(&bios[index], context.input_page, false));
        CHECK(!memcmp(context.input_page, originals[index], SWAPZ_BLOCK_BYTES));
    }
    tracked_bios = bios + begin; tracked_count = end - begin;
    CHECK(context.batch_count == end - begin && !context.authority.batch_pending);
    return 0;
}
static int admit_all(unsigned witness) {
    populate(witness);
    CHECK(admit_range(0, 16) == 0 && !write_requests);
    return 0;
}
static int dm_witness(unsigned witness, unsigned fault) {
    CHECK(start_fixture(251) == 0); CHECK(admit_all(witness) == 0);
    if (fault == 1) fail_request = 2;
    context.next_window_close = SWAPZ_CLOSE_FULL;
    int result = swapz_flush_window(&context);
    if (request_pending) { CHECK(!result); deliver_lower(0, 0); CHECK(!swapz_finalize_all_inflight(&context, false)); }
    CHECK(!context.batch_count && !context.inflight_count && !context.authority.batch_pending);
    CHECK(!first_ack_during_io);
    unsigned committed = 0;
    for (unsigned index = 0; index < 16; ++index) {
        CHECK(bios[index].acks == 1 && !bios[index].entry.prepared_page);
        if (maps[index].valid) ++committed;
        CHECK(bios[index].status == (fault ? -EIO : 0));
    }
    if (fault) CHECK(result == -EIO && committed && committed < 16 && context.last_error == -EIO);
    else { CHECK(!result && committed == 16); CHECK(check_reads(16) == 0); }
    printf("DM_WITNESS fault=%u committed=%u M=%u holes=%llu requests=%u copies=%llu\n", fault, committed, write_blocks, context.authority.alignment_hole_blocks_foreground, write_requests, (unsigned long long)context.ordered_write_copy_bytes);
    return 0;
}
/* A second flush is NOT equivalent to splitting placement within one owner. */
static int split_ack_boundary(void) {
    CHECK(start_fixture(251) == 0); populate(0);
    CHECK(admit_range(0, 11) == 0);
    context.next_window_close = SWAPZ_CLOSE_FULL;
    CHECK(!swapz_flush_window(&context));
    if (request_pending) { deliver_lower(0, 0); CHECK(!swapz_finalize_all_inflight(&context, false)); }
    for (unsigned index = 0; index < 11; ++index) CHECK(bios[index].acks == 1 && !bios[index].status && maps[index].valid);
    CHECK(admit_range(11, 16) == 0);
    fail_request = write_requests + 1;
    context.next_window_close = SWAPZ_CLOSE_FULL;
    int result = swapz_flush_window(&context);
    if (request_pending) { CHECK(!result); deliver_lower(1, 0); result = swapz_finalize_all_inflight(&context, false); }
    CHECK(result == -EIO && context.last_error == -EIO);
    for (unsigned index = 0; index < 11; ++index) CHECK(bios[index].acks == 1 && !bios[index].status && maps[index].valid);
    for (unsigned index = 11; index < 16; ++index) CHECK(bios[index].acks == 1 && bios[index].status == -EIO && !maps[index].valid);
    CHECK(check_reads(11) == 0 && !first_ack_during_io);
    puts("DM_SPLIT_REFUSED distinct_success_ACK_prefix=11 suffix_EIO=5"); return 0;
}
static int detached(void) {
    CHECK(start_fixture(0) == 0); CHECK(admit_all(0) == 0);
    context.next_window_close = SWAPZ_CLOSE_IDLE;
    CHECK(!swapz_flush_window(&context) && request_pending && context.inflight_count == 1);
    CHECK(!context.batch_count && !context.preparation_slots_in_use);
    for (unsigned i = 0; i < 16; ++i) CHECK(!bios[i].acks && !maps[i].valid);
    CHECK(!swapz_inflight_tail_slot(&context)); /* K=1 forbids younger callback reordering. */
    CHECK(!swapz_finalize_all_inflight(&context, false) && request_pending);
    memset(context.batch_bytes, 0xbc, sizeof(context.batch_storage));
    deliver_lower(0, 0);
    for (unsigned i = 0; i < 16; ++i) CHECK(!bios[i].acks && !maps[i].valid);
    CHECK(!swapz_finalize_all_inflight(&context, false));
    for (unsigned i = 0; i < 16; ++i) CHECK(bios[i].acks == 1 && !bios[i].status);
    CHECK(check_reads(16) == 0 && !first_ack_during_io);
    CHECK(!swapz_finalize_all_inflight(&context, false));
    puts("DM_DETACHED_IMMUTABLE_FIFO_PASS"); return 0;
}
static int fences(void) {
    CHECK(start_fixture(0) == 0); populate(0);
    struct bio first, duplicate, read_bio, fua, zero, malformed;
    u8 output[SWAPZ_BLOCK_BYTES], zeros[SWAPZ_BLOCK_BYTES] = {0};
    init_bio(&first, 0, REQ_OP_WRITE, originals[0]);
    swapz_process(&context, &first); CHECK(!first.acks && context.batch_count == 1);
    init_bio(&duplicate, 0, REQ_OP_WRITE, originals[1]);
    swapz_process(&context, &duplicate); CHECK(first.acks == 1 && !duplicate.acks && context.batch_count == 1);
    init_bio(&read_bio, 0, REQ_OP_READ, output);
    swapz_process(&context, &read_bio); CHECK(duplicate.acks == 1 && read_bio.acks == 1 && !read_bio.status && !memcmp(output, originals[1], sizeof(output)));
    init_bio(&fua, 2, REQ_OP_WRITE | REQ_FUA | REQ_PREFLUSH, originals[2]);
    swapz_process(&context, &fua); CHECK(fua.acks == 1 && !fua.status && flushes >= 2 && !context.batch_count);
    init_bio(&zero, 2, REQ_OP_WRITE, zeros);
    swapz_process(&context, &zero); CHECK(zero.acks == 1 && !zero.status && !maps[2].valid);
    init_bio(&malformed, 3, REQ_OP_WRITE, originals[3]); malformed.vecs[1].bv_len = 3073;
    memset(output, 0xa5, sizeof(output));
    CHECK(swapz_copy_bio(&malformed, output, false) == -EINVAL);
    for (unsigned i = 0; i < sizeof(output); ++i) CHECK(output[i] == 0xa5);
    context.accepting = false; context.next_window_close = SWAPZ_CLOSE_SHUTDOWN;
    CHECK(!swapz_flush_window(&context) && !context.batch_count);
    puts("DM_DUPLICATE_CONFLICT_FUA_PREFLUSH_ZERO_MALFORMED_SHUTDOWN_PASS"); return 0;
}
/* The R148 supplemental case began with absent logical maps. Exercise a
 * different boundary: overwrite a fully mapped cohort, exhaust actual
 * foreground capacity after a committed prefix, then retry only the suffix.
 * Lower transport is RAM; GC refusal is the existing host shim. */
static int capacity_read_expected(unsigned logical, const u8 *expected) {
    struct bio read_bio;
    u8 decoded[SWAPZ_BLOCK_BYTES];
    init_bio(&read_bio, logical, REQ_OP_READ, decoded);
    swapz_engine_invalidate_read_cache(&context.engine);
    swapz_process(&context, &read_bio);
    CHECK(read_bio.acks == 1 && !read_bio.status);
    CHECK(!memcmp(decoded, expected, sizeof(decoded)));
    return 0;
}
static int capacity_overwrite_prefix(void) {
    struct swapz_map before[16], after_failure[16], sentinels[2];
    u8 old_page[SWAPZ_BLOCK_BYTES];
    struct bio discard, retry[16];
    unsigned committed = 0, retried = 0;
    CHECK(start_fixture(0) == 0);
    /* Real stage/finish fills two foreground segments, retaining a sentinel
     * in each and all sixteen old RAW generations in segment one. */
    for (unsigned index = 0; index < 507; ++index) {
        struct swapz_tx tx;
        swapz_u32 logical = index < SWAPZ_SEGMENT_BLOCKS ? 126U :
            (index < SWAPZ_SEGMENT_BLOCKS + 16U ? index - SWAPZ_SEGMENT_BLOCKS : 127U);
        CHECK(!swapz_stage(&context.authority, &logical, 1, 1, &tx));
        CHECK(tx.start_block == index);
        u8 *stored = media + (size_t)tx.start_block * SWAPZ_BLOCK_BYTES;
        memset(stored, (int)logical + 1, SWAPZ_BLOCK_BYTES);
        CHECK(!swapz_finish_raw(&context.authority, &tx, stored, 1, 0));
    }
    CHECK(context.authority.next_block == 507 && context.authority.open_segment == 1);
    CHECK(maps[126].valid && maps[126].start_block < SWAPZ_SEGMENT_BLOCKS);
    CHECK(maps[127].valid && maps[127].start_block >= SWAPZ_SEGMENT_BLOCKS);
    memcpy(before, maps, sizeof(before));
    memcpy(sentinels, maps + 126, sizeof(sentinels));
    for (unsigned index = 0; index < 16; ++index) {
        CHECK(before[index].valid && before[index].raw && live[before[index].start_block] == 1);
        memset(old_page, (int)index + 1, sizeof(old_page));
        CHECK(!capacity_read_expected(index, old_page));
    }
    CHECK(!admit_all(0));
    context.next_window_close = SWAPZ_CLOSE_FULL;
    CHECK(swapz_flush_window(&context) == -ENOSPC);
    CHECK(gc_calls == 1 && write_requests == 1 && write_blocks == 3);
    CHECK(!context.failed && !context.last_error && !context.io_failures);
    CHECK(!request_pending && !context.batch_count && !context.inflight_count);
    CHECK(!context.authority.batch_pending && !context.authority.in_flight && !first_ack_during_io);
    CHECK(!context.preparation_slots_in_use && !context.preparation_ready_current && !context.preparation_tail_credit);
    CHECK((context.preparation_free_mask & UINT64_C(0xffff)) == UINT64_C(0xffff));
    CHECK(!memcmp(maps + 126, sentinels, sizeof(sentinels)));
    memcpy(after_failure, maps, sizeof(after_failure));
    for (unsigned index = 0; index < 16; ++index) {
        CHECK(bios[index].acks == 1 && !bios[index].entry.prepared_page && maps[index].valid);
        if (maps[index].generation == before[index].generation + 1U) {
            CHECK(!bios[index].status && !live[before[index].start_block]);
            CHECK(!capacity_read_expected(index, originals[index]));
            ++committed;
        } else {
            CHECK(bios[index].status == -ENOSPC && !memcmp(&maps[index], &before[index], sizeof(before[index])));
            CHECK(live[before[index].start_block] == 1);
            memset(old_page, (int)index + 1, sizeof(old_page));
            CHECK(!capacity_read_expected(index, old_page));
        }
    }
    CHECK(committed == 6 && context.upper_write_completed_ok == committed);
    CHECK(context.upper_write_completed_err == 16U - committed);
    /* Every original upper BIO has completed. Poison the host BIO array
     * before discard/retry; ASan must catch any residual production access. */
    tracked_bios = NULL; tracked_count = 0;
    __asan_poison_memory_region(bios, sizeof(bios));
    CHECK(__asan_address_is_poisoned(&bios[0].entry));
    CHECK(__asan_address_is_poisoned(&bios[15].entry));
    init_bio(&discard, 126, REQ_OP_DISCARD, originals[0]);
    swapz_process(&context, &discard);
    CHECK(discard.acks == 1 && !discard.status && !maps[126].valid);
    context.async_prepare = false;
    tracked_bios = retry;
    for (unsigned index = 0; index < 16; ++index) {
        if (after_failure[index].generation != before[index].generation) continue;
        init_bio(&retry[retried], index, REQ_OP_WRITE, originals[index]);
        swapz_process(&context, &retry[retried]);
        CHECK(!retry[retried].acks);
        tracked_count = ++retried;
    }
    context.next_window_close = SWAPZ_CLOSE_FULL;
    CHECK(!swapz_flush_window(&context));
    if (request_pending) {
        deliver_lower(0, 0);
        CHECK(!swapz_finalize_all_inflight(&context, false));
    }
    CHECK(!swapz_finalize_all_inflight(&context, false));
    CHECK(!context.failed && !first_ack_during_io && gc_calls == 1);
    CHECK(write_requests == 2 && write_blocks == 7);
    CHECK(retried == 16U - committed && context.upper_write_completed_ok == 16U);
    CHECK(context.upper_write_completed_err == retried);
    CHECK(!request_pending && !context.batch_count && !context.inflight_count);
    CHECK(!context.authority.batch_pending && !context.authority.in_flight);
    CHECK(!context.preparation_slots_in_use && !context.preparation_ready_current && !context.preparation_tail_credit);
    CHECK((context.preparation_free_mask & UINT64_C(0xffff)) == UINT64_C(0xffff));
    for (unsigned index = 0; index < retried; ++index)
        CHECK(retry[index].acks == 1 && !retry[index].status);
    for (unsigned index = 0; index < 16; ++index) {
        CHECK(maps[index].generation == before[index].generation + 1U);
        CHECK(!live[before[index].start_block]);
        if (after_failure[index].generation != before[index].generation)
            CHECK(!memcmp(&maps[index], &after_failure[index], sizeof(maps[index])));
        CHECK(!capacity_read_expected(index, originals[index]));
    }
    CHECK(!memcmp(&maps[127], &sentinels[1], sizeof(maps[127])));
    memset(old_page, 128, sizeof(old_page));
    CHECK(!capacity_read_expected(127, old_page));
    unsigned live_count = 0;
    for (unsigned block = 0; block < PHYSICAL; ++block) live_count += live[block];
    CHECK(live_count == 17);
    __asan_unpoison_memory_region(bios, sizeof(bios));
    for (unsigned index = 0; index < 16; ++index) CHECK(bios[index].acks == 1);
    printf("DM_CAPACITY_OVERWRITE_PREFIX committed=%u suffix_retry=%u ok_ACK=%llu error_ACK=%llu live=%u lower_requests=%u lower_blocks=%u\n",
           committed, retried, (unsigned long long)context.upper_write_completed_ok,
           (unsigned long long)context.upper_write_completed_err, live_count, write_requests, write_blocks);
    tracked_bios = NULL; tracked_count = 0;
    return 0;
}
int main(int argc, char **argv) {
    if (argc == 2 && !strcmp(argv[1], "--capacity-overwrite"))
        return capacity_overwrite_prefix();
    CHECK(argc == 1);
    unsigned witness;
    CHECK(find_witness(&witness) == 0);
    CHECK(dm_witness(witness, 0) == 0);
    CHECK(dm_witness(witness, 1) == 0);
    CHECK(split_ack_boundary() == 0);
    CHECK(detached() == 0);
    CHECK(fences() == 0);
    CHECK(capacity_overwrite_prefix() == 0);
    puts("ROUND148_WINDOW_OWNERSHIP_PASS"); return 0;
}
'''


def main():
    with tempfile.TemporaryDirectory(prefix='round148-window-') as directory:
        source = Path(directory) / 'host.c'
        source.write_text(compose())
        for compiler in ('gcc', 'clang'):
            executable = Path(directory) / compiler
            command = [compiler, '-std=gnu11', '-O1', '-g', '-Wall', '-Wextra', '-Werror', '-Wno-sign-compare',
                       '-fsanitize=address,undefined', '-fno-sanitize-recover=all',
                       '-fno-omit-frame-pointer', '-I', str(ROOT/'src/kernel'),
                       '-I', str(ROOT/'tests/runtime/native/io'), str(source),
                       *[str(ROOT/'src/kernel'/f'{name}.c') for name in ('engine','authority','codec')],
                       '-llz4', '-o', str(executable)]
            print(' '.join(command), flush=True)
            subprocess.run(command, check=True, timeout=90)
            subprocess.run([str(executable), *sys.argv[1:]], check=True, timeout=90, env={**os.environ,
                'ASAN_OPTIONS':'halt_on_error=1:detect_leaks=1','UBSAN_OPTIONS':'halt_on_error=1:print_stacktrace=1'})


if __name__ == '__main__':
    main()
