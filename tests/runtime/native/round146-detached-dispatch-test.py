#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Execute real DM singleton submitter dispatch against bounded host fences.

Only kernel primitives, upper BIOs, the preparation producer and lower-I/O
callback are fake. Every dispatch decision, authority geometry quote and
retention decision is extracted unchanged from the pinned production C.
No Linux device, ->map callback, module, or real physical I/O is executed.
"""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[3]
TARGET = ROOT / "src/kernel/dm-target.c"
AUTHORITY = ROOT / "src/kernel/authority.c"
POLICY = ROOT / "src/kernel/window-policy.h"


def extract_function(source: str, signature: str) -> str:
    assert source.count(signature) == 1, signature
    start = source.index(signature)
    opening = source.index("{", start)
    depth = 1
    for end in range(opening + 1, len(source)):
        if source[end] == "{":
            depth += 1
        elif source[end] == "}":
            depth -= 1
            if depth == 0:
                return source[start:end + 1]
    raise AssertionError(f"unterminated function: {signature}")


def compose_source(mutant: str = "") -> str:
    target = TARGET.read_text(encoding="utf-8")
    authority = AUTHORITY.read_text(encoding="utf-8")
    policy = POLICY.read_text(encoding="utf-8")
    dispatch = extract_function(target, "static void swapz_submitter_dispatch(")
    placement = extract_function(authority, "int swapz_open_segment_fits(")
    ready = extract_function(policy, "static inline int swapz_window_submitter_dispatch_ready(")
    # Assert source identities and the non-mock ownership boundaries.
    for value in (
        "swapz_submitter_prepare_payload(ctx, entry,",
        "!ctx->gc_recovery.active && !ctx->authority.gc_allocation &&",
        "!(entry->bio->bi_opf & (REQ_PREFLUSH | REQ_FUA)) &&",
        "swapz_process(ctx, bio);",
        "ctx->submitter_dispatch_active = true;",
        "swapz_flush_window(ctx);",
        "list_add(&entry->list, &ctx->incoming);",
        "atomic_set_release(&entry->preparation_submitter_active, 0);",
    ):
        assert value in dispatch, value
    assert "a->gc_allocation" in placement
    assert "!queued_followers" in ready
    if mutant == "gc":
        dispatch = dispatch.replace(
            "!ctx->gc_recovery.active && !ctx->authority.gc_allocation &&", "", 1)
    elif mutant == "fua":
        dispatch = dispatch.replace(
            "!(entry->bio->bi_opf & (REQ_PREFLUSH | REQ_FUA)) &&", "", 1)
    elif mutant == "fifo":
        dispatch = dispatch.replace("list_add(&entry->list, &ctx->incoming);",
                                    "list_add_tail(&entry->list, &ctx->incoming);", 1)
    elif mutant == "gate":
        dispatch = dispatch.replace(
            "atomic_set_release(&entry->preparation_submitter_active, 0);", "", 1)
    elif mutant == "active":
        dispatch = dispatch.replace("ctx->submitter_dispatch_active = true;", "", 1)
    elif mutant:
        raise AssertionError(f"unsupported mutant {mutant}")
    return HOST_PREFIX + "\n" + placement + "\n" + ready + "\n" + dispatch + "\n" + HOST_MAIN


HOST_PREFIX = r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <stdio.h>
#include <string.h>

typedef uint8_t swapz_u8;
typedef uint32_t swapz_u32;
typedef uint64_t u64;
typedef unsigned long ulong;
#define SWAPZ_MAX_BLOCKS 4U
#define SWAPZ_SEGMENT_BLOCKS 256U
#define SWAPZ_PREPARATION_ERROR (-1)
#define SWAPZ_PREPARATION_READY_RAW 3
#define SWAPZ_PREPARATION_READY_COMPRESSED 2
#define SWAPZ_CLOSE_IDLE 1
#define REQ_FUA 1
#define REQ_PREFLUSH 2
#define READ_ONCE(value) (value)
#define SWAPZ_ROUND094_TARGET_OWNER_TEST_DISABLED 1

struct atomic_int { int value; };
static int atomic_read(const struct atomic_int *value) { return value->value; }
static void atomic_set(struct atomic_int *value, int next) { value->value = next; }
static void atomic_set_release(struct atomic_int *value, int next) { value->value = next; }
static void atomic_dec(struct atomic_int *value) { assert(value->value > 0); --value->value; }

struct list_head { struct list_head *next, *prev; };
static void list_init(struct list_head *list) { list->next = list->prev = list; }
static bool list_empty(const struct list_head *list) { return list->next == list; }
static void list_add(struct list_head *item, struct list_head *head) {
    item->next = head->next; item->prev = head;
    head->next->prev = item; head->next = item;
}
static void list_add_tail(struct list_head *item, struct list_head *head) {
    item->next = head; item->prev = head->prev;
    head->prev->next = item; head->prev = item;
}

struct fake_mutex { bool held; };
static void mutex_unlock(struct fake_mutex *owner) { assert(owner->held); owner->held = false; }
#define spin_lock_irqsave(lock, flags) do { (void)(lock); (flags) = 0; } while (0)
#define spin_unlock_irqrestore(lock, flags) do { (void)(lock); (void)(flags); } while (0)

struct bio { int bi_opf; unsigned char bytes[4096]; unsigned int acknowledges; int status; };
struct swapz_prepared_page { struct atomic_int state; bool zero; unsigned char raw_bytes[4096]; };
struct swapz_bio_ref {
    struct bio *bio;
    struct swapz_prepared_page *prepared_page;
    int preparation_error;
    struct list_head list;
    struct atomic_int preparation_submitter_active;
    u64 admitted_ns, lane_owned_ns;
};
struct swapz_authority {
    void *maps;
    int in_flight, batch_pending, gc_allocation;
    swapz_u32 next_sequence, next_block, physical_blocks, reserve_blocks;
    int reuse_dead_segments;
    unsigned char *segment_foreground;
    swapz_u32 open_segment;
};
struct fake_engine { bool bulk_enabled, verify_after_write; };
struct swapz_submitter_lane { unsigned int dummy; };
struct swapz_dm {
    bool accepting, failed, singleton_fast_close;
    struct { bool active; } gc_recovery;
    struct swapz_authority authority;
    struct fake_engine engine;
    struct atomic_int lower_write_active, submitter_preparation_active;
    swapz_u8 retain_ms, batch_count;
    bool retained_single_tail_deferred, pack_close_pending_tail_sample;
    struct list_head incoming, preparation_incoming;
    unsigned int preparation_queued;
    struct fake_mutex ordered_owner;
    int queue_lock;
    struct swapz_submitter_lane submitter_lanes[1];
    unsigned int submitter_dispatches, submitter_dispatch_declines;
    bool submitter_dispatch_active, worker_has_immediate_followup;
    unsigned int next_window_close;
    unsigned int submitter_lane_free_mask, worker, workqueue;
    unsigned int prepare_calls, process_calls, flush_calls, lower_submissions;
    unsigned int wakes, slot_releases, sync_lower_waits;
    int desired_prepared_state;
    unsigned char sealed[4096];
    struct bio *inflight_bio;
};
static u64 fake_clock = 100;
static u64 ktime_get_ns(void) { return ++fake_clock; }
static int swapz_preparation_read_state(const struct atomic_int *state) { return state->value; }
static int swapz_legal_class(swapz_u8 blocks) {
    return blocks == 1U || blocks == 2U || blocks == 4U;
}
static bool swapz_has_inflight(const struct swapz_dm *ctx) { return ctx->inflight_bio != NULL; }
static void swapz_submitter_prepare_payload(struct swapz_dm *ctx,
                   struct swapz_bio_ref *entry, struct swapz_submitter_lane *lane) {
    (void)lane;
    ++ctx->prepare_calls;
    memcpy(entry->prepared_page->raw_bytes, entry->bio->bytes, 4096);
    atomic_set(&entry->prepared_page->state, ctx->desired_prepared_state);
}
static void swapz_process(struct swapz_dm *ctx, struct bio *bio) {
    /* This mock deliberately exposes the synchronous GC/FUA path. */
    assert(!ctx->gc_recovery.active && !ctx->authority.gc_allocation);
    assert(!(bio->bi_opf & (REQ_FUA | REQ_PREFLUSH)));
    assert(!ctx->batch_count && !ctx->inflight_bio);
    ++ctx->process_calls;
    memcpy(ctx->sealed, bio->bytes, sizeof(ctx->sealed));
    ctx->batch_count = 1;
    ctx->inflight_bio = bio;
}
static int swapz_flush_window(struct swapz_dm *ctx) {
    assert(ctx->submitter_dispatch_active);
    assert(ctx->batch_count == 1 && ctx->inflight_bio);
    ++ctx->flush_calls;
    ++ctx->lower_submissions;
    ctx->batch_count = 0;
    return 0;
}
static void swapz_preparation_release_slot(unsigned int *mask, unsigned int slot) {
    *mask |= 1U << slot;
}
static void swapz_note_accepted_lower_idle_wake(struct swapz_dm *ctx) { ++ctx->wakes; }
static void mod_delayed_work(unsigned int unused, unsigned int *work, unsigned int delay) {
    (void)unused; (void)work; (void)delay;
    /* A real worker callback must observe the published active gate. */
}
'''

HOST_MAIN = r'''
static void initialize(struct swapz_dm *ctx, struct swapz_bio_ref *entry,
                       struct swapz_prepared_page *prepared, struct bio *bio) {
    memset(ctx, 0, sizeof(*ctx));
    memset(entry, 0, sizeof(*entry));
    memset(prepared, 0, sizeof(*prepared));
    memset(bio, 0, sizeof(*bio));
    memset(bio->bytes, 0x7d, sizeof(bio->bytes));
    /* Both list primitives are part of the production/mutant ABI. */
    (void)&list_add; (void)&list_add_tail;
    list_init(&ctx->incoming); list_init(&ctx->preparation_incoming);
    list_init(&entry->list);
    ctx->accepting = true; ctx->ordered_owner.held = true;
    ctx->authority.maps = ctx;
    ctx->authority.physical_blocks = 4096;
    ctx->authority.reserve_blocks = 256;
    ctx->authority.next_block = 300;
    ctx->authority.next_sequence = 1;
    ctx->engine.bulk_enabled = true;
    ctx->retain_ms = 1; ctx->singleton_fast_close = true;
    ctx->desired_prepared_state = SWAPZ_PREPARATION_READY_RAW;
    ctx->submitter_preparation_active.value = 1;
    atomic_set_release(&entry->preparation_submitter_active, 1);
    entry->bio = bio; entry->prepared_page = prepared;
}
static void finish_once(struct swapz_dm *ctx, int completion_error) {
    struct bio *bio = ctx->inflight_bio;
    if (!bio) return;
    assert(ctx->lower_submissions == 1);
    assert(!memcmp(ctx->sealed, bio->bytes, sizeof(ctx->sealed)));
    ctx->inflight_bio = NULL;
    ++bio->acknowledges;
    bio->status = completion_error;
}
static void successful_dispatch(int state, int error) {
    struct swapz_dm ctx;
    struct swapz_bio_ref entry;
    struct swapz_prepared_page prepared;
    struct bio bio;
    initialize(&ctx, &entry, &prepared, &bio);
    ctx.desired_prepared_state = state;
    swapz_submitter_dispatch(&ctx, &entry, 0);
    assert(!ctx.ordered_owner.held && !ctx.submitter_dispatch_active);
    assert(ctx.submitter_dispatches == 1 && ctx.submitter_dispatch_declines == 0);
    assert(ctx.process_calls == 1 && ctx.flush_calls == 1 && ctx.lower_submissions == 1);
    assert(!bio.acknowledges && !ctx.sync_lower_waits);
    assert(!atomic_read(&entry.preparation_submitter_active));
    assert(!atomic_read(&ctx.submitter_preparation_active));
    assert(ctx.submitter_lane_free_mask == 1U);
    finish_once(&ctx, error);
    finish_once(&ctx, error);
    assert(bio.acknowledges == 1 && bio.status == error);
}
static void declined_dispatch(bool gc_recovery, bool gc_allocation, int flags,
                              bool zero, bool follower) {
    struct swapz_dm ctx;
    struct swapz_bio_ref entry, younger;
    struct swapz_prepared_page prepared;
    struct bio bio;
    initialize(&ctx, &entry, &prepared, &bio);
    ctx.gc_recovery.active = gc_recovery;
    ctx.authority.gc_allocation = gc_allocation;
    bio.bi_opf = flags;
    prepared.zero = zero;
    if (zero) ctx.desired_prepared_state = SWAPZ_PREPARATION_READY_COMPRESSED;
    if (follower) {
        memset(&younger, 0, sizeof(younger));
        list_init(&younger.list);
        list_add_tail(&younger.list, &ctx.incoming);
    }
    swapz_submitter_dispatch(&ctx, &entry, 0);
    assert(!ctx.ordered_owner.held && ctx.submitter_dispatches == 0);
    assert(ctx.submitter_dispatch_declines == 1 && ctx.process_calls == 0);
    assert(ctx.flush_calls == 0 && ctx.lower_submissions == 0 && !bio.acknowledges);
    assert(!atomic_read(&entry.preparation_submitter_active));
    assert(!atomic_read(&ctx.submitter_preparation_active));
    assert(ctx.submitter_lane_free_mask == 1U && ctx.wakes == 1);
    assert(ctx.incoming.next == &entry.list && entry.list.prev == &ctx.incoming);
    if (follower) assert(entry.list.next == &younger.list);
    assert(entry.prepared_page == &prepared && prepared.raw_bytes[0] == 0x7d);
}
int main(void) {
    successful_dispatch(SWAPZ_PREPARATION_READY_RAW, 0);
    successful_dispatch(SWAPZ_PREPARATION_READY_COMPRESSED, 0);
    successful_dispatch(SWAPZ_PREPARATION_READY_RAW, -5);
    declined_dispatch(true, false, 0, false, false);
    declined_dispatch(false, true, 0, false, false);
    declined_dispatch(false, false, REQ_FUA, false, false);
    declined_dispatch(false, false, REQ_PREFLUSH, false, false);
    declined_dispatch(false, false, 0, true, false);
    declined_dispatch(false, false, 0, false, true);
    puts("ROUND146_DETACHED_SUBMITTER_DISPATCH_EXACT_C_ASAN_UBSAN_PASS");
    return 0;
}
'''


def run() -> None:
    for compiler in ("gcc", "clang"):
        assert shutil.which(compiler), f"missing {compiler}"
    with tempfile.TemporaryDirectory(prefix="round146-dm-dispatch-") as temporary:
        work = Path(temporary)
        for compiler in ("gcc", "clang"):
            for mutant in ("", "gc", "fua", "fifo", "gate", "active"):
                source = work / f"{compiler}-{mutant or 'baseline'}.c"
                binary = work / f"{compiler}-{mutant or 'baseline'}"
                source.write_text(compose_source(mutant), encoding="utf-8")
                flags = [
                    compiler, "-std=gnu11", "-O1", "-g", "-Wall", "-Wextra",
                    "-Wconversion", "-Wshadow", "-Werror",
                    "-fsanitize=address,undefined", "-fno-sanitize-recover=all",
                    "-fno-omit-frame-pointer", str(source), "-o", str(binary),
                ]
                compiled = subprocess.run(flags, text=True, capture_output=True,
                                          timeout=90, check=False)
                if compiled.returncode:
                    raise AssertionError(f"{compiler}/{mutant} compile:\n{compiled.stderr}")
                result = subprocess.run(
                    [str(binary)], text=True, capture_output=True, timeout=90,
                    env={**os.environ, "ASAN_OPTIONS": "halt_on_error=1:detect_leaks=1",
                         "UBSAN_OPTIONS": "halt_on_error=1:print_stacktrace=1"},
                    check=False,
                )
                if not mutant:
                    if result.returncode or "ROUND146_DETACHED_SUBMITTER_DISPATCH_EXACT_C_ASAN_UBSAN_PASS" not in result.stdout:
                        raise AssertionError(f"{compiler} baseline: {result.returncode}\n{result.stdout}\n{result.stderr}")
                    print(f"ROUND146_{compiler.upper()}_9_DISPATCH_CASES_PASS")
                else:
                    # Assertions in the deliberate mutation are the expected negative proof.
                    if result.returncode != -6 or "Assertion" not in result.stderr:
                        raise AssertionError(f"{compiler}/{mutant} mutant not killed by assertion: {result.returncode}\n{result.stdout}\n{result.stderr}")
                    print(f"ROUND146_{compiler.upper()}_{mutant.upper()}_MUTANT_KILLED")


if __name__ == "__main__":
    run()
