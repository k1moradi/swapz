#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Host-source projection of the real synchronous DM terminal ACK region.

This copies the production commit_done tail verbatim, but uses fake BIOs,
ordered owner and preparation callbacks. The original authority mapping has
already been committed before this projection begins. It cannot certify native
->map, Linux memory ordering or physical allocation.
"""
from pathlib import Path
import os
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[3]
TARGET = ROOT / 'src/kernel/dm-target.c'

SYNC_RECHECK = '''\t/* A producer may have failed after the lower fence and authority replay.
\t * Keep the exact committed prefix, but return the elected terminal errno
\t * instead of reporting a successful window with failed upper BIOs.
\t * A detached window is still owned by its asynchronous finalizer. */
\tif (!async_submitted && !error && smp_load_acquire(&ctx->failed)) {
\t\tint failure = READ_ONCE(ctx->last_error);

\t\terror = failure ? failure : -EIO;
\t}
'''


def terminal_source(mutant: bool = False) -> str:
    source = TARGET.read_text(encoding='utf-8')
    begin = source.index('\ncommit_done:\n')
    wait = source.index('\tif (!async_submitted && committed && !READ_ONCE(ctx->failed)) {', begin)
    end = source.index('\naccounted:\n', wait)
    body = source[wait:end]
    assert body.count(SYNC_RECHECK) == 1, 'source terminal recheck identity'
    assert body.count('swapz_wait_raw_selected_preparation(bio)') == 1
    assert body.count('swapz_complete(bio, error ? error : -EIO);') == 1
    assert body.count('swapz_count_verified_zswap_writeback_commit(ctx, bio);') == 1
    if mutant:
        body = body.replace(SYNC_RECHECK, '', 1)
    return PREFIX + '\n' + body + '\n' + SUFFIX


PREFIX = r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <errno.h>
typedef uint8_t swapz_u8;
typedef uint64_t u64;
#define SWAPZ_BLOCK_BYTES 4096
#define READ_ONCE(value) (value)
#define smp_load_acquire(pointer) (*(pointer))
struct swapz_ack_dwell_batch { u64 delivered_ns; };
struct swapz_bio_ref { u64 published_ns; bool published_deferred;
    struct swapz_ack_dwell_batch *ack_batch; };
struct bio { struct swapz_bio_ref entry; unsigned acknowledges; int status; };
struct swapz_pending_bio { struct bio *bio; };
struct swapz_compressed_page { bool raw; };
struct swapz_inflight_write { struct bio *bios[1]; bool raw[1]; };
struct swapz_dm {
    bool failed; int last_error;
    struct swapz_pending_bio batch[1];
    struct swapz_compressed_page planned[1];
    swapz_u8 planned_to_batch[1];
    u64 logical_write_bytes, raw_pages, compressed_pages;
    unsigned verified_successes, ack_flushes;
    unsigned committed_generation;
    unsigned char committed_bytes[SWAPZ_BLOCK_BYTES];
};
static struct swapz_dm *simulated_other_producer;
static u64 ktime_get_ns(void) { return 100; }
static void swapz_fail(struct swapz_dm *ctx, int error)
{ assert(!ctx->failed); ctx->last_error = error; ctx->failed = true; }
static int swapz_wait_raw_selected_preparation(struct bio *bio)
{
    (void)bio;
    if (simulated_other_producer) {
        struct swapz_dm *ctx = simulated_other_producer;
        simulated_other_producer = NULL;
        swapz_fail(ctx, -EILSEQ);
    }
    return 0;
}
static void *dm_per_bio_data(struct bio *bio, unsigned long bytes)
{ (void)bytes; assert(!bio->acknowledges); return &bio->entry; }
static void swapz_count_verified_zswap_writeback_commit(struct swapz_dm *ctx,
                                                         struct bio *bio)
{ (void)bio; ++ctx->verified_successes; }
static void swapz_complete(struct bio *bio, int error)
{ assert(!bio->acknowledges++); bio->status = error; }
static void swapz_lane_gap_ack_flush(struct swapz_dm *ctx,
                                     struct swapz_ack_dwell_batch *batch)
{ assert(batch->delivered_ns); ++ctx->ack_flushes; }
static void execute_terminal(struct swapz_dm *ctx, bool async_submitted,
                             int error, swapz_u8 committed, swapz_u8 count)
{
    struct swapz_ack_dwell_batch acknowledgements = {};
    struct swapz_inflight_write inflight = {};
    struct swapz_inflight_write *detached_inflight = &inflight;
    swapz_u8 index;
'''

SUFFIX = r'''
}
static void check_case(unsigned scenario)
{
    struct swapz_dm ctx = {};
    struct bio bio = {};
    const unsigned generation = 33;
    ctx.committed_generation = generation;
    memset(ctx.committed_bytes, 0x2d, sizeof(ctx.committed_bytes));
    ctx.batch[0].bio = &bio;
    ctx.planned[0].raw = true;
    /* The prefix is already published; this test NEVER rewinds it. */
    if (scenario == 1 || scenario == 2)
        simulated_other_producer = &ctx;
    if (scenario == 2)
        bio.status = 0;
    if (scenario == 3) {
        ctx.failed = true;
        ctx.last_error = 0;
    }
    /* A prior lower error wins over the later independent producer error. */
    int prior_error = scenario == 2 ? -EIO : 0;
    execute_terminal(&ctx, false, prior_error, 1, 1);
    assert(ctx.committed_generation == generation);
    for (unsigned index = 0; index < sizeof(ctx.committed_bytes); ++index)
        assert(ctx.committed_bytes[index] == 0x2d);
    assert(bio.acknowledges == 1);
    if (scenario == 0) {
        assert(bio.status == 0);
        assert(ctx.logical_write_bytes == SWAPZ_BLOCK_BYTES);
        assert(ctx.raw_pages == 1 && ctx.verified_successes == 1);
        assert(ctx.ack_flushes == 1);
    } else {
        const int expected = scenario == 1 ? -EILSEQ : -EIO;
        assert(bio.status == expected);
        assert(ctx.logical_write_bytes == 0 && ctx.raw_pages == 0);
        assert(!ctx.verified_successes && !ctx.ack_flushes);
    }
}
int main(void)
{
    for (unsigned scenario = 0; scenario < 4; ++scenario)
        check_case(scenario);
    puts("ROUND146_SYNCHRONOUS_TERMINAL_POSTPREFIX_PASS");
    return 0;
}
'''


def main() -> None:
    with tempfile.TemporaryDirectory(prefix='round146-sync-terminal-') as directory:
        work = Path(directory)
        for compiler in ('gcc', 'clang'):
            assert shutil.which(compiler), f'missing compiler {compiler}'
            for mutant in (False, True):
                source = work / f'{compiler}-{int(mutant)}.c'
                binary = work / f'{compiler}-{int(mutant)}'
                source.write_text(terminal_source(mutant), encoding='utf-8')
                command = [compiler, '-std=gnu11', '-O1', '-g', '-Wall', '-Wextra',
                           '-Wconversion', '-Wshadow', '-Werror',
                           '-fsanitize=address,undefined', '-fno-sanitize-recover=all',
                           '-fno-omit-frame-pointer', str(source), '-o', str(binary)]
                built = subprocess.run(command, capture_output=True, text=True, timeout=90)
                if built.returncode:
                    raise AssertionError(f'compile {compiler}/{mutant}: {built.stderr}')
                ran = subprocess.run([str(binary)], capture_output=True, text=True, timeout=90,
                                     env={**os.environ, 'ASAN_OPTIONS': 'halt_on_error=1:detect_leaks=1',
                                          'UBSAN_OPTIONS': 'halt_on_error=1:print_stacktrace=1'})
                if not mutant:
                    assert ran.returncode == 0, (compiler, ran.stdout, ran.stderr)
                    assert 'ROUND146_SYNCHRONOUS_TERMINAL_POSTPREFIX_PASS' in ran.stdout
                    print(f'{compiler.upper()}_SYNC_TERMINAL_FOUR_CASES_PASS', flush=True)
                else:
                    assert ran.returncode == -6, (compiler, ran.returncode, ran.stderr)
                    assert 'Assertion' in ran.stderr, (compiler, ran.stderr)
                    print(f'{compiler.upper()}_SYNC_TERMINAL_MUTANT_KILLED', flush=True)


if __name__ == '__main__':
    main()
