#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Exercise detached DM ownership with a late RAW_SELECTED producer result.

Reuse the integrated R148 accept/flush/engine/callback/ACK composition. Only
host scheduling and primitive shims are extended; no module or device I/O.
"""
from pathlib import Path
import hashlib
import os
import runpy
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[3]
BASE = runpy.run_path(str(Path(__file__).with_name('round148-window-ownership-test.py')))


def compose(mutant=""):
    # Do not execute R148's fixed witness; retain its actual production composition.
    composer = BASE['compose']
    composer.__globals__['MAIN'] = ''
    source = composer()
    replace = BASE['replace_exact']
    callback = BASE['extract']('static void swapz_async_lower_write_done(')
    # Enable the actual callback's kernel-only failure election in isolation.
    # No kernel headers or other experimental paths are enabled.
    source = replace(source, callback, '#define __KERNEL__\n' + callback + '#undef __KERNEL__\n')
    source = replace(source,
        'static void wait_for_completion(bool *done) { if (!*done && request_pending) deliver_lower(0, 0); assert(*done); }',
        '')
    # Execute the real preparation state machine with deterministic host atomics.
    header = (ROOT / 'src/kernel/preparation-slots.h').read_text()
    def state_body(name):
        start = header.index('static inline int ' + name + '(')
        end = header.index('\n}', start) + 2
        return header[start:end]
    source = replace(source,
        'static int swapz_preparation_read_state(const int *state) { return *state; }',
        'typedef int atomic_t;\n'
        'static int atomic_read_acquire(const int *state) { return *state; }\n'
        'static int atomic_cmpxchg(int *state, int old, int next) { int value = *state; if (value == old) *state = next; return value; }\n'
        'static int atomic_inc_return(int *state) { return ++*state; }\n'
        'static int atomic_read(const int *state) { return *state; }\n' +
        state_body('swapz_preparation_read_state'))
    start = source.index('static int swapz_preparation_consume_ready(')
    end = source.index('static void swapz_lane_gap_ack(', start)
    source = source[:start] + '\n'.join(state_body(name) for name in (
        'swapz_preparation_consume_ready', 'swapz_preparation_select_raw',
        'swapz_preparation_retire', 'swapz_preparation_codec_result_state',
        'swapz_preparation_publish_codec_result')) + '\n' + source[end:]
    source = replace(source, 'int preparation_slots_in_use, preparation_ready_current, preparation_tail_credit;',
        'int preparation_slots_in_use, preparation_ready_current, preparation_tail_credit, preparation_ready_max;')
    # Exact worker result/slot release region; inject only the codec result and
    # scheduling point, never dereference the producer's former upper BIO.
    dm = BASE['SOURCE']
    start = dm.index('\n\t\tfinal_state = swapz_preparation_codec_result_state(prepared->length);')
    end = dm.index('\n\t\tswapz_prepared_put(ctx, prepared);', start) + len('\n\t\tswapz_prepared_put(ctx, prepared);')
    result_region = dm[start:end]
    assert 'After snapshot_ready the producer must not dereference entry.' in result_region
    assert 'entry->' not in result_region
    source += '''
static void publish_producer_result(struct swapz_dm *ctx, struct swapz_prepared_page *prepared) {
    struct { unsigned prepared_pages, late_results_discarded; } stats = {0}, *lane = &stats;
    int final_state, publish_state, active = 0, peak, observed;
''' + result_region + '\n    assert(stats.prepared_pages == 1);\n}\n'
    if mutant == 'callback-election':
        election = callback[callback.index('\tif (lower_error)\n'):callback.index('#endif', callback.index('\tif (lower_error)\n'))]
        source = replace(source, election, '')
    elif mutant == 'wait-result':
        wait = BASE['extract']('static int swapz_wait_raw_selected_preparation(')
        source = replace(source, wait, wait.replace('wait_for_completion(&prepared->result_ready);', '(void)prepared;'))
    elif mutant == 'post-wait-gate':
        finalizer = BASE['extract']('static int swapz_finalize_inflight_write(')
        start = finalizer.index('\tif (!error && smp_load_acquire(&ctx->failed)) {', finalizer.index('swapz_wait_raw_selected_preparation('))
        end = finalizer.index('\n\t}', start) + len('\n\t}')
        source = replace(source, finalizer, finalizer[:start] + finalizer[end:])
    else:
        assert not mutant, mutant
    return source + MAIN


MAIN = r'''
static struct swapz_dm context;
static struct backing backing;
static struct swapz_prepared_page preparation[5];
static struct bio bios[5];
static u8 original[5][SWAPZ_BLOCK_BYTES], prefix[SWAPZ_BLOCK_BYTES];
static unsigned producer_finishes, producer_waits;
static int producer_result;
static bool fail_on_wait, independent_failure;

/* The producer scheduler is simulated, but failure election, consumer wait,
 * and both reference drops use the actual DM functions. RAW_SELECTED is
 * unchanged by a producer result; the result_ready fence carries its length.
 * Do not touch the upper BIO from this producer-side hook. */
static void finish_producer(void) {
    struct swapz_prepared_page *slot = &preparation[0];
    assert(slot->state == SWAPZ_PREPARATION_RAW_SELECTED && slot->refs > 0);
    assert(!slot->result_ready && !producer_finishes++);
    slot->length = producer_result;
    publish_producer_result(&context, slot);
}
static void wait_for_completion(bool *done) {
    if (!*done && done == &preparation[0].result_ready) {
        assert(fail_on_wait && !request_pending && context.inflight_count == 1);
        assert(maps[0].valid && !bios[0].acks && preparation[0].refs == 2);
        ++producer_waits;
        if (independent_failure) swapz_fail(&context, -EILSEQ);
        finish_producer();
    } else if (!*done && request_pending) {
        deliver_lower(0, 0);
    }
    assert(*done);
}
static void init_bio(struct bio *bio, unsigned logical, unsigned flags, u8 *bytes) {
    memset(bio, 0, sizeof(*bio)); bio->bi_opf = flags;
    bio->bi_iter.bi_size = SWAPZ_BLOCK_BYTES; bio->bi_iter.bi_sector = logical * SWAPZ_SECTORS;
    bio->nvec = 2; bio->vecs[0] = (struct bio_vec){bytes, 0, 1024};
    bio->vecs[1] = (struct bio_vec){bytes, 1024, 3072};
    bio->entry.preparation_ctx = &context;
}
static int start_fixture(void) {
    CHECK(setup() == 0);
    memset(&context, 0, sizeof(context));
    memset(preparation, 0, sizeof(preparation));
    context.authority = a; context.engine = e; context.engine.authority = &context.authority;
    context.engine.io.opaque = &context;
    context.engine.io.write_run = ram_write; context.engine.io.write_extent = ram_extent;
    context.engine.io.read_blocks = ram_read;
    context.engine.io.write_sealed = NULL; context.engine.io.write_published = NULL;
    context.engine.bulk_enabled = 2; context.engine.max_read_blocks_per_record = 2;
    context.accepting = true; context.max_window = SWAPZ_MAX_RECORDS;
    context.batch_bytes = context.batch_storage; context.input_page = context.scratch_page;
    context.maps = maps; context.preparation_pages = preparation;
    context.backing = &backing; context.physical_blocks = PHYSICAL; context.lane_profile_epoch = 1;
    context.inflight_write.ctx = &context; context.inflight_write.run.bytes = bulk;
    context.inflight_write.run.txs = bulk_txs;
    init_list(&context.incoming); init_list(&context.preparation_incoming);
    write_requests = write_blocks = read_block_count = flushes = gc_calls = fail_request = first_ack_during_io = 0;
    capacity_error = 0; tracked_count = 0; tracked_bios = NULL;
    producer_finishes = producer_waits = 0; producer_result = -EILSEQ; fail_on_wait = independent_failure = false;
    CHECK(!request_pending);
    return 0;
}
static int verify_page(unsigned logical, const u8 *expected) {
    u8 output[SWAPZ_BLOCK_BYTES]; struct bio read_bio;
    init_bio(&read_bio, logical, REQ_OP_READ, output);
    swapz_engine_invalidate_read_cache(&context.engine);
    CHECK(!swapz_read(&context, &read_bio));
    CHECK(!memcmp(output, expected, sizeof(output)));
    return 0;
}
/* 0: producer failure during actual wait after lower success and publication.
 * 1: producer failure before successful callback, no publication.
 * 2: lower failure first; later producer failure cannot replace first errno.
 * 3: producer failure first; lower failure cannot replace elected target errno.
 * 4: successful producer during actual wait; positive control.
 * 5: lower failure, upper ends before final producer reference is released.
 * 6: independent producer error during selected producer success wait. */
static int scenario(unsigned mode) {
    CHECK(!start_fixture());
    struct bio first, rejected;
    memset(prefix, 0x5b, sizeof(prefix));
    init_bio(&first, 0, REQ_OP_WRITE | REQ_FUA | REQ_PREFLUSH, prefix);
    first.entry.preparation_force_raw = true;
    swapz_process(&context, &first);
    CHECK(first.acks == 1 && !first.status && maps[0].valid && flushes >= 2);
    CHECK(!verify_page(0, prefix));
    const struct swapz_map old = maps[0];
    const unsigned prior_requests = write_requests;
    const unsigned prior_blocks = write_blocks;
    context.async_prepare = true;
    for (unsigned index = 0; index < 5; ++index) {
        struct swapz_prepared_page *slot = &preparation[index];
        for (unsigned byte = 0; byte < SWAPZ_BLOCK_BYTES; ++byte)
            original[index][byte] = (u8)(byte * 13U + byte / 17U + index * 23U);
        init_bio(&bios[index], index, REQ_OP_WRITE, original[index]);
        slot->state = index ? SWAPZ_PREPARATION_READY_RAW : SWAPZ_PREPARATION_PREPARING;
        slot->refs = index ? 1 : 2;
        memcpy(slot->raw_bytes, original[index], SWAPZ_BLOCK_BYTES);
        bios[index].entry.prepared_page = slot;
        ++context.preparation_slots_in_use;
        if (index) ++context.preparation_ready_current;
        swapz_process(&context, &bios[index]);
        CHECK(!bios[index].acks);
        if (index) {
            CHECK(!slot->refs && !bios[index].entry.prepared_page);
            memset(slot->raw_bytes, 0xec, sizeof(slot->raw_bytes));
        } else CHECK(slot->state == SWAPZ_PREPARATION_RAW_SELECTED && slot->refs == 2);
    }
    CHECK(context.batch_count == 5 && context.preparation_slots_in_use == 1 && !context.preparation_ready_current);
    tracked_bios = bios; tracked_count = 5;
    context.next_window_close = SWAPZ_CLOSE_IDLE;
    CHECK(!swapz_flush_window(&context) && request_pending && context.inflight_count == 1);
    CHECK(!context.batch_count && context.authority.batch_pending && !memcmp(&old, &maps[0], sizeof(old)));
    CHECK(context.inflight_write.run.blocks == 5 && !swapz_inflight_tail_slot(&context));
    CHECK(!swapz_finalize_all_inflight(&context, false) && request_pending);
    memset(context.batch_bytes, 0xa5, sizeof(context.batch_storage));
    if (mode == 1 || mode == 3) finish_producer();
    deliver_lower(mode == 2 || mode == 3 || mode == 5, 0);
    CHECK(!request_pending && context.inflight_count == 1 && context.inflight_write.lower_done);
    CHECK(!memcmp(&old, &maps[0], sizeof(old)));
    for (unsigned index = 0; index < 5; ++index) CHECK(!bios[index].acks);
    if (mode == 2) {
        CHECK(context.failed && context.last_error == -EIO && context.io_failures == 1);
        finish_producer();
    }
    if (mode == 0 || mode == 4 || mode == 6) {
        fail_on_wait = true;
        if (mode == 4 || mode == 6) producer_result = 0;
        independent_failure = mode == 6;
    }
    const int expected = mode == 4 ? 0 : mode == 2 || mode == 3 || mode == 5 ? -EIO : -EILSEQ;
    const int first_error = mode == 4 ? 0 : mode == 2 || mode == 5 ? -EIO : -EILSEQ;
    CHECK(swapz_finalize_all_inflight(&context, false) == expected);
    CHECK(!context.inflight_count && !context.authority.batch_pending && !context.authority.in_flight);
    if (mode == 5) {
        CHECK(bios[0].acks == 1 && !bios[0].entry.prepared_page && preparation[0].refs == 1);
        CHECK(context.preparation_slots_in_use == 1 && !(context.preparation_free_mask & 1U));
        /* The upper entry is no longer owned. Poison it before the producer
         * result and ensure the result path never needs the former upper BIO. */
        memset(&bios[0].entry, 0xa5, sizeof(bios[0].entry));
        finish_producer();
        for (size_t byte = 0; byte < sizeof(bios[0].entry); ++byte)
            CHECK(((const u8 *)&bios[0].entry)[byte] == 0xa5);
        memset(&bios[0].entry, 0, sizeof(bios[0].entry));
    }
    CHECK(context.last_error == first_error && context.io_failures == (mode != 4));
    CHECK(!context.preparation_slots_in_use && !context.preparation_ready_current);
    CHECK((context.preparation_free_mask & 31U) == 31U && producer_finishes == 1);
    CHECK(producer_waits == (mode == 0 || mode == 4 || mode == 6));
    CHECK(write_requests == prior_requests + 1 && !first_ack_during_io);
    CHECK(write_blocks == prior_blocks + (mode == 2 || mode == 3 || mode == 5 ? 0 : 5));
    for (unsigned index = 0; index < 5; ++index) {
        CHECK(bios[index].acks == 1 && bios[index].status == expected && !bios[index].entry.prepared_page);
        CHECK(!preparation[index].refs);
        if (mode == 0 || mode == 4 || mode == 6) {
            CHECK(maps[index].valid && !verify_page(index, original[index]));
        } else if (index) CHECK(!maps[index].valid);
    }
    if (mode == 0 || mode == 4 || mode == 6) CHECK(maps[0].generation == old.generation + 1U);
    else CHECK(!memcmp(&old, &maps[0], sizeof(old)) && !verify_page(0, prefix));
    CHECK(first.acks == 1 && !first.status);
    CHECK(context.upper_write_completed_ok == (mode == 4 ? 6U : 1U));
    CHECK(context.upper_write_completed_err == (mode == 4 ? 0U : 5U));
    CHECK(!swapz_finalize_all_inflight(&context, false));
    if (mode != 4) {
        init_bio(&rejected, 9, REQ_OP_WRITE, prefix);
        swapz_process(&context, &rejected);
        CHECK(rejected.acks == 1 && rejected.status == first_error && !maps[9].valid);
        CHECK(write_requests == prior_requests + 1 && context.io_failures == 1);
    }
    printf("R149 mode=%u result=%d first=%d published=%u requests=%u producer_waits=%u exactly_once=5\n",
           mode, expected, first_error, mode == 0 || mode == 4 || mode == 6 ? 5U : 0U,
           write_requests - prior_requests, producer_waits);
    return 0;
}
int main(void) {
    for (unsigned mode = 0; mode < 7; ++mode) CHECK(!scenario(mode));
    puts("ROUND149_DETACHED_PRODUCER_PASS"); return 0;
}
'''


def main():
    with tempfile.TemporaryDirectory(prefix='round149-producer-') as directory:
        source = Path(directory) / 'host.c'
        environment = {**os.environ, 'ASAN_OPTIONS':'halt_on_error=1:detect_leaks=1',
                       'UBSAN_OPTIONS':'halt_on_error=1:print_stacktrace=1'}
        for mutant in ('', 'callback-election', 'wait-result', 'post-wait-gate'):
            source.write_text(compose(mutant))
            print('case=' + (mutant or 'baseline') + ' composed_sha256=' +
                  hashlib.sha256(source.read_bytes()).hexdigest(), flush=True)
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
                print('compile_exit=0', flush=True)
                result = subprocess.run([str(executable)], timeout=90, env=environment,
                                        capture_output=True, text=True)
                print(result.stdout, end='', flush=True)
                print(result.stderr, end='', flush=True)
                print('run_exit=' + str(result.returncode), flush=True)
                if mutant:
                    assert result.returncode == 1, (mutant, compiler, result.returncode)
                    expected = ('context.failed && context.last_error == -EIO && context.io_failures == 1'
                                if mutant == 'callback-election' else
                                'swapz_finalize_all_inflight(&context, false) == expected')
                    assert 'expression=' + expected in result.stderr, (mutant, compiler, result.stderr)
                else:
                    assert result.returncode == 0, (compiler, result.returncode)
                    assert 'ROUND149_DETACHED_PRODUCER_PASS' in result.stdout


if __name__ == '__main__':
    main()
