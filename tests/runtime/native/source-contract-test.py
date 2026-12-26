#!/usr/bin/env python3
"""Fail-closed source qualifications for *real* swapz vs codec-only smoke.

This is not a replacement for live kernel BIO/GC tests. It prevents CI and
future privileged harnesses from accidentally selecting the old swapz module
or the standalone memory-only research smoke instead of the real DM target.
"""
from collections import Counter
from functools import lru_cache
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

import replay_lifecycle

# Only against a hang: on a busy computer a helper program can start very late.
HANG_GUARD_SECONDS = 180

ROOT = Path(__file__).resolve().parents[3]
DM = (ROOT / "src/kernel/dm-target.c").read_text()
ENGINE = (ROOT / "src/kernel/engine.c").read_text()
AUTH = (ROOT / "src/kernel/authority.c").read_text()
CODEC = (ROOT / "src/kernel/codec.c").read_text()
MK = (ROOT / "src/kernel/Makefile").read_text()
README = (ROOT / "docs/README.md").read_text()
PRIMARY = (ROOT / "src/userspace/swapz-primary.c").read_text()
SWAPZCTL = (ROOT / "src/userspace/swapzctl.c").read_text()
PACKAGE_DKMS = (ROOT / "packaging/package-dkms.sh").read_text()
MANDATORY_ROOTLESS_PYTHON_SUITES = (
    "tests/runtime/native/source-contract-test.py",
    "tests/runtime/native/owned-ram-resources-test.py",
    "tests/runtime/native/userspace/swapzctl-active-swap-provenance-test.py",
    "tests/runtime/native/primary-lifecycle-audit-test.py",
    "tests/runtime/native/primary-lifecycle-nullblk-qualifier-test.py",
    "tests/runtime/native/primary-real-swap-test.py",
    "tests/runtime/benchmark/metadata-ram-evidence-test.py",
    "tests/runtime/benchmark/io-replay-test.py",
    "tests/runtime/native/make-interface-test.py",
    "tests/runtime/native/test-report-test.py",
    "tests/runtime/native/production-readiness-test.py",
    "tests/runtime/native/package-dkms-test.py",
    "tests/runtime/native/systemd/swapz-primary-systemd-test.py",
    "tests/runtime/native/systemd/swapz-primary-generator-transaction-test.py",
    "tests/runtime/native/physical-swap-probe-test.py",
)


def _balanced_function_body(source: str, start: int, unclosed_label: str) -> str:
    """Find exact body boundaries without walking each source byte in Python.

    This deliberately counts literal braces in comments and strings, just as
    the existing source-contract extractor does. Only the search engine changes.
    """
    depth = 1
    next_character = start
    while next_character < len(source):
        next_open = source.find("{", next_character)
        next_close = source.find("}", next_character)
        if next_close < 0:
            break
        if 0 <= next_open < next_close:
            depth += 1
            next_character = next_open + 1
        else:
            depth -= 1
            if depth == 0:
                return source[start:next_close]
            next_character = next_close + 1
    raise AssertionError("Unclosed " + unclosed_label)


@lru_cache(maxsize=128)
def _raw_body(symbol: str) -> str:
    match = re.search(r"static\s+(?:noinline\s+)?(?:int|void|bool|u64|unsigned\s+long|enum\s+hrtimer_restart|const\s+u8\s*\*)\s*" + re.escape(symbol) +
                      r"\s*\([^;]*?\)\s*\{", DM, re.S)
    if not match:
        raise AssertionError(f"Missing production symbol {symbol}")
    return _balanced_function_body(DM, match.end(), "function: " + symbol)


@lru_cache(maxsize=128)
def body(symbol: str) -> str:
    source = _raw_body(symbol)
    if symbol == "swapz_status":
        return source + "\n" + status_format_sequence(source)
    return source


@lru_cache(maxsize=128)
def source_body(symbol: str, source: str) -> str:
    match = re.search(r"(?:static\s+)?(?:int|void|swapz_u8|swapz_u16|swapz_u32)\s+" + re.escape(symbol) +
                      r"\s*\([^;]*?\)\s*\{", source, re.S)
    if not match:
        raise AssertionError(f"Missing source symbol {symbol}")
    return _balanced_function_body(
        source, match.end(), "source function: " + symbol)


def status_format_sequence(source: str = "") -> str:
    """Reconstruct INFO status text across bounded DMEMIT calls."""
    if not source:
        source = _raw_body("swapz_status")
    source = source.split("case STATUSTYPE_INFO:", 1)[1]
    source = source.split("case STATUSTYPE_TABLE:", 1)[0]
    emitted = []
    cursor = 0
    while True:
        start = source.find("DMEMIT(", cursor)
        if start < 0:
            break
        pos = start + len("DMEMIT(")
        arg_start = pos
        depth = 1
        in_string = False
        escaped = False
        while pos < len(source) and depth:
            char = source[pos]
            if in_string:
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == '"':
                    in_string = False
            elif char == '"':
                in_string = True
            elif char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
            pos += 1
        if depth:
            raise AssertionError("Unclosed DMEMIT in swapz_status")
        call = source[arg_start:pos - 1]
        literals = re.findall(r'"([^"\\]*(?:\\.[^"\\]*)*)"', call)
        if literals:
            text = "".join(literals)
            if not text.startswith("status_snapshot_error="):
                emitted.append(text)
        cursor = pos
    return "".join(emitted)


READAHEAD_HARNESS_HEAD = r"""
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "codec.h"
#include "readahead-policy.h"
#define SWAPZ_SECTORS 8U
#define SWAPZ_SEGMENT_BLOCKS 256U
#define SWAPZ_MAX_BLOCKS 4U
/* Four times what the copies hold, so that the random mix evicts all the time. */
#define BLOCKS 8192U
#define SEGMENTS (BLOCKS / 256U)
#define REQ_OP_READ 0
#define REQ_SWAP 0
#define REQ_SYNC 0
#define DM_IO_PAGE_LIST 1
#define GFP_KERNEL 1
#define GFP_NOWAIT 2
#define __GFP_NOWARN 4
#define __GFP_NOMEMALLOC 8
#define HZ 250UL
#define READ_ONCE(x) (x)
#define WRITE_ONCE(x, v) ((x) = (v))
#define time_after(a, b) ((long)((b) - (a)) < 0)
#define container_of(p, type, member) ((type *)((char *)(p) - offsetof(type, member)))
#define to_delayed_work(w) container_of(w, struct delayed_work, work)
typedef unsigned gfp_t;
#define min(a, b) ((a) < (b) ? (a) : (b))
typedef uint8_t u8;
typedef uint64_t u64;
typedef uint64_t sector_t;
/* Each page is its own heap block, so a use after its return is reported. */
struct page { u8 *bytes; };
struct page_list { struct page_list *next; struct page *page; };
static unsigned pages_out, alloc_fail_in, alloc_fail;
static gfp_t alloc_flags;
static struct page *alloc_page(gfp_t flags)
{
	struct page *page;

	alloc_flags = flags;
	if (alloc_fail || (alloc_fail_in && !--alloc_fail_in)) return NULL;
	page = malloc(sizeof(*page)); page->bytes = malloc(4096);
	memset(page->bytes, 0xdd, 4096); pages_out++;
	return page;
}
static void __free_page(struct page *page) { free(page->bytes); free(page); pages_out--; }
static void *page_address(struct page *page) { return page->bytes; }
static unsigned long jiffies = ~0UL - 5000; /* wraps during the run */
struct mutex { int held; };
static bool mutex_trylock(struct mutex *m) { return !m->held && (m->held = 1); }
static void mutex_unlock(struct mutex *m) { assert(m->held); m->held = 0; }
struct work_struct { int unused; };
struct delayed_work { struct work_struct work; unsigned long at; bool pending; };
static bool schedule_delayed_work(struct delayed_work *w, unsigned long delay)
{
	if (w->pending) return false;
	w->at = jiffies + delay; return w->pending = true;
}
struct dm_io_region { void *bdev; sector_t sector, count; };
struct dm_io_request {
	int bi_opf;
	struct { int type; unsigned offset; union { void *vma; struct page_list *pl; } ptr; } mem;
	struct { void *fn, *context; } notify;
	void *client;
};
struct swapz_io_run { swapz_u32 start_block; swapz_u16 blocks; };
struct swapz_authority { swapz_u32 open_segment, next_block; };
struct backing { void *bdev; };
@STRUCT@
struct swapz_dm {
	struct swapz_authority authority;
	struct { struct swapz_io_run run; } inflight_write;
	struct { int verify_after_write; } engine;
	struct backing *backing;
	void *io_client;
	bool inflight;
	struct mutex ordered_owner;
	struct swapz_readahead readahead;
	struct delayed_work readahead_release;
	u64 lower_read_submitted_bytes, lower_read_submitted_reqs, lower_read_wall_ns;
	u64 physical_read_bytes, physical_read_reqs;
};
static struct swapz_dm ctx;
/* Every block holds one word that names its content, or junk during a write. */
static u64 device[BLOCKS], now, command_ns = 1000, block_ns;
static unsigned commands, chunk_commands, fail_next;
static struct page_list store[SWAPZ_READAHEAD_ENTRIES][SWAPZ_READAHEAD_BLOCKS];
static bool swapz_has_inflight(const struct swapz_dm *c) { return c->inflight; }
static bool swapz_backing_range_valid(const struct swapz_dm *c, swapz_u32 block, swapz_u16 blocks)
{
	return blocks && block < BLOCKS && blocks <= BLOCKS - block &&
	       block / SWAPZ_SEGMENT_BLOCKS == (block + blocks - 1U) / SWAPZ_SEGMENT_BLOCKS;
}
static sector_t swapz_backing_data_sector(const struct swapz_dm *c, swapz_u32 block)
{
	return ((sector_t)block + 1U) * SWAPZ_SECTORS; /* after the swap header */
}
static u64 ktime_get_ns(void) { return now; }
static u64 swapz_elapsed_ns(u64 a, u64 b) { return b - a; }
static int swapz_dm_io(struct dm_io_request *req, struct dm_io_region *region, unsigned long *bitmap)
{
	swapz_u32 block = (swapz_u32)(region->sector / SWAPZ_SECTORS) - 1U;
	swapz_u32 count = (swapz_u32)(region->count / SWAPZ_SECTORS);

	assert(region->sector >= SWAPZ_SECTORS && swapz_backing_range_valid(&ctx, block, count));
	commands++;
	chunk_commands += count == SWAPZ_READAHEAD_BLOCKS;
	now += command_ns + block_ns * count;
	struct page_list *list = req->mem.type == DM_IO_PAGE_LIST ? req->mem.ptr.pl : NULL;
	bool fail = fail_next != 0;

	for (swapz_u32 i = 0; i < count; ++i) {
		u8 *to = list ? list->page->bytes : (u8 *)req->mem.ptr.vma + i * 4096UL;

		memset(to, fail ? 0xee : 0, 4096);
		if (!fail) memcpy(to, &device[block + i], 8);
		if (list) list = list->next;
	}
	assert(!list); /* the list ends with the chunk */
	if (fail) { fail_next--; *bitmap = fail_next & 1U; return *bitmap ? 0 : -EIO; }
	return 0;
}
static int swapz_lower(struct swapz_dm *c, int op, swapz_u32 block, swapz_u8 blocks, u8 *bytes)
{
	struct dm_io_region region = { NULL, swapz_backing_data_sector(c, block), blocks * SWAPZ_SECTORS };
	struct dm_io_request req = { .mem.ptr.vma = bytes };
	unsigned long bitmap = 0;
	u64 start = now;
	int error = swapz_dm_io(&req, &region, &bitmap);

	c->lower_read_wall_ns += now - start;
	return error ? error : bitmap ? -EIO : 0;
}
"""

READAHEAD_HARNESS_TESTS = r"""
static u64 content = 1;
static void setup(void)
{
	static struct backing backing;

	if (ctx.readahead.pages)
		for (unsigned n = 0; n < SWAPZ_READAHEAD_ENTRIES; ++n)
			if (ctx.readahead.entries[n].present) swapz_readahead_remove(&ctx.readahead, n);
	assert(!pages_out && !ctx.readahead.copies);
	memset(&ctx, 0, sizeof(ctx));
	ctx.authority.open_segment = ~0U; ctx.backing = &backing;
	ctx.readahead.pages = store; alloc_fail = alloc_fail_in = 0;
	swapz_readahead_init(&ctx.readahead.policy);
	for (unsigned n = 0; n < SWAPZ_READAHEAD_KEPT_ENTRIES; ++n)
		assert(swapz_readahead_add(&ctx.readahead, n, GFP_KERNEL));
	for (unsigned i = 0; i < BLOCKS; ++i) device[i] = content++;
	now = 1; commands = chunk_commands = fail_next = 0; command_ns = 1000000; block_ns = 5000;
}
/* Read like the engine and compare with what the device holds now. */
static void check_read(swapz_u32 block, swapz_u8 blocks)
{
	static u8 bytes[8 * 4096];

	memset(bytes, 0xaa, sizeof(bytes));
	assert(!swapz_lower_read(&ctx, block, blocks, bytes));
	for (unsigned i = 0; i < blocks; ++i)
		assert(!memcmp(bytes + i * 4096UL, &device[block + i], 8));
	for (unsigned i = blocks * 4096U; i < sizeof(bytes); i += 512)
		assert(bytes[i] == 0xaa);
}
/* Time passes; the release work runs whenever it is due. */
static unsigned pass(unsigned long time)
{
	u64 before = ctx.readahead.released;

	for (; time; --time) {
		jiffies++;
		if (!ctx.readahead_release.pending || time_after(ctx.readahead_release.at, jiffies)) continue;
		ctx.readahead_release.pending = false;
		swapz_readahead_release(&ctx.readahead_release.work);
	}
	/* Waiting exactly as long as there is something to give back. */
	assert(ctx.readahead.copies >= SWAPZ_READAHEAD_KEPT_ENTRIES && pages_out == 32U * ctx.readahead.copies);
	assert(ctx.readahead_release.pending == (ctx.readahead.copies > SWAPZ_READAHEAD_KEPT_ENTRIES));
	return (unsigned)(ctx.readahead.released - before);
}
/* The device changes between submission and completion of an async WRITE. */
static void begin_write(swapz_u32 block, swapz_u16 blocks)
{
	swapz_readahead_drop_range(&ctx, block, blocks);
	ctx.inflight_write.run = (struct swapz_io_run){ block, blocks };
	ctx.inflight = true;
	for (unsigned i = 0; i < blocks; ++i) device[block + i] = content++;
}
static void end_write(void)
{
	for (unsigned i = 0; i < ctx.inflight_write.run.blocks; ++i)
		device[ctx.inflight_write.run.start_block + i] = content++;
	ctx.inflight = false;
}
static bool write_covers(swapz_u32 block, swapz_u8 blocks)
{
	const struct swapz_io_run *run = &ctx.inflight_write.run;
	return ctx.inflight && block < run->start_block + run->blocks && block + blocks > run->start_block;
}
int main(void)
{
	/* Random mix: reads, sync and async writes, failures, a moving open segment. */
	unsigned released = 0;
	srand(7); setup();
	for (unsigned step = 0; step < 150000; ++step) {
		static swapz_u32 stream;
		swapz_u8 blocks = 1 + rand() % 8;
		swapz_u32 block = rand() % 4 ? stream : (swapz_u32)rand() % BLOCKS;

		if (block / 256U != (block + blocks - 1U) / 256U || block + blocks > BLOCKS)
			block = block / 256U * 256U;
		stream = (block + blocks) % (BLOCKS - 8U);
		/* Phases with and without free memory, with pauses, and a busy owner. */
		alloc_fail = step / 5000 % 3 == 1;
		if (rand() % 64 == 0) alloc_fail_in = 1 + rand() % 40;
		if (rand() % 512 == 0) { ctx.ordered_owner.held = rand() % 4 == 0; released += pass(rand() % (50 * HZ)) != 0; ctx.ordered_owner.held = 0; }
		if (rand() % 16 == 0) pass(1);
		switch (rand() % 16) {
		case 0: if (!ctx.inflight) begin_write(rand() % SEGMENTS * 256U + rand() % 192U, 1 + rand() % 64); break;
		case 1: if (ctx.inflight) end_write(); break;
		case 2: /* a synchronous WRITE, or a retired segment that TRIM may clear */
			if (!ctx.inflight) {
				swapz_u16 n = rand() % 8 ? 1 + rand() % 4 : 256;
				swapz_u32 at = n == 256 ? rand() % SEGMENTS * 256U : rand() % SEGMENTS * 256U + rand() % 252U;
				swapz_readahead_drop_range(&ctx, at, n);
				for (unsigned i = 0; i < n; ++i) device[at + i] = content++;
			}
			break;
		case 3: ctx.authority.open_segment = rand() % (SEGMENTS + 1U);
			ctx.authority.next_block = ctx.authority.open_segment * 256U + rand() % 257; break;
		default: /* published records never lie in a run that is being written */
			if (!write_covers(block, blocks)) check_read(block, blocks);
		}
	}
	assert(ctx.readahead.chunks > 1000 && ctx.readahead.hits > 10000 && released > 20);

	/* 1 MiB until chunks are read, 8 MiB at most, and back when nobody uses them. */
	setup(); assert(pages_out == 32 * 8 && !pass(100 * HZ));
	for (swapz_u32 b = 0; b < 32 * 20; ++b) check_read(b, 1);
	assert(ctx.readahead.copies > 8 && ctx.readahead.copies <= 21);
	assert((alloc_flags & GFP_NOWAIT) && (alloc_flags & __GFP_NOMEMALLOC) && !(alloc_flags & GFP_KERNEL));
	for (swapz_u32 b = 0; b < 32 * 100; ++b) check_read(b, 1);
	assert(ctx.readahead.copies == 64 && !pass(29 * HZ));
	for (swapz_u32 b = 32 * 90; b < 32 * 100; ++b) check_read(b, 1);
	/* A busy owner is asked again later. The copies in use stay and still serve. */
	ctx.ordered_owner.held = 1; assert(!pass(12 * HZ)); ctx.ordered_owner.held = 0;
	assert(pass(10 * HZ) >= 64 - 18 && ctx.readahead.copies >= 10);
	commands = 0; for (swapz_u32 b = 32 * 90; b < 32 * 100; ++b) check_read(b, 1);
	assert(!commands);
	pass(42 * HZ); assert(ctx.readahead.copies == 8 && ctx.readahead.released == 56 && !pass(100 * HZ));
	/* Without free memory the eight that stay are used, also after half a chunk. */
	alloc_fail = 1; commands = 0;
	for (swapz_u32 b = 0; b < 32 * 100; ++b) check_read(b, 1);
	assert(ctx.readahead.copies == 8 && commands <= 2 * 100);
	alloc_fail = 0; alloc_fail_in = 17; check_read(4000, 1); check_read(4001, 1);
	assert(ctx.readahead.copies == 8 && pages_out == 32 * 8);

	/* A failed chunk costs a chance, never the request. */
	setup(); check_read(0, 1); fail_next = 1; check_read(2, 1);
	assert(ctx.readahead.failed == 1 && !ctx.readahead.chunks && commands == 3);
	setup(); check_read(0, 1); fail_next = 2; /* transfer error without an errno */
	{ static u8 bytes[4096]; assert(swapz_lower_read(&ctx, 2, 1, bytes) == -EIO); }
	check_read(2, 1);

	/* Ordered reading on a slow device: one command per 128 KiB, both ways. */
	setup(); for (swapz_u32 b = 0; b + 4 <= 1024; b += 4) check_read(b, 4);
	assert(commands <= 1024 / 32 + 2);
	setup(); for (swapz_u32 b = 1024; b >= 4; b -= 4) check_read(b - 4, 4);
	assert(commands <= 1024 / 32 + 2);
	/* 48 programs taking turns, two reads each: the first read of a chunk is exact,
	 * the second fetches it, and it has to stay until the program is done with it. */
	setup();
	for (swapz_u32 b = 0; b < 128; b += 4)
		for (swapz_u32 program = 0; program < 48; ++program)
			for (swapz_u32 n = 0; n < 4; n += 2) check_read(program * 128U + b + n, 2);
	assert(commands <= 2 * 48 * 128 / 32);

	/* A joined READ proves locality alone: no exact read comes first. */
	setup(); check_read(64, 8); assert(commands == 1 && chunk_commands == 1);

	/* Far jumps never read ahead. */
	setup(); for (unsigned i = 0; i < 400; ++i) check_read(i * 23U % 64U * 32U, 1);
	assert(commands == 400 && !chunk_commands);

	/* Not next to the write cursor: the following WRITE would drop the chunk. */
	setup(); ctx.authority.open_segment = 0; ctx.authority.next_block = 40;
	for (swapz_u32 b = 33; b < 39; ++b) check_read(b, 1);
	assert(commands == 6 && !chunk_commands);
	ctx.authority.next_block = 64; check_read(39, 1); assert(chunk_commands == 1);

	/* A fast device: neighbouring reads that never reuse a chunk are given up,
	 * except for a probe now and then. */
	setup(); command_ns = 10000; block_ns = 1500;
	for (unsigned i = 0; i < 4000; ++i) {
		check_read(i % 64U * 32U + i % 31U, 1);
		for (unsigned n = 0; n < SWAPZ_READAHEAD_ENTRIES; ++n) swapz_readahead_drop(&ctx.readahead, n);
	}
	assert(chunk_commands >= 4000 / SWAPZ_READAHEAD_PROBE && chunk_commands < 4000 / 40);
	/* The probes find out when it starts to pay again. */
	chunk_commands = 0;
	for (swapz_u32 b = 0; b < 2048; ++b) check_read(b, 1);
	assert(chunk_commands >= 2048 / 32 - 4);
	/* The same device with real savings keeps using them. */
	setup(); command_ns = 10000; block_ns = 1500;
	for (swapz_u32 b = 0; b < 2048; ++b) check_read(b, 1);
	assert(chunk_commands >= 2048 / 32 - 2);

	/* Verification after a WRITE always asks the device; without memory too. */
	setup(); ctx.engine.verify_after_write = 1;
	for (swapz_u32 b = 0; b < 64; ++b) check_read(b, 1);
	assert(commands == 64 && !ctx.readahead.chunks);
	setup();
	for (unsigned n = 0; n < SWAPZ_READAHEAD_KEPT_ENTRIES; ++n) swapz_readahead_remove(&ctx.readahead, n);
	assert(!pages_out); ctx.readahead.pages = NULL;
	for (swapz_u32 b = 0; b < 64; ++b) check_read(b, 1);
	assert(commands == 64);
	puts("PASS: read-ahead model");
	return 0;
}
"""

TRIM_HARNESS_HEAD = r"""
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "codec.h"
#include "trim-policy.h"
#define EUCLEAN_ EUCLEAN
#define U32_MAX UINT32_MAX
#define SECTOR_SHIFT 9
#define SWAPZ_SECTORS 8U
#define SWAPZ_SEGMENT_BLOCKS 256U
#define SEG 2048U
#define SEGMENTS 96U
#define GFP_NOIO 0
#define READ_ONCE(x) (x)
#define WRITE_ONCE(x, v) ((x) = (v))
#define max(a, b) ((a) > (b) ? (a) : (b))
typedef uint64_t u64;
typedef uint64_t sector_t;
struct block_device { unsigned granularity, alignment, supported; };
struct dm_dev { struct block_device *bdev; };
struct list_head { int waiting; };
struct swapz_authority {
	swapz_u32 open_segment, active_start, batch_segment, *segment_mapped_pages;
	swapz_u8 *segment_proven_dead;
	uint16_t *live_records;
	int in_flight, batch_pending, batch_replaying, gc_allocation;
};
struct swapz_dm {
	struct swapz_authority authority;
	struct dm_dev *backing;
	struct list_head incoming, preparation_incoming;
	struct { int active; } gc_recovery;
	swapz_u32 segment_count, logical_pages, batch_count;
	swapz_u32 segment_trims_pending, segment_trims_proven, segment_trim_failures;
	swapz_u32 *segment_backing_pages;
	uint16_t *live_records;
	swapz_u8 *segment_trimmed;
	u64 segment_trim_next_ns, segment_discard_wall_ns, segment_discard_sectors;
	u64 segment_discards_eligible, segment_discards_issued;
	u64 segment_discards_completed, segment_discards_unsupported;
	u64 segment_discards_failed, segment_discards_skipped_already_trimmed;
	bool accepting; int failed, lower_write_active, inflight, queue_lock, ordered_owner;
};
static struct swapz_dm ctx;
static struct block_device bdev;
static u64 now = 1, command_ns = 1000, fatal;
static unsigned commands, busy_after, fail_with, unit, phase, scans;
static uint16_t live[SEGMENTS * SWAPZ_SEGMENT_BLOCKS];
static swapz_u32 mapped[SEGMENTS], backing[SEGMENTS];
static swapz_u8 proven[SEGMENTS], trimmed[SEGMENTS];
static bool dead[SEGMENTS], prove_open;
/* Per device unit: written since it was last trimmed? */
static bool stale[SEGMENTS * SEG];

static bool list_empty(const struct list_head *list) { return !list->waiting; }
static int atomic_read(const int *value) { return *value; }
#define spin_lock_irqsave(lock, flags) ((void)(lock), (flags) = 0)
#define spin_unlock_irqrestore(lock, flags) ((void)(lock), (void)(flags))
#define mutex_lock(lock) assert(!(*(lock))++)
#define mutex_unlock(lock) assert(!--(*(lock)))
static void cond_resched(void) {}
static u64 ktime_get_ns(void) { return now; }
static u64 swapz_elapsed_ns(u64 a, u64 b) { return b - a; }
static bool swapz_has_inflight(struct swapz_dm *c) { return c->inflight; }
static bool swapz_inflight_uses_segment(struct swapz_dm *c, swapz_u32 s) { return false; }
static void swapz_invalidate_read_caches_range(struct swapz_dm *c, swapz_u32 b, unsigned n) {}
static void swapz_fail(struct swapz_dm *c, int error) { c->failed = 1; fatal = (u64)-error; }
static unsigned bdev_max_discard_sectors(struct block_device *b) { return b->supported ? 1U << 20 : 0; }
static unsigned bdev_discard_granularity(struct block_device *b) { return b->granularity; }
static unsigned bdev_discard_alignment(struct block_device *b) { return b->alignment; }
static sector_t swapz_backing_data_sector(const struct swapz_dm *c, swapz_u32 block)
{
	return ((sector_t)c->segment_backing_pages[block / SWAPZ_SEGMENT_BLOCKS] +
		block % SWAPZ_SEGMENT_BLOCKS) * SWAPZ_SECTORS;
}
static int swapz_refresh_dead_proofs(struct swapz_authority *a)
{
	assert(ctx.ordered_owner == 1 && !a->in_flight && !a->batch_replaying);
	now += 100; scans++;
	for (unsigned s = 0; s < SEGMENTS; ++s)
		proven[s] = dead[s] && (prove_open || s != a->open_segment);
	return 0;
}
static bool sector_dead(sector_t sector)
{
	for (unsigned s = 0; s < SEGMENTS; ++s) {
		sector_t start = (sector_t)backing[s] * SWAPZ_SECTORS;
		if (sector >= start && sector < start + SEG)
			return dead[s] && s != ctx.authority.open_segment;
	}
	return false; /* the swap header, bad pages, or beyond the data area */
}
static int blkdev_issue_discard(struct block_device *b, sector_t sector, sector_t count, int gfp)
{
	assert(b == &bdev && bdev.supported && count);
	/* Whole units only, and nothing but dead segments. */
	assert(sector >= phase && (sector - phase) % unit == 0 && count % unit == 0);
	for (sector_t at = sector; at < sector + count; at += SWAPZ_SECTORS)
		assert(sector_dead(at));
	commands++;
	now += command_ns;
	if (busy_after && commands >= busy_after)
		ctx.incoming.waiting = 1;
	if (fail_with)
		return -(int)fail_with;
	for (sector_t u = (sector - phase) / unit; u < (sector + count - phase) / unit; ++u)
		stale[u] = false;
	return 0;
}
"""

TRIM_HARNESS_TESTS = r"""
static void setup(unsigned unit_sectors, unsigned phase_sectors, bool holes)
{
	unsigned page = 1; /* the protected swap header page comes first */

	memset(&ctx, 0, sizeof(ctx)); memset(live, 0, sizeof(live));
	memset(mapped, 0, sizeof(mapped)); memset(trimmed, 0, sizeof(trimmed));
	memset(proven, 0, sizeof(proven));
	unit = unit_sectors; phase = phase_sectors;
	bdev = (struct block_device){ unit * 512U, phase * 512U, 1 };
	static struct dm_dev device = { &bdev };
	for (unsigned s = 0; s < SEGMENTS; ++s) {
		if (holes && s % 17 == 16)
			page += 3; /* bad pages between clean segments */
		backing[s] = page; page += SWAPZ_SEGMENT_BLOCKS;
		dead[s] = true;
	}
	for (unsigned u = 0; u < SEGMENTS * SEG; ++u)
		stale[u] = true; /* an earlier boot wrote everywhere */
	dead[0] = false; mapped[0] = 1; live[0] = 1; /* the first WRITE */
	ctx.authority = (struct swapz_authority){ .open_segment = 0,
		.segment_mapped_pages = mapped, .segment_proven_dead = proven, .live_records = live };
	ctx.backing = &device; ctx.segment_count = SEGMENTS; ctx.logical_pages = 4096;
	ctx.segment_backing_pages = backing; ctx.live_records = live;
	ctx.segment_trimmed = trimmed; ctx.accepting = true; ctx.segment_trims_pending = 1;
	commands = busy_after = fail_with = scans = 0; fatal = 0; command_ns = 1000;
}
static void write_segment(unsigned s)
{
	/* claim (with the recycle hook), first write, publication */
	if (dead[s]) {
		unsigned before = commands;
		assert(!swapz_retire_dead_segment(&ctx, s) && commands == before);
	}
	dead[s] = false; proven[s] = 0; trimmed[s] = 0; mapped[s] = 1;
	live[s * SWAPZ_SEGMENT_BLOCKS] = 1;
	sector_t start = (sector_t)backing[s] * SWAPZ_SECTORS;
	for (sector_t at = start; at < start + SEG; at += SWAPZ_SECTORS)
		if (at >= phase)
			stale[(at - phase) / unit] = true;
}
static void empty_segment(unsigned s)
{
	mapped[s] = 0; live[s * SWAPZ_SEGMENT_BLOCKS] = 0; dead[s] = true;
	assert(!swapz_retire_dead_segment(&ctx, s));
}
/* No unit may still hold garbage if the whole unit is dead, except the sliver
 * case: only a segment whose middle lies elsewhere was written since. */
static void check_complete(const bool *sliver)
{
	sector_t end = ((sector_t)backing[SEGMENTS - 1] + SWAPZ_SEGMENT_BLOCKS) * SWAPZ_SECTORS;
	for (sector_t u = 0; phase + (u + 1) * unit <= end; ++u) {
		bool whole = true;
		if (!stale[u] || (sliver && sliver[u]))
			continue;
		for (sector_t at = phase + u * unit; at < phase + (u + 1) * unit; at += SWAPZ_SECTORS)
			whole = whole && sector_dead(at);
		assert(!whole);
	}
}
static void mark_slivers(bool *sliver, unsigned s)
{
	sector_t start = (sector_t)backing[s] * SWAPZ_SECTORS, middle = start + SEG / 2;
	for (sector_t at = start; at < start + SEG; at += SWAPZ_SECTORS)
		if (at >= phase) {
			sector_t u = (at - phase) / unit;
			bool own = middle >= phase + u * unit && middle < phase + (u + 1) * unit;
			if (unit >= SEG && !own) sliver[u] = true;
			if (unit >= SEG && own) sliver[u] = false;
			if (unit < SEG && (phase + u * unit < start || phase + (u + 1) * unit > start + SEG))
				sliver[u] = true; /* edge shared with a neighbour */
		}
}
static void settle(void)
{
	do {
		now += 1000000000ULL;
		swapz_trim_when_quiet(&ctx);
	} while (ctx.segment_trims_pending >= swapz_trim_batch_segments(ctx.logical_pages));
	assert(!ctx.failed && !ctx.ordered_owner);
}
int main(void)
{
	static const unsigned units[] = { 8, 128, 2048, 6144, 8192, 16384 };
	static bool sliver[SEGMENTS * SEG];
	u64 total = 0;

	srand(1);
	for (unsigned g = 0; g < sizeof(units) / sizeof(units[0]); ++g)
	for (unsigned p = 0; p < 4; ++p)
	for (unsigned holes = 0; holes < 2; ++holes) {
		setup(units[g], p ? (rand() % units[g]) / 8U * 8U : 0, holes);
		memset(sliver, 0, sizeof(sliver));
		/* First pass: everything that an earlier boot left behind. */
		settle();
		assert(commands && (holes || commands <= SEGMENTS / SWAPZ_TRIM_COMMAND_SEGMENTS + 2));
		check_complete(NULL);
		for (unsigned round = 0; round < 60; ++round) {
			for (unsigned n = rand() % 24; n; --n) {
				unsigned s = rand() % SEGMENTS;
				if (dead[s]) { write_segment(s); mark_slivers(sliver, s); }
				else empty_segment(s);
			}
			unsigned open = rand() % SEGMENTS;
			if (dead[open]) { write_segment(open); mark_slivers(sliver, open); }
			ctx.authority.open_segment = open;
			ctx.segment_trims_pending++;
			settle();
			check_complete(sliver);
			/* Telling the device again would be useless. */
			unsigned before = commands;
			ctx.segment_trims_pending++;
			settle();
			assert(commands == before);
		}
		total += commands;
		assert(ctx.segment_discards_issued == commands && !ctx.segment_discards_failed);
	}

	/* No support: no scan, no command, no pending work. */
	setup(8, 0, false); bdev.supported = 0; ctx.segment_trims_pending = 0;
	write_segment(3); empty_segment(3);
	swapz_trim_when_quiet(&ctx);
	assert(!commands && !ctx.segment_trims_pending && ctx.segment_discards_unsupported == 2);

	/* Only in quiet moments, for each kind of pending work. */
	int *blockers[] = { &ctx.incoming.waiting, &ctx.preparation_incoming.waiting, &ctx.failed,
		&ctx.gc_recovery.active, &ctx.lower_write_active, &ctx.inflight, &ctx.authority.in_flight,
		&ctx.authority.batch_pending, &ctx.authority.batch_replaying, &ctx.authority.gc_allocation };
	for (unsigned b = 0; b < sizeof(blockers) / sizeof(blockers[0]); ++b) {
		setup(8, 0, false); *blockers[b] = 1;
		swapz_trim_when_quiet(&ctx); assert(!commands && ctx.segment_trims_pending);
		*blockers[b] = 0;
		swapz_trim_when_quiet(&ctx); assert(commands);
	}
	setup(8, 0, false); ctx.accepting = false; swapz_trim_when_quiet(&ctx); assert(!commands);
	setup(8, 0, false); ctx.batch_count = 1; swapz_trim_when_quiet(&ctx); assert(!commands);
	/* Creating or probing a mapping must not touch the device. */
	setup(8, 0, false); ctx.authority.open_segment = U32_MAX;
	swapz_trim_when_quiet(&ctx); assert(!commands && ctx.segment_trims_pending);

	/* New work ends a pass after the current command; a later pass finishes. */
	setup(8, 0, true); busy_after = 2;
	swapz_trim_when_quiet(&ctx); assert(commands == 2 && ctx.segment_trims_pending);
	busy_after = 0; ctx.incoming.waiting = 0; settle(); check_complete(NULL);

	/* A slow device gets one command per pass and at most 1/20 of the time. */
	setup(8, 0, true); command_ns = 50000000;
	swapz_trim_when_quiet(&ctx); assert(commands == 1);
	u64 finished = now;
	swapz_trim_when_quiet(&ctx); assert(commands == 1);
	now = finished + 19 * command_ns; swapz_trim_when_quiet(&ctx); assert(commands == 1);
	now = finished + 21 * command_ns; swapz_trim_when_quiet(&ctx); assert(commands == 2);

	/* All these steps are one pass with one scan. What dies in between waits for
	 * the next pass, what is reused in between is left alone. */
	assert(scans == 1);
	write_segment(40); write_segment(SEGMENTS - 1U); empty_segment(40);
	command_ns = 1000;
	for (unsigned n = 0; n < 1000 && scans == 1; ++n) {
		now += 1000000000ULL; swapz_trim_when_quiet(&ctx);
		if (ctx.segment_trims_pending && !ctx.segment_trims_proven) break;
	}
	assert(scans == 1 && ctx.segment_trims_pending == 3 && !trimmed[SEGMENTS - 1U]);
	settle(); assert(scans == 2 && trimmed[40] && !ctx.segment_trims_pending);
	{ static bool none[SEGMENTS * SEG]; memset(none, 0, sizeof(none)); mark_slivers(none, 40); mark_slivers(none, SEGMENTS - 1U); check_complete(none); }

	/* Three failures in a row end TRIM. One success in between resets them. */
	setup(8, 0, false); fail_with = EIO;
	for (unsigned n = 0; n < 2; ++n) { now += 1000000000ULL; swapz_trim_when_quiet(&ctx); }
	fail_with = 0; settle(); assert(commands == 4 && !ctx.segment_trim_failures);
	fail_with = EIO; trimmed[5] = 0;
	for (unsigned n = 0; n < 9; ++n) {
		now += 1000000000ULL; ctx.segment_trims_pending = 1; swapz_trim_when_quiet(&ctx);
	}
	assert(commands == 7 && ctx.segment_discards_failed == 5 && !ctx.failed);

	/* Counters that wrongly say "empty" are no permission without the proof. */
	setup(8, 0, false); dead[7] = false; settle(); assert(commands);
	/* The open segment receives data next, even if a proof named it dead. */
	setup(8, 0, false); prove_open = true; ctx.authority.open_segment = 7; settle();
	assert(commands && !trimmed[7]); prove_open = false;

	/* Contradicting liveness is fatal before any command. */
	setup(8, 0, false); live[7 * SWAPZ_SEGMENT_BLOCKS + 9] = 1;
	swapz_trim_when_quiet(&ctx); assert(!commands && fatal == EUCLEAN);

	/* Large maps wait for a batch: 28 segments at the 16 GB geometry. */
	assert(swapz_trim_batch_segments(3727616) == 28);
	setup(8, 0, false); ctx.logical_pages = 3727616; ctx.segment_trims_pending = 27;
	swapz_trim_when_quiet(&ctx); assert(!commands);
	ctx.segment_trims_pending = 28; swapz_trim_when_quiet(&ctx); assert(commands);
	printf("PASS: TRIM model, %llu commands checked\n", (unsigned long long)total);
	return 0;
}
"""


class SwapzProductionSourceQualification(unittest.TestCase):
    def test_source_body_cache_is_bound_to_exact_source_content(self):
        """Caching must not reuse an extraction from a different source."""
        original = "static int swapz_cache_probe(void) { return 1; }\n"
        changed = original.replace("return 1", "return 2")
        self.assertEqual(
            source_body("swapz_cache_probe", original).strip(), "return 1;")
        self.assertEqual(
            source_body("swapz_cache_probe", changed).strip(), "return 2;")
        self.assertIs(
            source_body("swapz_cache_probe", original),
            source_body("swapz_cache_probe", original))
        self.assertIs(_raw_body("swapz_status"), _raw_body("swapz_status"))

    def test_source_body_delimiter_search_preserves_nested_brace_boundaries(self):
        # Source-contract extraction has historically counted literal braces
        # even inside strings and comments. Preserve that exact byte oracle.
        bodies = (
            " return 1; ",
            " if (ready) { return 2; } return 0; ",
            ' const char *text = "{literal}"; /* {comment} */ '
            "if (ready) { { return 3; } } ",
        )
        for body_bytes in bodies:
            with self.subTest(body=body_bytes):
                source = "static int swapz_brace_probe(void) {" + body_bytes + "}"
                self.assertEqual(source_body("swapz_brace_probe", source),
                                 body_bytes)
                self.assertIs(
                    source_body("swapz_brace_probe", source),
                    source_body("swapz_brace_probe", source))
        with self.assertRaisesRegex(
                AssertionError, "Unclosed source function: swapz_brace_probe"):
            source_body("swapz_brace_probe",
                        "static int swapz_brace_probe(void) { if (ready) { }")
        with self.assertRaisesRegex(
                AssertionError, "Missing source symbol swapz_missing_probe"):
            source_body("swapz_missing_probe",
                        "static int swapz_brace_probe(void) { return 0; }")

    def test_rootless_native_make_synchronizes_parallel_evidence_output(self):
        runner = (ROOT / "tests/tools/test-rootless.sh").read_text(
            encoding="utf-8")
        self.assertIn("make_args=(make --output-sync=target)", runner)
        self.assertIn('"${make_args[@]}" -C tests test', runner)

    def test_rootless_native_userspace_failures_are_attributed(self):
        suites = (ROOT / "tests/suites/Makefile").read_text(encoding="utf-8")
        runner = (ROOT / "tests/tools/test-rootless.sh").read_text(
            encoding="utf-8")
        self.assertIn(
            "FAIL: native test-userspace binary=%s exit=%s", suites)
        self.assertIn(
            "FAIL: native test-userspace script=%s exit=%s", suites)
        for fixed_name in (
                "swapzctl-status", "swapz-primary-policy",
                "swapz-primary-mount-namespace",
                "swapz-primary-late-race-test.py"):
            with self.subTest(fixed_name=fixed_name):
                self.assertIn(fixed_name, runner)
        self.assertIn("userspace_native_test=", runner)
        self.assertIn("rootless_classified_test=$userspace_native_test", runner)

    def test_rootless_runner_registers_every_mandatory_python_suite_once(self):
        runner = (ROOT / "tests/tools/test-rootless.sh").read_text(
            encoding="utf-8")
        for relative_path in MANDATORY_ROOTLESS_PYTHON_SUITES:
            with self.subTest(relative_path=relative_path):
                self.assertTrue(
                    (ROOT / relative_path).is_file(),
                    f"mandatory rootless suite missing: {relative_path}")
                invocation = f"python3 -B {relative_path} -v"
                self.assertEqual(
                    runner.count(invocation), 1,
                    f"mandatory rootless suite must run exactly once: "
                    f"{relative_path}")

    def test_rootless_swap_inventory_helper_stays_out_of_production_fixture(self):
        helper = "swapz_primary_swap_inventory_target_is_admissible("
        policy = (
            ROOT / "tests/runtime/native/userspace/swapz-primary-policy.c"
        ).read_text(encoding="utf-8")
        mount_namespace = (
            ROOT /
            "tests/runtime/native/userspace/swapz-primary-mount-namespace.c"
        ).read_text(encoding="utf-8")

        # The policy fixture defines SWAPZ_PRIMARY_ROOTLESS_TEST and owns this
        # synthetic helper's coverage. The mount-namespace fixture intentionally
        # compiles production scope and must not depend on the test-only symbol.
        self.assertGreaterEqual(policy.count(helper), 2)
        self.assertNotIn(helper, mount_namespace)

    def test_active_original_swap_may_have_used_pages_before_swapoff(self):
        policy = source_body(
            "swapz_primary_original_swap_policy_snapshot", PRIMARY)
        admissible = source_body(
            "swapz_primary_original_swap_policy_admissible", PRIMARY)
        transition = source_body(
            "swapz_primary_transition_original_swap", PRIMARY)
        prepare = source_body("swapz_primary_prepare_metadata", PRIMARY)

        # Used pages are legitimate while ordinary swap is active. Production
        # policy identity never gates on /proc/swaps Used; START's swapoff is
        # the authoritative migration boundary.
        self.assertNotIn("require_zero_used", policy)
        self.assertNotIn("used_kib != 0U", policy)
        self.assertIn("target_size_kib, NULL, NULL, NULL", admissible)
        self.assertEqual(
            prepare.count(
                "swapz_primary_original_swap_policy_admissible("), 3)
        self.assertIn(
            "original_swap_size_kib, &original_swap_active,",
            prepare)
        self.assertNotIn("used_kib != 0U", prepare)
        self.assertIn("&current_used_kib", transition)
        self.assertIn(
            "swapz_primary_swapoff_headroom_sufficient(current_used_kib)",
            transition)
        self.assertIn("syscall(SYS_swapoff, target_path)", transition)
        self.assertLess(
            transition.index(
                "swapz_primary_swapoff_headroom_sufficient(current_used_kib)"),
            transition.index("syscall(SYS_swapoff, target_path)"))
        headroom = source_body(
            "swapz_primary_swapoff_headroom_sufficient", PRIMARY)
        self.assertIn("SWAPZ_PRIMARY_SWAPOFF_MARGIN_KIB", headroom)
        self.assertIn("SWAPZ_PRIMARY_SWAPOFF_MIN_AVAILABLE_KIB", headroom)
        self.assertIn("errno = ENOMEM", headroom)
        self.assertIn("if (!used_kib)\n\t\treturn 0;", headroom)
        self.assertLess(
            headroom.index("if (!used_kib)"),
            headroom.index("swapz_primary_read_memavailable_kib("))

    def test_late_race_raw_swap_transition_seam_is_single_and_ordered(self):
        fixture = (
            ROOT /
            "tests/runtime/native/userspace/swapz-primary-late-race-test.py"
        ).read_text(encoding="utf-8")
        macro = "#define swapz_primary_transition_original_swap("
        function = "static int fixture_original_swap_transition("

        # START now owns an ordinary-swap transition before mapper mutation.
        # The generated rootless TU must intercept that boundary exactly once:
        # duplicate concurrent stubs are a -Werror regression, while omitting
        # the seam would make the extracted coordinator depend on host swap.
        self.assertEqual(fixture.count(macro), 1)
        self.assertEqual(fixture.count(function), 1)
        self.assertNotIn("fixture_transition_original_swap", fixture)
        transition = fixture.split(function, 1)[1].split(
            "static int fixture_swapon(", 1)[0]
        self.assertIn("starting_state_writes == 1U", transition)
        self.assertIn("++raw_swap_transition_calls", transition)
        self.assertIn("++raw_swap_policy_checks", transition)
        self.assertLess(fixture.index(macro),
                        fixture.index("@@START_FUNCTION@@"))
        self.assertIn("#undef swapz_primary_transition_original_swap",
                      fixture)

    def test_package_and_primary_share_global_mutation_lock(self):
        mutation = source_body("swapz_primary_run_mutating_action", PRIMARY)
        command = source_body("swapz_primary_command", PRIMARY)
        self.assertIn(
            '#define SWAPZ_PRIMARY_MUTATION_LOCK_DIRECTORY "/run/lock/swapz"',
            PRIMARY)
        self.assertIn(
            '#define SWAPZ_PRIMARY_MUTATION_LOCK_NAME "package.lock"',
            PRIMARY)
        self.assertIn(
            'package_lock="/run/lock/swapz/package.lock"', PACKAGE_DKMS)
        lock_position = mutation.index("swapz_primary_mutation_lock()")
        for operation in (
                "swapz_primary_prepare_metadata(",
                "swapz_primary_start_prepared()",
                "swapz_primary_stop_active()",
                "swapz_primary_recover()"):
            self.assertIn(operation, mutation)
            self.assertLess(lock_position, mutation.index(operation))
        for action in (
                "SWAPZ_PRIMARY_MUTATING_PREPARE",
                "SWAPZ_PRIMARY_MUTATING_START",
                "SWAPZ_PRIMARY_MUTATING_STOP",
                "SWAPZ_PRIMARY_MUTATING_RECOVER"):
            self.assertIn(action, command)
        self.assertNotIn("swapz_primary_prepare_metadata(", command)
        self.assertNotIn("swapz_primary_start_prepared()", command)
        self.assertNotIn("swapz_primary_stop_active()", command)
        self.assertNotIn("swapz_primary_recover()", command)

    def test_primary_prepare_failures_report_the_rejecting_gate(self):
        primary = PRIMARY
        prepare = source_body("swapz_primary_prepare_metadata", primary)
        mutation = source_body("swapz_primary_run_mutating_action", primary)
        for phase in (
                "identity-admission", "configured-target-identity",
                "runtime-state-directory-open", "partition-lock-and-prior-claim",
                "prior-claim-reconciliation", "runtime-state-inspection",
                "runtime-state-directory-safety",
                "runtime-state-filesystem",
                "runtime-state-scope-compatibility",
                "runtime-state-source-chain-compatibility", "prior-active-marker",
                "qualification-report-read", "qualification-source-identity",
                "qualified-artifact-hash-readback",
                "qualified-artifact-identity", "target-header-inspection",
                "target-geometry-identity", "original-header-identity-proof",
                "swapspace2-clean-segment-geometry",
                "original-header-digest", "raw-target-swap-inventory",
                "target-physical-parent-identity",
                "cross-namespace-mount-inventory",
                "target-mounted-in-visible-namespace",
                "root-device-parent-identity",
                "shared-root-parent-authorization-record",
                "repeated-raw-target-swap-inventory",
                "repeated-target-physical-parent-identity",
                "repeated-cross-namespace-mount-inventory",
                "repeated-target-mounted-in-visible-namespace",
                "repeated-root-device-parent-identity",
                "repeated-root-parent-identity",
                "repeated-shared-root-parent-authorization",
                "physical-parent-swap-inventory", "module-mapper-inventory",
                "unexpected-module-or-mapper-present",
                "final-raw-target-swap-inventory",
                "final-preclaim-identity-revalidation",
                "final-root-parent-identity-revalidation",
                "final-shared-root-parent-authorization",
                "final-physical-parent-swap-inventory",
                "run-id-construction", "partition-owner-claim",
                "manifest-write", "manifest-readback",
                "partition-lock-close", "runtime-state-directory-close"):
            with self.subTest(phase=phase):
                self.assertIn(f'failure_phase = "{phase}"', prepare)
        self.assertNotIn(
            'failure_phase = "repeated-target-recovery-parent-separation"',
            prepare)
        for obsolete_phase in (
                "recovery-directory-open", "recovery-storage-inspection",
                "recovery-directory-safety", "recovery-filesystem-persistence",
                "recovery-target-device-separation",
                "recovery-physical-parent-identity",
                "recovery-directory-close"):
            self.assertNotIn(
                f'failure_phase = "{obsolete_phase}"', prepare)
        self.assertIn(
            '"PRIMARY_PREPARE=FAILED phase=%s errno=%d error=%s "',
            prepare)
        self.assertIn("claim=retained target_unchanged=true", prepare)
        self.assertIn("phase=global-mutation-lock", mutation)
        self.assertIn("phase=package-transaction-", mutation)
        self.assertLess(
            prepare.index('"PRIMARY_PREPARE=FAILED'),
            prepare.index("errno = saved_errno"))

    def test_runtime_state_marker_name_rejects_snprintf_truncation(self):
        preflight = source_body("swapz_primary_runtime_state_preflight", PRIMARY)
        self.assertIn("marker_length = snprintf(", preflight)
        self.assertIn(
            "(size_t)marker_length >= sizeof(marker_name)", preflight)
        self.assertNotIn(
            "strlen(marker_name) >= sizeof(marker_name)", preflight)

    def test_shared_root_fingerprint_is_readable_before_scope_record_gate(self):
        scope = source_body(
            "swapz_primary_shared_root_scope_record_live", PRIMARY)
        plan = source_body("swapz_primary_read_only_plan", PRIMARY)
        self.assertLess(
            scope.index("memcpy(scope_sha256, scope_digest"),
            scope.index("swapz_primary_shared_root_scope_record_read_at"))
        self.assertLess(
            scope.index("swapz_primary_shared_root_parent_relationship_valid"),
            scope.index("memcpy(scope_sha256, scope_digest"))
        self.assertNotIn("swapz_primary_recovery_parent_separation_valid",
                         PRIMARY)
        self.assertIn("shared_root_parent_scope_fingerprint", plan)
        self.assertNotIn("blocked_recovery_same_parent", plan)

    def test_shared_root_host_binding_includes_physical_machine_identity(self):
        host_identity = source_body(
            "swapz_primary_live_host_identity_sha256", PRIMARY)
        normalize_uuid = source_body(
            "swapz_primary_host_uuid_normalize", PRIMARY)
        self.assertIn("/sys/class/dmi/id/product_uuid", host_identity)
        self.assertIn("/etc/machine-id", host_identity)
        self.assertIn("swapz-host-v2", host_identity)
        self.assertIn("swapz_primary_host_uuid_normalize", host_identity)
        self.assertIn("length != 36U", normalize_uuid)
        self.assertIn("!nonzero", normalize_uuid)

    def test_native_make_stage_keeps_analyzer_contract_discovered(self):
        relative_path = (
            "tests/runtime/native/codec/anon-page-analyzer-test.py")
        suites = (ROOT / "tests/suites/Makefile").read_text(
            encoding="utf-8")
        self.assertTrue((ROOT / relative_path).is_file())
        self.assertEqual(
            suites.count(
                'python3 -B "$(NATIVE)/codec/anon-page-analyzer-test.py" '
                '"$(OUT)/anon-page-analyzer"'),
            1)
        self.assertIn(
            "test-predictor: $(OUT)/predictor-qualification "
            "test-anon-page-analyzer", suites)
        self.assertIn("test-all: test-codec test-predictor", suites)

    def test_native_compilation_shares_objects_without_merging_tests(self):
        suites = (ROOT / "tests/suites/Makefile").read_text(encoding="utf-8")
        self.assertIn("native_production_objects = ", suites)
        self.assertIn("$(foreach program,$(PROGRAMS),$(eval ", suites)
        self.assertIn("$$(filter-out $$(PRODUCTION_C_SOURCES)", suites)
        self.assertIn("native-compiler-configuration-force", suites)
        self.assertIn(
            "NATIVE_BUILD_RULES := $(lastword $(MAKEFILE_LIST))", suites)
        self.assertIn(
            "NATIVE_BUILD_PREREQUISITES := "
            "$(NATIVE_COMPILER_CONFIGURATION) $(NATIVE_BUILD_RULES)", suites)
        self.assertIn("$$(NATIVE_BUILD_PREREQUISITES)", suites)
        self.assertIn("-MMD -MP -MF", suites)
        for source_name in ("codec", "authority", "engine"):
            self.assertIn(f"$(OUT)/production-{source_name}.o:", suites)
        self.assertIn("test-mapping: $(OUT)/zero-write-elision", suites)
        self.assertIn("test-gc: $(OUT)/gc-forbidden-victim", suites)

    def test_native_sanitizers_fail_hard_in_ci(self):
        suites = (ROOT / "tests/suites/Makefile").read_text(encoding="utf-8")
        workflow = (
            ROOT / ".github/workflows/product-codec.yml").read_text(
                encoding="utf-8")
        self.assertIn(
            "-fsanitize=address,undefined -fno-sanitize-recover=all "
            "-fno-omit-frame-pointer",
            suites)
        self.assertIn(
            "ASAN_OPTIONS: halt_on_error=1:abort_on_error=1:detect_leaks=1",
            workflow)
        self.assertIn(
            "UBSAN_OPTIONS: halt_on_error=1:print_stacktrace=1",
            workflow)
        self.assertIn("TSAN_OPTIONS: halt_on_error=1", workflow)

    def test_product_codec_runs_for_every_main_push(self):
        workflow = (
            ROOT / ".github/workflows/product-codec.yml").read_text(
                encoding="utf-8")
        trigger = workflow.split("jobs:", 1)[0]
        self.assertIn("push:\n    branches: [main]", trigger)
        self.assertNotIn(
            "paths:", trigger,
            "exact-source production-C evidence cannot use path-filtered pushes")

    def test_owned_nullblk_lifecycle_interruptions_are_test_only(self):
        primary = PRIMARY
        start = source_body("swapz_primary_start_prepared", primary)
        stop = source_body("swapz_primary_stop_active", primary)
        recover = source_body("swapz_primary_recover", primary)
        self.assertIn("#ifdef SWAPZ_PRIMARY_OWNED_NULLBLK_TEST", primary)
        self.assertIn(
            'getenv("SWAPZ_PRIMARY_TEST_INTERRUPT_AFTER")', primary)
        self.assertIn(
            "#define SWAPZ_PRIMARY_TEST_INTERRUPT_AFTER(phase) do { } while (0)",
            primary)
        for phase in (
                "start-starting", "start-header-verified",
                "start-module-inserted", "start-module-loaded",
                "start-mapper-resumed", "start-mkswap", "start-swapon"):
            self.assertIn(
                f'SWAPZ_PRIMARY_TEST_INTERRUPT_AFTER("{phase}")', start)
        self.assertIn(
            'SWAPZ_PRIMARY_TEST_INTERRUPT_AFTER("start-mapper-inactive")',
            source_body("swapz_primary_dm_create_mapper", primary))
        for phase in ("stop-stopping", "stop-swapoff"):
            self.assertIn(
                f'SWAPZ_PRIMARY_TEST_INTERRUPT_AFTER("{phase}")', stop)
        for phase in (
                "recover-recovering", "recover-swapoff", "recover-mapper-removed",
                "recover-module-unloaded",
                "recover-restored"):
            self.assertIn(
                f'SWAPZ_PRIMARY_TEST_INTERRUPT_AFTER("{phase}")', recover)
        self.assertLess(
            start.index("swapz_primary_activate_mapper_swap("),
            start.index("active_state.stage = SWAPZ_PRIMARY_STAGE_ACTIVE"))
        self.assertLess(
            stop.index("swapz_primary_deactivate_mapper_swap("),
            stop.index("swapz_primary_dm_remove_mapper("))
        self.assertLess(
            recover.index("swapz_primary_deactivate_mapper_swap("),
            recover.index("swapz_primary_dm_remove_mapper("))
        preflight = source_body("swapz_primary_target_preflight", primary)
        prepare = source_body("swapz_primary_prepare_metadata", primary)
        self.assertLess(
            preflight.index("swapz_primary_partuuid_normalize(partuuid"),
            preflight.index("memset(target, 0, sizeof(*target))"))
        self.assertIn(
            "swapz_primary_target_inspect(expected_partuuid, target)",
            preflight)
        inspect = source_body("swapz_primary_target_inspect", primary)
        self.assertIn("ioctl(fd, BLKGETSIZE64, &bytes)", inspect)
        self.assertIn("bytes < SWAPZ_PRIMARY_BLOCK_BYTES", inspect)
        self.assertNotIn("bytes % SWAPZ_PRIMARY_BLOCK_BYTES", inspect)
        self.assertIn("inspected.device_bytes = bytes", inspect)
        self.assertIn("target.partuuid, &target", prepare)

        existing_mapper = source_body(
            "swapz_primary_dm_existing_mapper_ioctl_initialize", primary)
        self.assertIn(
            "io, buffer_bytes, NULL, expected_uuid", existing_mapper)
        for symbol in (
                "swapz_primary_dm_table_load_buffer",
                "swapz_primary_dm_status_fd",
                "swapz_primary_dm_inactive_target_count_fd",
                "swapz_primary_dm_table_query_fd",
                "swapz_primary_dm_dependencies_match_fd",
                "swapz_primary_dm_create_mapper",
                "swapz_primary_dm_remove_mapper"):
            self.assertIn(
                "swapz_primary_dm_existing_mapper_ioctl_initialize(",
                source_body(symbol, primary),
                f"{symbol} must select an existing mapper by UUID only")
        create = source_body("swapz_primary_dm_create_mapper", primary)
        self.assertRegex(
            create,
            r"swapz_primary_dm_ioctl_initialize\([^;]*mapper_name\s*,\s*mapper_uuid",
            "DM_DEV_CREATE must bind both the expected name and UUID")
        self.assertNotRegex(
            primary.replace(create, "", 1),
            r"swapz_primary_dm_ioctl_initialize\([^;]*mapper_name\s*,\s*mapper_uuid",
            "existing mapper lookups must not provide both Device Mapper selectors")

        rehearsal = (
            ROOT / "tests/tools/qualify-primary-lifecycle-nullblk.sh").read_text()
        for phase in (
                "start-starting", "start-header-verified",
                "start-module-inserted", "start-module-loaded",
                "start-mapper-inactive", "start-mapper-resumed",
                "start-mkswap", "start-swapon",
                "stop-stopping", "stop-swapoff",
                "stop-mapper-removed", "stop-module-unloaded",
                "stop-restored", "recover-recovering", "recover-swapoff",
                "recover-mapper-removed", "recover-module-unloaded",
                "recover-restored"):
            self.assertIn(phase, rehearsal)
        self.assertIn(
            'SWAPZ_PRIMARY_TEST_INTERRUPT_AFTER="$phase"', rehearsal)
        self.assertIn('"$CONTROL" primary recover', rehearsal)
        self.assertIn(
            "PASS_LOADED_PRIMARY_NULLBLK_INTERRUPTION_RECOVERY=cases:18",
            rehearsal)
        self.assertEqual(
            rehearsal.count('"$CONTROL" primary prepare 2>&1'), 2)
        self.assertNotIn(
            'output="$("$CONTROL" primary prepare 2>&1)', rehearsal)
        self.assertNotIn(
            'prepare_output="$("$CONTROL" primary prepare 2>&1)', rehearsal)
        self.assertIn(
            'timeout --signal=TERM --kill-after=10s 90s \\\n'
            '\t\t"$CONTROL" primary prepare 2>&1', rehearsal)
        self.assertIn(
            'timeout --signal=TERM --kill-after=10s 90s \\\n'
            '\t"$CONTROL" primary prepare 2>&1', rehearsal)
        self.assertIn(
            'timeout --signal=TERM --kill-after=10s 90s \\\n'
            '\t\t"$CONTROL" primary plan 2>&1', rehearsal)
        self.assertIn(
            'TEST_BASE="/var/lib/swapz-primary-owned-nullblk-test-$TOKEN"',
            rehearsal)
        self.assertIn(
            '"$TEST_BASE" != '
            '"/var/lib/swapz-primary-owned-nullblk-test-$TOKEN"',
            rehearsal)
        self.assertEqual(
            rehearsal.count("TOKEN=\"$(od -An -N8 -tx1 /dev/urandom"), 1)
        self.assertNotIn(
            "TEST_BASE=/var/lib/swapz-primary-owned-nullblk-test\n",
            rehearsal)

    def test_physical_real_swap_source_admission_is_unprivileged(self):
        child = (
            ROOT / "tests/tools/qualify-primary-real-swap.py").read_text()
        parent = (
            ROOT / "tests/tools/qualify-primary-real-swap-parent.py").read_text()

        self.assertNotIn("_check_git_source", child)
        self.assertNotIn('["git",', child)
        self.assertIn("class SourceAdmissionClient:", child)
        self.assertIn("socket.SO_PEERCRED", child)
        self.assertIn('admission.require(f"cycle-{index}")', child)
        self.assertIn('admission.require("final")', child)
        self.assertIn("def _check_git_source(", parent)
        self.assertIn('_trusted_executable("git")', parent)
        self.assertIn('"ls-remote"', parent)
        self.assertIn("source_admission_parent_must_be_unprivileged", parent)
        self.assertIn("socket.SO_PEERCRED", parent)
        for forbidden in ('["swapon"', '["swapoff"', '["dmsetup", "remove"'):
            self.assertNotIn(forbidden, parent)

    def test_physical_lifecycle_qualification_seam_is_noninstalled_and_guarded(self):
        primary = PRIMARY
        command = source_body("swapz_primary_command", primary)
        live_hashes = source_body("swapz_primary_live_artifact_hashes", primary)
        runtime_gate = source_body(
            "swapz_primary_lifecycle_runtime_enabled", primary)
        privileged_gate = source_body(
            "swapz_primary_privileged_execution_enabled", primary)
        plan = source_body("swapz_primary_read_only_plan", primary)
        production_authorization = source_body(
            "swapz_primary_production_execution_authorized", primary)
        boot_verify = (
            ROOT / "packaging/swapz-primary-boot-verify").read_text()
        mapper_service = (
            ROOT / "packaging/swapz-primary-mapper.service").read_text()
        rootless = (ROOT / "tests/tools/test-rootless.sh").read_text()

        self.assertIn("#define SWAPZ_PRIMARY_EXECUTION_ENABLED 1", primary)
        self.assertIn(
            "#elif defined(SWAPZ_PRIMARY_PHYSICAL_QUALIFICATION_TEST)",
            primary)
        self.assertIn(
            "#error \"physical lifecycle qualification requires installed "
            "qualified control path\"",
            primary)
        self.assertIn(
            "#error \"primary lifecycle test modes are mutually exclusive\"",
            primary)
        self.assertIn(
            'getenv("SWAPZ_PRIMARY_PHYSICAL_QUALIFICATION")', runtime_gate)
        self.assertIn('!strcmp(enabled, "1")', runtime_gate)
        self.assertIn(
            "swapz_primary_production_execution_authorized()", runtime_gate)
        self.assertIn(
            "SWAPZ_PRIMARY_EXECUTION_RUNTIME_DIRECTORY",
            production_authorization)
        self.assertIn(
            "swapz_primary_execution_record_matches(",
            production_authorization)
        self.assertIn(
            "swapz_primary_configured_target(&target)",
            production_authorization)
        self.assertIn(
            "SWAPZ_BUILD_SOURCE_SHA", production_authorization)
        self.assertIn("SWAPZ_PRIMARY_EXECUTION_ENABLED", privileged_gate)
        self.assertIn(
            "swapz_primary_lifecycle_runtime_enabled()", privileged_gate)
        self.assertIn(
            "!swapz_primary_privileged_execution_enabled()", command)
        self.assertIn(
            "swapz_primary_privileged_execution_enabled()", plan)
        self.assertIn(
            '"\\\"privileged_execution_enabled\\\":%s,"', plan)
        self.assertNotIn(
            '"\\\"privileged_execution_enabled\\\":false,"', plan)
        self.assertIn(
            "SWAPZ_PRIMARY_PHYSICAL_QUALIFIED_CONTROL", live_hashes)
        self.assertIn(
            "swapz_primary_hash_regular_path(control_path, 1", live_hashes)
        self.assertIn(
            "-DSWAPZ_PRIMARY_PHYSICAL_QUALIFICATION_TEST=1", rootless)
        self.assertIn(
            'SWAPZ_PRIMARY_PHYSICAL_QUALIFIED_CONTROL="/usr/local/sbin/swapzctl"',
            rootless)
        self.assertNotIn(
            "SWAPZ_PRIMARY_PHYSICAL_QUALIFICATION_TEST",
            (ROOT / "Makefile").read_text())
        self.assertIn(
            "commit_runtime_authorization", boot_verify)
        self.assertIn(
            "clear_runtime_authorization", boot_verify)
        self.assertLess(
            boot_verify.index("clear_runtime_authorization",
                              boot_verify.index("preflight_boot()")),
            boot_verify.index("validate_arm_file",
                              boot_verify.index("preflight_boot()")))
        self.assertIn("RuntimeDirectory=swapz", mapper_service)
        self.assertIn("RuntimeDirectoryMode=0700", mapper_service)
        self.assertLess(
            mapper_service.index(
                "ExecStartPre=@SWAPZ_SBINDIR@/swapz-primary-boot-verify preflight"),
            mapper_service.index(
                "ExecStartPre=-@SWAPZ_SBINDIR@/swapzctl primary recover"))

    def test_primary_manager_target_is_runtime_selected(self):
        # Historical trial paths and device numbers may appear in fixtures or
        # recovery documentation, but must never become production manager
        # constants. The configured PARTUUID is resolved and its observed
        # identity/geometry is carried through the transaction manifest.
        for fixed_target in (
                "/dev/sda4", "8:4", "17179869184"):
            self.assertNotIn(fixed_target, PRIMARY)
        self.assertIn("swapz_primary_selected_target.device_bytes", PRIMARY)
        self.assertIn("swapz_primary_selected_target.device_major", PRIMARY)
        self.assertIn("swapz_primary_selected_target.device_minor", PRIMARY)
        self.assertIn("swapz_primary_configured_target(&target)", PRIMARY)
        self.assertIn("manifest.target = target", PRIMARY)

    def test_standalone_formatter_is_identity_bound_and_never_discards(self):
        # The raw formatter was deleted. Keep that removal as a source contract.
        self.assertNotIn(
            'if (argc == 3 && !strcmp(argv[1], "format"))', SWAPZCTL)
        self.assertNotIn("pwrite(", SWAPZCTL)
        self.assertNotIn("BLKDISCARD", SWAPZCTL)
        self.assertNotIn("FITRIM", SWAPZCTL)
        self.assertNotIn("format_device_with_ops", SWAPZCTL)
        self.assertNotIn("format_report_uncertain", SWAPZCTL)
        self.assertNotIn("target identity changed before header write", SWAPZCTL)
        self.assertNotIn("SWZ header readback mismatch", SWAPZCTL)
        self.assertIn("Raw backing partitions are never formatted by swapzctl.", SWAPZCTL)
        self.assertIn("Only the new virtual mapper may receive mkswap.", SWAPZCTL)

    def test_primary_raw_target_exclusive_descriptor_is_read_only(self):
        checked_open = source_body(
            "swapz_primary_open_target_checked_paths_mode", PRIMARY)
        exclusive_open = source_body(
            "swapz_primary_target_open_exclusive", PRIMARY)
        self.assertIn("open_flags != (O_RDONLY | O_EXCL)", checked_open)
        self.assertNotIn("O_RDWR | O_EXCL", checked_open)
        self.assertNotIn("O_WRONLY", checked_open)
        self.assertIn("O_RDONLY | O_EXCL", exclusive_open)
        self.assertNotIn("O_RDWR | O_EXCL", exclusive_open)
        self.assertNotIn("O_WRONLY", exclusive_open)

    def test_lane_gap_observation_only_and_single_owner(self):
        header = (ROOT / "src/kernel/lane-gap.h").read_text()
        engine_header = (ROOT / "src/kernel/engine.h").read_text()
        helper_names = (
            "swapz_lane_gap_note_foreign_write", "swapz_lane_gap_publish",
            "swapz_lane_gap_submit", "swapz_lane_gap_note_owner_read",
            "swapz_lane_gap_sync_sealed", "swapz_lane_gap_sync_published",
            "swapz_lane_gap_sync_window_begin",
            "swapz_lane_gap_sync_window_end", "swapz_lane_gap_ack",
        )
        for symbol in helper_names:
            source = body(symbol)
            for forbidden in ("wait_for_completion(", "mutex_lock(",
                              "spin_lock(", "queue_work(", "kmalloc(",
                              "kzalloc(", "vmalloc("):
                self.assertNotIn(forbidden, source)
        self.assertIn('#include "codec.h"', header)
        self.assertIn("struct swapz_lane_gap_parts", header)
        self.assertNotIn("mutex_", header)
        self.assertNotIn("wait_for_completion(", header)
        self.assertIn("write_sealed", engine_header)
        self.assertIn("write_published", engine_header)
        self.assertGreaterEqual(ENGINE.count("io.write_sealed"), 2)
        self.assertGreaterEqual(ENGINE.count("io.write_published"), 2)
        self.assertIn("struct swapz_bio_ref {", DM)
        for field in ("lane_admitted_ns", "lane_owned_ns", "published_ns",
                      "published_deferred"):
            self.assertIn(field + ";", DM)
        self.assertIn("atomic64_t lane_profile_epoch;", DM)
        self.assertIn("u64 lane_prev_epoch;", DM)
        self.assertIn("u64 lane_epoch;", DM)
        # t3 is the seal start (commit_start_ns), never a post-prepare mark.
        self.assertNotIn("lane_seal_ns;", DM)
        self.assertNotIn("lane_prev_foreign", DM)
        self.assertIn("u64 lane_foreign_write_end_ns;", DM)
        self.assertIn("bool lane_sync_run_pending;", DM)
        self.assertIn("entry->lane_admitted_ns = entry->admitted_ns;",
                      body("swapz_map"))
        self.assertIn("entry->lane_owned_ns = owned_ns;",
                      body("swapz_worker_pass"))
        self.assertIn("entry->lane_owned_ns = ktime_get_ns();",
                      body("swapz_submitter_dispatch"))
        self.assertIn("ctx->write_admit_worker_samples++;",
                      body("swapz_worker_pass"))
        self.assertIn("ctx->write_admit_worker_wall_ns +=",
                      body("swapz_worker_pass"))
        epoch = body("swapz_message")
        self.assertIn("atomic64_inc(&ctx->lane_profile_epoch)", epoch)
        self.assertIn("WRITE_ONCE(ctx->lane_prev_valid, false)", epoch)
        self.assertIn("WRITE_ONCE(ctx->sync4_last_done_ns, 0)", epoch)
        self.assertNotIn("lane_runs_submitted =", epoch)
        submit = body("swapz_lane_gap_submit")
        self.assertIn("atomic64_read(&ctx->lane_profile_epoch)", submit)
        self.assertIn("READ_ONCE(ctx->lane_prev_epoch) == epoch", submit)
        self.assertIn("page_count > ctx->batch_count - first_page", submit)
        self.assertIn("ctx->planned_to_batch[planned_index]", submit)
        self.assertIn("WRITE_ONCE(ctx->lane_prev_valid, false)", submit)
        worker = body("swapz_worker")
        self.assertIn("mutex_lock(&ctx->ordered_owner)", worker)
        self.assertIn("swapz_worker_pass(ctx)", worker)
        self.assertIn("mutex_unlock(&ctx->ordered_owner)", worker)
        submitter = body("swapz_submitter_dispatch")
        self.assertIn("mutex_unlock(&ctx->ordered_owner)", submitter)
        completion = body("swapz_async_lower_write_done")
        self.assertNotIn("lane_prev_", completion)
        complete = body("swapz_complete")
        self.assertLess(complete.index("swapz_lane_gap_ack(ctx, entry);"),
                        complete.index("bio_endio(bio);"))
        self.assertIn("atomic64_inc(count)", body("swapz_lane_gap_ack"))
        self.assertIn("entry->ack_batch->bins[mode][bin]++",
                      body("swapz_lane_gap_ack"))
        self.assertIn("swapz_lane_gap_ack_flush(ctx, &acknowledgements)",
                      body("swapz_completion_work"))
        self.assertIn("swapz_lane_gap_ack_flush(ctx, &acknowledgements)",
                      body("swapz_deliver_bio_list"))
        self.assertIn("entry->ack_batch = NULL;", body("swapz_map"))
        self.assertIn("atomic64_add(", body("swapz_lane_gap_ack"))
        lower = body("swapz_lower")
        self.assertIn("lane_epoch_before", lower)
        # Only the one run the engine sealed is consumed; every other lower
        # WRITE (GC relocation, single-page RAW) is foreign by its end time.
        self.assertIn("ctx->lane_sync_window &&\n\t    ctx->lane_sync_run_pending", lower)
        self.assertIn("ctx->lane_sync_run_pending = false;", lower)
        self.assertIn("swapz_lane_gap_note_foreign_write(ctx, section_end)",
                      lower)
        # Accounting follows the synchronous lower WRITE, never precedes it.
        self.assertLess(lower.index("swapz_dm_io(&req, &region, &bitmap)"),
                        lower.index("swapz_lane_gap_submit(ctx, lane_epoch,"))
        self.assertIn("ctx->lane_sync_published_pages", lower)
        self.assertIn("ctx->lane_sync_run_pages", lower)
        self.assertIn("lane_seal_ns ? lane_seal_ns : section_start", lower)
        submit = body("swapz_lane_gap_submit")
        self.assertIn("ctx->lane_foreign_write_end_ns > previous_done_ns",
                      submit)
        async_submit = body("swapz_submit_inflight_write")
        self.assertIn("swapz_lane_gap_submit(ctx, inflight->lane_epoch, 0, "
                      "inflight->count,\n\t\t\t      inflight->commit_start_ns, "
                      "inflight->lower_start_ns);", async_submit)
        # Only a submitted run is counted, after the asynchronous dm_io.
        self.assertLess(async_submit.index("swapz_dm_io(&req, &region, NULL)"),
                        async_submit.index("swapz_lane_gap_submit("))
        self.assertLess(async_submit.index("ctx->pipeline_async_runs++;"),
                        async_submit.index("swapz_lane_gap_submit("))
        flush = body("swapz_flush_window")
        self.assertLess(flush.index("inflight->commit_start_ns = prepare_start;"),
                        flush.index("swapz_engine_prepare_batched_run("))
        self.assertNotIn("prepare_end", flush)
        self.assertIn("swapz_lane_gap_sync_window_begin(ctx, committed, "
                      "section_start);", flush)
        self.assertIn("swapz_lane_gap_sync_window_begin(ctx, 0, prepare_start);",
                      flush)
        self.assertIn("swapz_lane_gap_sync_sealed(ctx, prepared);", flush)
        self.assertEqual(flush.count("swapz_lane_gap_sync_window_end("), 2)
        begin = body("swapz_lane_gap_sync_window_begin")
        self.assertIn("ctx->lane_sync_published_pages = committed;", begin)
        self.assertIn("ctx->lane_sync_seal_ns = seal_ns;", begin)
        window_end = body("swapz_lane_gap_sync_window_end")
        self.assertIn("ctx->lane_sync_run_pending || ctx->lane_sync_done_ns",
                      window_end)
        self.assertIn("WRITE_ONCE(ctx->lane_prev_valid, false);", window_end)
        sync_sealed = body("swapz_lane_gap_sync_sealed")
        # GC compaction drives the same engine with no window open.
        self.assertIn("if (!ctx->lane_sync_window)\n\t\treturn;", sync_sealed)
        self.assertIn("ctx->lane_sync_run_pages = sealed_pages;", sync_sealed)
        self.assertIn("ctx->lane_sync_run_pending = true;", sync_sealed)
        self.assertNotIn("ktime_get_ns()", sync_sealed)
        sync_publish = body("swapz_lane_gap_sync_published")
        self.assertIn("if (!ctx->lane_sync_window)\n\t\treturn;", sync_publish)
        self.assertIn("published_pages != ctx->lane_sync_run_pages",
                      sync_publish)
        self.assertNotIn("!ctx->lane_sync_epoch", sync_publish)
        self.assertIn("entry->published_ns = published_ns;", sync_publish)
        self.assertIn("ctx->lane_sync_seal_ns = published_ns;", sync_publish)
        self.assertIn("atomic64_inc(&ctx->lane_profile_epoch);",
                      body("swapz_resume"))
        self.assertIn("ctx->lane_gap_owner_read_ns +=", submit)
        constructor = body("swapz_ctr")
        self.assertIn("ctx->engine.io.write_sealed = "
                      "swapz_lane_gap_sync_sealed;", constructor)
        self.assertIn("ctx->engine.io.write_published = "
                      "swapz_lane_gap_sync_published;", constructor)
        self.assertIn("atomic64_set(&ctx->lane_profile_epoch, 1);",
                      constructor)
        status = body("swapz_status")
        for key in ("lane_gap_wall_ns", "lane_gap_invalid",
                    "ack_dwell_deferred_gt_1ms",
                    "lane_successor_admitted_by_completion_16_plus"):
            self.assertIn(key + "=%llu", status)
        for forbidden in ("if (ctx->lane_gap_", "if (ctx->ack_dwell_"):
            self.assertNotIn(forbidden, body("swapz_worker_pass"))

    def test_lane_gap_chronology_executes_actual_helpers(self):
        """Run the real ID178 chronology bodies through boundary sequences."""
        import subprocess
        import tempfile
        signatures = {
            "swapz_lane_gap_note_foreign_write":
                "static void swapz_lane_gap_note_foreign_write("
                "struct swapz_dm *ctx, u64 end_ns)",
            "swapz_lane_gap_publish":
                "static void swapz_lane_gap_publish(struct swapz_dm *ctx, "
                "u64 epoch, u64 done_ns, u64 observed_ns, u64 published_ns, "
                "bool success)",
            "swapz_lane_gap_submit":
                "static void swapz_lane_gap_submit(struct swapz_dm *ctx, "
                "u64 epoch, swapz_u8 first_page, swapz_u8 page_count, "
                "u64 seal_ns, u64 submit_ns)",
            "swapz_lane_gap_sync_sealed":
                "static void swapz_lane_gap_sync_sealed(void *opaque, "
                "swapz_u8 sealed_pages)",
            "swapz_lane_gap_sync_published":
                "static void swapz_lane_gap_sync_published(void *opaque, "
                "swapz_u8 published_pages)",
            "swapz_lane_gap_sync_window_begin":
                "static void swapz_lane_gap_sync_window_begin("
                "struct swapz_dm *ctx, swapz_u8 committed, u64 seal_ns)",
            "swapz_lane_gap_sync_window_end":
                "static void swapz_lane_gap_sync_window_end("
                "struct swapz_dm *ctx, int error)",
        }
        functions = "\n".join(
            signature + "\n{" + body(name) + "}\n"
            for name, signature in signatures.items())
        source = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include "lane-gap.h"
typedef unsigned long long u64;
typedef long long s64;
typedef struct { s64 counter; } atomic64_t;
#define U64_MAX UINT64_MAX
#define READ_ONCE(value) (value)
#define WRITE_ONCE(value, new_value) ((value) = (new_value))
static s64 atomic64_read(const atomic64_t *value) { return value->counter; }
static u64 clock_ns;
static u64 ktime_get_ns(void) { return clock_ns; }
struct swapz_bio_ref {
    u64 lane_admitted_ns, lane_owned_ns, published_ns;
    bool published_deferred;
};
struct bio { struct swapz_bio_ref ref; };
struct swapz_pending_bio { struct bio *bio; };
#define dm_per_bio_data(bio, size) (&(bio)->ref)
struct swapz_dm {
    atomic64_t lane_profile_epoch;
    u64 lane_prev_epoch, lane_prev_done_ns, lane_prev_owner_ns;
    u64 lane_prev_published_ns, lane_foreign_write_end_ns;
    bool lane_prev_valid, lane_sync_window, lane_sync_run_pending;
    u64 lane_sync_epoch, lane_sync_seal_ns, lane_sync_done_ns;
    swapz_u8 lane_sync_published_pages, lane_sync_run_pages, batch_count;
    u64 lane_gap_pending_owner_read_ns, lane_gap_pending_owner_reads;
    u64 lane_runs_submitted, lane_gap_runs, lane_gap_wall_ns;
    u64 lane_gap_completion_wake_ns, lane_gap_publication_ns;
    u64 lane_gap_no_work_ns, lane_gap_admitted_unowned_ns;
    u64 lane_gap_staged_held_ns, lane_gap_seal_ns;
    u64 lane_gap_foreign_runs, lane_gap_foreign_ns;
    u64 lane_gap_unpaired_runs, lane_gap_invalid;
    u64 lane_gap_owner_read_ns, lane_gap_owner_reads;
    u64 lane_gap_successor_admitted_by_completion[SWAPZ_LANE_SUCCESSOR_BINS];
    u64 lane_gap_successor_owned_by_completion[SWAPZ_LANE_SUCCESSOR_BINS];
    struct swapz_pending_bio batch[4];
    swapz_u8 planned_to_batch[4];
};
FUNCTIONS
static struct bio bios[4];
static void window(struct swapz_dm *ctx, u64 admitted0, u64 owned0,
                   u64 admitted1, u64 owned1)
{
    unsigned int index;
    for (index = 0; index < 4; ++index) {
        bios[index].ref = (struct swapz_bio_ref){0};
        ctx->batch[index].bio = &bios[index];
        /* Planned order differs from batch order on purpose. */
        ctx->planned_to_batch[index] = (swapz_u8)(3 - index);
    }
    ctx->batch_count = 4;
    bios[3].ref.lane_admitted_ns = admitted0;
    bios[3].ref.lane_owned_ns = owned0;
    bios[2].ref.lane_admitted_ns = admitted1;
    bios[2].ref.lane_owned_ns = owned1;
    /* Already-published prefix pages carry earlier marks. */
    bios[1].ref.lane_admitted_ns = 1;
    bios[1].ref.lane_owned_ns = 1;
}
static u64 parts(const struct swapz_dm *ctx)
{
    return ctx->lane_gap_completion_wake_ns + ctx->lane_gap_publication_ns +
        ctx->lane_gap_no_work_ns + ctx->lane_gap_admitted_unowned_ns +
        ctx->lane_gap_staged_held_ns + ctx->lane_gap_seal_ns;
}
int main(void)
{
    static struct swapz_dm zero;
    struct swapz_dm ctx = zero;

    ctx.lane_profile_epoch.counter = 1;
    /* Paired: t0=100 t1=110 t2=120 a=125 s=140 t3=150 t4=160. */
    swapz_lane_gap_publish(&ctx, 1, 100, 110, 120, true);
    assert(ctx.lane_prev_valid);
    window(&ctx, 130, 140, 125, 150);
    swapz_lane_gap_submit(&ctx, 1, 0, 2, 150, 160);
    assert(ctx.lane_gap_runs == 1 && ctx.lane_gap_wall_ns == 60);
    assert(ctx.lane_gap_completion_wake_ns == 10);
    assert(ctx.lane_gap_publication_ns == 10);
    assert(ctx.lane_gap_no_work_ns == 5);
    assert(ctx.lane_gap_admitted_unowned_ns == 15);
    assert(ctx.lane_gap_staged_held_ns == 10 && ctx.lane_gap_seal_ns == 10);
    assert(parts(&ctx) == ctx.lane_gap_wall_ns);
    assert(ctx.lane_gap_successor_admitted_by_completion[0] == 1);
    assert(!ctx.lane_prev_valid && ctx.lane_runs_submitted == 1);

    /* Successor work admitted/owned by t0 lands in the 2-3 bins. */
    swapz_lane_gap_publish(&ctx, 1, 200, 205, 210, true);
    window(&ctx, 180, 190, 195, 220);
    swapz_lane_gap_submit(&ctx, 1, 0, 2, 230, 240);
    assert(ctx.lane_gap_successor_admitted_by_completion[2] == 1);
    assert(ctx.lane_gap_successor_owned_by_completion[1] == 1);
    assert(ctx.lane_gap_no_work_ns == 5 && parts(&ctx) == ctx.lane_gap_wall_ns);

    /* A planned range starting after a published prefix ignores it. */
    swapz_lane_gap_publish(&ctx, 1, 250, 251, 252, true);
    window(&ctx, 260, 261, 262, 263);
    swapz_lane_gap_submit(&ctx, 1, 1, 1, 264, 265);
    assert(ctx.lane_gap_runs == 3 && parts(&ctx) == ctx.lane_gap_wall_ns);

    /* A foreign WRITE ending inside the gap makes it foreign as a whole,
     * even when it ran before the predecessor was published. */
    ctx.lane_foreign_write_end_ns = 305;
    swapz_lane_gap_publish(&ctx, 1, 300, 310, 320, true);
    window(&ctx, 330, 331, 332, 333);
    swapz_lane_gap_submit(&ctx, 1, 0, 2, 340, 350);
    assert(ctx.lane_gap_foreign_runs == 1 && ctx.lane_gap_foreign_ns == 50);
    assert(ctx.lane_gap_runs == 3);
    /* A foreign WRITE that ended before t0 does not. */
    swapz_lane_gap_note_foreign_write(&ctx, 360);
    swapz_lane_gap_publish(&ctx, 1, 400, 401, 402, true);
    window(&ctx, 403, 404, 405, 406);
    swapz_lane_gap_submit(&ctx, 1, 0, 2, 407, 408);
    assert(ctx.lane_gap_runs == 4);

    /* profile_epoch between publication and submission: unpaired; a stale
     * finalizer can neither create nor clear a newer predecessor. */
    swapz_lane_gap_publish(&ctx, 1, 500, 501, 502, true);
    ctx.lane_profile_epoch.counter = 2;         /* swapz_message() */
    ctx.lane_prev_valid = false;
    window(&ctx, 503, 504, 505, 506);
    swapz_lane_gap_submit(&ctx, 2, 0, 2, 507, 508);
    assert(ctx.lane_gap_unpaired_runs == 1 && !ctx.lane_prev_valid);
    swapz_lane_gap_publish(&ctx, 1, 510, 511, 512, true);
    assert(!ctx.lane_prev_valid);
    swapz_lane_gap_publish(&ctx, 2, 520, 521, 522, true);
    swapz_lane_gap_publish(&ctx, 1, 530, 531, 532, false);
    assert(ctx.lane_prev_valid && ctx.lane_prev_done_ns == 520);
    window(&ctx, 525, 526, 527, 528);
    swapz_lane_gap_submit(&ctx, 0, 0, 2, 529, 540);
    assert(ctx.lane_gap_unpaired_runs == 2);

    /* GC drives the engine with no window open: hooks are inert. */
    ctx.lane_sync_window = false;
    swapz_lane_gap_sync_sealed(&ctx, 3);
    swapz_lane_gap_sync_published(&ctx, 3);
    assert(!ctx.lane_sync_run_pending && !ctx.lane_gap_invalid);

    /* Synchronous two-run window: second run seals at the first publish. */
    swapz_lane_gap_publish(&ctx, 2, 600, 601, 602, true);
    window(&ctx, 610, 611, 612, 613);
    swapz_lane_gap_sync_window_begin(&ctx, 0, 615);
    swapz_lane_gap_sync_sealed(&ctx, 1);
    assert(ctx.lane_sync_run_pending && ctx.lane_sync_run_pages == 1);
    ctx.lane_sync_run_pending = false;          /* swapz_lower consumes */
    ctx.lane_sync_epoch = 2;
    ctx.lane_sync_done_ns = 640;
    swapz_lane_gap_submit(&ctx, 2, ctx.lane_sync_published_pages,
                          ctx.lane_sync_run_pages, ctx.lane_sync_seal_ns, 620);
    assert(ctx.lane_gap_runs == 5 && parts(&ctx) == ctx.lane_gap_wall_ns);
    clock_ns = 650;
    swapz_lane_gap_sync_published(&ctx, 1);
    assert(bios[3].ref.published_ns == 650 && !bios[3].ref.published_deferred);
    assert(ctx.lane_prev_valid && ctx.lane_prev_done_ns == 640);
    assert(ctx.lane_sync_seal_ns == 650 && ctx.lane_sync_published_pages == 1);
    swapz_lane_gap_sync_sealed(&ctx, 1);
    ctx.lane_sync_run_pending = false;
    ctx.lane_sync_epoch = 0;                    /* profile_epoch race */
    ctx.lane_sync_done_ns = 680;
    swapz_lane_gap_submit(&ctx, 0, ctx.lane_sync_published_pages,
                          ctx.lane_sync_run_pages, ctx.lane_sync_seal_ns, 660);
    clock_ns = 690;
    swapz_lane_gap_sync_published(&ctx, 1);
    assert(bios[2].ref.published_ns == 690 && !ctx.lane_gap_invalid);
    assert(!ctx.lane_prev_valid);
    swapz_lane_gap_sync_window_end(&ctx, 0);
    assert(!ctx.lane_sync_window && !ctx.lane_gap_invalid);

    /* A sealed run that was never submitted without an engine error is an
     * accounting anomaly; with an error it only drops the predecessor. */
    swapz_lane_gap_publish(&ctx, 2, 700, 701, 702, true);
    swapz_lane_gap_sync_window_begin(&ctx, 0, 705);
    swapz_lane_gap_sync_sealed(&ctx, 1);
    swapz_lane_gap_sync_window_end(&ctx, -5);
    assert(!ctx.lane_gap_invalid && !ctx.lane_prev_valid);
    swapz_lane_gap_sync_window_begin(&ctx, 0, 710);
    swapz_lane_gap_sync_sealed(&ctx, 1);
    swapz_lane_gap_sync_window_end(&ctx, 0);
    assert(ctx.lane_gap_invalid == 1 && !ctx.lane_sync_run_pending);
    assert(ctx.lane_runs_submitted == ctx.lane_gap_runs +
           ctx.lane_gap_foreign_runs + ctx.lane_gap_unpaired_runs);
    return 0;
}
""".replace("FUNCTIONS", functions)
        with tempfile.TemporaryDirectory(prefix="swapz-lane-gap-") as temp:
            binary = Path(temp) / "lane-gap-chronology"
            compiled = subprocess.run(
                ["cc", "-std=c11", "-Wall", "-Wextra", "-Werror",
                 "-I", str(ROOT / "src/kernel"), "-x", "c", "-", "-o",
                 str(binary)], input=source, text=True,
                capture_output=True, timeout=HANG_GUARD_SECONDS)
            self.assertEqual(compiled.returncode, 0, compiled.stderr)
            executed = subprocess.run([str(binary)], cwd=temp,
                                      capture_output=True, text=True,
                                      timeout=HANG_GUARD_SECONDS)
            self.assertEqual(executed.returncode, 0, executed.stderr)


    def test_raw_selected_codec_error_gates_success_ack(self):
        helper = body("swapz_wait_raw_selected_preparation")
        accept = body("swapz_accept_write")
        flush = body("swapz_flush_window")
        finalize = body("swapz_finalize_inflight_write")

        self.assertIn("SWAPZ_PREPARATION_RAW_SELECTED", helper)
        self.assertIn("wait_for_completion(&prepared->result_ready)", helper)
        self.assertIn("error = READ_ONCE(prepared->length)", helper)
        self.assertIn("return error < 0 ? error : 0;", helper)
        self.assertIn(
            "prepared_state != SWAPZ_PREPARATION_RAW_SELECTED", accept)
        self.assertLess(
            flush.index("swapz_wait_raw_selected_preparation(bio)"),
            flush.index("acknowledgements.delivered_ns = ktime_get_ns();"))
        self.assertLess(
            finalize.index("swapz_wait_raw_selected_preparation("),
            finalize.index("swapz_lane_gap_publish(ctx,"))
        self.assertLess(
            finalize.index("swapz_wait_raw_selected_preparation("),
            finalize.index("swapz_defer_upper_completion(ctx,"))

        import subprocess
        import tempfile

        source = r"""
#include <assert.h>
#include <errno.h>
#include <pthread.h>
#include <stdatomic.h>
#include <stdbool.h>
#include <string.h>

#define SWAPZ_PREPARATION_READY_RAW 3
#define SWAPZ_PREPARATION_RAW_SELECTED 4
typedef struct { _Atomic int value; } atomic_t;
struct completion {
    pthread_mutex_t lock;
    pthread_cond_t condition;
    bool done;
    bool waiter_present;
};
struct swapz_prepared_page {
    atomic_t state;
    struct completion result_ready;
    int length;
};
struct swapz_bio_ref { struct swapz_prepared_page *prepared_page; };
struct bio { struct swapz_bio_ref reference; };
#define READ_ONCE(value) (value)
#define dm_per_bio_data(bio, size) ((void)(size), &(bio)->reference)
static int swapz_preparation_read_state(const atomic_t *state)
{
    return atomic_load_explicit(&state->value, memory_order_acquire);
}
static void wait_for_completion(struct completion *completion)
{
    assert(pthread_mutex_lock(&completion->lock) == 0);
    completion->waiter_present = true;
    assert(pthread_cond_broadcast(&completion->condition) == 0);
    while (!completion->done)
        assert(pthread_cond_wait(&completion->condition,
                                 &completion->lock) == 0);
    assert(pthread_mutex_unlock(&completion->lock) == 0);
}
"""
        source += (
            "static int swapz_wait_raw_selected_preparation(struct bio *bio) {\n" +
            helper + "\n}\n")
        source += r"""
struct waiter_context {
    struct bio *bio;
    _Atomic bool returned;
    int result;
};
static void *waiter(void *opaque)
{
    struct waiter_context *context = opaque;
    context->result = swapz_wait_raw_selected_preparation(context->bio);
    atomic_store_explicit(&context->returned, true, memory_order_release);
    return NULL;
}
static void init_completion(struct completion *completion)
{
    memset(completion, 0, sizeof(*completion));
    assert(pthread_mutex_init(&completion->lock, NULL) == 0);
    assert(pthread_cond_init(&completion->condition, NULL) == 0);
}
static void complete_result(struct swapz_prepared_page *prepared, int result)
{
    assert(pthread_mutex_lock(&prepared->result_ready.lock) == 0);
    prepared->length = result;
    prepared->result_ready.done = true;
    assert(pthread_cond_broadcast(&prepared->result_ready.condition) == 0);
    assert(pthread_mutex_unlock(&prepared->result_ready.lock) == 0);
}
static void wait_until_blocked(struct completion *completion)
{
    assert(pthread_mutex_lock(&completion->lock) == 0);
    while (!completion->waiter_present)
        assert(pthread_cond_wait(&completion->condition,
                                 &completion->lock) == 0);
    assert(pthread_mutex_unlock(&completion->lock) == 0);
}
int main(void)
{
    struct swapz_prepared_page prepared;
    struct bio bio = {0};
    struct waiter_context context = {.bio = &bio};
    pthread_t thread;

    memset(&prepared, 0, sizeof(prepared));
    init_completion(&prepared.result_ready);
    atomic_init(&prepared.state.value, SWAPZ_PREPARATION_RAW_SELECTED);
    atomic_init(&context.returned, false);
    bio.reference.prepared_page = &prepared;
    assert(pthread_create(&thread, NULL, waiter, &context) == 0);
    wait_until_blocked(&prepared.result_ready);
    assert(!atomic_load_explicit(&context.returned, memory_order_acquire));
    complete_result(&prepared, -EIO);
    assert(pthread_join(thread, NULL) == 0);
    assert(context.result == -EIO);

    prepared.result_ready.done = false;
    prepared.result_ready.waiter_present = false;
    atomic_store(&context.returned, false);
    context.result = -1;
    assert(pthread_create(&thread, NULL, waiter, &context) == 0);
    wait_until_blocked(&prepared.result_ready);
    complete_result(&prepared, 2048);
    assert(pthread_join(thread, NULL) == 0);
    assert(context.result == 0);

    atomic_store(&prepared.state.value, SWAPZ_PREPARATION_READY_RAW);
    prepared.result_ready.done = false;
    assert(swapz_wait_raw_selected_preparation(&bio) == 0);
    return 0;
}
"""
        with tempfile.TemporaryDirectory(prefix="swapz-raw-ack-barrier-") as temp:
            binary = Path(temp) / "probe"
            compiled = subprocess.run(
                ["cc", "-std=c11", "-O1", "-Wall", "-Wextra", "-Werror",
                 "-pthread", "-x", "c", "-", "-o", str(binary)],
                input=source, text=True, capture_output=True, timeout=HANG_GUARD_SECONDS)
            self.assertEqual(compiled.returncode, 0, compiled.stderr)
            executed = subprocess.run(
                [str(binary)], capture_output=True, text=True, timeout=HANG_GUARD_SECONDS)
            self.assertEqual(executed.returncode, 0, executed.stderr)

    def test_pressure_hand_requires_completed_representation(self):
        ready = body("swapz_next_local_write_ready")
        policy = (ROOT / "src/kernel/window-policy.h").read_text()
        self.assertNotIn("swapz_window_inline_short_tail_fits(", policy)
        self.assertNotIn("spin_lock_irqsave(&ctx->queue_lock", ready)
        self.assertNotIn("preparation_ordered_inline", ready)
        self.assertIn("prepared = READ_ONCE(next_entry->prepared_page);", ready)
        self.assertIn("if (!prepared)", ready)
        self.assertIn("completion_done(&next_entry->preparation_snapshot_ready)", ready)
        self.assertIn("SWAPZ_PREPARATION_READY_COMPRESSED", ready)
        self.assertIn("SWAPZ_PREPARATION_READY_RAW", ready)
        self.assertNotIn("wait_for_completion(", ready)

    def test_retained_read_bypass_requires_open_window(self):
        concurrent = body("swapz_try_concurrent_read_slots")
        coalesced = body("swapz_try_parallel_read_batch")
        self.assertIn("if (missing_slots < 2U)", concurrent)
        self.assertIn(
            "retained_bypass = ctx->batch_count && ctx->retain_ms;", concurrent)
        self.assertIn("ctx->batch_count || skipped_write_count", concurrent)
        self.assertIn(
            "retained_bypass = ctx->batch_count && ctx->retain_ms;", coalesced)

    def test_source_body_extracts_u16_definition_after_prototype(self):
        source = """
static swapz_u16 swapz_probe_set(swapz_u32 block);
static swapz_u16 swapz_probe_set(
        swapz_u32 block)
{
    return (swapz_u16)(block & 127U);
}
"""
        self.assertEqual(source_body("swapz_probe_set", source).strip(),
                         "return (swapz_u16)(block & 127U);")

    def test_legacy_serialized_fixture_has_no_physical_format_version(self):
        legacy_format_name = "SWZ" + "3"
        text_suffixes = {".c", ".h", ".md", ".py", ".sh", ".yml", ".yaml"}
        paths = [ROOT / "Makefile", ROOT / "dkms.conf"]

        for source_root in (ROOT / "docs", ROOT / "src", ROOT / "tests",
                            ROOT / "packaging", ROOT / ".github"):
            paths.extend(
                path for path in source_root.rglob("*")
                if path.is_file() and
                (path.suffix in text_suffixes or path.name == "Makefile"))

        for path in paths:
            with self.subTest(path=path.relative_to(ROOT)):
                self.assertNotIn(legacy_format_name, path.read_text())

        codec_header = (ROOT / "src/kernel/codec.h").read_text()
        self.assertIn("#define SWAPZ_MAGIC 0x005a5753U", codec_header)
        self.assertIn("swapz_u16 flags_le;", codec_header)
        self.assertNotIn("SWAPZ_VERSION", codec_header)

        superblock = (ROOT / "src/kernel/superblock.h").read_text()
        self.assertIn("#define SWAPZ_SUPERBLOCK_BYTES 4096U", superblock)
        self.assertIn("#define SWAPZ_LINUX_SWAP_VERSION_OFFSET 1024U",
                      superblock)
        self.assertNotIn("SWAPZ001", superblock)
        self.assertNotIn("swapz_sb_valid", superblock)

    def test_publish_crc_probe_times_only_final_payload_crc(self):
        descriptor = source_body("swapz_lookup_validated_descriptor", CODEC)
        validated = source_body("swapz_lookup_validated", CODEC)
        finish = source_body("swapz_finish", AUTH)
        self.assertNotIn("swapz_crc32c_bytes", descriptor)
        self.assertIn("swapz_crc32c_bytes", validated)
        self.assertIn("swapz_lookup_validated_descriptor", finish)
        self.assertIn("swapz_publish_crc32c(a, payload, decoded.payload_length)",
                      finish)
        self.assertNotIn("swapz_lookup_validated(image", finish)

    def test_completed_dry_probe_is_removed_and_queue_starvation_probe_is_bounded(self):
        lower = body("swapz_lower")
        self.assertNotIn("dry_pack_", DM)
        self.assertIn("prep_lower_write_start_queued", lower)
        self.assertIn("prep_lower_write_end_queued", lower)
        self.assertIn("ctx->preparation_queued", lower)
        self.assertIn("ctx->preparation_queued++", DM)
        self.assertGreaterEqual(DM.count("ctx->preparation_queued--"), 2)

    def test_gc_tracks_committed_victim_distribution(self):
        gc = body("swapz_gc_compact_one_inner")
        self.assertIn("gc_segment_evictions[victim]", gc)
        self.assertIn("gc_distinct_victims", DM)
        self.assertIn("gc_victim_min_evictions", DM)
        self.assertIn("gc_victim_max_evictions", DM)
        self.assertIn("kvfree(ctx->gc_segment_evictions)", DM)

    def test_dead_segment_probe_and_trim_lifecycle_are_fail_safe(self):
        pick = source_body("swapz_pick_dead_segment", AUTH)
        eligible = source_body("swapz_dead_segment_eligible", AUTH)
        claim = source_body("swapz_claim_dead_segment", AUTH)
        proof = source_body("swapz_prove_dead_segment", AUTH)
        dead_sidecars = source_body("swapz_dead_segment_sidecars_validate", AUTH)
        commit_rotation = source_body("swapz_gc_commit_rotation", AUTH)
        self.assertIn("!a->segment_mapped_pages[segment]", eligible)
        self.assertIn("a->alloc_probe_segments++", pick)
        self.assertNotIn("a->balance_segment_opens", pick)
        self.assertNotIn("programs < best", pick)
        self.assertIn("a->alloc_probe_full_scans++", claim)
        self.assertIn("for (off = 0; off < SWAPZ_SEGMENT_BLOCKS; ++off)", proof)
        self.assertIn("swapz_dead_segment_sidecars_validate(a, segment)", proof)
        self.assertLess(proof.index("swapz_dead_segment_sidecars_validate"),
                        proof.index("for (off = 0; off < SWAPZ_SEGMENT_BLOCKS; ++off)"))
        self.assertIn("proof_error = swapz_prove_dead_segment(a, segment, &proof)", claim)
        self.assertLess(claim.index("swapz_prove_dead_segment"),
                        claim.index("a->alloc_probe_full_scans++"))
        self.assertIn("if (proof.scanned)", claim)
        self.assertNotIn("a->alloc_probe_full_scans++", proof)
        self.assertIn("swapz_page_list_validate_segment(a, segment)", dead_sidecars)
        self.assertIn("a->segment_gc_live_bytes[segment]", dead_sidecars)
        self.assertIn("a->segment_gc_io_cost[segment]", dead_sidecars)
        self.assertIn("a->segment_gc_min_live_blocks[segment]", dead_sidecars)
        self.assertLess(claim.index("swapz_prove_dead_segment"),
                        claim.index("a->dead_segment_recycle"))
        self.assertNotIn("a->dead_segment_recycle", proof)
        self.assertIn("swapz_dead_segment_sidecars_validate(a, victim)",
                      commit_rotation)
        self.assertIn("a->segment_program_counts[segment]++", claim)
        stage = source_body("swapz_stage_policy", AUTH)
        self.assertIn("tail_waste = SWAPZ_SEGMENT_BLOCKS -", stage)
        self.assertLess(stage.index("tail_waste = SWAPZ_SEGMENT_BLOCKS -"),
                        stage.index("error = swapz_pick_dead_segment(a)"))
        self.assertNotIn("swapz_placement_start", AUTH)
        resume = source_body("swapz_batch_resume", AUTH)
        self.assertNotIn("packed_placement", resume)
        self.assertNotIn("tx->start_block % tx->extent_blocks", resume)

        retire = body("swapz_retire_dead_segment")
        send = body("swapz_trim_send")
        lower = body("swapz_lower")
        async_submit = body("swapz_submit_inflight_write")
        dirty = body("swapz_mark_segments_dirty")
        status = body("swapz_status")
        # Reuse retires a segment without TRIM; only the quiet pass sends one.
        self.assertNotIn("blkdev_issue_discard", retire)
        self.assertEqual(DM.count("blkdev_issue_discard("), 1)
        self.assertIn("WRITE_ONCE(ctx->segment_trimmed[segment], 1)", send)
        self.assertIn("swapz_mark_segments_dirty(ctx, block, blocks)", lower)
        self.assertIn("swapz_mark_segments_dirty(ctx, inflight->run.start_block",
                      async_submit)
        self.assertIn("WRITE_ONCE(ctx->segment_trimmed[segment], 0)", dirty)
        upper_discard = body("swapz_discard")
        self.assertIn("became_dead", upper_discard)
        self.assertIn("swapz_retire_dead_segment(ctx, old_segment)", upper_discard)
        worker = body("swapz_worker")
        self.assertLess(worker.index("swapz_deliver_bio_list(ctx, &ready)"),
                        worker.index("swapz_trim_when_quiet(ctx)"))
        self.assertEqual(DM.count("swapz_trim_when_quiet(ctx)"), 1)
        # A new mapping starts with a full batch: leftovers of an earlier boot.
        self.assertRegex(body("swapz_ctr"), r"ctx->segment_trims_pending =\s+"
                         r"swapz_trim_batch_segments\(ctx->logical_pages\);")
        self.assertNotIn("swapz_packed_placement", DM)
        self.assertNotIn("module_param_named(packed_placement", DM)
        self.assertIn("packed_placement=%u", status)
        engine = (ROOT / "src/kernel/engine.c").read_text()
        self.assertNotIn("packed_placement", engine)
        self.assertIn("alignment_cursor % SWAPZ_SEGMENT_BLOCKS", engine)
        self.assertIn("alignment_hole_blocks_foreground", status)
        self.assertIn("segment_tail_waste_blocks_foreground", status)
        self.assertIn("segment_tail_waste_blocks_gc", status)
        self.assertIn("alloc_probe_full_scans", status)
        self.assertIn("segment_program_sum", status)
        self.assertIn("logical_open_balance=%u", status)
        self.assertNotIn("module_param_named(logical_open_balance", DM)
        self.assertNotIn("swapz_logical_open_balance", DM)
        self.assertIn("swapz_enable_segment_page_lists", DM)
        self.assertIn("ctx->segment_first_page", DM)
        self.assertIn("swapz_page_next(a, logical)", DM)
        self.assertNotIn("balance_segment_opens", DM)

    def test_codec_append_rejects_invalid_length_before_payload_hash(self):
        validate = source_body("swapz_validate", CODEC)
        self.assertIn("swapz_record_logical_le(bytes, earlier)", validate)
        self.assertNotIn("swapz_get_record(bytes, earlier", validate)
        append = source_body("swapz_append", CODEC)
        guard = append.index("length > SWAPZ_MAX_COMPRESSED")
        payload_hash = append.index("swapz_crc32c_bytes(payload, length)")
        self.assertLess(guard, payload_hash)
        self.assertIn("!payload || !length", append)

    def test_separate_target_and_release_metadata(self):
        self.assertRegex(DM, r'\.name\s*=\s*"swapz"')
        self.assertRegex(DM, r'MODULE_ALIAS\("dm-swapz"\)')
        version = (ROOT / "src/kernel/VERSION").read_text().strip()
        self.assertRegex(version, r"^3\.0\.0-alpha\.[0-9]+$")
        self.assertIn('#include "swapz-version.h"', DM)
        self.assertIn("MODULE_VERSION(SWAPZ_ALPHA_VERSION)", DM)
        self.assertNotIn('#define SWAPZ_ALPHA_VERSION "3.0.0-alpha.', DM)
        self.assertIn('swapz-version.h', MK)
        self.assertIn('$(CURDIR)/VERSION', MK)
        self.assertIn('^3[.]0[.]0-alpha[.][0-9]+', MK)
        dkms = (ROOT / "dkms.conf").read_text()
        self.assertIn('BASH_SOURCE[0]', dkms)
        self.assertIn('src/kernel/VERSION', dkms)
        self.assertNotIn('PACKAGE_VERSION="' + version + '"', dkms)
        self.assertIn("obj-m += dm-swapz.o", MK)
        self.assertNotIn('"swapz3"', DM)
        # The compact README links to the canonical naming policy rather
        # than duplicating its exact wording. Verify that link separately.
        self.assertIn("[VISION.md](VISION.md)", README)
        for path in ("docs/VISION.md", "docs/coding_standards.md",
                     "docs/testing_standards.md", "docs/compile.md",
                     "docs/benchmark.md"):
            with self.subTest(naming_policy=path):
                document = (ROOT / path).read_text()
                self.assertIn("Immutable naming policy (read before every prompt)",
                              document)
                self.assertIn("Device Mapper target is exactly `swapz`",
                              document)
                self.assertIn("module alias is `dm-swapz`", document)
        context = (ROOT / "docs/context.md").read_text()
        self.assertIn("**Current contracts (linked rather than restated):**",
                      context)
        self.assertIn("[VISION.md](VISION.md)", context)
        self.assertIn("immutable product/module/SWZ names", context)
        self.assertNotIn("SWAPZ_BUILD_SMOKE", MK)
        self.assertNotIn("swapz_extent", MK)
        # A public README must link to the single version source rather
        # than becoming a second, manually edited alpha-number string.
        self.assertIn(
            "[`src/kernel/VERSION`](../src/kernel/VERSION)", README)
        self.assertIn("single source of truth", README)

    def test_owned_pair_cost_summary_is_observational_and_source_bounded(self):
        runner = (ROOT / "tests/tools/run-tests.py").read_text()
        tests = (ROOT / "tests/runtime/native/test-report-test.py").read_text()
        self.assertIn("def owned_pair_phase_time_summary(benchmarks):", runner)
        self.assertIn("def print_owned_pair_phase_time_summary(benchmarks):", runner)
        self.assertIn(
            'print_owned_pair_phase_time_summary(result["benchmarks"])', runner)
        self.assertIn('coverage.get("status") != "COLLECTED"', runner)
        self.assertIn('not 0 < len(pairs) <= 160', runner)
        self.assertIn('summary.sort(key=lambda record: -record["total_ms"])',
                      runner)
        self.assertIn(
            "def test_owned_pair_timing_summary_ranks_cost_without_changing_verdicts",
            tests)

    def test_owned_pair_mapper_status_snapshot_preserves_all_policy_gates(self):
        """Hermetically exercise the exact policy guard with a mocked dmsetup."""
        import os
        import subprocess
        import tempfile

        pair = (ROOT / "tests/tools/benchmark-owned-pair.sh").read_text()
        start = pair.index(
            "if (( !LINEAR_CALIBRATION )); then\n# Capture the freshly created")
        end = pair.index("\nfi\ndmsetup deps ", start) + len("\nfi")
        guard = pair[start:end]
        self.assertEqual(guard.count("check_owned_dm_status "), 18)
        self.assertEqual(guard.count('dmsetup status "$DMNAME"'), 1)

        values_and_failures = (
            ("retain_ms=2", "unexpected swapz retained policy"),
            ("lz4_acceleration=1", "ordinary LZ4 policy"),
            ("delta64_lz4_acceleration=4", "second-LZ4 acceleration"),
            ("write_pipeline_depth=1", "pipeline depth"),
            ("async_prepare=1", "async preparation does not match"),
            ("submitter_prepare=1", "submitter preparation does not match"),
            ("work_conserving_hand_records=8", "hand threshold"),
            ("delta64_rescue=1", "rescue is not"),
            ("delta64_prepare_workers=1", "preparation width"),
            ("guard_inflight_zero_shrink=0", "ID64 compatibility"),
            ("packed_placement=1", "packed-placement invariant"),
            ("logical_open_balance=0", "logical-open balance"),
            ("read_grouping_enabled=1", "read-grouping gate"),
            ("read_coalescing_enabled=1", "read-coalescing gate"),
            ("read_coalesce_max_blocks=8", "coalescing cap"),
            ("k1_allow_after_read_bypass=0", "read-bypass override"),
            ("invalidate_cache_on_write_admit=0", "write-admission cache policy"),
            ("parallel_reads_enabled=1", "independent lower-READ"),
        )
        self.assertEqual(len(values_and_failures), 18)
        normal_status = "0 8192 swapz 253:0 " + " ".join(
            value for value, _ in values_and_failures)
        mock_prefix = r"""
set -Eeuo pipefail
LINEAR_CALIBRATION=0
DMNAME=owned-fixture
RETAIN_MS=2
DELTA64_LZ4_ACCELERATION=4
ASYNC_PREPARE=$MOCK_ASYNC
SUBMITTER_PREPARE=1
HAND_RECORDS=8
DELTA64_RESCUE=1
READ_COALESCE=1
INVALIDATE_CACHE_ON_WRITE_ADMIT=0
fail() { printf 'BLOCKED: %s\n' "$*" >&2; exit 1; }
dmsetup() {
    printf '1' >> "$STATUS_CALLS"
    [[ $# == 2 && $1 == status && $2 == "$DMNAME" ]] || return 2
    [[ $MOCK_DM_FAIL == 0 ]] || return 7
    printf '%s\n' "$MOCK_STATUS"
}
"""
        with tempfile.TemporaryDirectory(prefix="swapz-dm-status-") as folder:
            calls = Path(folder) / "calls"

            def check_status(status, *, failed_query=False, async_mode=1):
                calls.write_text("")
                env = dict(os.environ)
                env.update({
                    "STATUS_CALLS": str(calls),
                    "MOCK_STATUS": status,
                    "MOCK_DM_FAIL": "1" if failed_query else "0",
                    "MOCK_ASYNC": str(async_mode),
                })
                completed = subprocess.run(
                    ("bash", "-c", mock_prefix + guard),
                    env=env, capture_output=True, text=True,
                    check=False, timeout=HANG_GUARD_SECONDS)
                self.assertEqual(calls.read_text(), "1")
                return completed

            self.assertEqual(check_status(normal_status).returncode, 0)
            for token, reason in values_and_failures:
                with self.subTest(policy=token):
                    invalid_status = normal_status.replace(
                        token, token.split("=")[0] + "=999", 1)
                    result = check_status(invalid_status)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(reason, result.stderr)

            # Prefix collisions, query errors, and the synchronous arm
            # cannot silently pass fixed-policy admission.
            boundary_status = normal_status.replace(
                "retain_ms=2", "not_retain_ms=2", 1)
            self.assertIn("unexpected swapz retained policy",
                          check_status(boundary_status).stderr)
            self.assertIn("owned DM target status unavailable",
                          check_status(normal_status, failed_query=True).stderr)
            synchronous_status = normal_status.replace(
                "async_prepare=1", "async_prepare=0", 1).replace(
                "submitter_prepare=1", "submitter_prepare=0", 1).replace(
                "delta64_prepare_workers=1", "delta64_prepare_workers=0", 1)
            self.assertEqual(
                check_status(synchronous_status, async_mode=0).returncode, 0)

    def test_write_saturation_evidence_stays_private_bounded_and_write_only(self):
        loaded = (ROOT / "tests/tools/test-loaded.sh").read_text()
        pair = (ROOT / "tests/tools/benchmark-owned-pair.sh").read_text()
        reporter = (ROOT / "tests/tools/run-tests.py").read_text()
        self.assertIn("for qd in 1 4 8 32", loaded)
        self.assertIn("--write-qd-variants", loaded)
        self.assertIn('--output-dir "$shared_plan" --write-qd-variants', loaded)
        self.assertIn("--read-pct 0", loaded)
        self.assertIn("--write-only-qd", loaded)
        self.assertIn("--sustained-write", loaded)
        self.assertIn("START_WRITE_SATURATION_PAIR_QD=", loaded)
        self.assertIn("PASS_WRITE_SATURATION_PAIR_QD=", loaded)
        self.assertIn("WRITE_ONLY_QD=0", pair)
        self.assertIn("READ_PCT=0", pair)
        self.assertIn("PACKED_READ=0", pair)
        self.assertIn("ASYNC_PREPARE && !WRITE_ONLY_QD", pair)
        self.assertIn("def parse_write_saturation", reporter)
        self.assertIn('"replay_mode": obj.get("replay_mode")', reporter)
        self.assertIn('arm.get("replay_mode") != "persistent-write"', reporter)
        self.assertIn("PASS_WRITE_SATURATION_EVIDENCE", reporter)
        self.assertIn(
            "FAST_QD4_QD8_QD32_AND_SERIAL_QD32_PAIRED_95PCT_CI", reporter)
        self.assertIn("serial_qd32_paired", reporter)
        self.assertIn("fast_qd4_paired", reporter)
        self.assertIn("fast_qd8_paired", reporter)
        self.assertIn("fast_qd32_paired", reporter)
        self.assertIn("$qd == 4 || $qd == 8 || $qd == 32", loaded)
        self.assertIn("confirmation_modes=(0 1 1 0 0 1 1 0 0 1)", loaded)


    def test_lz4_foreground_size_histogram_is_attempt_side_only(self):
        accept = body("swapz_accept_write")
        compressor = body("swapz_compress_page")
        status = body("swapz_status")
        self.assertIn("baseline = LZ4_compress_fast(input", compressor)
        self.assertIn("ctx->lz4_attempts++", accept)
        self.assertIn("ctx->lz4_size_bins[5]++", accept)
        self.assertIn("ctx->lz4_accepted_bytes += length", accept)
        for threshold in ("256", "1024", "2048", "3072"):
            self.assertIn(f"length <= {threshold}", accept)
        self.assertLess(accept.index("length = swapz_compress_page("),
                        accept.index("ctx->lz4_attempts++"))
        self.assertLess(accept.index("ctx->lz4_size_bins[5]++"),
                        accept.index("if (length <= 0 && bulk_raw_eligible)"))
        self.assertIn("lz4_attempts=%llu lz4_accepted_bytes=%llu", status)
        self.assertIn("lz4_size_3073_3568=%llu lz4_raw_fallback=%llu", status)
        self.assertIn("ctx->lz4_size_bins[5]", status)
        self.assertNotIn("LZ4_compress_fast(", body("swapz_gc_compact_one_inner"))

    def test_production_delta64_telemetry_has_separate_worker_owners(self):
        compressor = body("swapz_compress_page")
        route = (ROOT / "src/kernel/predictor-route.h").read_text()
        producer = body("swapz_preparation_worker")
        ordered = body("swapz_accept_write")
        status = body("swapz_status")
        totals = body("swapz_preparation_totals_snapshot")
        self.assertIn("&lane->delta64", producer)
        self.assertNotIn("&ctx->ordered_delta64", producer)
        self.assertIn("&ctx->ordered_delta64", ordered)
        self.assertNotIn("&lane->delta64", ordered)
        self.assertIn("swapz_delta64_stats_add(&total->delta64, &lane->delta64)",
                      totals)
        self.assertNotIn("atomic_", compressor)
        self.assertNotIn("spin_lock", compressor)
        self.assertIn("swapz_engine_next_uniform_pack_limit", route)
        self.assertIn("SWAPZ_PREDICTOR_PACK_THRESHOLD", route)
        self.assertLess(compressor.index("swapz_predict_delta64_sample_score"),
                        compressor.index("ordinary:"))
        self.assertLess(compressor.index("swapz_predict_delta64_sample_score"),
                        compressor.index("baseline = LZ4_compress_fast(input"))
        self.assertLess(compressor.index("stats->classifier_pass++"),
                        compressor.index("swapz_predict_delta64_shuf8(input"))
        self.assertLess(compressor.index("stats->attempts++"),
                        compressor.index("swapz_predict_delta64_shuf8(input"))
        self.assertIn("candidate <= (int)SWAPZ_PREDICTOR_RESCUE_MIN_LENGTH",
                      compressor)
        self.assertIn("stats->direct_adopted++", compressor)
        self.assertIn("stats->first_lz4_skipped++", compressor)
        self.assertIn("swapz_delta64_route_init", compressor)
        self.assertIn("swapz_delta64_candidate_adoptable", compressor)
        self.assertIn("swapz_delta64_candidate_smaller", compressor)
        self.assertIn("saved = baseline > 0 ? (u64)baseline : SWAPZ_BLOCK_BYTES",
                      compressor)
        self.assertIn("stats->raw_payload_bytes_saved += saved", compressor)
        self.assertIn("stats->lz4_payload_bytes_saved += saved", compressor)
        self.assertIn("stats->wall_ns += rescue_wall", compressor)
        for field in ("eligible", "classifier_pass", "attempts", "adopted",
                      "direct_adopted", "first_lz4_skipped",
                      "raw_rescues", "lz4_rescues", "pack_eligible",
                      "pack_attempts", "pack_cliff_crossings", "pack_adopted",
                      "score_0_7", "score_8_15", "score_16_23", "score_ge24",
                      "payload_bytes_saved", "raw_payload_bytes_saved",
                      "lz4_payload_bytes_saved", "transform_calls",
                      "transform_wall_ns", "wall_ns"):
            self.assertIn(f"delta64_{field}=%llu", status)
            self.assertIn(f"READ_ONCE(ctx->ordered_delta64.{field})", status)
            self.assertIn(f"prep->delta64.{field}", status)

    def test_preparation_array_reservation_and_release_are_bounded(self):
        slots = (ROOT / "src/kernel/preparation-slots.h").read_text()
        claim = source_body("swapz_preparation_claim_slot", slots)
        release_slot = source_body("swapz_preparation_release_slot", slots)
        producer = body("swapz_preparation_worker")
        drain = body("swapz_drain")
        self.assertIn("SWAPZ_MAX_RECORDS != 64U", slots)
        self.assertIn("attempt <= SWAPZ_MAX_RECORDS", claim)
        self.assertIn("if (!mask)", claim)
        self.assertIn("__ffs64(mask)", claim)
        self.assertIn("atomic64_cmpxchg", claim)
        self.assertLess(release_slot.index("smp_mb__before_atomic()"),
                        release_slot.index("atomic64_or("))
        self.assertIn("prepared = &ctx->preparation_pages[slot]", producer)
        self.assertEqual(producer.count("swapz_preparation_release_slot("), 2)
        self.assertIn("refcount_set(&prepared->refs, 2)", producer)
        self.assertIn("reinit_completion(&prepared->result_ready)", producer)
        self.assertIn("complete(&prepared->result_ready)", producer)
        self.assertNotIn("-ENOMEM", producer)
        for allocation in ("kmalloc(", "kzalloc(", "vzalloc(", "mempool_alloc("):
            self.assertNotIn(allocation, producer)
        self.assertIn("atomic64_read(&ctx->preparation_free_mask)", drain)
        self.assertIn("SWAPZ_PREPARATION_FREE_MASK", drain)

    def test_terminal_failure_retires_unconsumed_preparation_results(self):
        slots = (ROOT / "src/kernel/preparation-slots.h").read_text()
        retire = source_body("swapz_preparation_retire", slots)
        consume = source_body("swapz_preparation_consume_ready", slots)
        complete = body("swapz_complete")
        accept = body("swapz_accept_write")
        background = body("swapz_preparation_worker")
        submitter = body("swapz_submitter_prepare_payload")
        self.assertIn("SWAPZ_PREPARATION_CANCELLED", retire)
        self.assertIn("SWAPZ_PREPARATION_CONSUMED", retire)
        self.assertIn("SWAPZ_PREPARATION_CONSUMED", consume)
        self.assertLess(complete.index("swapz_preparation_retire("),
                        complete.index("swapz_release_prepared(bio)"))
        self.assertIn("atomic_dec(&ctx->preparation_ready_current)", complete)
        self.assertEqual(accept.count("swapz_preparation_consume_ready("), 2)
        self.assertIn("publish_state != SWAPZ_PREPARATION_CANCELLED", background)
        self.assertIn("publish_state == SWAPZ_PREPARATION_CANCELLED", submitter)

    def test_delta64_rescue_defaults_on_and_disabled_avoids_scratch(self):
        ctor = body("swapz_ctr")
        producer = body("swapz_preparation_worker")
        ordered = body("swapz_accept_write")
        compressor = body("swapz_compress_page")
        read = body("swapz_read")
        slot_read = body("swapz_read_slot_run")
        # Product policy: emulated devices always use the production-on stack;
        # the module-level 0 remains only a debug/compatibility escape hatch.
        self.assertRegex(
            DM, r"static\s+bool\s+swapz_delta64_rescue_enabled\s*=\s*true\s*;")
        self.assertIn("default on (0 disables)", DM)
        self.assertIn("module_param_named(delta64_rescue, "
                      "swapz_delta64_rescue_enabled, bool, 0444)", DM)
        self.assertIn("ctx->delta64_rescue_enabled = swapz_delta64_rescue_enabled",
                      ctor)
        self.assertIn("prepared->length = swapz_compress_prepared_page(", producer)
        self.assertIn("prepared->raw_bytes", producer)
        self.assertIn("swapz_preparation_publish_codec_result(", producer)
        self.assertIn("length = swapz_compress_page(", ordered)
        self.assertIn("if (ctx->delta64_rescue_enabled)", compressor)
        self.assertIn("swapz_predict_delta64_sample_score(input)", compressor)
        self.assertRegex(
            ctor,
            r"(?s)if \(ctx->delta64_rescue_enabled\)\s*\{\s*"
            r"ctx->predictor_page = kvmalloc\(.*?"
            r"ctx->delta64_candidate_page = kvmalloc\(")
        self.assertRegex(
            ctor,
            r"if \(ctx->delta64_rescue_enabled\)\s+"
            r"slot->predictor_page = kvmalloc\(")
        self.assertRegex(
            ctor,
            r"(?s)if \(ctx->delta64_rescue_enabled\)\s*\{\s*"
            r"lane->predictor_page =.*?"
            r"lane->delta64_candidate_page =")
        self.assertIn("if (!ctx->predictor_page)", read)
        self.assertIn("if (!slot->predictor_page)", slot_read)
        self.assertIn("delta64_rescue=%u", body("swapz_status"))
        self.assertIn("ctx->preparation_worker_count =", ctor)
        self.assertIn("ctx->async_prepare ? SWAPZ_DELTA64_PREPARATION_WORKERS : 0U",
                      ctor)
        self.assertNotIn("ctx->delta64_rescue_enabled ?", ctor)
        deploy = (ROOT / "tests/tools/deploy-nullblk.sh").read_text()
        self.assertIn("delta64_rescue=1([[:space:]]|$)", deploy)
        self.assertIn('PASS_DEFAULT_DELTA64_RESCUE=1', deploy)
        self.assertIn('status_u64 "$packed_before" delta64_rescue) == 1', deploy)
        self.assertIn('require_delta64_default "$status_after"', deploy)
        self.assertNotIn("require_delta64_disabled", deploy)
        # Retiring the off/on benchmark must not retire loaded positive-path
        # coverage: the default-policy smoke writes and reads back 128
        # delta64-positive pages and requires classifier passes and adoptions
        # before the oracle profile is accepted.
        oracle_phase = deploy.split('note "PASS_LOADED_ORACLE_PROFILE=', 1)[0]
        for needle in ("--delta64-write-series 128 1",
                       "--delta64-verify-series 128 1",
                       "delta64_counter_delta delta64_classifier_pass",
                       "delta64_counter_delta delta64_adopted",
                       "delta64_pass >= 128 && delta64_adopted >= 128"):
            self.assertIn(needle, oracle_phase)
        self.assertLess(oracle_phase.index("--delta64-write-series"),
                        oracle_phase.index("--delta64-verify-series"))
        roundtrip = (ROOT / "tests/tools/device-roundtrip.c").read_text()
        self.assertIn("static void delta64_pattern(", roundtrip)
        self.assertIn('"--delta64-write-series"', roundtrip)
        self.assertIn('"--delta64-verify-series"', roundtrip)
        self.assertIn("raw_series == 2", roundtrip)
        pair = (ROOT / "tests/tools/benchmark-owned-pair.sh").read_text()
        self.assertIn("\nDELTA64_RESCUE=1\n", pair)
        self.assertIn("\nDELTA64_LZ4_ACCELERATION=4\n", pair)
        self.assertNotIn("--no-delta64-rescue", pair)
        self.assertNotIn("--delta64-rescue", pair)
        self.assertNotIn("DELTA64_POSITIVE_EXPERIMENT", pair)
        self.assertNotIn('"delta64_rescue=$DELTA64_RESCUE" \\\\n', pair)
        self.assertNotIn('"delta64_lz4_acceleration=$DELTA64_LZ4_ACCELERATION" \\\\n', pair)
        loaded = (ROOT / "tests/tools/test-loaded.sh").read_text()
        self.assertNotIn("--no-delta64-rescue", loaded)
        self.assertNotIn("--delta64-rescue", loaded)
        self.assertNotIn("START_DELTA64_RESCUE=", loaded)
        self.assertNotIn("PASS_DELTA64_RESCUE=", loaded)
        self.assertIn("START_STORAGE_ENVELOPE=%s", loaded)
        runner = (ROOT / "tests/tools/run-tests.py").read_text()
        self.assertIn("PRODUCTION_DELTA64_RESCUE = 1", runner)
        fast = (ROOT / "tests/tools/fast-test.py").read_text()
        self.assertNotIn("DELTA64=0", fast)
        self.assertNotIn('os.environ.get("DELTA64"', fast)
        self.assertNotIn('parser.add_argument("--delta64"', fast)
        for doc_name in ("README.md", "VISION.md", "testing_standards.md",
                         "benchmark.md", "ROADMAP.md"):
            doc = (ROOT / "docs" / doc_name).read_text()
            self.assertIn("DELTA64_SHUF8", doc)
        striped = (ROOT / "tests/tools/benchmark-striped-owned.sh").read_text()
        self.assertIn('STRIPED_PAIR = "tests/tools/benchmark-striped-owned.sh"', fast)
        self.assertIn("--run-owned-striped", striped)
        self.assertIn('fast:4)  LOWER_MBPS=20;', striped)
        self.assertIn('OFFERED_QD="${WORKLOAD: -1}"', striped)
        self.assertIn('report.get("replay_mode") != expected_mode', striped)
        self.assertIn('report.get("qd") != offered_qd // stripes', striped)
        self.assertIn('STRIPED_WRITE_QDS = (4, 8)', fast)
        self.assertIn('arguments += ["--submitter-prepare", "0"]', fast)
        self.assertNotIn("START_SERIAL_QUEUE_CONTROL=", loaded)
        self.assertNotIn("benchmark-striped-owned.sh", loaded)
        pair = (ROOT / "tests/tools/benchmark-owned-pair.sh").read_text()
        self.assertIn("SUBMITTER_PREPARE_EXPLICIT=0", pair)
        self.assertIn("== --submitter-prepare", pair)
        self.assertIn('submitter_prepare=$SUBMITTER_PREPARE', pair)
        self.assertIn('submitter_prepare=$expected_submitter_prepare', pair)
        self.assertIn("SUBMITTER_PREPARE_EXPLICIT ))", pair)
        # ID161 is retired; ordinary qualification never varies submitter placement.
        self.assertEqual(loaded.count("--submitter-prepare 0"), 0)
        self.assertIn('"host_load_profile": args.host_load_profile', fast)
        self.assertIn("reject_raw_drift(striped_rows)", fast)

    def test_reclaim_scratch_uses_kvmalloc_and_read_bypass_is_window_local(self):
        ctor = body("swapz_ctr")
        freeing = body("swapz_free")
        flush = body("swapz_flush_window")
        self.assertIn("ctx->lz4_workmem = kvmalloc(LZ4_MEM_COMPRESS, GFP_KERNEL)", ctor)
        self.assertIn("lane->lz4_workmem = kvmalloc(LZ4_MEM_COMPRESS, GFP_KERNEL)", ctor)
        self.assertIn("ctx->predictor_page = kvmalloc(SWAPZ_BLOCK_BYTES, GFP_KERNEL)", ctor)
        self.assertIn("ctx->delta64_candidate_page = kvmalloc(SWAPZ_BLOCK_BYTES, GFP_KERNEL)", ctor)
        self.assertIn("slot->predictor_page = kvmalloc(SWAPZ_BLOCK_BYTES, GFP_KERNEL)", ctor)
        self.assertIn("kvfree(ctx->lz4_workmem)", freeing)
        self.assertIn("kvfree(ctx->predictor_page)", freeing)
        self.assertIn("kvfree(ctx->delta64_candidate_page)", freeing)
        reset = flush.rindex("ctx->retained_window_read_bypasses = 0;")
        policy = flush.rindex("if (!ctx->retain_ms || hard_boundary ||")
        self.assertLess(reset, policy)

    def test_exact_zero_write_elides_lower_io_without_losing_ordering(self):
        accept = body("swapz_accept_write")
        compressor = body("swapz_compress_page")
        read = body("swapz_read")
        status = body("swapz_status")
        self.assertIn("length > 0 && length <= 64", accept)
        self.assertIn("baseline > 0 && baseline <= 64 && swapz_page_is_zero(input)",
                      compressor)
        self.assertIn("candidate <= 64 && swapz_page_is_zero(input)", compressor)
        self.assertIn("(prepared_async ? entry->prepared_page->zero : inline_zero)",
                      accept)
        self.assertLess(accept.index("length = swapz_compress_page("),
                        accept.index("kunmap_local(mapped_input)"))
        self.assertIn("swapz_flush_window(ctx)", accept)
        self.assertIn("swapz_discard_page(&ctx->authority, logical)", accept)
        self.assertIn("ctx->logical_write_bytes += SWAPZ_BLOCK_BYTES", accept)
        self.assertIn("ctx->zero_elided_pages++", accept)
        self.assertIn("swapz_complete(bio, error)", accept)
        self.assertIn("swapz_issue_flush(ctx)", accept)
        zero_branch = accept.index(
            "(prepared_async ? entry->prepared_page->zero : inline_zero)")
        self.assertLess(zero_branch,
                        accept.index("swapz_flush_window(ctx);", zero_branch))
        self.assertLess(accept.index("swapz_flush_window(ctx);", zero_branch),
                        accept.index("swapz_discard_page(&ctx->authority"))
        self.assertIn("if (!map->valid)", read)
        self.assertIn("memset(ctx->read_page, 0, SWAPZ_BLOCK_BYTES)", read)
        self.assertIn("zero_elided=%llu", status)
        # The predicate itself is exercised by an actual-C native test.
        engine = (ROOT / "src/kernel/engine.c").read_text()
        zero_scan = source_body("swapz_page_is_zero", engine)
        self.assertIn("4U * sizeof(unsigned long long)", zero_scan)
        self.assertIn("word0 | word1 | word2 | word3", zero_scan)
        self.assertIn("became_dead", accept)
        self.assertIn("ctx->segment_mapped_pages[old_segment] == 1U", accept)
        self.assertLess(accept.index("swapz_discard_page(&ctx->authority, logical)"),
                        accept.index("swapz_retire_dead_segment(ctx, old_segment)"))

    def test_zero_elision_bounds_checks_old_map_before_segment_probe(self):
        accept = body("swapz_accept_write")
        bounds = body("swapz_map_extent_bounds_valid")
        start = accept.index("if (length > 0 && length <= 64 &&")
        end = accept.index("if (length <= 0 && bulk_raw_eligible)", start)
        zero = accept[start:end]
        self.assertIn("blocks <= ctx->physical_blocks - start", bounds)
        self.assertIn(
            "start % SWAPZ_SEGMENT_BLOCKS + blocks <= SWAPZ_SEGMENT_BLOCKS",
            bounds)
        self.assertIn("!swapz_map_extent_bounds_valid(ctx, old)", zero)
        self.assertLess(
            zero.index("!swapz_map_extent_bounds_valid(ctx, old)"),
            zero.index("ctx->segment_mapped_pages[old_segment]"))
        self.assertRegex(
            zero,
            r"if \(!error\)\s+error = swapz_discard_page\(")
        self.assertLess(
            zero.index("ctx->segment_mapped_pages[old_segment]"),
            zero.index("swapz_discard_page(&ctx->authority, logical)"))

    def test_targeted_read_metadata_and_payload_diagnostics_are_success_only(self):
        engine = (ROOT / "src/kernel/engine.c").read_text()
        header = (ROOT / "src/kernel/engine.h").read_text()
        status = body("swapz_status")
        self.assertIn("read_metadata_requests", header)
        self.assertIn("read_payload_requests", header)
        self.assertIn("read_payload_blocks", header)
        # Kept as a status-ABI counter only; serialized metadata I/O is retired.
        self.assertNotIn("engine->read_metadata_requests++", engine)
        self.assertIn("engine->read_payload_requests++", engine)
        self.assertIn("engine->read_payload_blocks += count", engine)
        engine_read = source_body("swapz_engine_read_page", engine)
        self.assertIn("read_scratch = engine->read_scratch;", engine_read)
        self.assertNotIn("read_scratch = read_scratch;", engine_read)
        self.assertLess(engine_read.index("error = engine->io.read_blocks("),
                        engine_read.index("engine->read_payload_requests++"))
        self.assertIn("read_meta_reqs=%u read_payload_reqs=%u", status)
        self.assertIn("read_payload_blocks=%u", status)
        self.assertIn("read_meta_cache_hits=%u", status)
        self.assertIn("read_meta_lru_hits=%u", status)
        self.assertIn("read_meta_set_lookups=%llu read_meta_set_hits=%llu", status)
        self.assertIn("read_meta_set_probes=%llu read_meta_set_replacements=%llu", status)
        self.assertIn("read_meta_primary_hits=%llu read_meta_secondary_hits=%llu", status)
        self.assertIn("read_meta_copy_bytes=%llu", status)
        self.assertIn("read_full_extent_reqs=%u read_full_cache_hits=%u", status)
        self.assertIn("read_two_block_skips=%u", status)
        self.assertIn("read_two_block_skips++", engine)
        ram_authority = source_body("swapz_read_authoritative_payload", AUTH)
        self.assertIn("observed.payload_offset >= extent_bytes", engine_read)
        self.assertIn("swapz_read_authoritative_payload(", engine_read)
        self.assertNotIn("swapz_peek(", engine_read)
        self.assertNotIn("swapz_lookup_validated_descriptor(", engine_read)
        self.assertIn("swapz_crc32c_bytes(", ram_authority)
        self.assertNotIn("swapz_disk_sequence(", ram_authority)
        self.assertNotIn("swapz_lookup(", ram_authority)
        self.assertIn("payload_offsets[index] = record->payload_offset",
                      (ROOT / "src/kernel/authority.c").read_text())
        self.assertIn("read_full_extent_requests", header)
        self.assertIn("read_full_extent_cache_hits", header)
        self.assertIn("engine->read_full_extent_requests++", engine)
        self.assertIn("engine->read_full_extent_cache_hits++", engine)
        self.assertIn(
            "single_block_read_mode = engine->max_read_blocks_per_record == 1U",
            engine_read)
        self.assertIn("if (!single_block_read_mode)", engine_read)
        self.assertIn("engine->read_metadata_cache_hits++", engine)
        self.assertIn("engine->read_metadata_lru_hits++", engine)
        self.assertIn("swapz_read_metadata_lru_lookup(", engine)
        self.assertIn("swapz_read_metadata_lru_commit(", engine)
        self.assertIn("payload_first == 0U", engine_read)
        self.assertIn("engine->read_metadata_copy_bytes +=", engine_read)
        self.assertIn("remaining_coalesced", engine_read)
        self.assertIn("#define SWAPZ_READ_METADATA_CACHE_ENTRIES 512U", header)
        self.assertIn("#define SWAPZ_READ_METADATA_CACHE_WAYS 4U", header)
        self.assertIn("#define SWAPZ_READ_METADATA_CACHE_CHOICES 2U", header)
        self.assertIn("SWAPZ_READ_METADATA_CACHE_SETS", header)
        self.assertNotIn("read_metadata_front_slots", header)
        set_lookup = source_body("swapz_read_metadata_set_lookup", engine)
        lookup = source_body("swapz_read_metadata_lru_lookup", engine)
        lru_commit = source_body("swapz_read_metadata_lru_commit", engine)
        self.assertIn("way < SWAPZ_READ_METADATA_CACHE_WAYS", set_lookup)
        self.assertNotIn("SWAPZ_READ_METADATA_CACHE_ENTRIES", set_lookup)
        self.assertIn("engine->read_metadata_set_lookups++", lookup)
        self.assertIn("engine->read_metadata_set_probes += probes", lookup)
        self.assertIn("engine->read_metadata_primary_hits++", lookup)
        self.assertIn("engine->read_metadata_secondary_hits++", lookup)
        self.assertIn("choice < SWAPZ_READ_METADATA_CACHE_CHOICES", set_lookup)
        self.assertIn("choice < SWAPZ_READ_METADATA_CACHE_CHOICES", lru_commit)
        secondary = source_body("swapz_read_metadata_secondary_set", engine)
        self.assertIn("if (secondary == primary)", secondary)
        self.assertIn("swapz_read_metadata_secondary_set(", set_lookup)
        self.assertIn("swapz_read_metadata_secondary_set(", lru_commit)
        self.assertIn("way < SWAPZ_READ_METADATA_CACHE_WAYS", lru_commit)
        self.assertNotIn("index < SWAPZ_READ_METADATA_CACHE_ENTRIES", lru_commit)
        self.assertIn("engine->read_metadata_set_replacements++", lru_commit)
        self.assertIn("tag->start_block == start_block", lru_commit)
        self.assertIn("tag->extent_blocks == extent_blocks", lru_commit)
        self.assertIn("hit_slot = candidate", lru_commit)
        self.assertIn("if (hit_slot < 0 && have_slot &&", lru_commit)
        self.assertIn("if (hit_slot < 0)\n\t\tmemcpy(", lru_commit)
        self.assertIn("struct swapz_read_metadata_tag", header)
        self.assertIn("read_metadata_tags[SWAPZ_READ_METADATA_CACHE_ENTRIES]", header)
        self.assertIn("__attribute__((aligned(64)))", header)
        self.assertIn("epoch = engine->read_metadata_epoch", set_lookup)
        self.assertIn("tag = &tags[slot]", set_lookup)
        self.assertIn("tag->epoch == epoch", set_lookup)
        self.assertIn("tag->age < oldest_age", lru_commit)
        self.assertIn("engine->read_metadata_cache +", engine)
        self.assertNotIn("read_metadata_lru_valid", engine)
        invalidate = source_body("swapz_engine_invalidate_read_cache", engine)
        planned = source_body("swapz_engine_write_window_planned", engine)
        stage_pos = planned.index("error = swapz_stage(")
        write_pos = planned.index("error = engine->io.write_extent(")
        range_pos = planned.index("swapz_engine_invalidate_read_range(",
                                  stage_pos)
        self.assertLess(stage_pos, range_pos)
        self.assertLess(range_pos, write_pos)
        self.assertNotIn("swapz_engine_invalidate_read_cache(engine)",
                         planned[:stage_pos])
        self.assertIn("if (engine->verify_after_write)",
                      planned[stage_pos:write_pos])
        self.assertIn("swapz_engine_invalidate_read_cache(engine)",
                      planned[stage_pos:write_pos])
        self.assertIn("if (engine->read_metadata_lru_clock)", invalidate)
        self.assertIn("swapz_read_metadata_advance_epoch(engine)", invalidate)
        self.assertNotIn("memset(engine->read_metadata_tags", invalidate)
        self.assertIn("engine->read_cache_valid = 0", engine)
        self.assertIn("swapz_engine_invalidate_read_cache(engine)", engine)
        self.assertIn("swapz_engine_invalidate_read_range(e,", engine)
        self.assertIn("swapz_invalidate_read_caches_range(ctx,", body("swapz_lower"))
        self.assertIn("swapz_invalidate_read_caches(ctx)", body("swapz_process"))
        self.assertIn("ctx->engine.read_metadata_cache =",
                      body("swapz_ctr"))
        self.assertIn("SWAPZ_READ_METADATA_CACHE_ENTRIES * SWAPZ_BLOCK_BYTES",
                      body("swapz_ctr"))
        self.assertIn("vfree(ctx->engine.read_metadata_cache)",
                      body("swapz_free"))

    def test_synthetic_anon_fixture_is_deterministic_and_size_exact(self):
        import importlib.util
        path = ROOT / "tests/runtime/benchmark/anon-page-fixture.py"
        spec = importlib.util.spec_from_file_location("anon_page_fixture", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        for name in module.PROFILES:
            a = module.page_bytes(123, 7, name)
            self.assertEqual(len(a), 4096, name)
            self.assertEqual(a, module.page_bytes(123, 7, name))
        self.assertEqual(len(module.schedule(7, 103, module.parse_weights(
            module.DEFAULT_WEIGHTS))), 103)
        # Fully deterministic without installing liblz4 on rootless CI:
        # the fake compressor exercises manifest/scheduling logic, not
        # the real compression size measurement claim.
        fake = lambda src, dst, page_size, cap, acceleration: (
            0 if bytes(src)[:4] == b"\\0" * 4 else 1024)
        raw_a, report_a = module.generate(91, 31, module.parse_weights(
            module.DEFAULT_WEIGHTS), fake)
        raw_b, report_b = module.generate(91, 31, module.parse_weights(
            module.DEFAULT_WEIGHTS), fake)
        self.assertEqual(raw_a, raw_b)
        self.assertEqual(report_a, report_b)
        self.assertEqual(len(raw_a), 31 * 4096)
        self.assertEqual(sum(report_a["lz4_size_buckets"].values()), 31)
        self.assertEqual(sum(report_a["profile_pages"].values()), 31)
        self.assertEqual(report_a["fixture_sha256"],
                         __import__("hashlib").sha256(raw_a).hexdigest())
        self.assertEqual(module.classify(0), "raw")
        self.assertEqual(module.classify(3568), "3073_3568")
        self.assertEqual(module.classify(256), "1_256")

    def test_actual_liblz4_anonymous_page_controls(self):
        import importlib.util
        path = ROOT / "tests/runtime/benchmark/anon-page-fixture.py"
        spec = importlib.util.spec_from_file_location("anon_page_fixture", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        try:
            compress = module.lz4_compressor()
        except RuntimeError as err:
            self.skipTest(str(err))
        zero = module.measure(compress, module.page_bytes(444, 0, "zero"))
        entropy = module.measure(compress, module.page_bytes(444, 0, "entropy"))
        self.assertGreater(zero, 0)
        self.assertLessEqual(zero, 256)
        self.assertEqual(entropy, 0)
        pages, info = module.generate(
            444, 70, module.parse_weights(module.DEFAULT_WEIGHTS), compress)
        self.assertEqual(len(pages), 70 * 4096)
        self.assertEqual(sum(info["lz4_size_buckets"].values()), 70)
        self.assertEqual(info["raw_page_bytes"], info["raw_pages"] * 4096)
        self.assertGreater(info["lz4_accepted_payload_bytes"], 0)
        self.assertGreater(info["raw_pages"], 0)

    def test_anon_page_lz4_buffers_are_reused_only_within_each_pass(self):
        generator = (
            ROOT / "tests/runtime/benchmark/anon-page-fixture.py").read_text()
        tests = (
            ROOT / "tests/runtime/benchmark/anon-page-fixture-test.py").read_text()
        self.assertIn("def measure(compress, page, buffers=None):", generator)
        self.assertIn("ctypes.memmove(source, page, PAGE)", generator)
        self.assertEqual(
            generator.count("buffers = (ctypes.create_string_buffer(PAGE),"),
            2)
        self.assertIn("measure(compress, page, buffers)", generator)
        self.assertIn("measure(compress, observed, buffers)", generator)
        self.assertIn(
            "def test_reused_lz4_buffers_are_pass_local_and_byte_equivalent",
            tests)

    def test_representative_fixture_never_crosses_unprotected_copy_process(self):
        owned_pair = (ROOT / "tests/tools/benchmark-owned-pair.sh").read_text()
        striped_pair = (ROOT / "tests/tools/benchmark-striped-owned.sh").read_text()
        fast_test = (ROOT / "tests/tools/fast-test.py").read_text()
        self.assertGreaterEqual(
            fast_test.count('args.content == "representative"'), 3)
        for helper in (owned_pair, striped_pair):
            self.assertNotIn(
                'cp -- "$SHARED_PLAN/fixture.bin" "$SESSION/fixture.bin"', helper)
            self.assertIn("--private-fixture", helper)
            self.assertIn("SWAPZ_PRIVATE_FIXTURE=1", helper)
            self.assertIn(
                "tests/runtime/benchmark/private_memory.py copy-fixture", helper)
            self.assertIn('--source "$SHARED_PLAN/fixture.bin"', helper)
            self.assertIn('--destination "$SESSION/fixture.bin"', helper)
            self.assertIn('FIXTURE_PATH="$SESSION/fixture.bin"', helper)
            self.assertIn('--fixture "$FIXTURE_PATH"', helper)
        self.assertIn(
            '-f $SHARED_PLAN/fixture.json && ! -L $SHARED_PLAN/fixture.json',
            striped_pair)

    def test_physical_benchmark_entrypoints_keep_executable_mode(self):
        # Invoked directly by qualification tooling as well as by Python.
        # Catch accidental Git-mode loss before the physical campaign.
        for relative_path in (
                "tests/runtime/benchmark/physical-campaign-evidence-test.py",
                "tests/runtime/benchmark/sustained-replay.py"):
            with self.subTest(entrypoint=relative_path):
                entrypoint = ROOT / relative_path
                self.assertTrue(entrypoint.is_file())
                self.assertTrue(entrypoint.stat().st_mode & 0o111)

    def replay_failure_detail(self, script, status, stderr):
        """Only source-known test identifiers and fixed status reach the console."""
        import ast
        import hashlib
        import sys

        source_digest = "unavailable"
        descriptions = {}
        try:
            source = script.read_bytes()
            source_digest = hashlib.sha256(source).hexdigest()
            descriptions = {
                node.name: (ast.get_docstring(node, clean=False) or "").strip().splitlines()[:1]
                for group in ast.parse(source).body
                if isinstance(group, ast.ClassDef) and group.name == "PairReplayContract"
                for node in group.body if isinstance(node, ast.FunctionDef)
                and node.name.startswith("test_")}
        except (OSError, SyntaxError):
            # A missing or malformed child source is still the original failure.
            pass
        # Verbose unittest emits a source-known header before execution. A
        # timeout can leave an incomplete record; unrelated stderr (including
        # a bare " ... FAIL" suffix) must not become a test failure.
        if isinstance(stderr, bytes):
            stderr = stderr[:65536].decode("utf-8", errors="replace")
        else:
            stderr = (stderr or "")[:65536]
        record = re.compile(
            r"(?P<indent>  )?(?P<name>test_[a-z0-9_]+) "
            r"\(__main__\.PairReplayContract\.(?P=name)\)"
            r"(?P<subtest> \([^\r\n]*\))?(?P<status> \.\.\. (?:FAIL|ERROR|ok|"
            r"expected failure|unexpected success|skipped [^\r\n]+)?)?")
        current = first_failure = "unknown"
        pending = None
        for raw_line in stderr.splitlines(keepends=True):
            complete = raw_line.endswith("\n")
            line = raw_line.removesuffix("\n").removesuffix("\r")
            match = record.fullmatch(line)
            failure = None
            if match and match["name"] in descriptions and bool(match["indent"]) == bool(match["subtest"]):
                current = match["name"]
                pending = current if match["status"] is None and complete else None
                if complete and match["status"] in (" ... FAIL", " ... ERROR"):
                    failure = current
            elif pending is not None and descriptions[pending]:
                # unittest emits a known source docstring on a second line.
                if complete and line in (descriptions[pending][0] + " ... FAIL",
                                         descriptions[pending][0] + " ... ERROR"):
                    failure = pending
                pending = None
            else:
                pending = None
            if first_failure == "unknown" and failure is not None:
                first_failure = failure
        interpreter = "venv" if sys.prefix != sys.base_prefix else "non-venv"
        version = ".".join(map(str, sys.version_info[:3]))
        return (f"phase=rootless-replay source=tests/runtime/benchmark/io-replay-test.py "
                f"source_sha256={source_digest} "
                f"interpreter=python-{version}/{interpreter} {status} "
                f"first_failed_test={first_failure} last_observed_test={current} "
                "watchdog_seconds=90 (child output withheld; no automatic retry)")

    def test_identical_off_swapz_replay_contract(self):
        # Rootless regular files exercise the immutable plan and full-image
        # oracle. They do NOT claim a loaded swapz module test.
        import sys
        script = ROOT / "tests/runtime/benchmark/io-replay-test.py"
        # The bounded 65536-op mixed oracle/prefix checks bring this CPU-only
        # suite to ~44s on the two-core qualification host. This is separate
        # from every loaded-I/O and kernel-progress watchdog.
        result = replay_lifecycle.run_owned_replay(
            [sys.executable, str(script), "-v"], timeout=90)
        status = result.failure
        if status is None:
            # Retain the original numeric exit and success-marker gates even
            # if a malformed supervisor outcome omitted its primary failure.
            if result.returncode is None:
                status = "status=supervisor-no-exit"
            elif result.returncode:
                status = f"status=exit-error exit_status={result.returncode}"
            elif not re.search(r"^OK(?: \(skipped=\d+\))?$", result.stderr, re.MULTILINE):
                status = "status=missing-success-marker exit_status=0"
        if result.cleanup_errors:
            # Cleanup is mandatory but cannot replace the original diagnostic.
            status = (status or "status=cleanup-error exit_status=0") + (
                " cleanup=" + ",".join(result.cleanup_errors))
        if status is not None:
            self.fail(self.replay_failure_detail(script, status, result.stderr))

    def test_replay_watchdog_diagnostics_preserve_failure_and_privacy(self):
        import sys
        from unittest import mock

        method = "test_long_mixed_development_plan_preserves_prefix_and_oracle"
        progress = f"{method} (__main__.PairReplayContract.{method}) ... "
        private = "/private/fixture token=must-not-appear"
        command = [sys.executable, str(ROOT / "tests/runtime/benchmark/io-replay-test.py"), "-v"]
        later = "test_native_replay_preserves_rootless_oracle"
        later_progress = f"{later} (__main__.PairReplayContract.{later}) ... "
        cases = (
            (subprocess.TimeoutExpired(command, 90, stderr=(progress + "\n" + private).encode()),
             "status=internal-watchdog-timeout", "first_failed_test=unknown"),
            (subprocess.TimeoutExpired(command, 90, stderr=(progress + "FAIL\n" +
                                                            later_progress).encode()),
             "status=internal-watchdog-timeout", f"first_failed_test={method}"),
            (subprocess.CompletedProcess(command, 1, private, progress + "FAIL\n" + private),
             "status=exit-error exit_status=1", f"first_failed_test={method}"),
            (subprocess.CompletedProcess(command, 0, private, progress + "ok\n" + private),
             "status=missing-success-marker", "first_failed_test=unknown"),
            (subprocess.CompletedProcess(command, 1, private,
                 progress + "ok\n" + private + " ... FAIL\n" +
                 later_progress + "ERROR\n"),
             "status=exit-error exit_status=1", f"first_failed_test={later}"),
            (subprocess.CompletedProcess(command, 1, private,
                 progress + "ok\n" + private + " ... ERROR\n" +
                 "test_unknown (__main__.PairReplayContract.test_unknown) ... FAIL\n" +
                 later_progress + "FAIL"),
             "status=exit-error exit_status=1", "first_failed_test=unknown"),
            (subprocess.CompletedProcess(command, 1, private,
                 progress + "\n  " + progress.removesuffix(" ... ") +
                 " (case='PRIVATE_VALUE') ... FAIL\n"),
             "status=exit-error exit_status=1", f"first_failed_test={method}"),
            (subprocess.CompletedProcess(command, 1, private,
                 "test_striped_helper_targets_satisfy_replay_owned_checks "
                 "(__main__.PairReplayContract.test_striped_helper_targets_satisfy_replay_owned_checks)\n"
                 "The loaded swapz arm validates UUID shape and exact mapped size. ... FAIL\n"),
             "status=exit-error exit_status=1",
             "first_failed_test=test_striped_helper_targets_satisfy_replay_owned_checks"),
            (OSError(13, private), "status=launch-error errno=13", "first_failed_test=unknown"),
        )
        for response, status, first in cases:
            with self.subTest(status=status), mock.patch.object(
                    replay_lifecycle, "run_owned_replay") as run:
                if isinstance(response, subprocess.TimeoutExpired):
                    run.return_value = replay_lifecycle.ReplayOutcome(
                        stderr=response.stderr,
                        failure="status=internal-watchdog-timeout")
                elif isinstance(response, OSError):
                    run.return_value = replay_lifecycle.ReplayOutcome(
                        failure=f"status=launch-error errno={response.errno}")
                else:
                    run.return_value = replay_lifecycle.ReplayOutcome(
                        returncode=response.returncode, stderr=response.stderr,
                        failure=(f"status=exit-error exit_status={response.returncode}"
                                 if response.returncode else None))
                with self.assertRaises(self.failureException) as error:
                    self.test_identical_off_swapz_replay_contract()
                detail = str(error.exception)
                self.assertIn(status, detail)
                self.assertIn(first, detail)
                self.assertIn("watchdog_seconds=90", detail)
                self.assertNotIn("/private/fixture", detail)
                self.assertNotIn("must-not-appear", detail)
                self.assertNotIn("PRIVATE_VALUE", detail)
                self.assertNotIn(str(ROOT), detail)
                if isinstance(response, subprocess.TimeoutExpired):
                    self.assertIn(f"last_observed_test={later if first.endswith(method) else method}", detail)
                self.assertLess(len(detail), 700)
                run.assert_called_once_with(command, timeout=90)

    def test_replay_supervisor_owned_descendants_and_private_root(self):
        import signal

        # Both the timeout and successful leader exit leave a real descendant
        # holding inherited output descriptors. No global process-name search.
        child = r'''
            printf '%s\n' "$TMPDIR" > "$1/root"
            printf '%s\n' "$$" > "$1/leader"
            printf private-fixture > "$TMPDIR/fixture"
            /bin/sh -c 'sleep 12 & printf "%s\n" "$!" > "$1/grandchild"; wait' replay "$1" &
            printf '%s\n' "$!" > "$1/child"
            while [ ! -s "$1/grandchild" ]; do sleep .01; done
            if [ "$2" = normal ]; then printf 'OK\n' >&2; exit 0; fi
            printf '%s\n' 'test_native_replay_preserves_rootless_oracle (__main__.PairReplayContract.test_native_replay_preserves_rootless_oracle) ... FAIL' >&2
            printf '%s\n' '/private/fixture token=must-not-appear' >&2
            wait
        '''
        before = replay_lifecycle._subreaper_state()
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            sentinel = subprocess.Popen(["sleep", "20"], start_new_session=True)
            try:
                for mode in ("timeout", "normal"):
                    with self.subTest(mode=mode):
                        marker = base / mode
                        marker.mkdir(mode=0o700)
                        result = replay_lifecycle.run_owned_replay(
                            ["/bin/sh", "-c", child, "replay", str(marker), mode],
                            timeout=2, temp_parent=base)
                        self.assertEqual(result.cleanup_errors, ())
                        self.assertEqual(result.failure,
                                         "status=internal-watchdog-timeout"
                                         if mode == "timeout" else None)
                        self.assertEqual(result.returncode,
                                         -signal.SIGKILL if mode == "timeout" else 0)
                        root = Path((marker / "root").read_text().strip())
                        self.assertEqual(root.parent, base)
                        self.assertFalse(root.exists())
                        for name in ("leader", "child", "grandchild"):
                            pid = int((marker / name).read_text())
                            self.assertFalse((Path("/proc") / str(pid)).exists(),
                                             f"owned {name} was not reaped")
                        self.assertIsNone(sentinel.poll())
                        self.assertEqual(replay_lifecycle._subreaper_state(), before)
                        if mode == "timeout":
                            detail = self.replay_failure_detail(
                                ROOT / "tests/runtime/benchmark/io-replay-test.py",
                                result.failure, result.stderr)
                            self.assertIn("first_failed_test=test_native_replay_preserves_rootless_oracle", detail)
                            self.assertNotIn("must-not-appear", detail)
                            self.assertNotIn("/private/fixture", detail)
                        else:
                            self.assertEqual(result.stderr, "OK\n")
                self.assertEqual({entry.name for entry in base.iterdir()},
                                 {"normal", "timeout"})
            finally:
                sentinel.terminate()
                try:
                    sentinel.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    sentinel.kill()
                    sentinel.wait(timeout=2)

    def test_replay_supervisor_launch_and_nonzero_exit_cleanup(self):
        import errno

        before = replay_lifecycle._subreaper_state()
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            missing = replay_lifecycle.run_owned_replay(
                [str(base / "absent")], timeout=2, temp_parent=base)
            self.assertEqual(missing.failure, f"status=launch-error errno={errno.ENOENT}")
            self.assertIsNone(missing.returncode)
            self.assertEqual(missing.cleanup_errors, ())
            self.assertEqual(list(base.iterdir()), [])
            failed = replay_lifecycle.run_owned_replay(
                ["/bin/sh", "-c", "printf private >&2; exit 7"],
                timeout=2, temp_parent=base)
            self.assertEqual(failed.failure, "status=exit-error exit_status=7")
            self.assertEqual(failed.returncode, 7)
            self.assertEqual(failed.stderr, "private")
            self.assertEqual(failed.cleanup_errors, ())
            self.assertEqual(list(base.iterdir()), [])
            self.assertEqual(replay_lifecycle._subreaper_state(), before)

    def test_replay_supervisor_fixture_identity_and_no_duplicate_cleanup(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            sentinel = base / "unrelated"
            sentinel.mkdir(mode=0o700)
            preserved = sentinel / "sentinel"
            preserved.write_text("unrelated")
            # Descendant links are removed as links, never followed.
            fixture = replay_lifecycle.OwnedReplayDirectory(base)
            self.assertEqual(fixture.path.stat().st_mode & 0o777, 0o700)
            (fixture.path / "foreign-link").symlink_to(sentinel, target_is_directory=True)
            (fixture.path / "owned").mkdir()
            (fixture.path / "owned" / "file").write_text("owned")
            self.assertIsNone(fixture.cleanup())
            self.assertFalse(fixture.path.exists())
            self.assertEqual(preserved.read_text(), "unrelated")
            # A second cleanup cannot delete a new object at the old name.
            fixture.path.mkdir(mode=0o700)
            replacement = fixture.path / "replacement"
            replacement.write_text("keep")
            self.assertIsNone(fixture.cleanup())
            self.assertEqual(replacement.read_text(), "keep")
            # A symlink in place of the root, and a different real directory
            # at the same name, are both ownership failures, not cleanup targets.
            for substitute in ("symlink", "directory"):
                with self.subTest(substitute=substitute):
                    fixture = replay_lifecycle.OwnedReplayDirectory(base)
                    moved = fixture.path.with_name(fixture.path.name + "-moved")
                    (fixture.path / "owned").write_text("retain on mismatch")
                    fixture.path.rename(moved)
                    if substitute == "symlink":
                        fixture.path.symlink_to(sentinel, target_is_directory=True)
                    else:
                        fixture.path.mkdir(mode=0o700)
                        (fixture.path / "foreign").write_text("keep")
                    self.assertEqual(fixture.cleanup(), "fixture-identity-mismatch")
                    self.assertEqual(fixture.cleanup(), "fixture-identity-mismatch")
                    self.assertEqual((moved / "owned").read_text(), "retain on mismatch")
                    self.assertEqual(preserved.read_text(), "unrelated")
                    if substitute == "directory":
                        self.assertEqual((fixture.path / "foreign").read_text(), "keep")
                    else:
                        self.assertTrue(fixture.path.is_symlink())
            # A symlink parent is refused before creating any fixture there.
            linked_parent = base / "linked-parent"
            linked_parent.symlink_to(sentinel, target_is_directory=True)
            refused = replay_lifecycle.run_owned_replay(
                ["/bin/sh", "-c", "exit 0"], timeout=2, temp_parent=linked_parent)
            self.assertTrue(refused.failure.startswith("status=supervisor-error"))
            self.assertEqual(list(sentinel.iterdir()), [preserved])
            # Exercise the same refusal through the real supervised child.
            replaced = replay_lifecycle.run_owned_replay(
                ["/bin/sh", "-c", 'mv "$TMPDIR" "$TMPDIR-moved"; '
                 'ln -s "$1" "$TMPDIR"; exit 7', "replay", str(sentinel)],
                timeout=2, temp_parent=base)
            self.assertEqual(replaced.failure, "status=exit-error exit_status=7")
            self.assertEqual(replaced.cleanup_errors, ("fixture-identity-mismatch",))
            self.assertEqual(preserved.read_text(), "unrelated")

    def test_replay_supervisor_never_signals_a_reaped_leader(self):
        import os
        from unittest import mock

        child = subprocess.Popen(["/bin/sh", "-c", "exit 0"], start_new_session=True)
        self.assertEqual(child.wait(timeout=HANG_GUARD_SECONDS), 0)
        with mock.patch.object(os, "killpg") as kill_group:
            self.assertEqual(replay_lifecycle._stop_and_reap(child),
                             ("leader-ownership-lost",))
            kill_group.assert_not_called()

    def test_replay_supervisor_cleanup_failure_preserves_primary_diagnostic(self):
        from unittest import mock

        progress = ("test_native_replay_preserves_rootless_oracle "
                    "(__main__.PairReplayContract.test_native_replay_preserves_rootless_oracle) ... FAIL\n")
        for failure, stderr, status in (
                ("status=internal-watchdog-timeout", progress, "status=internal-watchdog-timeout"),
                ("status=exit-error exit_status=7", progress, "status=exit-error exit_status=7"),
                (None, "OK\n", "status=cleanup-error exit_status=0")):
            with self.subTest(status=status), mock.patch.object(
                    replay_lifecycle, "run_owned_replay", return_value=
                    replay_lifecycle.ReplayOutcome(
                        returncode=0 if failure is None else 7,
                        stderr=stderr + "/private/fixture token=must-not-appear\n",
                        failure=failure, cleanup_errors=("fixture-identity-mismatch",))):
                with self.assertRaises(self.failureException) as error:
                    self.test_identical_off_swapz_replay_contract()
                detail = str(error.exception)
                self.assertIn(status + " cleanup=fixture-identity-mismatch", detail)
                self.assertIn("first_failed_test=" +
                              ("test_native_replay_preserves_rootless_oracle"
                               if failure else "unknown"), detail)
                self.assertNotIn("/private/fixture", detail)
                self.assertNotIn("must-not-appear", detail)
                self.assertIn("watchdog_seconds=90", detail)

    def test_replay_supervisor_interrupted_wait_and_setup_failure(self):
        import errno
        import os
        from unittest import mock

        before = replay_lifecycle._subreaper_state()
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            original_open = os.open

            def fail_root_open(path, flags, *args, **kwargs):
                if (kwargs.get("dir_fd") is not None and
                        str(path).startswith("swapz-replay-supervisor-")):
                    raise OSError(errno.EMFILE, "private setup error")
                return original_open(path, flags, *args, **kwargs)

            with mock.patch.object(os, "open", side_effect=fail_root_open):
                result = replay_lifecycle.run_owned_replay(
                    ["/bin/sh", "-c", "exit 0"], timeout=2, temp_parent=base)
            self.assertEqual(result.failure, f"status=supervisor-error errno={errno.EMFILE}")
            self.assertEqual(list(base.iterdir()), [])
            launched = []
            original_popen = subprocess.Popen

            def record_child(*args, **kwargs):
                child = original_popen(*args, **kwargs)
                launched.append(child)
                return child

            with mock.patch.object(subprocess, "Popen", side_effect=record_child), \
                    mock.patch.object(replay_lifecycle, "_wait_for_exit",
                                      side_effect=KeyboardInterrupt):
                with self.assertRaises(KeyboardInterrupt):
                    replay_lifecycle.run_owned_replay(
                        ["/bin/sh", "-c", "sleep 12"], timeout=2, temp_parent=base)
            self.assertEqual(len(launched), 1)
            self.assertIsNotNone(launched[0].returncode)
            self.assertEqual(list(base.iterdir()), [])
            self.assertEqual(replay_lifecycle._subreaper_state(), before)

    def test_replay_supervisor_output_bound_and_independent_exit_gate(self):
        from unittest import mock

        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            with mock.patch.object(replay_lifecycle, "_CAPTURE_BYTES", 128):
                result = replay_lifecycle.run_owned_replay(
                    ["/bin/sh", "-c", "printf '%0256d' 0 >&2; exit 0"],
                    timeout=2, temp_parent=base)
                self.assertEqual(result.failure, "status=child-output-limit")
                self.assertEqual(len(result.stderr), 128)
                self.assertEqual(result.cleanup_errors, ())
                failed = replay_lifecycle.run_owned_replay(
                    ["/bin/sh", "-c", "printf '%0256d' 0 >&2; exit 7"],
                    timeout=2, temp_parent=base)
                self.assertEqual(failed.failure, "status=exit-error exit_status=7")
                self.assertEqual(len(failed.stderr), 128)
                self.assertEqual(failed.cleanup_errors, ())
            self.assertEqual(list(base.iterdir()), [])
        for returncode, status in ((None, "status=supervisor-no-exit"),
                                   (7, "status=exit-error exit_status=7")):
            with self.subTest(returncode=returncode), mock.patch.object(
                    replay_lifecycle, "run_owned_replay", return_value=
                    replay_lifecycle.ReplayOutcome(returncode=returncode, stderr="OK\n")):
                with self.assertRaises(self.failureException) as error:
                    self.test_identical_off_swapz_replay_contract()
                self.assertIn(status, str(error.exception))

    def test_replay_supervisor_stream_capture_storage_and_boundaries(self):
        import json
        import sys

        limit = replay_lifecycle._CAPTURE_BYTES
        method = "test_native_replay_preserves_rootless_oracle"
        prefix = (f"{method} (__main__.PairReplayContract.{method}) ... FAIL\n"
                  "private=/private/fixture token=must-not-appear\n")
        # Fixed, synthetic writes; fstat the actual inherited descriptors before
        # exit so deleting an oversized anonymous file cannot hide allocation.
        child = r'''
import fcntl, json, os, stat, sys
stdout_bytes, stderr_bytes, code = map(int, sys.argv[2:5])
prefix = sys.argv[5].encode()
def write_all(fd, data):
    while data:
        data = data[os.write(fd, data):]
def fill(fd, size):
    while size:
        chunk = b"x" * min(size, 65536)
        write_all(fd, chunk)
        size -= len(chunk)
write_all(2, prefix)
# Interleave both streams to exercise fair draining with both pipes ready.
while stdout_bytes or stderr_bytes > len(prefix) + 3:
    chunk = min(stdout_bytes, 65536)
    fill(1, chunk)
    stdout_bytes -= chunk
    chunk = min(max(0, stderr_bytes - len(prefix) - 3), 65536)
    fill(2, chunk)
    stderr_bytes -= chunk
write_all(2, b"OK\n")
with open(sys.argv[1], "w") as receipt:
    json.dump([{
        "fifo": stat.S_ISFIFO(os.fstat(fd).st_mode),
        "size": os.fstat(fd).st_size,
        "allocated": os.fstat(fd).st_blocks * 512,
        "pipe_capacity": fcntl.fcntl(fd, fcntl.F_GETPIPE_SZ),
    } for fd in (1, 2)], receipt)
sys.exit(code)
'''
        cases = (
            (limit, limit, 0, None, ""),
            (limit + 1, 3, 0, "status=child-output-limit", ""),
            (0, limit + 1, 0, "status=child-output-limit", ""),
            (2 * limit, 2 * limit, 7, "status=exit-error exit_status=7", prefix),
        )
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            marker = base / "capture.json"
            for stdout_bytes, stderr_bytes, code, failure, header in cases:
                with self.subTest(stdout_bytes=stdout_bytes, stderr_bytes=stderr_bytes,
                                  code=code):
                    result = replay_lifecycle.run_owned_replay(
                        [sys.executable, "-B", "-c", child, str(marker),
                         str(stdout_bytes), str(stderr_bytes), str(code), header],
                        timeout=15, temp_parent=base)
                    self.assertEqual(result.returncode, code)
                    self.assertEqual(result.failure, failure)
                    self.assertEqual(result.cleanup_errors, ())
                    self.assertEqual(len(result.stderr), min(stderr_bytes, limit))
                    self.assertTrue(result.stderr.startswith(header))
                    if stderr_bytes <= limit:
                        self.assertTrue(result.stderr.endswith("OK\n"))
                    else:
                        self.assertFalse(result.stderr.endswith("OK\n"))
                    for stream in json.loads(marker.read_text()):
                        self.assertTrue(stream["fifo"])
                        self.assertEqual(stream["size"], 0)
                        self.assertEqual(stream["allocated"], 0)
                        self.assertGreater(stream["pipe_capacity"], 0)
                    if header:
                        detail = self.replay_failure_detail(
                            ROOT / "tests/runtime/benchmark/io-replay-test.py",
                            result.failure, result.stderr)
                        self.assertIn(f"first_failed_test={method}", detail)
                        self.assertNotIn("must-not-appear", detail)
                        self.assertNotIn("/private/fixture", detail)
                    self.assertEqual(list(base.iterdir()), [marker])
                    marker.unlink()
            self.assertEqual(list(base.iterdir()), [])

    def test_replay_supervisor_flood_preserves_timeout_and_descendants(self):
        import signal
        import sys
        import time

        method = "test_native_replay_preserves_rootless_oracle"
        prefix = (f"{method} (__main__.PairReplayContract.{method}) ... FAIL\n"
                  "/private/fixture token=must-not-appear\n")
        # A controlled finite flood followed by a blocked leader and inherited
        # writers must retain the watchdog and first diagnostic, not wait for EOF.
        child = r'''
import os, pathlib, subprocess, sys
os.write(2, sys.argv[2].encode())
for _ in range(64):
    for fd in (1, 2):
        data = b"x" * 65536
        while data:
            data = data[os.write(fd, data):]
pathlib.Path(os.environ["TMPDIR"], "fixture").write_text("synthetic")
descendant = subprocess.Popen(["sleep", "20"])
pathlib.Path(sys.argv[1]).write_text(f"{os.getpid()} {descendant.pid}")
descendant.wait()
'''
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            marker = base / "owned-pids"
            sentinel = subprocess.Popen(["sleep", "20"], start_new_session=True)
            try:
                started = time.monotonic()
                result = replay_lifecycle.run_owned_replay(
                    [sys.executable, "-B", "-c", child, str(marker), prefix],
                    timeout=5, temp_parent=base)
                self.assertEqual(result.failure, "status=internal-watchdog-timeout")
                self.assertEqual(result.returncode, -signal.SIGKILL)
                self.assertEqual(result.cleanup_errors, ())
                self.assertLess(time.monotonic() - started, 16)
                self.assertEqual(len(result.stderr), replay_lifecycle._CAPTURE_BYTES)
                self.assertTrue(result.stderr.startswith(prefix.encode()))
                detail = self.replay_failure_detail(
                    ROOT / "tests/runtime/benchmark/io-replay-test.py",
                    result.failure, result.stderr)
                self.assertIn(f"first_failed_test={method}", detail)
                self.assertNotIn("must-not-appear", detail)
                self.assertNotIn("/private/fixture", detail)
                for pid in marker.read_text().split():
                    self.assertFalse((Path("/proc") / pid).exists())
                self.assertEqual(list(base.iterdir()), [marker])
                self.assertIsNone(sentinel.poll())
            finally:
                sentinel.terminate()
                try:
                    sentinel.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    sentinel.kill()
                    sentinel.wait(timeout=2)

    def test_partition_architecture_gate_executes_supported_and_rejected_configs(self):
        import subprocess
        import tempfile
        gate = body("swapz_physical_backing_arch_supported")
        for defines, expected in ((["CONFIG_X86_64"], 1),
                                  (["CONFIG_ARM64"], 1),
                                  (["CONFIG_ARM64", "CONFIG_CPU_BIG_ENDIAN"], 0),
                                  (["CONFIG_ARM"], 0), ([], 0)):
            with self.subTest(defines=defines), tempfile.TemporaryDirectory() as temp:
                program = ("#include <stdbool.h>\n"
                           "static bool swapz_physical_backing_arch_supported(void) {\n" +
                           gate + "\n}\n") + (
                    "\nint main(void) { return "
                    f"swapz_physical_backing_arch_supported() != {expected}; }}\n")
                binary = str(Path(temp) / "architecture")
                compiled = subprocess.run(
                    ["cc", "-std=c11", "-Wall", "-Wextra", "-Werror",
                     *["-D" + name for name in defines], "-x", "c", "-",
                     "-o", binary], input=program, text=True,
                    capture_output=True, timeout=HANG_GUARD_SECONDS)
                self.assertEqual(compiled.returncode, 0, compiled.stderr)
                self.assertEqual(subprocess.run([binary], timeout=HANG_GUARD_SECONDS).returncode, 0)

    def test_physical_backing_is_opt_in_and_linux_swap_header_guarded(self):
        ctr = body("swapz_ctr")
        lower = body("swapz_lower")
        parallel = body("swapz_parallel_lower_read")
        async_read = body("swapz_submit_read_slot_range")
        submit = body("swapz_submit_inflight_write")
        discard = body("swapz_trim_send") + body("swapz_trim_pass")
        iterate_devices = body("swapz_iterate_devices")
        validator = body("swapz_validate_linux_swap_header")
        layout_builder = body("swapz_configure_linux_swap_layout")
        fail_at = body("swapz_fail_at")
        fail = body("swapz_fail")
        process = body("swapz_process")

        self.assertIn('disk_name, "nullb", 5', ctr)
        # Synthetic configfs disks have an owned nullb-swapz-<16hex> name;
        # arbitrary nullb-prefixed disks must still take physical admission.
        self.assertIn(
            'owned_prefix_length = sizeof("-swapz-") - 1U', ctr)
        self.assertIn(
            '!strncmp(disk_suffix, "-swapz-", owned_prefix_length)', ctr)
        self.assertIn(
            "owned_token = disk_suffix + owned_prefix_length", ctr)
        self.assertIn("token_index < 16", ctr)
        self.assertIn("owned_token[16] != '\\0'", ctr)
        self.assertIn("token_character < 'a' || token_character > 'f'", ctr)
        self.assertIn("if (!is_nullb && !bdev_is_partition", ctr)
        arch_gate = body("swapz_physical_backing_arch_supported")
        self.assertIn("defined(CONFIG_X86_64)", arch_gate)
        self.assertIn("CONFIG_ARM64", arch_gate)
        self.assertIn("CONFIG_CPU_BIG_ENDIAN", arch_gate)
        self.assertIn("return true", arch_gate)
        self.assertIn("return false", arch_gate)
        self.assertIn("swapz_physical_backing_arch_supported()", ctr)
        self.assertIn("Physical backing requires supported little-endian x86_64 or ARM64", ctr)
        self.assertIn("swapz_allow_physical_backing", ctr)
        compact_ctr = re.sub(r"\s+", " ", ctr)
        compact_validator = re.sub(r"\s+", " ", validator)
        compact_layout_builder = re.sub(r"\s+", " ", layout_builder)
        self.assertIn(
            "swapz_validate_linux_swap_header( ctx, device_bytes, "
            "&swap_magic_present)", compact_ctr)
        self.assertIn(
            "swapz_validate_linux_swap_header( ctx, device_bytes, NULL)",
            compact_ctr)
        self.assertIn("error != -EPERM || swap_magic_present", compact_ctr)
        self.assertIn("if (swapz_allow_physical_backing)", compact_ctr)
        self.assertIn("ctx->physical_backing = true", compact_ctr)
        self.assertIn("ctx->physical_backing = false", compact_ctr)
        self.assertLess(
            compact_ctr.rindex("if (swapz_allow_physical_backing)"),
            compact_ctr.index(
                "swapz_validate_linux_swap_header( ctx, device_bytes, "
                "&swap_magic_present)"))
        physical_path = compact_ctr.rsplit(
            "if (!swapz_physical_backing_arch_supported())", 1)[1]
        self.assertLess(physical_path.index("swapz_allow_physical_backing"),
                        physical_path.index(
                            "swapz_validate_linux_swap_header("))
        self.assertIn("ctx->data_start_block = 0", ctr)
        self.assertIn("ctx->data_start_block = 1U", ctr)
        self.assertIn("flush_fail_nth || write_fail_nth", ctr)
        self.assertIn("swapz_linux_swap_header_parse(block, device_bytes, &layout)",
                      compact_validator)
        self.assertIn("swapz_configure_linux_swap_layout(ctx, block, &layout)",
                      compact_validator)
        self.assertNotIn("swapz_linux_swap_header_valid", validator)
        self.assertNotIn("swapz_sb_valid", validator)
        # An undersized ordinary swap layout must fail before allocating
        # a sparse bitmap or its larger clean-segment translation array.
        self.assertIn("if (raw_segments < 3U)", compact_layout_builder)
        self.assertIn("if (clean_segments < 3U)", compact_layout_builder)
        self.assertLess(
            layout_builder.index("if (raw_segments < 3U)"),
            layout_builder.index("bitmap_zalloc(raw_segments, GFP_KERNEL)"))
        self.assertLess(
            layout_builder.index("if (clean_segments < 3U)"),
            layout_builder.index("ctx->segment_backing_pages = kvcalloc("))
        self.assertIn("bitmap_zalloc(raw_segments, GFP_KERNEL)",
                      compact_layout_builder)
        self.assertIn("test_and_set_bit(raw_segment, bad_segments)",
                      compact_layout_builder)
        self.assertIn("test_bit(raw_segment, bad_segments)",
                      compact_layout_builder)
        self.assertNotIn("swapz_linux_swap_clean_segment_count(",
                         layout_builder)
        primary_start = (ROOT / "src/userspace/swapz-primary.c").read_text()
        primary_start_body = primary_start.split(
            "static int swapz_primary_start_prepared(void)", 1)[1].split(
            "static int swapz_primary_state_recoverable(", 1)[0]
        self.assertNotIn("swapz_primary_write_header_checked_fd(",
                         primary_start_body)
        self.assertNotIn("memcmp(observed_header, original_header",
                         primary_start_body)
        self.assertIn("swapz_primary_backing_header_matches_manifest(",
                      primary_start_body)
        self.assertIn("swapz_primary_format_mapper_swap(",
                      primary_start_body)
        self.assertNotIn("swapz_primary_header_backup_", primary_start)
        self.assertIn("swapz_primary_backing_header_matches_manifest(",
                      primary_start)
        self.assertIn("swapz_primary_linux_swap_header_valid(", primary_start)
        self.assertIn(
            "Physical backing requires a valid ordinary Linux swap header", ctr)
        self.assertIn("if (swap_magic_present) *swap_magic_present = false",
                      compact_validator)
        self.assertIn('linux_swap_magic[] = "SWAPSPACE2"', validator)
        self.assertIn("!memcmp(block + SWAPZ_SUPERBLOCK_BYTES -",
                      compact_validator)
        self.assertIn("region.sector = 0", validator)
        compact_dm = re.sub(r"\s+", " ", DM)
        compact_lower = re.sub(r"\s+", " ", lower)
        compact_parallel = re.sub(r"\s+", " ", parallel)
        compact_async_read = re.sub(r"\s+", " ", async_read)
        compact_submit = re.sub(r"\s+", " ", submit)
        compact_discard = re.sub(r"\s+", " ", discard)
        compact_iterate = re.sub(r"\s+", " ", iterate_devices)
        self.assertIn("if (ctx->segment_backing_pages)", compact_iterate)
        # Sparse backing must expose only contiguous clean-segment runs.
        self.assertIn("while (segment < ctx->segment_count)", compact_iterate)
        self.assertIn("ctx->segment_backing_pages[segment - 1U]",
                      compact_iterate)
        self.assertIn("(sector_t)(segment - start_segment) * "
                      "sectors_per_segment", compact_iterate)
        self.assertNotIn("ctx->backing_last_page", compact_iterate)
        self.assertIn("swapz_backing_data_sector(ctx, 0)", compact_iterate)
        self.assertIn("(sector_t)ctx->physical_blocks * SWAPZ_SECTORS",
                      compact_iterate)
        self.assertIn(
            "return ((sector_t)ctx->data_start_block + data_block) * "
            "SWAPZ_SECTORS", compact_dm)
        self.assertIn("swapz_backing_data_sector(ctx, block)", compact_lower)
        self.assertIn("swapz_backing_data_sector(ctx, block)", compact_parallel)
        self.assertIn(
            "swapz_backing_data_sector(ctx, slot->start_block + first_block)",
            compact_async_read)
        self.assertIn(
            "swapz_backing_data_sector(ctx, inflight->run.start_block)",
            compact_submit)
        self.assertIn(
            "swapz_backing_data_sector( ctx, segment * SWAPZ_SEGMENT_BLOCKS)",
            compact_discard)
        self.assertNotIn("ctx->data_start_block + block", lower)
        self.assertNotIn("ctx->data_start_block + block", parallel)
        # Per-WRITE authority capacity exhaustion is filtered by the generic
        # failure wrapper. Any errno reaching fail_at is terminal, including
        # a device-originated ENOSPC.
        self.assertIn("terminal_error = error < 0 ? error : -EIO", fail_at)
        self.assertIn("if (error == -ENOSPC)", fail)
        self.assertIn("swapz_fail_at(ctx, error", fail)
        self.assertIn("error != -ENOSPC", process)
        self.assertGreaterEqual(process.count("op == REQ_OP_READ && error == -ENOSPC"),
                                2)

    def test_physical_trial_swaps_off_only_selected_partition(self):
        physical_probe = (
            ROOT / "tests/tools/physical-swap-probe.py"
        ).read_text()
        quiesce_start = physical_probe.index(
            "def _quiesce_development_swap_inventory(")
        quiesce_end = physical_probe.index("\ndef ", quiesce_start + 5)
        quiesce = physical_probe[quiesce_start:quiesce_end]
        self.assertIn(
            '["swapoff", "--", target["device"]]', quiesce)
        self.assertNotIn(
            '["swapoff", "--", saved["path"]]', quiesce)
        self.assertNotIn(
            "require_development_formatter_inventory_clear", physical_probe)
        self.assertNotIn("formatter_inventory", physical_probe)
        self.assertIn(
            'state.get("unrelated_swapfiles_deactivated_by_run") is not False',
            quiesce)
        prepare_start = physical_probe.index("def _prepare_state(")
        prepare_end = physical_probe.index("\ndef ", prepare_start + 5)
        prepare = physical_probe[prepare_start:prepare_end]
        self.assertIn(
            '"unrelated_swapfiles_deactivated_by_run": False', prepare)

    def test_real_swapz_not_memory_smoke(self):
        for snippet in ("dm_register_target(&swapz_target)",
                        "LZ4_compress_fast(", "LZ4_decompress_safe(",
                        "swapz_dm_io(&req,", "DM_IO_VMA", "SWAPZ_SECTORS"):
            self.assertIn(snippet, DM)

    def test_dm_io_unsupported_bitmap_api_is_feature_probed(self):
        wrapper = body("swapz_dm_io")
        write_done = body("swapz_async_lower_write_done")
        read_done = body("swapz_async_lower_read_done")
        self.assertIn("sync_unsup_bits", MK)
        self.assertIn("SWAPZ_DM_IO_HAS_UNSUPPORTED_BITS", MK)
        self.assertIn("$(srctree)/include/linux/dm-io.h", MK)
        self.assertNotIn("LINUX_VERSION_CODE", MK)
        self.assertIn("#ifdef SWAPZ_DM_IO_HAS_UNSUPPORTED_BITS", wrapper)
        self.assertIn("sync_unsupported_bits", wrapper)
        self.assertIn("&unsupported_bits", wrapper)
        self.assertIn("return -EOPNOTSUPP", wrapper)
        self.assertIn("if (!error && unsupported_bits)", wrapper)
        self.assertIn("dm_io(req, 1, region, sync_error_bits,", wrapper)
        self.assertIn("SWAPZ_DM_IO_NOTIFY_PARAMETERS(error, context)", DM)
        self.assertIn("do { (error_name) |= unsupported; } while (0)", DM)
        self.assertIn("SWAPZ_DM_IO_MERGE_UNSUPPORTED(error)", write_done)
        self.assertIn("SWAPZ_DM_IO_MERGE_UNSUPPORTED(error)", read_done)
        self.assertIn("bool unsupported_only = !error && unsupported", write_done)
        self.assertIn("bool unsupported_only = !error && unsupported", read_done)
        self.assertIn("if (unsupported_only)", write_done)
        self.assertIn("if (unsupported_only)", read_done)
        self.assertIn(".fn = swapz_async_lower_write_done",
                      body("swapz_submit_inflight_write"))
        self.assertIn(".fn = swapz_async_lower_read_done",
                      body("swapz_submit_read_slot_range"))

    def test_allocation_has_gc_reserve_and_fail_closed_reuse(self):
        compact = body("swapz_gc_compact_one_inner")
        relocate = body("swapz_gc_relocate_one")
        ctor = body("swapz_ctr")
        self.assertIn("swapz_gc_compact_one(ctx)", body("swapz_flush_window"))
        self.assertIn("swapz_gc_compact_one(ctx)", body("swapz_raw_write"))
        self.assertIn("swapz_gc_choose_victim(ctx,", compact)
        self.assertIn("live_total += a->live_records[start + off]", AUTH)
        self.assertIn("a->segment_mapped_pages[segment]", AUTH)
        self.assertIn("if (live_total)", AUTH)
        self.assertIn("swapz_enable_segment_mapping_counts", AUTH)
        self.assertIn("swapz_gc_live_byte_cost(m)", AUTH)
        self.assertIn("a->segment_gc_live_bytes[segment] += bytes", AUTH)
        self.assertIn("swapz_gc_prefer(score, count, best, best_count)", DM)
        self.assertIn("swapz_gc_relocate_one(ctx, victim, logical)", compact)
        self.assertIn("swapz_engine_read_page(&ctx->engine", relocate)
        self.assertIn("swapz_authority_validate_geometry(", ctor)
        self.assertLess(
            ctor.index("swapz_authority_validate_geometry("),
            ctor.index("ctx->gc_scores = kvmalloc_array"))
        self.assertLess(
            ctor.index("swapz_authority_validate_geometry("),
            ctor.index("ctx->map_chunks = kvmalloc_array"))
        self.assertIn("swapz_gc_flush(ctx)", compact)
        gc_flush = body("swapz_gc_flush")
        gc_raw = body("swapz_gc_move_raw")
        self.assertIn("finish_error = swapz_finish_raw(&ctx->authority", gc_raw)
        self.assertIn(
            "error = swapz_preserve_first_error(error, finish_error);", gc_raw)
        self.assertIn('"gc-raw-finalization"', gc_raw)
        self.assertIn("ctx->authority.in_flight", gc_raw)
        self.assertIn("ctx->authority.in_flight", gc_flush)
        self.assertIn("ctx->authority.batch_replaying", gc_flush)
        self.assertIn("ctx->authority.batch_pending", gc_flush)
        self.assertIn('"gc-engine-finalization"', gc_flush)
        self.assertIn("if (a->live_records[block])", compact)

    def test_discard_validates_entire_range_before_mutating(self):
        discard = body("swapz_discard")
        self.assertIn("swapz_prevalidate_discard_range(", discard)
        self.assertLess(discard.index("swapz_prevalidate_discard_range("),
                        discard.index("while (check_remaining)"))
        self.assertLess(discard.index("while (check_remaining)"),
                        discard.index("while (remaining)"))
        self.assertLess(discard.index("if (m->generation =="),
                        discard.index("swapz_discard_page(&ctx->authority"))
        self.assertIn("swapz_map_extent_bounds_valid(ctx, m)", discard)
        self.assertIn("ctx->live_records[start]--", discard)
        self.assertIn("ctx->live_records[m->start_block]++", discard)
        self.assertIn("for (restore_sector = sector;", discard)
        self.assertLess(discard.index("ctx->live_records[start]--"),
                        discard.index("ctx->live_records[m->start_block]++"))
        self.assertLess(discard.index("ctx->live_records[m->start_block]++"),
                        discard.index("swapz_discard_page(&ctx->authority"))
        self.assertNotIn("discard_epoch", DM)
        self.assertNotIn("discard_count", DM)
        self.assertNotIn("discard_serial", DM)
        authority_preflight = source_body(
            "swapz_prevalidate_discard_range", AUTH)
        authority_discard = source_body("swapz_discard_page", AUTH)
        for discard_path in (discard, authority_preflight, authority_discard):
            for forbidden in (
                    "swapz_lower_read", "swapz_engine_read_page",
                    "swapz_read_authoritative", "swapz_decompress",
                    "alloc_page", "kmalloc", "kzalloc", "kvcalloc"):
                self.assertNotIn(forbidden, discard_path)

    def test_discard_preflight_extent_bounds_exercises_production_c(self):
        """A corrupt later extent cannot partially discard an earlier page."""
        import subprocess
        import tempfile

        # Use the real Device Mapper function body, not a rewritten model.
        # Both failures must occur before the first authority mutation.
        self.assertIn("#define SWAPZ_SEGMENT_BLOCKS 256U",
                      (ROOT / "src/kernel/authority.h").read_text())
        source = r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
#include <errno.h>
typedef uint64_t sector_t;
typedef uint32_t swapz_u32;
typedef uint8_t swapz_u8;
#define SWAPZ_SECTORS 8U
#define SWAPZ_SEGMENT_BLOCKS 256U
#define PHYSICAL_BLOCKS 512U
struct swapz_map { swapz_u32 start_block, generation; unsigned extent_blocks, valid; };
struct swapz_authority { swapz_u32 open_segment; struct swapz_map *maps; };
#define swapz_map_at(a, logical) ((const struct swapz_map *)&(a)->maps[logical])
struct swapz_dm {
    swapz_u32 logical_pages, physical_blocks;
    struct swapz_map *maps;
    uint8_t *extent_classes;
    uint16_t *live_records;
    swapz_u32 *segment_mapped_pages;
    struct swapz_authority authority;
    unsigned discard_pages;
};
struct bio { struct { sector_t bi_sector; } bi_iter; sector_t sectors; };
static struct swapz_dm *current;
static unsigned discarded;
static sector_t bio_sectors(struct bio *bio) { return bio->sectors; }
static int swapz_prevalidate_discard_range(struct swapz_authority *authority,
                                           swapz_u32 first, swapz_u32 count) {
    swapz_u32 logical;
    assert(authority == &current->authority);
    for (logical = first; logical < first + count; ++logical) {
        const struct swapz_map *map = &current->maps[logical];
        if (map->valid &&
            !current->segment_mapped_pages[
                map->start_block / SWAPZ_SEGMENT_BLOCKS])
            return -EUCLEAN;
    }
    return 0;
}
static int swapz_discard_page(struct swapz_authority *authority, swapz_u32 logical) {
    struct swapz_map *map = &current->maps[logical];
    swapz_u32 segment = map->start_block / SWAPZ_SEGMENT_BLOCKS;
    assert(authority == &current->authority && map->valid);
    assert(current->live_records[map->start_block]);
    if (!current->segment_mapped_pages[segment])
        return -EUCLEAN;
    --current->live_records[map->start_block];
    --current->segment_mapped_pages[segment];
    map->valid = 0;
    ++map->generation;
    ++discarded;
    return 0;
}
static int swapz_retire_dead_segment(struct swapz_dm *ctx, swapz_u32 segment) {
    (void)ctx; (void)segment;
    assert(!"unexpected dead-segment retirement");
    return 0;
}
static bool swapz_map_extent_bounds_valid(const struct swapz_dm *ctx,
                                          const struct swapz_map *map) {
'''
        source += body("swapz_map_extent_bounds_valid")
        source += r'''
}
static int swapz_discard(struct swapz_dm *ctx, struct bio *bio) {
'''
        source += body("swapz_discard")
        source += r'''
}
static struct swapz_dm ctx;
static struct swapz_map maps[2];
static uint8_t classes[PHYSICAL_BLOCKS];
static uint16_t live[PHYSICAL_BLOCKS];
static swapz_u32 segments[PHYSICAL_BLOCKS / SWAPZ_SEGMENT_BLOCKS];
static void initialize(unsigned second_start, unsigned second_blocks) {
    memset(&ctx,0,sizeof(ctx)); memset(maps,0,sizeof(maps));
    memset(classes,0,sizeof(classes)); memset(live,0,sizeof(live));
    memset(segments,0,sizeof(segments));
    ctx.logical_pages=2; ctx.physical_blocks=PHYSICAL_BLOCKS;
    ctx.maps=ctx.authority.maps=maps; ctx.extent_classes=classes; ctx.live_records=live;
    ctx.segment_mapped_pages=segments; ctx.authority.open_segment=0;
    maps[0]=(struct swapz_map){ .start_block=0, .generation=1, .extent_blocks=1, .valid=1 };
    maps[1]=(struct swapz_map){ .start_block=second_start, .generation=1,
                               .extent_blocks=second_blocks, .valid=1 };
    classes[0]=1; live[0]=1; segments[0]++;
    classes[second_start]=second_blocks; live[second_start]=1;
    segments[second_start / SWAPZ_SEGMENT_BLOCKS]++;
    current=&ctx; discarded=0;
}
int main(void) {
    struct bio whole={.bi_iter.bi_sector=0, .sectors=2*SWAPZ_SECTORS};
    initialize(PHYSICAL_BLOCKS-1,4); /* Overruns physical capacity. */
    assert(swapz_discard(&ctx,&whole)==-EUCLEAN);
    assert(!discarded && !ctx.discard_pages && live[0]==1 &&
           live[PHYSICAL_BLOCKS-1]==1 && maps[0].valid && maps[1].valid &&
           maps[0].generation==1 && maps[1].generation==1);
    initialize(SWAPZ_SEGMENT_BLOCKS-1,2); /* Crosses segment boundary. */
    assert(swapz_discard(&ctx,&whole)==-EUCLEAN);
    assert(!discarded && !ctx.discard_pages && live[0]==1 &&
           live[SWAPZ_SEGMENT_BLOCKS-1]==1 && maps[0].valid && maps[1].valid &&
           maps[0].generation==1 && maps[1].generation==1);
    initialize(SWAPZ_SEGMENT_BLOCKS,1); /* Later authority sidecar is corrupt. */
    segments[1]=0;
    assert(swapz_discard(&ctx,&whole)==-EUCLEAN);
    assert(!discarded && !ctx.discard_pages && live[0]==1 &&
           live[SWAPZ_SEGMENT_BLOCKS]==1 && maps[0].valid && maps[1].valid &&
           maps[0].generation==1 && maps[1].generation==1);
    initialize(4,2); /* Valid two-page DISCARD still succeeds. */
    assert(swapz_discard(&ctx,&whole)==0);
    assert(discarded==2 && ctx.discard_pages==2 && !live[0] && !live[4]);
    assert(!maps[0].valid && !maps[1].valid &&
           maps[0].generation==2 && maps[1].generation==2);
    return 0;
}
'''
        with tempfile.TemporaryDirectory(prefix="swapz-discard-bounds-") as temp:
            path = Path(temp)
            (path / "probe.c").write_text(source)
            built = subprocess.run(
                ["cc", "-std=c11", "-O1", "-Wall", "-Wextra", "-Werror",
                 str(path / "probe.c"), "-o", str(path / "probe")],
                capture_output=True, text=True)
            self.assertEqual(built.returncode, 0, built.stderr)
            ran = subprocess.run([str(path / "probe")],
                                 capture_output=True, text=True)
            self.assertEqual(ran.returncode, 0, ran.stderr)

    def test_trim_passes_match_a_device_model(self):
        """Run the real TRIM code against a device that checks every command."""
        start = DM.index("static int swapz_retire_dead_segment(")
        end = DM.index("/* Private read-slot lower adapter.")
        source = TRIM_HARNESS_HEAD + DM[start:end] + TRIM_HARNESS_TESTS
        with tempfile.TemporaryDirectory(prefix="swapz-trim-") as temp:
            probe = Path(temp) / "probe"
            probe.with_suffix(".c").write_text(source)
            built = subprocess.run(
                ["cc", "-std=gnu11", "-O2", "-Wall", "-Wextra", "-Werror",
                 "-Wno-unused-parameter", "-fsanitize=address,undefined",
                 "-I", str(ROOT / "src/kernel"), str(probe) + ".c", "-o", str(probe)],
                capture_output=True, text=True, timeout=120)
            self.assertEqual(built.returncode, 0, built.stderr)
            ran = subprocess.run([str(probe)], capture_output=True, text=True,
                                 timeout=120)
            self.assertEqual(ran.returncode, 0, ran.stdout + ran.stderr)
            self.assertIn("PASS: TRIM", ran.stdout)

    def test_read_ahead_never_returns_stale_blocks(self):
        """Run the real cache against a device whose content keeps changing."""
        start = DM.index("struct swapz_readahead {")
        structure = DM[start:DM.index("};", DM.index("u64 released;", start)) + 3]
        drop = DM[DM.index("static void swapz_readahead_drop("):
                  DM.index("static void swapz_invalidate_read_caches(struct")]
        serve = DM[DM.index("static int swapz_readahead_find("):
                   DM.index("static int swapz_lower_read(")]
        source = (READAHEAD_HARNESS_HEAD.replace("@STRUCT@", structure) + drop + serve +
                  "static int swapz_lower_read(void *opaque, swapz_u32 block, "
                  "swapz_u8 blocks, swapz_u8 *destination)\n{" +
                  body("swapz_lower_read") + "}\n" + READAHEAD_HARNESS_TESTS)
        with tempfile.TemporaryDirectory(prefix="swapz-readahead-") as temp:
            probe = Path(temp) / "probe"
            probe.with_suffix(".c").write_text(source)
            built = subprocess.run(
                ["cc", "-std=gnu11", "-O2", "-Wall", "-Wextra", "-Werror",
                 "-Wno-unused-parameter", "-Wno-unused-function",
                 "-fsanitize=address,undefined",
                 "-I", str(ROOT / "src/kernel"), str(probe) + ".c", "-o", str(probe)],
                capture_output=True, text=True, timeout=120)
            self.assertEqual(built.returncode, 0, built.stderr)
            ran = subprocess.run([str(probe)], capture_output=True, text=True,
                                 timeout=300)
            self.assertEqual(ran.returncode, 0, ran.stdout + ran.stderr)
            self.assertIn("PASS: read-ahead model", ran.stdout)
        # Every change of lower blocks goes through the one invalidation.
        self.assertIn("swapz_readahead_drop_range(ctx, block, blocks)",
                      body("swapz_invalidate_read_caches_range"))
        for writer in ("swapz_lower", "swapz_submit_inflight_write",
                       "swapz_retire_dead_segment"):
            self.assertIn("swapz_invalidate_read_caches_range(", body(writer))

    def test_fua_acknowledged_only_after_flush(self):
        flush = body("swapz_flush_window")
        lower_extent = body("swapz_lower_write")
        lower_run = body("swapz_lower_write_run")
        raw = body("swapz_raw_write")
        accept = body("swapz_accept_write")

        # Packed FUA publication is gated inside the synchronous lower adapter,
        # and the target-wide callback flag exists only across that engine call.
        engine_call = flush.index(
            "error = swapz_engine_write_window_batched_read_cap")
        scope_set = flush.rfind(
            "ctx->prepublication_fua = needs_fua;", 0, engine_call)
        scope_clear = flush.index(
            "ctx->prepublication_fua = false;", engine_call)
        gc_after = flush.index(
            "error = swapz_gc_compact_one(ctx);", scope_clear)
        commit_update = flush.index("committed += succeeded;")
        terminal_guard = flush.index(
            "if (smp_load_acquire(&ctx->failed))", commit_update)
        capacity_retry = flush.index("if (error == -ENOSPC)", commit_update)
        compact_process = re.sub(r"\s+", " ", body("swapz_process"))
        self.assertGreaterEqual(scope_set, 0)
        self.assertLess(scope_set, engine_call)
        self.assertLess(engine_call, scope_clear)
        self.assertLess(scope_clear, gc_after)
        self.assertLess(terminal_guard, capacity_retry)
        self.assertGreaterEqual(
            compact_process.count(
                "op == REQ_OP_READ && error == -ENOSPC && "
                "!smp_load_acquire(&ctx->failed)"),
            2)
        self.assertIn("!needs_fua && ctx->engine.bulk_enabled", flush)

        for lower in (lower_extent, lower_run):
            gate = lower.index("swapz_write_flush_before_publish(")
            self.assertLess(gate, lower.index("*completed = blocks;"))

        # Standalone RAW applies FUA only after any ENOSPC/GC recovery and
        # clears the gate before authority publication or another operation.
        raw_set = raw.index(
            "ctx->prepublication_fua = !!(bio->bi_opf & REQ_FUA);")
        raw_write = raw.index("error = swapz_lower_write(", raw_set)
        raw_clear = raw.index("ctx->prepublication_fua = false;", raw_write)
        raw_publish = raw.index("finish_error = swapz_finish_raw(", raw_clear)
        raw_precedence = raw.index(
            "error = swapz_preserve_first_error(error, finish_error);",
            raw_publish)
        self.assertLess(raw_set, raw_write)
        self.assertLess(raw_write, raw_clear)
        self.assertLess(raw_clear, raw_publish)
        self.assertLess(raw_publish, raw_precedence)

        # Zero elision has no lower data write; its required FUA must still
        # succeed before discard_page advances the logical generation.
        zero_flush = accept.index("error = swapz_issue_flush(ctx);")
        zero_publish = accept.index(
            "error = swapz_discard_page(&ctx->authority, logical);")
        self.assertLess(zero_flush, zero_publish)

        # The former post-publication flush is intentionally gone.
        self.assertNotIn("error = swapz_issue_flush(ctx);", flush)
        self.assertIn("if (error && needs_fua &&", flush)
        self.assertIn("(!recoverable_gc_error || committed)", flush)
        self.assertIn("swapz_fail(ctx, error)", flush)
        self.assertNotIn("DM_MAPIO_KILL; /* Until FUA", body("swapz_map"))

    def test_first_io_error_survives_secondary_finalization_failures(self):
        complete = source_body("swapz_engine_complete_batched_run", ENGINE)
        flush = body("swapz_flush_window")
        self.assertEqual(
            complete.count(
                "return swapz_preserve_first_error(error, cleanup);"), 2)
        self.assertNotIn("return cleanup ? cleanup : error;", complete)
        self.assertIn(
            "error = swapz_preserve_first_error(older_error,",
            flush)
        self.assertNotIn("error = cleanup ? cleanup : older_error;", flush)

    def test_valid_empty_flush_protocol_and_failure_accounting(self):
        # REQ_OP_FLUSH as a BIO is rejected in Linux blk-core itself.
        # The supported upper-bio encoding is zero sector WRITE|PREFLUSH.
        admitted = body("swapz_map")
        process = body("swapz_process")
        lower = body("swapz_issue_flush")
        raw = body("swapz_accept_write")
        drain = body("swapz_drain")
        self.assertIn("REQ_OP_WRITE && !count", admitted)
        self.assertIn("bio->bi_opf & REQ_PREFLUSH", admitted)
        self.assertNotIn("bio_op(bio) != REQ_OP_FLUSH", admitted)
        self.assertNotIn("case REQ_OP_FLUSH:", process)
        self.assertIn("if (bio->bi_opf & REQ_PREFLUSH)", process)
        self.assertIn("swapz_issue_flush(ctx)", process)
        self.assertIn("swapz_issue_flush(ctx)", raw)
        self.assertIn("swapz_issue_flush(ctx)", drain)
        self.assertIn("swapz_flush_accounted(&ctx->flush_meter", lower)
        self.assertIn('swapz_fail_at(ctx, error, "flush"', lower)
        self.assertIn('"durability-fence"', lower)
        status = status_format_sequence()
        self.assertIn("flush_calls=%llu flush_ok=%llu flush_err=%llu", status)
        self.assertIn("flush_injected=%llu flush_fault_nth=%u", status)
        self.assertIn("flush_fail_nth > 64U", body("swapz_ctr"))
        self.assertIn("flush_meter.fail_nth = flush_fail_nth", body("swapz_ctr"))

    def test_owned_nullblk_codec_fault_covers_all_compression_owners(self):
        ctor = body("swapz_ctr")
        submitter = body("swapz_submitter_prepare_payload")
        background = body("swapz_preparation_worker")
        ordered = body("swapz_accept_write")
        injector = body("swapz_maybe_inject_codec_fault")
        status = body("swapz_status")
        deploy = (ROOT / "tests/tools/deploy-nullblk.sh").read_text()

        for owner in ("SWAPZ_CODEC_FAULT_SUBMITTER",
                      "SWAPZ_CODEC_FAULT_BACKGROUND",
                      "SWAPZ_CODEC_FAULT_INLINE"):
            self.assertIn(owner, DM)
        self.assertIn("ctx->codec_fault_owner != (u32)owner", injector)
        self.assertIn("atomic64_inc(&ctx->codec_fault_calls)", injector)
        self.assertIn("atomic_cmpxchg(&ctx->codec_fault_injected, 0, 1)",
                      injector)
        self.assertIn("return -EIO", injector)

        submitter_fault = submitter.index("swapz_maybe_inject_codec_fault(")
        self.assertLess(submitter_fault,
                        submitter.index("swapz_compress_prepared_page("))
        self.assertIn("SWAPZ_CODEC_FAULT_SUBMITTER", submitter)

        background_fault = background.index("swapz_maybe_inject_codec_fault(")
        self.assertLess(background_fault,
                        background.index("swapz_compress_prepared_page("))
        self.assertIn("SWAPZ_CODEC_FAULT_BACKGROUND", background)

        inline_fault = ordered.index("swapz_maybe_inject_codec_fault(")
        self.assertLess(inline_fault, ordered.index("swapz_compress_page("))
        self.assertIn("SWAPZ_CODEC_FAULT_INLINE", ordered)
        self.assertLess(inline_fault, ordered.index("if (unlikely(length < 0))"))
        self.assertIn("swapz_fail(ctx, length)", ordered)

        self.assertIn("argc < 1 || argc > 11", ctor)
        self.assertIn("codec_fault_owner > SWAPZ_CODEC_FAULT_INLINE", ctor)
        self.assertIn("ctx->codec_fault_owner = codec_fault_owner", ctor)
        self.assertIn("flush_fail_nth || write_fail_nth || codec_fault_owner",
                      ctor)
        self.assertIn("read_fail_nth", ctor)
        self.assertIn("codec_fault_owner=%u codec_fault_calls=%lld "
                      "codec_fault_injected=%d", status)

        self.assertIn("START_LOADED_CODEC_ERROR_PATHS", deploy)
        self.assertIn("PASS_LOADED_CODEC_ERROR_PATHS=", deploy)
        self.assertIn("run_codec_fault_direct_case 3 inline async_prepare=0",
                      deploy)
        self.assertIn(
            "run_codec_fault_direct_case 1 submitter async_prepare=1 "
            "submitter_prepare=1", deploy)
        self.assertIn(
            'insmod "$MODULE" async_prepare=1 submitter_prepare=0', deploy)
        self.assertIn(
            '--table "0 32768 swapz $LOWER 0 64 0 2 0 1 0 2 2"', deploy)
        self.assertIn(
            'after[4] == before[4] && after[6] == before[6]', deploy)

    def test_serialized_completed_lower_write_wall_wait_buckets(self):
        lower = body("swapz_lower")
        status = body("swapz_status")
        self.assertIn("elapsed_ns = swapz_elapsed_ns(section_start", lower)
        self.assertIn("ctx->lower_write_wall_ns += elapsed_ns", lower)
        self.assertIn("ctx->write_wait_le_1ms++", lower)
        self.assertIn("ctx->write_wait_1_to_4ms++", lower)
        self.assertIn("ctx->write_wait_gt_4ms++", lower)
        self.assertLess(lower.index("if (error || bitmap)"),
                        lower.index("ctx->write_wait_le_1ms++"))
        self.assertIn("write_wait_le1ms=%llu write_wait_1to4ms=%llu", status)
        self.assertIn("write_wait_gt4ms=%llu", status)

    def test_owned_nullblk_read_fault_node_publication_is_owned_and_fail_closed(self):
        """Execute isolated shell node-publication logic without any devices."""
        deploy = (ROOT / "tests/tools/deploy-nullblk.sh").read_text()
        function_body = deploy.split(
            "swapz_publish_read_fault_node() {", 1)[1].split("\n}\n", 1)[0]
        function_text = ("swapz_publish_read_fault_node() {" + function_body +
                         "\n}\n").replace(
            'local mapper_node="/dev/mapper/$DMNAME"',
            'local mapper_node="$TEST_MAPPER_NODE"')
        self.assertIn('dmsetup mknodes "$DMNAME"', function_text)
        self.assertIn("swapz_verify_owned_dm_node", function_text)
        fixture = (
            "set -eu\n"
            'DMNAME=swapz-demo-fixture\n'
            'TEST_MAPPER_NODE="$1"\n'
            'TRACE="$2"\n'
            'fail() { printf "FAIL:%s\\n" "$*" >&2; exit 1; }\n'
            'udevadm() { printf "settle:%s\\n" "$*" >> "$TRACE"; }\n'
            'dmsetup() { printf "mknodes:%s\\n" "$*" >> "$TRACE"; '
            'if [[ "${FAIL_MKNODES:-0}" == 1 ]]; then return 1; fi; }\n'
            'swapz_verify_owned_dm_node() { '
            'printf "verified\\n" >> "$TRACE"; }\n'
            + function_text + "swapz_publish_read_fault_node\n"
        )
        with tempfile.TemporaryDirectory() as directory:
            node = Path(directory) / "mapper-node"
            trace = Path(directory) / "trace"
            def run_fixture(*, fail_mknodes=False):
                return subprocess.run(
                    ["bash", "-c", fixture, "read-fault-node-fixture",
                     str(node), str(trace)],
                    text=True, capture_output=True, check=False,
                    env={"PATH": "/usr/bin:/bin",
                         "FAIL_MKNODES": "1" if fail_mknodes else "0"})
            missing = run_fixture()
            self.assertEqual(missing.returncode, 0, missing.stderr)
            self.assertEqual(trace.read_text().splitlines(),
                             ["settle:settle --timeout=10",
                              "mknodes:mknodes swapz-demo-fixture", "verified"])
            trace.unlink()
            failed_command = run_fixture(fail_mknodes=True)
            self.assertNotEqual(failed_command.returncode, 0)
            self.assertIn("cannot publish owned READ-fault mapper node",
                          failed_command.stderr)
            self.assertNotIn("verified", trace.read_text())
            trace.unlink()
            node.write_text("not a block node")
            occupied = run_fixture()
            self.assertNotEqual(occupied.returncode, 0)
            self.assertIn("occupied by an unexpected node", occupied.stderr)
            self.assertEqual(trace.read_text().splitlines(),
                             ["settle:settle --timeout=10"])

    def test_owned_nullblk_lower_read_fault_is_pre_submission_and_counted(self):
        ctor = body("swapz_ctr")
        injector = body("swapz_maybe_inject_read_fault")
        lower = body("swapz_lower")
        parallel = body("swapz_parallel_lower_read")
        async_range = body("swapz_submit_read_slot_range")
        status = body("swapz_status")
        deploy = (ROOT / "tests/tools/deploy-nullblk.sh").read_text()

        self.assertIn("argc < 1 || argc > 11", ctor)
        self.assertIn("read_fail_nth > 65535U", ctor)
        self.assertIn("ctx->read_fault_nth = read_fail_nth", ctor)
        self.assertIn("read_fail_nth", ctor)
        self.assertIn("atomic64_inc_return(&ctx->read_fault_calls)", injector)
        self.assertIn("atomic_cmpxchg(&ctx->read_fault_injected, 0, 1)",
                      injector)
        self.assertIn("return -EIO", injector)

        for read_path in (lower, parallel, async_range):
            fault = read_path.index("swapz_maybe_inject_read_fault(")
            self.assertLess(fault, read_path.index("swapz_dm_io(&req"))
        self.assertLess(
            lower.index("swapz_maybe_inject_read_fault("),
            lower.index("ctx->lower_read_submitted_reqs++"))
        self.assertLess(
            parallel.index("swapz_maybe_inject_read_fault("),
            parallel.index("slot->lower_read_submitted_reqs++"))
        self.assertLess(
            async_range.index("swapz_maybe_inject_read_fault("),
            async_range.index("slot->lower_read_submitted_reqs++"))

        self.assertIn("read_fault_nth=%u", status)
        self.assertIn("read_fault_calls=%lld read_fault_injected=%d", status)
        self.assertIn("START_LOADED_SYNTHETIC_READ_FAULT", deploy)
        # Suppress udev's asynchronous signature reads only on the isolated
        # synthetic READ-fault mapper; this preserves the one-shot oracle.
        read_fault_phase = deploy.split(
            'note "START_LOADED_SYNTHETIC_READ_FAULT"', 1)[1].split(
            'note "START_LOADED_RETAINED_FLUSH_FAULT"', 1)[0]
        self.assertIn(
            'dmsetup --noudevrules create "$DMNAME" --uuid "$UUID"'
            ' --addnodeoncreate',
            read_fault_phase)
        # Both switches must stay scoped to the disposable fault mapping.
        self.assertEqual(deploy.count("dmsetup --noudevrules create"), 1)
        self.assertEqual(deploy.count("--addnodeoncreate"), 2)
        self.assertLess(read_fault_phase.index("--addnodeoncreate"),
                        read_fault_phase.index("swapz_publish_read_fault_node"))
        self.assertIn("swapz_publish_read_fault_node", read_fault_phase)
        self.assertIn('dmsetup mknodes "$DMNAME"', deploy)
        self.assertIn("swapz_verify_owned_dm_node", deploy)
        self.assertIn("READ-fault fired before verification READ",
                      read_fault_phase)
        self.assertIn("PASS_LOADED_SYNTHETIC_READ_FAULT=", deploy)
        self.assertIn('--write-page "$read_fault_seed_page" 73', deploy)
        self.assertIn('"$READ_PROBE" "/dev/mapper/$DMNAME" "$read_fault_seed_page"', deploy)
        self.assertIn('"PASS_LOADED_SYNTHETIC_READ_FAULT=page:$read_fault_seed_page', deploy)
        self.assertIn('READ_FAULT_SEED calls:$read_fault_seed_calls', deploy)
        # A premature READ must still fail the test, with bounded telemetry
        # attributed automatically by the top-level qualification reporter.
        self.assertIn(
            'fail "READ-fault fired before verification READ; '
            'calls=$read_fault_seed_calls inj=$read_fault_seed_injected '
            'fail=$read_fault_seed_failed logical=$read_fault_seed_logical '
            'sub=$read_fault_seed_submitted phys=$read_fault_seed_physical '
            'lower=$read_fault_seed_lower_reqs:$read_fault_seed_lower_sectors"',
            deploy)
        self.assertIn('logical:$read_fault_seed_logical', deploy)
        self.assertIn('submitted:$read_fault_seed_submitted', deploy)
        self.assertIn('physical:$read_fault_seed_physical', deploy)
        self.assertIn('lower:req$read_fault_seed_lower_reqs', deploy)
        self.assertIn(
            '--table "0 32768 swapz $LOWER 0 64 0 2 0 1 0 2 0 1"', deploy)
        self.assertIn(
            'read_fault_lower_after[2] == read_fault_lower_before[2]', deploy)
        self.assertIn(
            'read_fault_submitted_delta == 0', deploy)
        self.assertIn('READ_PROBE="$ROOT/build/tests/direct-read-probe"', deploy)
        self.assertIn('"$READ_PROBE" "/dev/mapper/$DMNAME"', deploy)
        self.assertIn("read_fault_probe_rc", deploy)
        read_probe = (ROOT / "tests/tools/direct-read-probe.c").read_text()
        self.assertIn("O_RDONLY | O_DIRECT | O_CLOEXEC", read_probe)
        self.assertIn("pread(fd, buffer, PROBE_BYTES, offset)", read_probe)
        self.assertIn("page > (unsigned long long)LLONG_MAX / PROBE_BYTES",
                      read_probe)
        self.assertIn('!strcmp(argv[2], "--write-page")',
                      (ROOT / "tests/tools/device-roundtrip.c").read_text())
        self.assertIn('!strcmp(argv[2], "--verify-page")',
                      (ROOT / "tests/tools/device-roundtrip.c").read_text())
        self.assertIn("read_ret == -1 && read_errno == EIO", read_probe)
        self.assertIn("DIRECT_READ_PROBE", read_probe)
        mk = (ROOT / "Makefile").read_text()
        self.assertIn(
            "build/tests/direct-read-probe: tests/tools/direct-read-probe.c Makefile",
            mk)
        device_roundtrip_rule = mk.split(
            "build/tests/device-roundtrip:", 1)[1].split("\n", 1)[0]
        self.assertIn("build/tests/direct-read-probe", device_roundtrip_rule)

    def test_owned_nullblk_lower_write_fault_is_pre_submission_and_counted(self):
        # This tests fail-closed propagation through the actual dm_io adapter.
        # It cannot model a device-originated partial/torn write.
        ctor = body("swapz_ctr")
        lower = body("swapz_lower")
        status = body("swapz_status")
        self.assertIn('disk_name, "nullb", 5', ctor)
        self.assertIn("argc < 1 || argc > 11", ctor)
        self.assertIn("write_fail_nth > 65535U", ctor)
        self.assertIn("ctx->write_fault_nth = write_fail_nth", ctor)
        self.assertIn("op == REQ_OP_WRITE", lower)
        self.assertIn("++ctx->write_fault_calls == ctx->write_fault_nth", lower)
        self.assertIn("ctx->write_fault_injected++", lower)
        self.assertIn("return -EIO", lower)
        self.assertLess(lower.index("ctx->write_fault_injected++"),
                        lower.index("ctx->lower_write_submitted_reqs++"))
        self.assertLess(lower.index("ctx->write_fault_injected++"),
                        lower.index("error = swapz_dm_io(&req"))
        self.assertIn("swapz_lower(ctx, REQ_OP_WRITE", body("swapz_lower_write"))
        self.assertIn("swapz_lower(ctx, REQ_OP_WRITE", body("swapz_lower_write_run"))
        async_submit = body("swapz_submit_inflight_write")
        self.assertIn("++ctx->write_fault_calls == ctx->write_fault_nth", async_submit)
        self.assertIn("ctx->write_fault_injected++", async_submit)
        self.assertIn("write_fault_nth=%u write_fault_calls=%llu "
                      "write_fault_injected=%llu", status)
        self.assertIn("ctx->engine.bulk_enabled, ctx->write_fault_nth", status)

    def test_failed_target_cannot_complete_new_upper_write_success(self):
        complete = body("swapz_complete")
        status = body("swapz_status")
        self.assertIn("if (!error && ctx && smp_load_acquire(&ctx->failed))", complete)
        self.assertIn("error = READ_ONCE(ctx->last_error)", complete)
        self.assertIn("error = -EIO", complete)
        self.assertIn("bio->bi_status = errno_to_blk_status(error)", complete)
        self.assertIn("atomic64_inc(&ctx->upper_write_completed_err)", complete)
        self.assertIn("atomic64_inc(&ctx->upper_write_completed_ok)", complete)
        self.assertLess(complete.index("atomic64_inc(&ctx->upper_write_completed_err)"),
                        complete.index("bio_endio(bio)"))
        self.assertIn("upper_write_completed_ok=%llu upper_write_completed_err=%llu",
                      status)
        deploy = (ROOT / "tests/tools/deploy-nullblk.sh").read_text()
        self.assertIn('status_u64 "$write_fault_status_after" upper_write_completed_ok',
                      deploy)
        self.assertIn('status_u64 "$write_fault_status_after" upper_write_completed_err',
                      deploy)
        self.assertIn('status_u64 "$write_fault_unexpected_status" upper_write_completed_err',
                      deploy)

    def test_dm_clone_endio_retains_injected_write_error(self):
        endio = body("swapz_end_io")
        status = body("swapz_status")
        self.assertIn("blk_status_t *error", DM)
        self.assertIn("if (*error)", endio)
        self.assertIn("atomic64_inc(&ctx->endio_write_seen_err)", endio)
        self.assertIn("if (!*error && smp_load_acquire(&ctx->failed))", endio)
        self.assertIn("*error = errno_to_blk_status(failure ? failure : -EIO)", endio)
        self.assertIn("atomic64_inc(&ctx->endio_write_forced_err)", endio)
        self.assertIn("return DM_ENDIO_DONE", endio)
        self.assertIn(".end_io = swapz_end_io", DM)
        self.assertIn("endio_write_seen_ok=%llu endio_write_seen_err=%llu", status)
        self.assertIn("endio_write_forced_err=%llu", status)
        deploy = (ROOT / "tests/tools/deploy-nullblk.sh").read_text()
        self.assertIn('status_u64 "$write_fault_unexpected_status" endio_write_seen_err',
                      deploy)
        self.assertIn('status_u64 "$write_fault_status_after" endio_write_seen_err',
                      deploy)

    def test_retained_write_fault_uses_exact_direct_syscall_oracle(self):
        mk = (ROOT / "Makefile").read_text()
        deploy = (ROOT / "tests/tools/deploy-nullblk.sh").read_text()
        probe = (ROOT / "tests/tools/direct-write-probe.c").read_text()
        self.assertIn("build/tests/direct-write-probe", mk)
        self.assertIn(
            "build/tests/device-roundtrip: tests/tools/device-roundtrip.c Makefile "
            "build/tests/direct-write-probe", mk)
        self.assertIn('WRITE_PROBE="$ROOT/build/tests/direct-write-probe"', deploy)
        self.assertIn('"$WRITE_PROBE" "/dev/mapper/$DMNAME"', deploy)
        self.assertIn("write_fault_probe_rc", deploy)
        self.assertIn("did not observe EIO", deploy)
        write_fault = deploy.split("START_LOADED_RETAINED_WRITE_FAULT", 1)[1].split(
            "START_LOADED_RETAINED_FLUSH_FAULT", 1)[0]
        self.assertIn('"$WRITE_PROBE" "/dev/mapper/$DMNAME"', write_fault)
        self.assertNotIn("dd if=/dev/urandom", write_fault)
        self.assertIn("O_DIRECT", probe)
        self.assertIn("posix_memalign", probe)
        self.assertIn("pwrite(fd, buffer, PROBE_BYTES, 0)", probe)
        self.assertIn("write_errno == EIO", probe)
        self.assertIn("DIRECT_WRITE_PROBE", probe)
        self.assertIn("write_ret=%zd write_errno=%d", probe)

    def test_immutable_io_run_split_preserves_publication_gate(self):
        engine_h = (ROOT / "src/kernel/engine.h").read_text()
        engine = (ROOT / "src/kernel/engine.c").read_text()
        prepare = source_body("swapz_engine_prepare_batched_run", engine)
        complete = source_body("swapz_engine_complete_batched_run", engine)
        self.assertIn("struct swapz_io_run", engine_h)
        self.assertIn("swapz_u8 *bytes", engine_h)
        self.assertIn("struct swapz_tx *txs", engine_h)
        self.assertIn("swapz_batch_pause_run(e->authority, tx, raw)", prepare)
        self.assertNotIn("e->io.write_run(", prepare)
        self.assertIn("swapz_batch_resume(e->authority, tx)", complete)
        self.assertIn("swapz_finish(", complete)
        self.assertIn("swapz_finish_raw(", complete)
        self.assertIn("swapz_bulk_abort(e, run, 0)", complete)
        self.assertLess(complete.index("swapz_batch_resume"),
                        complete.index("swapz_finish("))

    def test_bounded_lower_run_aggregation_preserves_commit_gate(self):
        engine = (ROOT / "src/kernel/engine.c").read_text()
        authority = (ROOT / "src/kernel/authority.c").read_text()
        writer = source_body("swapz_engine_write_window_batched_read_cap", engine)
        prepare = source_body("swapz_engine_prepare_batched_run", engine)
        complete = source_body("swapz_engine_complete_batched_run", engine)
        pause = source_body("swapz_batch_pause_representation", authority)
        resume = source_body("swapz_batch_resume", authority)
        self.assertIn("SWAPZ_BULK_BLOCKS 64U",
                      (ROOT / "src/kernel/engine.h").read_text())
        self.assertIn("swapz_engine_write_window_batched_read_cap(&ctx->engine", DM)
        self.assertIn("ctx->engine.io.write_run = swapz_lower_write_run", DM)
        self.assertIn("swapz_batch_pause_run(e->authority, tx, raw)", prepare)
        self.assertIn("swapz_engine_prepare_batched_run(", writer)
        planner = source_body("swapz_engine_plan_bounded_policy", engine)
        self.assertIn("swapz_u32 alignment_cursor", engine)
        self.assertIn("candidate_objective != objectives[position]", planner)
        self.assertIn("hole == best_hole && blocks > chosen_class", planner)
        self.assertIn("e->authority->next_block", prepare)
        self.assertIn("swapz_batch_resume(e->authority, tx)", complete)
        self.assertLess(writer.index("e->io.write_run"),
                        writer.index("swapz_engine_complete_batched_run"))
        self.assertLess(complete.index("swapz_batch_resume(e->authority, tx)"),
                        complete.index("swapz_finish("))
        self.assertIn("swapz_bulk_abort(e, run, 0)", complete)
        self.assertIn("a->batch_raw[snapshot_index] = raw", pause)
        self.assertIn(
            "a->batch_raw[snapshot_index] != raw_entries[index]",
            authority)
        self.assertIn("a->batch_pending++", pause)
        self.assertIn("a->batch_replaying = 1", resume)
        self.assertIn("ctx->engine.bulk_writes", body("swapz_status"))
        self.assertIn("bulk_mode=%u", body("swapz_status"))
        ctor = body("swapz_ctr")
        self.assertIn("lower_bulk = 1", ctor)
        self.assertIn("lower_bulk > 2U", ctor)
        self.assertIn("ctx->engine.bulk_enabled = lower_bulk", ctor)
        self.assertIn("e->bulk_enabled == 1", prepare)
        self.assertIn("placed = e->authority->next_block;", prepare)
        self.assertIn("(e->bulk_enabled == 1 && placed != run_end)", prepare)
        self.assertIn("tx->start_block != run_start + run_blocks", prepare)
        self.assertNotIn("e->run_splits_by_hole++", prepare)
        self.assertIn("swapz_stage_batch_unique(e->authority", prepare)
        self.assertIn("batch_hashes", authority)
        self.assertIn("batch_stage_allowed", authority)
        self.assertIn("a->batch_pending", source_body("swapz_gc_commit_rotation", authority))

    def test_partial_extent_read_cache_tracks_only_successful_blocks(self):
        engine_h = (ROOT / "src/kernel/engine.h").read_text()
        engine = (ROOT / "src/kernel/engine.c").read_text()
        read = source_body("swapz_engine_read_page", engine)
        invalidate = source_body("swapz_engine_invalidate_read_cache", engine)
        process = body("swapz_process")
        lower = body("swapz_lower")
        submit = body("swapz_submit_inflight_write")
        self.assertIn("read_cached_block_mask", engine_h)
        self.assertIn("read_extent_cache", engine_h)
        self.assertIn("engine->read_cached_block_mask = 0", invalidate)
        self.assertIn("read_extent_lru_valid", invalidate)
        self.assertIn("cached_mask = cached_extent ?", read)
        self.assertIn("cached_block_zero = !!(cached_mask & 1U)", read)
        self.assertIn("cached_mask |= 1U", read)
        self.assertIn("payload_first = observed.payload_offset >>", read)
        self.assertIn("while (start <= last && (cached_mask & (1U << start)))",
                      read)
        self.assertIn("while (start <= last && (cached_mask & (1U << last)))",
                      read)
        payload_read = read.index("engine->io.read_blocks",
                                  read.index("if (last >= start)"))
        residency_gate = read.index(
            "if (!single_block_read_mode)", payload_read)
        self.assertLess(payload_read, residency_gate)
        self.assertIn("cached_mask |= (swapz_u8)(1U << block)",
                      read[residency_gate:residency_gate + 300])
        self.assertLess(residency_gate,
                        read.index("cached_mask |=", residency_gate))
        # The one-block policy must not promote raw lower bytes into cache.
        self.assertIn("reusable_mask = single_block_read_mode ?",
                      read)
        self.assertIn("0U : cached_mask", read)
        self.assertIn("engine->read_cached_block_mask = reusable_mask", read)
        self.assertIn("engine->read_cached_full = reusable_mask ==", read)
        self.assertIn("!engine->read_coalesced_block_mask", read)
        self.assertIn("lru_commit_mask = reusable_mask &", read)
        self.assertIn("swapz_read_extent_lru_commit(", read)
        # RAM-only WRITE admission must not throw away validated residency.
        # Physical WRITE submission remains the mutation boundary.
        self.assertNotIn("op != REQ_OP_READ", process)
        self.assertIn("op == REQ_OP_DISCARD", process)
        self.assertIn(
            "op == REQ_OP_WRITE && ctx->invalidate_cache_on_write_admit",
            process)
        self.assertIn("REQ_PREFLUSH | REQ_FUA", process)
        self.assertIn("swapz_invalidate_read_caches_range(ctx,", lower)
        self.assertIn("swapz_invalidate_read_caches_range(ctx,", submit)

    def test_authority_snapshot_copies_only_active_transaction_prefix(self):
        authority = (ROOT / "src/kernel/authority.c").read_text()
        stage = source_body("swapz_stage_policy", authority)
        pause = source_body("swapz_batch_pause_representation", authority)
        resume = source_body("swapz_batch_resume", authority)
        forget = source_body("swapz_forget_active", authority)

        self.assertIn("swapz_tx_active_bytes", authority)
        # Keep the caller-visible handle fully initialized; only the private
        # authoritative snapshot is copied and cleared by active prefix.
        self.assertIn("memset(out, 0, sizeof(*out))", stage)
        self.assertIn("memcpy(&a->active_tx, out, swapz_tx_active_bytes(count))",
                      stage)
        self.assertNotIn("a->active_tx = *out", stage)
        self.assertIn(
            "memset(&a->active_tx, 0, swapz_tx_active_bytes(a->active_count))",
            pause)
        self.assertIn(
            "memcpy(&a->active_tx, tx, swapz_tx_active_bytes(tx->count))",
            resume)
        self.assertNotIn("a->active_tx = *tx", resume)
        self.assertIn(
            "memset(&a->active_tx, 0, swapz_tx_active_bytes(a->active_count))",
            forget)


    def test_mixed_raw_lower_run_preserves_authority_and_barriers(self):
        engine = (ROOT / "src/kernel/engine.c").read_text()
        writer = source_body("swapz_engine_write_window_batched_read_cap", engine)
        prepare = source_body("swapz_engine_prepare_batched_run", engine)
        engine_complete = source_body("swapz_engine_complete_batched_run", engine)
        accept = body("swapz_accept_write")
        dm_complete = body("swapz_flush_window")
        process = body("swapz_process")
        self.assertIn("!ctx->engine.verify_after_write", accept)
        self.assertIn("ctx->engine.bulk_enabled", accept)
        self.assertIn("ctx->batch_count++", accept)
        self.assertIn(".raw = 1", accept)
        self.assertIn("ctx->batch[index].raw", body("swapz_order_window"))
        self.assertIn("swapz_batch_pause_run(e->authority, tx, raw)", prepare)
        self.assertIn("run->raw[staged] = raw", prepare)
        self.assertIn("run->raw, run->extent_count", engine_complete)
        self.assertIn("swapz_finish_raw(", engine_complete)
        self.assertLess(writer.index("e->io.write_run"),
                        writer.index("swapz_engine_complete_batched_run"))
        self.assertIn("ctx->planned[index].raw", dm_complete)
        self.assertIn("bulk_mixed_io=%u", body("swapz_status"))
        self.assertIn("bulk_raw_only_io=%u", body("swapz_status"))
        self.assertIn("bulk_raw_entries=%u", body("swapz_status"))
        lower_run = body("swapz_lower_write_run")
        self.assertIn("swapz_write_flush_before_publish(", lower_run)
        self.assertLess(
            lower_run.index("swapz_write_flush_before_publish("),
            lower_run.index("*completed = blocks;"))
        self.assertIn("!needs_fua && ctx->engine.bulk_enabled", dm_complete)
        self.assertIn("swapz_flush_window(ctx)", process)
        self.assertIn("REQ_PREFLUSH", process)
        self.assertIn("swapz_raw_write(ctx, bio, logical)", accept)

    def test_gc_refuses_any_unpublished_lower_group(self):
        compact = body("swapz_gc_compact_one_inner")
        self.assertIn("a->batch_pending", compact)
        self.assertIn("a->batch_replaying", compact)
        self.assertLess(compact.index("a->batch_pending"),
                        compact.index("swapz_gc_choose_victim(ctx, &victim)"))
        drain = body("swapz_drain")
        self.assertIn("ctx->authority.batch_pending", drain)
        self.assertIn("ctx->authority.in_flight", drain)

    def test_gc_lower_write_eio_retry_is_limited_to_owned_recovery(self):
        policy = (ROOT / "src/kernel/gc-recovery-policy.h").read_text()
        lower = body("swapz_lower")
        compact = body("swapz_gc_compact_one")
        accept_write = body("swapz_accept_write")
        process = body("swapz_process")

        self.assertIn(
            "return recovery_active && is_write && is_eio;", policy)
        normalized_policy = re.sub(r"\s+", " ", policy)
        self.assertIn(
            "return !target_failed && "
            "swapz_gc_recovery_retryable_lower_write_error( "
            "recovery_active, 1, is_eio);",
            normalized_policy)
        injected = lower[lower.index(
            "if (op == REQ_OP_WRITE && ctx->write_fault_nth"):lower.index(
                "if (op == REQ_OP_READ)")]
        self.assertIn(
            "swapz_gc_recovery_retryable_lower_write_error( "
            "ctx->gc_recovery.active, true, true)",
            re.sub(r"\s+", " ", injected))
        self.assertIn("swapz_fail_at(ctx, -EIO", injected)

        completion_start = lower.index("if (error || bitmap)")
        completion = lower[completion_start:]
        normalized_completion = re.sub(r"\s+", " ", completion)
        self.assertIn("lower_error == -EIO", normalized_completion)
        self.assertIn(
            "if (!swapz_gc_recovery_retryable_lower_write_error(",
            normalized_completion)
        self.assertIn("swapz_fail_at(ctx, lower_error", completion)
        self.assertIn("error != -EIO && error != -ENOSPC", compact)
        self.assertIn("ctx->gc_recovery.active)", compact)

        zero_write = accept_write[
            accept_write.index("if (length > 0 && length <= 64"):
            accept_write.index("if (length <= 0 && bulk_raw_eligible)")]
        standalone_raw = accept_write[
            accept_write.index("if (length <= 0) {"):
            accept_write.index("/* batch_bytes now owns")]
        write_case = process[
            process.index("case REQ_OP_WRITE:"):
            process.index("case REQ_OP_READ:")]
        for propagated_owner in (zero_write, standalone_raw, write_case):
            normalized_owner = re.sub(r"\s+", " ", propagated_owner)
            self.assertIn(
                "swapz_gc_recovery_retryable_propagated_write_error( "
                "ctx->gc_recovery.active, "
                "smp_load_acquire(&ctx->failed), error == -EIO)",
                normalized_owner)

    def test_gc_production_uses_exact_segment_mapping_counts(self):
        authority = (ROOT / "src/kernel/authority.c").read_text()
        finish = source_body("swapz_finish", authority)
        raw = source_body("swapz_finish_raw", authority)
        single = source_body("swapz_finish_single", authority)
        discard = source_body("swapz_discard_page", authority)
        dead = source_body("swapz_pick_dead_segment", authority)
        eligible = source_body("swapz_dead_segment_eligible", authority)
        claim = source_body("swapz_claim_dead_segment", authority)
        proof = source_body("swapz_prove_dead_segment", authority)
        rotate = source_body("swapz_gc_commit_rotation", authority)
        ctor = body("swapz_ctr")
        compact = body("swapz_gc_compact_one_inner")
        self.assertIn("segment_mapped_pages", (ROOT / "src/kernel/authority.h").read_text())
        self.assertIn("segment_delta->mapped_pages++", finish)
        self.assertIn("a->segment_mapped_pages[delta->segment] -=", finish)
        self.assertIn("delta->mapped_pages", finish)
        self.assertIn("a->segment_mapped_pages[new_segment] += tx->count", finish)
        self.assertIn("return swapz_finish_single(a, tx, raw_page, completed_blocks, io_error", raw)
        self.assertIn("segment_mapped_pages[new_segment]++", single)
        self.assertIn("segment_mapped_pages[old_segment]--", single)
        self.assertIn("swapz_gc_account_transition_commit(a, old, &new_map)", single)
        self.assertLess(single.index("swapz_gc_account_transition_commit(a, old, &new_map)"),
                        single.index("segment_mapped_pages[new_segment]++"))
        self.assertLess(single.index("segment_mapped_pages[new_segment]++"),
                        single.index("swapz_map_replace(a, page, &new_map)"))
        self.assertIn("segment_mapped_pages[old_segment]--", discard)
        self.assertIn("!a->segment_mapped_pages[segment]", eligible)
        self.assertIn("swapz_dead_segment_eligible(a, segment)", dead)
        self.assertIn("swapz_claim_dead_segment(a, segment, probe_start)", dead)
        self.assertIn("for (off = 0; off < SWAPZ_SEGMENT_BLOCKS; ++off)", proof)
        self.assertIn("if (live_total)", proof)
        self.assertIn('"physical_live", -EUCLEAN', proof)
        self.assertIn("proof_error = swapz_prove_dead_segment(a, segment, &proof)", claim)
        self.assertIn("a->segment_mapped_pages[victim]", rotate)
        self.assertIn("ctx->segment_mapped_pages = kvmalloc_array", ctor)
        self.assertIn("swapz_enable_segment_mapping_counts(&ctx->authority", ctor)
        self.assertIn("a->segment_mapped_pages[victim]", compact)

    def test_gc_large_record_preflight_avoids_pointless_full_relocation(self):
        choose = body("swapz_gc_choose_victim")
        cost = (ROOT / "src/kernel/gc-cost.h").read_text()
        ctr = body("swapz_ctr")
        self.assertIn("SWAPZ_GC_UNSHAREABLE_MIN_LENGTH", cost)
        self.assertIn("swapz_gc_min_live_blocks", cost)
        self.assertIn("swapz_gc_candidate_can_free_block", cost)
        self.assertIn("a->segment_gc_min_live_blocks[segment] +=", AUTH)
        self.assertIn("swapz_gc_candidate_can_free_block", choose)
        self.assertIn("ctx->gc_no_headroom_skips++", choose)
        status = body("swapz_status")
        advance = body("swapz_gc_recovery_advance_destination")
        roll_forward = body("swapz_gc_recovery_roll_forward")
        self.assertIn("gc_no_headroom_skips=%llu", status)
        self.assertIn("gc_reserve_segments_initial=%u", status)
        self.assertIn("gc_reserve_segments_current=%u", status)
        self.assertIn("gc_destination_advances=%llu", status)
        self.assertIn("gc_roll_forwards=%llu", status)
        self.assertIn("ctx->gc_destination_advances++", advance)
        self.assertIn("ctx->gc_roll_forwards++", roll_forward)
        # The authority counts consumed reserve roles; nothing keeps a copy.
        self.assertIn("a->gc_reserve_missing++", AUTH)
        self.assertIn("swapz_gc_reserve_segments(&ctx->authority)", ctr)
        self.assertIn("READ_ONCE(ctx->authority.gc_reserve_missing)", status)
        self.assertIn("ctx->authority.gc_reserve_missing &&", choose)
        self.assertIn("ctx->gc_min_live_blocks = kvmalloc_array", ctr)

    def test_gc_io_aware_default_retains_old_control_policies(self):
        choose = body("swapz_gc_choose_victim")
        ctor = body("swapz_ctr")
        self.assertIn("gc_policy = 2", ctor)
        self.assertIn("gc_policy > 2U", ctor)
        self.assertIn("swapz_gc_estimated_io_cost(m)", AUTH)
        self.assertIn("a->segment_gc_io_cost[segment] += io_cost", AUTH)
        self.assertIn("case 0:", choose)
        self.assertIn("case 1:", choose)
        self.assertIn("score = ctx->gc_io_scores[segment]", choose)
        self.assertIn("gc_selected_io_estimate", body("swapz_status"))

    def test_gc_does_not_consume_or_complete_upper_bios(self):
        gc = body("swapz_gc_compact_one_inner")
        commit = source_body("swapz_gc_commit_rotation", AUTH)
        self.assertNotIn("swapz_complete(", gc)
        self.assertIn("ctx->gc_read_bytes", gc)
        self.assertIn("ctx->gc_write_bytes", gc)
        self.assertIn("swapz_gc_commit_rotation(a, victim)", gc)
        self.assertIn("a->gc_allocation = 0", commit)
        self.assertIn("a->gc_forbidden_open = ~(swapz_u32)0", commit)
        self.assertIn("a->gc_forbidden_victim = ~(swapz_u32)0", commit)

    def test_deferred_upper_completions_have_one_owner_and_join_before_drain(self):
        wrapper = body("swapz_worker")
        # ID175: the work item owns the ordered domain for its whole pass and
        # acknowledges its detached private list only after releasing it.
        self.assertLess(wrapper.index("mutex_lock(&ctx->ordered_owner);"),
                        wrapper.index("ctx->defer_upper_completions = true;"))
        self.assertLess(wrapper.index("ctx->defer_upper_completions = true;"),
                        wrapper.index("swapz_worker_pass(ctx);"))
        self.assertLess(wrapper.index("swapz_worker_pass(ctx);"),
                        wrapper.index("ctx->defer_upper_completions = false;"))
        self.assertLess(wrapper.index("ctx->defer_upper_completions = false;"),
                        wrapper.index(
                            "bio_list_merge(&ready, &ctx->deferred_upper_completions);"))
        self.assertLess(wrapper.index(
                            "bio_list_init(&ctx->deferred_upper_completions);"),
                        wrapper.index("mutex_unlock(&ctx->ordered_owner);"))
        self.assertLess(wrapper.index("mutex_unlock(&ctx->ordered_owner);"),
                        wrapper.index("swapz_deliver_bio_list(ctx, &ready);"))
        self.assertNotIn("swapz_deliver_upper_completions(ctx);", wrapper)
        self.assertNotIn("mutex_trylock", wrapper)
        finalize = body("swapz_finalize_inflight_write")
        # Deliver before sleeping on the lower device, never after.
        self.assertLess(finalize.index("swapz_deliver_upper_completions(ctx);"),
                        finalize.index("wait_for_completion(&inflight->lower_done)"))
        success = finalize[finalize.rindex("for (index = 0; index < inflight->count"):]
        self.assertIn("defer_for_successor =\n"
                      "\t\tctx->batch_count || !list_empty(&ctx->incoming);",
                      finalize)
        self.assertIn("defer = ctx->defer_upper_completions &&\n"
                      "\t\t(defer_for_successor || submitter_dispatched);",
                      finalize)
        # The ID175 marker is consumed exactly once, before either outcome.
        self.assertLess(finalize.index(
                            "inflight->submitter_dispatched = false;"),
                        finalize.index("if (error || committed != inflight->count)"))
        self.assertIn("if (defer)", success)
        self.assertIn("swapz_defer_upper_completion(ctx,", success)
        # Failed runs are still acknowledged immediately with their error.
        failed = finalize[finalize.index("if (error || committed != inflight->count)"):
                          finalize.rindex("for (index = 0; index < inflight->count")]
        self.assertIn("swapz_complete(inflight->bios[index], error)", failed)
        self.assertNotIn("swapz_defer_upper_completion", failed)
        defer = body("swapz_defer_upper_completion")
        self.assertLess(defer.index("swapz_release_prepared(bio);"),
                        defer.index("bio_list_add(&ctx->deferred_upper_completions"))
        deliver = body("swapz_deliver_upper_completions")
        self.assertIn("swapz_deliver_bio_list(ctx, &ctx->deferred_upper_completions)",
                      deliver)
        self.assertLess(deliver.index("swapz_try_completion_handoff(ctx)"),
                        deliver.index("swapz_deliver_bio_list("))
        delivered = body("swapz_deliver_bio_list")
        self.assertIn("bio_list_pop(bios)", delivered)
        self.assertIn("swapz_complete(bio, 0)", delivered)
        self.assertLess(delivered.index("preempt_disable();"),
                        delivered.index("bio_list_pop(bios)"))
        worker = body("swapz_worker_pass")
        self.assertIn("if (list_empty(&local) || !ctx->batch_count ||\n"
                      "\t\t\t    swapz_has_inflight(ctx))\n"
                      "\t\t\t\tswapz_deliver_upper_completions(ctx);", worker)
        self.assertIn("bio_list_init(&ctx->deferred_upper_completions);", DM)
        handoff = body("swapz_try_completion_handoff")
        # The retired early-publication exception must not bypass this gate.
        pending_guard = "swapz_inflight_lower_pending(ctx)"
        self.assertEqual(handoff.count(pending_guard), 2)
        self.assertLess(handoff.index(pending_guard),
                        handoff.index("spin_lock_irqsave"))
        self.assertLess(handoff.index("spin_lock_irqsave"),
                        handoff.rindex(pending_guard))
        self.assertNotIn("allow_without_lower_pending", handoff)
        self.assertLess(handoff.index("spin_lock_irqsave"),
                        handoff.index("ctx->accepting && !READ_ONCE(ctx->failed)"))
        self.assertLess(handoff.index("queue_work("),
                        handoff.index("spin_unlock_irqrestore"))
        self.assertIn("count > SWAPZ_MAX_RECORDS", handoff)
        self.assertIn("atomic_cmpxchg(&ctx->completion_active, 0, 1)", handoff)
        drain = body("swapz_drain")
        self.assertLess(drain.rindex("drain_workqueue(ctx->preparation_workqueue)"),
                        drain.index("atomic_read(&ctx->completion_active)"))
        self.assertIn("cancel_work_sync(&ctx->completion_work)", body("swapz_free"))

    def test_lower_write_completion_notification_shares_drain_lifetime_gate(self):
        """A waiter observing done cannot destroy the queue before notification."""
        import subprocess
        import tempfile

        callback = body("swapz_async_lower_write_done")
        unlock_tail = callback.split(
            "spin_unlock_irqrestore(&ctx->queue_lock, flags);", 1)[1]
        self.assertNotRegex(unlock_tail, r"\b(?:ctx|inflight)->")
        source = r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
typedef uint64_t u64;
#define WRITE_ONCE(x,v) ((x)=(v))
struct completion { bool done; };
struct swapz_dm {
    int queue_lock, lower_write_active, worker;
    unsigned preparation_queued;
    u64 prep_lower_write_end_queued, prep_lower_write_end_nonempty;
    void *workqueue;
};
struct swapz_inflight_write {
    struct swapz_dm *ctx;
    struct completion lower_done;
    int lower_error;
    u64 lower_end_ns;
};
static bool alive, teardown_waiting;
static unsigned lock_depth, notified, blocked;
static void drain_gate(void) {
    if (lock_depth) { ++blocked; teardown_waiting=true; return; }
    alive=false;
}
static void lock(void) { assert(alive&&!lock_depth); ++lock_depth; }
static void unlock(void) {
    assert(lock_depth==1); --lock_depth;
    if (teardown_waiting) { assert(notified==1); drain_gate(); }
}
#define spin_lock_irqsave(p,f) do { (void)(p);(f)=0;lock(); } while(0)
#define spin_unlock_irqrestore(p,f) do { (void)(p);assert(!(f));unlock(); } while(0)
static void atomic_dec(int *p) { assert(alive&&*p==1); --*p; }
static u64 ktime_get_ns(void) { return 42; }
static void complete(struct completion *c) {
    assert(alive&&!c->done); c->done=true;
    /* The awakened owner has finalized its last BIO; model a concurrent
     * teardown reaching the final queue-lock drain gate immediately. */
    drain_gate();
}
static void mod_delayed_work(void *queue,int *worker,unsigned delay) {
    (void)worker; assert(alive&&queue&&delay==0); ++notified;
}
#define EIO 5
#define EOPNOTSUPP 95
'''
        signatures = (
            ("unsigned long error, void *context",
             "#define SWAPZ_DM_IO_MERGE_UNSUPPORTED(error_bits) do { } while (0)\n",
             "0, &inflight", "1, &inflight", "-EIO"),
            ("unsigned long error, unsigned long unsupported, void *context",
             "#define SWAPZ_DM_IO_HAS_UNSUPPORTED_BITS 1\n"
             "#define SWAPZ_DM_IO_MERGE_UNSUPPORTED(error_bits) do { (error_bits) |= unsupported; } while (0)\n",
             "0, 0, &inflight", "0, 1, &inflight", "-EOPNOTSUPP"))
        with tempfile.TemporaryDirectory(prefix="swapz-lower-lifetime-") as temp:
            path = Path(temp)
            for index, (params, notify_macro, success, failure,
                        expected_failure) in enumerate(signatures):
                unit = source + (
                    notify_macro +
                    "static void callback(" + params + ") {\n" + callback + "\n}\n")
                unit += r'''
static void init(struct swapz_dm *ctx, struct swapz_inflight_write *inflight) {
    memset(ctx,0,sizeof(*ctx));memset(inflight,0,sizeof(*inflight));
    ctx->lower_write_active=1;ctx->preparation_queued=3;ctx->workqueue=ctx;
    inflight->ctx=ctx;alive=true;teardown_waiting=false;lock_depth=notified=blocked=0;
}
int main(void) {
    struct swapz_dm ctx;struct swapz_inflight_write inflight;
    init(&ctx,&inflight);
    callback(SUCCESS);
    assert(!alive&&blocked==1&&notified==1&&!lock_depth);
    assert(inflight.lower_done.done&&!inflight.lower_error&&inflight.lower_end_ns==42);
    assert(!ctx.lower_write_active&&ctx.prep_lower_write_end_queued==3);
    assert(ctx.prep_lower_write_end_nonempty==1);
    init(&ctx,&inflight);ctx.preparation_queued=0;
    callback(FAILURE);
    assert(!alive&&blocked==1&&notified==1&&inflight.lower_done.done);
    assert(inflight.lower_error==EXPECT_ERR&&!ctx.lower_write_active);
    assert(!ctx.prep_lower_write_end_queued&&!ctx.prep_lower_write_end_nonempty);
    return 0;
}
'''.replace("SUCCESS", success).replace("FAILURE", failure)
                unit = unit.replace("EXPECT_ERR", expected_failure)
                (path / "probe.c").write_text(unit)
                built = subprocess.run(
                    ["cc", "-std=c11", "-O1", "-Wall", "-Wextra", "-Werror",
                     str(path / "probe.c"), "-o", str(path / "probe")],
                    capture_output=True, text=True)
                self.assertEqual(built.returncode, 0, built.stderr)
                ran = subprocess.run([str(path / "probe")], capture_output=True, text=True)
                self.assertEqual(ran.returncode, 0, f"ABI {index}: {ran.stderr}")

    def test_ack_batch_executes_actual_accounting_helpers(self):
        """One cohort clock plus batched atomics must preserve dwell accounting."""
        import subprocess
        import tempfile

        completion_work = body("swapz_completion_work")
        ordered_delivery = body("swapz_deliver_bio_list")
        finalize = body("swapz_finalize_inflight_write")
        synchronous_flush = body("swapz_flush_window")
        self.assertIn("acknowledgements.delivered_ns = ktime_get_ns();",
                      completion_work)
        self.assertIn("acknowledgements.delivered_ns = start_ns;",
                      ordered_delivery)
        self.assertIn("acknowledgements.delivered_ns = ktime_get_ns();",
                      finalize)
        self.assertIn("entry->ack_batch = &acknowledgements", finalize)
        self.assertIn("swapz_lane_gap_ack_flush(ctx, &acknowledgements);",
                      finalize)
        self.assertIn("acknowledgements.delivered_ns = ktime_get_ns();",
                      synchronous_flush)
        self.assertIn("entry->published_ns = acknowledgements.delivered_ns;",
                      synchronous_flush)
        self.assertIn("entry->ack_batch = &acknowledgements;",
                      synchronous_flush)
        self.assertIn("swapz_lane_gap_ack_flush(ctx, &acknowledgements);",
                      synchronous_flush)

        source = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
#include "lane-gap.h"
typedef uint64_t u64;
typedef int64_t s64;
typedef struct { s64 counter; } atomic64_t;
struct swapz_ack_dwell_batch {
    u64 delivered_ns;
    u64 count[2], duration_ns[2], bins[2][SWAPZ_LANE_DWELL_BINS];
};
struct swapz_bio_ref {
    u64 published_ns;
    bool published_deferred;
    struct swapz_ack_dwell_batch *ack_batch;
};
struct swapz_dm {
    atomic64_t ack_dwell_deferred_count, ack_dwell_deferred_ns;
    atomic64_t ack_dwell_immediate_count, ack_dwell_immediate_ns;
    atomic64_t ack_dwell_deferred_bins[SWAPZ_LANE_DWELL_BINS];
    atomic64_t ack_dwell_immediate_bins[SWAPZ_LANE_DWELL_BINS];
};
static u64 clock_ns;
static unsigned int clock_reads;
static u64 ktime_get_ns(void) { ++clock_reads; return clock_ns; }
static void atomic64_inc(atomic64_t *p) { ++p->counter; }
static void atomic64_add(u64 value, atomic64_t *p) { p->counter += (s64)value; }
"""
        for name, signature in (
                ("swapz_lane_gap_ack",
                 "static void swapz_lane_gap_ack(struct swapz_dm *ctx, const struct swapz_bio_ref *entry)"),
                ("swapz_lane_gap_ack_flush",
                 "static void swapz_lane_gap_ack_flush(struct swapz_dm *ctx, const struct swapz_ack_dwell_batch *batch)")):
            source += signature + " {\n" + body(name) + "\n}\n"
        source += r"""
int main(void) {
    struct swapz_dm ctx = {0};
    struct swapz_ack_dwell_batch batch = {.delivered_ns=5001};
    struct swapz_bio_ref entry = {.published_ns=4001, .ack_batch=&batch};

    clock_ns=999999; swapz_lane_gap_ack(&ctx,&entry);
    assert(clock_reads==0);
    assert(batch.count[0]==1 && batch.duration_ns[0]==1000 && batch.bins[0][0]==1);
    assert(ctx.ack_dwell_immediate_count.counter==0);
    entry.published_deferred=true;
    entry.published_ns=1000; swapz_lane_gap_ack(&ctx,&entry);
    entry.published_ns=4001; swapz_lane_gap_ack(&ctx,&entry);
    assert(clock_reads==0);
    assert(batch.count[1]==2 && batch.duration_ns[1]==5001);
    assert(batch.bins[1][0]==1 && batch.bins[1][2]==1);
    entry.published_ns=6000; swapz_lane_gap_ack(&ctx,&entry);
    assert(batch.count[1]==2 && clock_reads==0);
    swapz_lane_gap_ack_flush(&ctx,&batch);
    assert(ctx.ack_dwell_immediate_count.counter==1);
    assert(ctx.ack_dwell_immediate_ns.counter==1000);
    assert(ctx.ack_dwell_immediate_bins[0].counter==1);
    assert(ctx.ack_dwell_deferred_count.counter==2);
    assert(ctx.ack_dwell_deferred_ns.counter==5001);
    assert(ctx.ack_dwell_deferred_bins[0].counter==1);
    assert(ctx.ack_dwell_deferred_bins[2].counter==1);

    memset(&entry,0,sizeof(entry));
    entry.published_ns=1000;
    clock_ns=65001; swapz_lane_gap_ack(&ctx,&entry);
    assert(clock_reads==1);
    assert(ctx.ack_dwell_immediate_count.counter==2);
    assert(ctx.ack_dwell_immediate_ns.counter==65001);
    assert(ctx.ack_dwell_immediate_bins[4].counter==1);
    entry.published_ns=70000; clock_ns=69999;
    swapz_lane_gap_ack(&ctx,&entry);
    assert(clock_reads==2);
    assert(ctx.ack_dwell_immediate_count.counter==2);
    return 0;
}
"""
        with tempfile.TemporaryDirectory(prefix="swapz-ack-batch-") as temp:
            path = Path(temp)
            (path / "probe.c").write_text(source)
            built = subprocess.run(
                ["cc", "-std=c11", "-O1", "-Wall", "-Wextra", "-Werror",
                 "-I", str(ROOT / "src/kernel"), str(path / "probe.c"),
                 "-o", str(path / "probe")], capture_output=True, text=True)
            self.assertEqual(built.returncode, 0, built.stderr)
            ran = subprocess.run([str(path / "probe")],
                                 capture_output=True, text=True)
            self.assertEqual(ran.returncode, 0, ran.stderr)

    def test_striped_plans_are_shared_by_same_workload_models(self):
        """Build the real plan split once for two models and clean failures."""
        import json
        import runpy
        import shutil
        import tempfile

        fast = runpy.run_path(str(ROOT / "tests/tools/fast-test.py"))
        directory = tempfile.TemporaryDirectory(prefix="swapz-striped-contract-")
        self.addCleanup(directory.cleanup)
        plan = fast["prepare_plan"]("medium", need_stripes=True,
                                    plan_parent=Path(directory.name))
        try:
            fast["prepare_striped_workload_plans"](
                plan, (1, 2, 4), (("nvme5", "mixed"), ("sata", "mixed")))
            parent_manifest = json.loads(
                (plan / "plan-striped-base" / "manifest.json").read_text())
            for stripe_count in (1, 2, 4):
                stripe_root = plan / f"striped-{stripe_count}"
                self.assertTrue(stripe_root.is_dir())
                for stripe_index in range(stripe_count):
                    child = stripe_root / f"stripe-{stripe_index}"
                    manifest = json.loads(
                        (child / "manifest.json").read_text())
                    self.assertEqual(manifest["stripe_count"], stripe_count)
                    self.assertEqual(manifest["stripe_index"], stripe_index)
                    self.assertEqual(manifest["parent_trace_sha256"],
                                     parent_manifest["trace_sha256"])
        finally:
            shutil.rmtree(plan, ignore_errors=True)

        with tempfile.TemporaryDirectory(prefix="swapz-striped-plan-") as temp:
            owned_plan = Path(temp) / "plan"
            owned_plan.mkdir()
            with self.assertRaisesRegex(ValueError,
                                        "unsupported striped workload"):
                fast["prepare_striped_workload_plans"](
                    owned_plan, (1,), (("nvme5", "invalid"),))
            self.assertFalse(owned_plan.exists())

    def test_rootless_plan_parent_is_private_isolated_and_cleans_failures(self):
        import os
        import runpy
        import shutil
        import stat
        from concurrent.futures import ThreadPoolExecutor
        from unittest import mock

        fast = runpy.run_path(str(ROOT / "tests/tools/fast-test.py"))
        prepare = fast["prepare_plan"]
        with tempfile.TemporaryDirectory(prefix="swapz-plan-parent-contract-") as temp:
            root = Path(temp)
            simulated_checkout = root / "checkout"
            default_parent = simulated_checkout / "build/tests"
            default_parent.mkdir(parents=True)
            # Keep the actual command and frozen source; redirect only the
            # default plan location to a writable test-owned checkout model.
            def actual_run(command, **kwargs):
                return subprocess.run(command, cwd=ROOT, check=True, **kwargs)

            with mock.patch.dict(prepare.__globals__, {
                    "ROOT": simulated_checkout, "run": actual_run}):
                default_plan = prepare()
                self.assertEqual(default_plan.parent, default_parent)
                self.assertEqual(stat.S_IMODE(default_plan.stat().st_mode), 0o700)
                expected_fixture = (default_plan / "fixture.bin").read_bytes()
                expected_trace = (default_plan / "plan/trace.jsonl").read_bytes()
                shutil.rmtree(default_plan)

            blocked_checkout = root / "blocked-checkout"
            (blocked_checkout / "build").mkdir(parents=True)
            blocked_parent = blocked_checkout / "build/tests"
            blocked_parent.mkdir(mode=0o500)
            left, right = root / "left", root / "right"
            left.mkdir(mode=0o700)
            right.mkdir(mode=0o700)
            with mock.patch.dict(prepare.__globals__, {
                    "ROOT": blocked_checkout, "run": actual_run}):
                if not os.access(blocked_parent, os.W_OK):
                    with self.assertRaises(PermissionError):
                        prepare()  # Owner default fails; never silently redirects.
                with ThreadPoolExecutor(max_workers=2) as executor:
                    futures = [executor.submit(prepare, plan_parent=parent)
                               for parent in (left, right)]
                    plans = [future.result() for future in futures]
                self.assertNotEqual(plans[0], plans[1])
                for parent, plan in zip((left, right), plans, strict=True):
                    self.assertEqual(plan.parent, parent)
                    self.assertEqual(stat.S_IMODE(plan.stat().st_mode), 0o700)
                    self.assertEqual((plan / "fixture.bin").read_bytes(), expected_fixture)
                    self.assertEqual((plan / "plan/trace.jsonl").read_bytes(), expected_trace)
                shutil.rmtree(plans[0])
                self.assertTrue(plans[1].is_dir())
                shutil.rmtree(plans[1])
                self.assertEqual(list(blocked_parent.iterdir()), [])

                link = root / "link"
                link.symlink_to(left, target_is_directory=True)
                public = root / "public"
                public.mkdir(mode=0o755)
                public.chmod(0o755)  # Only this new test-owned fixture.
                nested = left / "nested"
                nested.mkdir(mode=0o700)
                for invalid in (link, public, link / "nested"):
                    with self.subTest(invalid=invalid.name), self.assertRaisesRegex(
                            ValueError, "private owned directory"):
                        prepare(plan_parent=invalid)
                nested.rmdir()

                sentinel = left / "unrelated"
                sentinel.write_bytes(b"unchanged")
                def fail_after_fixture(command, **kwargs):
                    if "anon-page-fixture.py" in command[2]:
                        return actual_run(command, **kwargs)
                    raise subprocess.CalledProcessError(7, command)

                with mock.patch.dict(prepare.__globals__, {"run": fail_after_fixture}):
                    with self.assertRaises(subprocess.CalledProcessError) as failure:
                        prepare(plan_parent=left)
                self.assertEqual(failure.exception.returncode, 7)
                self.assertEqual(list(left.iterdir()), [sentinel])
                self.assertEqual(sentinel.read_bytes(), b"unchanged")
                self.assertEqual(list(right.iterdir()), [])

    def test_fast_test_development_evidence_is_atomic_and_private(self):
        import json
        import os
        import runpy
        import stat
        import tempfile

        fast = runpy.run_path(str(ROOT / "tests/tools/fast-test.py"))
        with tempfile.TemporaryDirectory(prefix="swapz-fast-evidence-") as temp:
            output = Path(temp) / "evidence"
            writer = fast["write_development_evidence"]
            writer.__globals__["OUT_DIR"] = output
            writer.__globals__["ADMISSION_EVIDENCE"] = (
                output / "development-evidence.json")
            record = {
                "schema": "swapz-fast-test-development-evidence-v1",
                "head": "a" * 40,
                "dirty": False,
                "nonce": "b" * 32,
                "native_status": "PASS",
                "loaded_preflight": {
                    "status": "BLOCKED", "check": "unclaimed_null_blk",
                    "errno": "unknown",
                },
                "fast_test_status": "BLOCKED",
            }
            writer(record)
            evidence_path = writer.__globals__["ADMISSION_EVIDENCE"]
            info = evidence_path.stat(follow_symlinks=False)
            self.assertTrue(stat.S_ISREG(info.st_mode))
            self.assertEqual(stat.S_IMODE(info.st_mode), 0o600)
            self.assertEqual(info.st_uid, os.getuid())
            self.assertEqual(json.loads(evidence_path.read_text()), record)
            self.assertEqual(
                [path.name for path in output.iterdir()],
                ["development-evidence.json"])

            parsed = fast["loaded_preflight_diagnostic"](
                "BLOCKED: LOADED_PREFLIGHT=BLOCKED "
                "check=unclaimed_null_blk errno=EBUSY remedy=leave-untouched\n")
            self.assertEqual(parsed["status"], "BLOCKED")
            self.assertEqual(parsed["check"], "unclaimed_null_blk")
            self.assertEqual(
                fast["loaded_preflight_diagnostic"](
                    "unrelated diagnostic\n")["check"], "unclassified")

    def test_fast_test_resume_checkpoint_is_private_and_artifact_bound(self):
        import os
        import runpy
        import stat
        import tempfile

        fast = runpy.run_path(str(ROOT / "tests/tools/fast-test.py"))
        namespace = fast["write_resume_checkpoint"].__globals__
        input_sha = "d" * 64
        artifact_sha = "e" * 64
        host = {"architecture": "synthetic"}
        checkpoint = {
            "schema": namespace["RESUME_SCHEMA"],
            "native": {
                "status": "PASS",
                "input_sha256": input_sha,
                "host": host,
                "artifacts_sha256": artifact_sha,
                "measurement_head": "a" * 40,
                "completed_at_ns": 1,
            },
        }
        with tempfile.TemporaryDirectory(prefix="swapz-fast-resume-") as temp:
            root = Path(temp)
            namespace["ROOT"] = root
            namespace["OUT_DIR"] = root / "build/tests/fast-test"
            namespace["RESUME_DIR"] = namespace["OUT_DIR"] / "resume"
            namespace["native_artifact_fingerprint"] = lambda: artifact_sha

            self.assertTrue(fast["write_resume_checkpoint"](checkpoint))
            resume_directory = namespace["RESUME_DIR"]
            checkpoint_path = resume_directory / "checkpoint.json"
            self.assertEqual(stat.S_IMODE(resume_directory.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(checkpoint_path.stat().st_mode), 0o600)
            loaded = fast["read_resume_checkpoint"]()
            self.assertEqual(loaded, checkpoint)
            self.assertTrue(fast["checkpoint_matches_native"](
                loaded, input_sha, host))
            self.assertFalse(fast["checkpoint_matches_native"](
                loaded, "f" * 64, host))
            self.assertFalse(fast["checkpoint_matches_native"](
                loaded, input_sha, {"architecture": "different"}))
            namespace["native_artifact_fingerprint"] = lambda: "0" * 64
            self.assertFalse(fast["checkpoint_matches_native"](
                loaded, input_sha, host))
            self.assertTrue(fast["invalidate_resume_checkpoint"]())
            self.assertIsNone(fast["read_resume_checkpoint"]())
            checkpoint_path.write_text('{"schema":', encoding="utf-8")
            checkpoint_path.chmod(0o600)
            self.assertIsNone(fast["read_resume_checkpoint"]())
            checkpoint_path.unlink()
            outside = root / "outside.json"
            outside.write_text("{}", encoding="utf-8")
            checkpoint_path.symlink_to(outside)
            self.assertIsNone(fast["read_resume_checkpoint"]())

    def test_fast_test_resume_reuses_only_native_stage_and_forced_run_invalidates(self):
        import contextlib
        import copy
        import io
        import os
        import runpy
        import subprocess
        import sys
        from unittest import mock

        head = "c" * 40
        input_sha = "d" * 64
        artifact_sha = "e" * 64
        host = {"architecture": "synthetic"}
        checkpoint = {
            "schema": "swapz-fast-test-resume",
            "native": {
                "status": "PASS",
                "input_sha256": input_sha,
                "host": host,
                "artifacts_sha256": artifact_sha,
                "measurement_head": "a" * 40,
                "completed_at_ns": 1,
            },
        }
        blocked = subprocess.CompletedProcess(
            args=[], returncode=1,
            stdout=("BLOCKED: LOADED_PREFLIGHT=BLOCKED "
                    "check=unclaimed_null_blk errno=EBUSY\n"), stderr="")

        def run_case(resume, current_input=input_sha, current_host=host,
                     current_artifact=artifact_sha, invalidate_success=True,
                     artifact_reads=None):
            fast = runpy.run_path(str(ROOT / "tests/tools/fast-test.py"))
            namespace = fast["main"].__globals__
            events = []
            evidence = []

            def fake_subprocess_run(command, **kwargs):
                if command == ["git", "rev-parse", "HEAD"]:
                    return subprocess.CompletedProcess(
                        command, 0, head + "\n", "")
                if command == ["git", "status", "--porcelain", "--", "src", "tests"]:
                    return subprocess.CompletedProcess(command, 0, "", "")
                raise AssertionError(f"unexpected subprocess: {command!r}")

            namespace["build"] = lambda: events.append("product-build")
            namespace["build_native_checks"] = lambda: events.append("native")
            namespace["resume_input_fingerprint"] = lambda: current_input
            namespace["resume_host_fingerprint"] = lambda: current_host
            artifact_digests = (
                iter(artifact_reads) if artifact_reads is not None else None)
            namespace["native_artifact_fingerprint"] = (
                lambda: next(artifact_digests) if artifact_digests is not None
                else current_artifact)
            namespace["read_resume_checkpoint"] = (
                lambda: copy.deepcopy(checkpoint))
            namespace["write_resume_checkpoint"] = (
                lambda value: events.append("checkpoint-write") or True)
            namespace["invalidate_resume_checkpoint"] = (
                lambda: events.append("invalidate") or invalidate_success)
            namespace["privileged"] = (
                lambda timeout, script: events.append("preflight") or blocked)
            namespace["write_development_evidence"] = (
                lambda value: evidence.append(copy.deepcopy(value)))

            arguments = ["fast-test", "--scenarios", "fast-mixed", "--repeat", "1"]
            if resume:
                arguments.append("--resume")
            with (mock.patch.object(os, "geteuid", return_value=0),
                  mock.patch.object(namespace["subprocess"], "run",
                                    side_effect=fake_subprocess_run),
                  mock.patch.object(sys, "argv", arguments),
                  mock.patch.dict(os.environ, {
                      "RESUME": "1" if resume else "0",
                      "SWAPZ_DEVELOPMENT_ADMISSION_NONCE": "f" * 32,
                  }),
                  contextlib.redirect_stdout(io.StringIO()),
                  contextlib.redirect_stderr(io.StringIO())):
                result = fast["main"]()
            self.assertEqual(result, 2)
            failed_to_invalidate = not resume and not invalidate_success
            self.assertEqual(len(evidence), 2 if failed_to_invalidate else 3)
            if failed_to_invalidate:
                self.assertEqual(evidence[-1]["native_status"], "BLOCKED")
                self.assertEqual(evidence[-1]["blocker"],
                                 "matching_resume_checkpoint_could_not_be_invalidated")
            else:
                self.assertEqual(evidence[-1]["native_status"], "PASS")
                self.assertEqual(evidence[-1]["loaded_preflight"]["check"],
                                 "unclaimed_null_blk")
            self.assertEqual(evidence[-1]["head"], head)
            self.assertFalse(evidence[-1]["dirty"])
            self.assertEqual(evidence[-1]["nonce"], "f" * 32)
            return events, evidence[-1]

        reused_events, reused_evidence = run_case(True)
        self.assertEqual(reused_events, ["product-build", "preflight"])
        self.assertTrue(reused_evidence["resume"]["native_reused"])

        # The first hash can match while a concurrent native rebuild
        # replaces an executable during checkpoint lookup. The second
        # check must refuse reuse and run all native/replay checks fresh.
        changed_artifact = "0" * 64
        racing_events, racing_evidence = run_case(
            True, current_artifact=changed_artifact,
            artifact_reads=(artifact_sha, changed_artifact, changed_artifact))
        self.assertEqual(racing_events, [
            "product-build", "native", "checkpoint-write", "preflight",
        ])
        self.assertFalse(racing_evidence["resume"]["native_reused"])

        for label, kwargs in (
                ("input", {"current_input": "f" * 64}),
                ("host", {"current_host": {"architecture": "changed"}}),
                ("artifact", {"current_artifact": "0" * 64})):
            with self.subTest(mismatch=label):
                events, evidence = run_case(True, **kwargs)
                self.assertEqual(events, [
                    "product-build", "native", "checkpoint-write", "preflight",
                ])
                self.assertFalse(evidence["resume"]["native_reused"])

        fresh_events, fresh_evidence = run_case(False)
        self.assertEqual(fresh_events, [
            "product-build", "invalidate", "native", "checkpoint-write",
            "preflight",
        ])
        self.assertFalse(fresh_evidence["resume"]["native_reused"])

        failed_invalidation_events, failed_invalidation_evidence = run_case(
            False, invalidate_success=False)
        self.assertEqual(failed_invalidation_events,
                         ["product-build", "invalidate"])
        self.assertEqual(failed_invalidation_evidence["fast_test_status"],
                         "BLOCKED")

    def test_completion_handoff_real_bodies_preserve_ownership_and_failure(self):
        """Exercise actual target C under controlled queue/close/reuse interleavings."""
        import subprocess
        import tempfile

        source = r'''
#include <assert.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>
#include <errno.h>
typedef uint64_t u64;
typedef int blk_status_t;
typedef int atomic_t;
typedef uint64_t atomic64_t;
typedef int64_t s64;
#define READ_ONCE(x) (x)
#define smp_load_acquire(ptr) __atomic_load_n((ptr), __ATOMIC_ACQUIRE)
#define SWAPZ_MAX_RECORDS 64U
#define REQ_OP_WRITE 1
#define DM_ENDIO_DONE 0
#define container_of(p,t,m) ((t *)((char *)(p)-offsetof(t,m)))
static int atomic_read_acquire(const atomic_t *p) { return *p; }
static int atomic_cmpxchg(atomic_t *p,int old,int value);
static s64 atomic64_read(atomic64_t *p) { return (s64)*p; }
static s64 atomic64_cmpxchg(atomic64_t *p,s64 old,s64 value) { s64 v=(s64)*p;if(v==old)*p=(atomic64_t)value;return v; }
static void atomic64_or(s64 bits,atomic64_t *p) { *p|=(atomic64_t)bits; }
static void atomic_dec(atomic_t *p) { --*p; }
#define smp_mb__before_atomic() ((void)0)
#define __ffs64(value) ((unsigned int)__builtin_ctzll(value))
#include "preparation-slots.h"
struct swapz_dm;
/* Keep fields consumed by extracted production completion bodies in sync. */
struct swapz_ack_dwell_batch { u64 delivered_ns; unsigned count[2]; };
struct swapz_prepared_page { atomic_t state; };
struct swapz_bio_ref {
    struct swapz_dm *preparation_ctx;
    struct swapz_ack_dwell_batch *ack_batch;
    struct swapz_prepared_page *prepared_page;
};
struct bio { struct bio *bi_next; struct swapz_bio_ref ref; unsigned id, ended; int bi_status; bool prepared; };
struct bio_list { struct bio *head, *tail; };
struct work_struct { void (*func)(struct work_struct *); };
struct dm_target { struct swapz_dm *private; };
struct swapz_dm {
    bool defer_upper_completions, accepting, failed, lower_pending;
    int last_error, queue_lock;
    void *preparation_workqueue;
    struct bio_list deferred_upper_completions, completion_bios;
    struct work_struct completion_work;
    atomic_t completion_active;
    atomic_t preparation_ready_current;
    u64 completion_offloaded_batches, deferred_upper_completion_bios;
    u64 deferred_upper_completion_wall_ns;
    atomic64_t upper_write_completed_ok, upper_write_completed_err;
    atomic64_t endio_write_seen_ok, endio_write_seen_err, endio_write_forced_err;
};
static struct work_struct *pending;
static struct swapz_dm *close_at_lock;
static void (*release_hook)(void);
static int lock_depth, preempt_depth, released, fail_after=-1, fail_at_endio=-1;
static int atomic_cmpxchg(atomic_t *p,int old,int new_value) { int v=*p; if(v==old)*p=new_value; return v; }
static void atomic64_inc(atomic64_t *p) { ++*p; }
static void atomic_set_release(atomic_t *p,int v) {
    *p=v;
    if(release_hook) { void (*hook)(void)=release_hook; release_hook=NULL; hook(); }
}
static void lock(void) { assert(!lock_depth); if(close_at_lock) {close_at_lock->accepting=false;close_at_lock=NULL;} ++lock_depth; }
#define spin_lock_irqsave(p,f) do { (void)(p); (f)=0; lock(); } while(0)
#define spin_unlock_irqrestore(p,f) do { (void)(p);assert(!(f));assert(lock_depth==1);--lock_depth; } while(0)
static void preempt_disable(void) { ++preempt_depth; }
static void preempt_enable(void) { assert(preempt_depth); --preempt_depth; }
static void bio_list_init(struct bio_list *l) { l->head=l->tail=NULL; }
static bool bio_list_empty(const struct bio_list *l) { return !l->head; }
static void bio_list_add(struct bio_list *l,struct bio *b) { b->bi_next=NULL; if(l->tail)l->tail->bi_next=b;else l->head=b;l->tail=b; }
static struct bio *bio_list_pop(struct bio_list *l) { struct bio *b=l->head; if(b) {l->head=b->bi_next;if(!l->head)l->tail=NULL;b->bi_next=NULL;}return b; }
static unsigned bio_list_size(const struct bio_list *l) { unsigned n=0;for(struct bio *b=l->head;b;b=b->bi_next)++n;return n; }
static bool queue_work(void *queue,struct work_struct *w) { assert(queue&&lock_depth&&!pending);pending=w;return true; }
static struct swapz_bio_ref *dm_per_bio_data(struct bio *b,size_t size) { (void)size; return &b->ref; }
static int bio_op(struct bio *b) { (void)b;return REQ_OP_WRITE; }
static unsigned bio_sectors(struct bio *b) { (void)b;return 8; }
static int errno_to_blk_status(int error) { return -error; }
static void swapz_release_prepared(struct bio *b) { if(b->prepared) {b->prepared=false;++released;} }
/* The completion probe asserts BIO ownership; ID178 atomic dwell is covered
 * by its separate source contract and native accounting test. */
static void swapz_lane_gap_ack(struct swapz_dm *ctx,
                               const struct swapz_bio_ref *entry)
{ (void)ctx; (void)entry; }
static void swapz_lane_gap_ack_flush(struct swapz_dm *ctx,
                                    const struct swapz_ack_dwell_batch *batch)
{ (void)ctx; (void)batch; }
static u64 ktime_get_ns(void) { static u64 clock;return ++clock; }
static u64 swapz_elapsed_ns(u64 a,u64 b) { return b-a; }
static bool swapz_inflight_lower_pending(struct swapz_dm *ctx) { return ctx->lower_pending; }
static int swapz_end_io(struct dm_target *,struct bio *,blk_status_t *);
static void bio_endio(struct bio *b) {
    struct swapz_dm *ctx=b->ref.preparation_ctx;
    struct dm_target ti={ctx};
    assert(!b->ended++);
    if((int)b->id==fail_at_endio) {ctx->failed=true;ctx->last_error=-EIO;}
    assert(swapz_end_io(&ti,b,&b->bi_status)==DM_ENDIO_DONE);
    if((int)b->id==fail_after) {ctx->failed=true;ctx->last_error=-EIO;}
}
'''
        # Use the real policy constants as well as the actual function bodies.
        # A private four-record stub previously hid the product's eight-record
        # dispatch threshold accidentally gating completion handoff as well.
        for name in ("SWAPZ_WORK_CONSERVING_HAND_RECORDS",
                     "SWAPZ_COMPLETION_HANDOFF_MIN_BIOS"):
            definition = re.search(r"^#define " + name + r" .+$", DM, re.M)
            self.assertIsNotNone(definition, name)
            source = definition.group(0) + "\n" + source
        for name, signature in (
                ("swapz_end_io", "static int swapz_end_io(struct dm_target *ti, struct bio *bio, blk_status_t *error)"),
                ("swapz_complete", "static void swapz_complete(struct bio *bio, int error)"),
                ("swapz_defer_upper_completion", "static void swapz_defer_upper_completion(struct swapz_dm *ctx, struct bio *bio)"),
                ("swapz_completion_work", "static void swapz_completion_work(struct work_struct *work)"),
                ("swapz_try_completion_handoff", "static bool swapz_try_completion_handoff(struct swapz_dm *ctx)"),
                ("swapz_deliver_bio_list", "static void swapz_deliver_bio_list(struct swapz_dm *ctx, struct bio_list *bios)"),
                ("swapz_deliver_upper_completions", "static void swapz_deliver_upper_completions(struct swapz_dm *ctx)")):
            source += signature + " {\n" + body(name) + "\n}\n"
        source += r'''
static struct swapz_dm ctx;
static struct bio bios[70];
static void init(void) {
    memset(&ctx,0,sizeof(ctx));memset(bios,0,sizeof(bios));
    assert(!pending&&!preempt_depth&&!lock_depth);
    ctx.defer_upper_completions=ctx.accepting=ctx.lower_pending=true;
    ctx.preparation_workqueue=&ctx;ctx.completion_work.func=swapz_completion_work;
    released=0;fail_after=fail_at_endio=-1;
    for(unsigned i=0;i<70;++i) {bios[i].id=i;bios[i].ref.preparation_ctx=&ctx;bios[i].prepared=true;}
}
static void add(unsigned start,unsigned count) {
    for(unsigned i=start;i<start+count;++i)swapz_defer_upper_completion(&ctx,&bios[i]);
}
static void run(void) { struct work_struct *w=pending;assert(w);pending=NULL;w->func(w); }
static void reuse(void) { add(4,4);assert(swapz_try_completion_handoff(&ctx)); }
int main(void) {
    init();add(0,4);assert(swapz_try_completion_handoff(&ctx));
    assert(ctx.completion_active&&bio_list_empty(&ctx.deferred_upper_completions));
    assert(released==4&&!bios[0].ended);
    add(4,4);assert(!swapz_try_completion_handoff(&ctx));
    swapz_deliver_upper_completions(&ctx); /* Occupied slot: original inline path. */
    for(unsigned i=0;i<8;++i)assert(bios[i].ended==(i>=4));
    run();assert(!ctx.completion_active&&released==8&&ctx.upper_write_completed_ok==8);
    for(unsigned i=0;i<8;++i)assert(bios[i].ended==1&&!bios[i].bi_status);

    /* Same work item is requeued after release, before its old call returns. */
    init();add(0,4);assert(swapz_try_completion_handoff(&ctx));release_hook=reuse;
    run();assert(ctx.completion_active&&pending&&ctx.completion_offloaded_batches==2);
    for(unsigned i=0;i<8;++i)assert(bios[i].ended==(i<4));
    run();assert(!ctx.completion_active&&ctx.upper_write_completed_ok==8);

    /* Closing admission between eligibility and lock acquisition rejects handoff. */
    init();add(0,4);close_at_lock=&ctx;assert(!swapz_try_completion_handoff(&ctx));
    assert(!pending&&!ctx.completion_active&&bio_list_size(&ctx.deferred_upper_completions)==4);
    swapz_deliver_upper_completions(&ctx);assert(ctx.upper_write_completed_ok==4);
    init();add(0,3);assert(!swapz_try_completion_handoff(&ctx));
    swapz_deliver_upper_completions(&ctx);assert(ctx.upper_write_completed_ok==3);
    init();add(0,65);assert(!swapz_try_completion_handoff(&ctx));
    swapz_deliver_upper_completions(&ctx);assert(ctx.upper_write_completed_ok==65);
    init();add(0,4);ctx.lower_pending=false;assert(!swapz_try_completion_handoff(&ctx));
    swapz_deliver_upper_completions(&ctx);assert(ctx.upper_write_completed_ok==4);
    init();add(0,4);ctx.defer_upper_completions=false;
    swapz_deliver_upper_completions(&ctx);assert(!pending&&ctx.upper_write_completed_ok==4);

    /* ID175 worker tail: a detached private list is acknowledged exactly once,
       with balanced preemption and no handoff or deferred-list access. */
    init();add(0,5);ctx.defer_upper_completions=false;
    {
        struct bio_list ready=ctx.deferred_upper_completions;
        bio_list_init(&ctx.deferred_upper_completions);
        swapz_deliver_bio_list(&ctx,&ready);
        assert(bio_list_empty(&ready)&&!pending&&!preempt_depth);
        assert(ctx.upper_write_completed_ok==5&&released==5);
        for(unsigned i=0;i<5;++i)assert(bios[i].ended==1);
        swapz_deliver_bio_list(&ctx,&ready);assert(ctx.upper_write_completed_ok==5);
    }

    /* Already-published BIOs still fail closed if failure precedes delivery. */
    init();add(0,4);assert(swapz_try_completion_handoff(&ctx));fail_after=0;run();
    assert(ctx.upper_write_completed_ok==1&&ctx.upper_write_completed_err==3);
    for(unsigned i=1;i<4;++i)assert(bios[i].bi_status==EIO);
    init();add(0,4);assert(swapz_try_completion_handoff(&ctx));fail_at_endio=0;run();
    assert(ctx.endio_write_forced_err==1&&bios[0].bi_status==EIO);
    assert(ctx.upper_write_completed_err==3&&!ctx.completion_active);
    return 0;
}
'''
        with tempfile.TemporaryDirectory(prefix="swapz-completion-") as temp:
            path = Path(temp)
            (path / "probe.c").write_text(source)
            built = subprocess.run(
                ["cc", "-std=c11", "-O1", "-Wall", "-Wextra", "-Werror",
                 "-I", str(ROOT / "src/kernel"),
                 str(path / "probe.c"), "-o", str(path / "probe")],
                capture_output=True, text=True)
            self.assertEqual(built.returncode, 0, built.stderr)
            subprocess.run([str(path / "probe")], check=True)

        deploy = (ROOT / "tests/tools/deploy-nullblk.sh").read_text()
        live = deploy.split('UUID="SWAPZ-TEST-$TOKEN-completion"', 1)[1].split(
            'dmsetup suspend "$DMNAME"', 1)[0]
        # The live handoff probe repeats the fixed series (bounded), polls each
        # writer until exit without a fixed poll budget, and needs a handoff
        # newer than that pass's own baseline while the writer is alive.
        self.assertIn("for completion_pass in {1..16}; do", live)
        self.assertNotIn("{1..500}", live)
        self.assertIn('while kill -0 "$writer_pid" 2>/dev/null; do', live)
        self.assertIn("completion_batches > completion_pass_base", live)
        self.assertLess(live.index('completion_before="$(dmsetup status'),
                        live.index("--parallel-write-series 128 128"))
        self.assertIn("(( completion_observed )) && break", live)
        # Include setup before the UUID: window/ordinal/pass bounds belong to
        # this fixture and must be checked within the same extracted region.
        completion_fault = deploy.split(
            "# The preceding mapping independently proves", 1)[1].split(
            'PASS_LOADED_COMPLETION_HANDOFF=', 1)[0]
        self.assertIn("completion_fault_window=4", completion_fault)
        self.assertIn("completion_fault_nth=65535", completion_fault)
        self.assertIn("completion_fault_max_passes=16", completion_fault)
        self.assertIn(
            '--table "0 32768 swapz $LOWER 0 $completion_fault_window 0 2 0 1 $completion_fault_nth 2"',
            completion_fault)
        self.assertIn("fault_calls == completion_fault_nth", completion_fault)
        # Eight known zero elisions leave 16,504 nonzero WRITEs. A four-record
        # window therefore guarantees ceil(16,504 / 4) = 4,126 lower attempts
        # per pass, so 16 bounded passes always reach fault ordinal 65,535.
        self.assertIn(
            "for ((fault_pass = 1; fault_pass <= completion_fault_max_passes; ++fault_pass)); do",
            completion_fault)
        self.assertGreaterEqual(16 * 4126, 65535)
        self.assertIn("(( fault_writer_rc == 0 )) || break", completion_fault)
        self.assertIn("(( fault_writer_rc == 1 )) ||", completion_fault)
        self.assertIn(">>\"$SESSION/completion-fault-writer.log\"",
                      completion_fault)
        for field in ("fault_batches", "fault_active", "fault_failed",
                      "fault_calls", "fault_injected", "fault_upper_err",
                      "fault_passes"):
            self.assertIn(field, completion_fault)
        self.assertIn(
            "completion-handoff fault invariant mismatch:", completion_fault)
        # The live mapping above proves handoff execution. This fresh fault
        # mapping may legitimately observe zero offloads before terminal failure.
        self.assertNotIn("fault_batches > 0", completion_fault)

    def test_worker_yields_after_finite_window_and_preserves_fifo(self):
        # Assert the finite-quantum semantics, not one obsolete decrement idiom.
        worker = body("swapz_worker_pass")
        self.assertIn("SWAPZ_WORK_QUANTUM_BIOS", worker)
        self.assertIn("while (remaining && !list_empty(&local))", worker)
        self.assertIn("remaining -= processed_bios", worker)
        self.assertIn("unsigned int processed_bios = 1", worker)
        self.assertIn("list_splice_init(&local, &ctx->incoming)", worker)
        self.assertIn("mod_delayed_work(ctx->workqueue, &ctx->worker, 0)", worker)
        self.assertIn("cond_resched()", worker)
        self.assertLess(worker.index("remaining -= processed_bios"),
                        worker.rindex("list_splice_init(&local, &ctx->incoming)"))
        self.assertLess(worker.index("swapz_flush_window(ctx)"),
                        worker.rindex("list_splice_init(&local, &ctx->incoming)"))

    def test_shutdown_completes_all_accepted_queued_bios(self):
        worker = body("swapz_worker_pass")
        drain = body("swapz_drain")
        self.assertIn("for (;;)", worker)
        self.assertIn("remaining = SWAPZ_WORK_QUANTUM_BIOS", worker)
        self.assertIn("if (ctx->accepting)", worker)
        self.assertIn("mod_delayed_work(ctx->workqueue, &ctx->worker, 0)", worker)
        self.assertIn("cond_resched();", worker)
        self.assertLess(worker.index("if (ctx->accepting)"),
                        worker.rindex("cond_resched();"))
        self.assertIn("drain_workqueue(ctx->workqueue)", drain)
        self.assertIn("swapz drain invariant: accepted BIOs remain", drain)
        self.assertIn("ctx->authority.batch_pending", drain)
        self.assertIn("ctx->authority.in_flight", drain)
        self.assertIn("swapz_fail(ctx, -EUCLEAN)", drain)

    def test_raw_read_slots_verify_authority_and_never_seed_swz_cache(self):
        import subprocess
        import tempfile

        def definition(name):
            match = re.search(r"static\s+(?:int|void|bool)\s+" + name +
                              r"\s*\([^;]*?\)\s*\{", DM, re.S)
            self.assertIsNotNone(match)
            return match.group(0) + body(name) + "}\n"

        start = DM.index("struct swapz_read_slot {")
        end = DM.index("\n};", start) + 3
        source = r'''
/* Execute the real target selection, extent validation, decode and completion bodies. */
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
#include "authority.h"
#include "engine.h"
typedef uint8_t u8;
typedef uint64_t u64;
#define SWAPZ_SECTORS 8U
#define REQ_OP_READ 0U
#define REQ_PREFLUSH 0x10U
#define REQ_FUA 0x20U
#define bio_op(bio) ((bio)->op)
#define READ_ONCE(value) (value)
struct completion { int done; };
struct bio { struct { unsigned long bi_sector; } bi_iter; unsigned int op, bi_opf; };
struct swapz_dm { struct swapz_map *maps; struct swapz_authority authority;
                 swapz_u32 physical_blocks; };
static unsigned int engine_reads, seeds, waits, independence_calls;
static bool independent = true;
static u64 clock_ns;
static u64 ktime_get_ns(void) { return ++clock_ns; }
static u64 swapz_elapsed_ns(u64 a, u64 b) { return b - a; }
static void wait_for_completion(struct completion *done) { assert(done->done); waits++; }
static bool swapz_read_can_parallel(struct swapz_dm *ctx, struct bio *bio)
{ (void)ctx; (void)bio; independence_calls++; return independent; }
void swapz_engine_invalidate_read_cache(struct swapz_engine *engine)
{ engine->read_cache_valid = 0; }
int swapz_engine_read_page(struct swapz_engine *engine, swapz_u32 logical,
                          swapz_u8 *output, swapz_u16 capacity, swapz_u16 *bytes)
{ (void)engine; (void)logical; (void)output; (void)capacity; (void)bytes;
  engine_reads++; return -EIO; }
int swapz_engine_seed_read_range(struct swapz_engine *engine, swapz_u32 start,
                                swapz_u8 extent, swapz_u8 first, swapz_u8 blocks)
{ (void)engine; (void)start; (void)extent; (void)first; (void)blocks; seeds++; return 0; }
void swapz_unpredict_delta64(const void *src, void *dst)
{ (void)src; (void)dst; assert(false); }
void swapz_unpredict_delta64_shuf8(const void *src, void *scratch, void *dst)
{ (void)src; (void)scratch; (void)dst; assert(false); }
static int LZ4_decompress_safe(const void *src, void *dst, int length, int capacity)
{ (void)src; (void)dst; (void)length; (void)capacity; assert(false); return -1; }
/* Insert actual struct swapz_read_slot and target function definitions here. */
''' + DM[start:end] + "\n" + "\n".join(definition(name) for name in (
            "swapz_map_extent_bounds_valid",
            "swapz_parallel_read_extent_mapped", "swapz_parallel_read_extent",
            "swapz_read_slot_prepare", "swapz_read_slot_run",
            "swapz_finish_read_slot_range")) + r'''
int main(void)
{
    struct swapz_map maps[2] = {{0}};
    swapz_u8 classes[8] = {0};
    swapz_u16 live[8] = {0};
    u8 raw[SWAPZ_BLOCK_BYTES], outputs[2 * SWAPZ_BLOCK_BYTES];
    struct swapz_dm ctx = {.maps = maps, .physical_blocks = 8};
    struct bio bio = {.bi_iter.bi_sector = 0, .op = REQ_OP_READ};
    struct swapz_read_slot slot = {.ctx = &ctx};
    swapz_u32 start;
    swapz_u8 blocks;
    unsigned int i;

    for (i = 0; i < sizeof(raw); ++i) raw[i] = (u8)(i * 13 + i / 17);
    maps[0] = (struct swapz_map){.valid = 1, .raw = 1, .start_block = 3,
        .extent_blocks = 1, .payload_length = SWAPZ_BLOCK_BYTES,
        .raw_crc32c = swapz_crc32c_bytes(raw, sizeof(raw)), .generation = 7};
    classes[3] = 1; live[3] = 1;
    ctx.authority = (struct swapz_authority){.maps = maps, .logical_pages = 2,
        .physical_blocks = 8, .extent_classes = classes, .live_records = live};
    /* RAW never enters compressed coalescing; asynchronous fan-out opts in. */
    assert(!swapz_parallel_read_extent(&ctx, &bio, &start, &blocks, false));
    assert(swapz_parallel_read_extent(&ctx, &bio, &start, &blocks, true));
    assert(start == 3 && blocks == 1 && independence_calls == 1);
    independent = false;
    assert(!swapz_parallel_read_extent(&ctx, &bio, &start, &blocks, true));
    independent = true;
    bio.bi_opf = REQ_FUA;
    assert(!swapz_parallel_read_extent(&ctx, &bio, &start, &blocks, true));
    bio.bi_opf = REQ_PREFLUSH;
    assert(!swapz_parallel_read_extent(&ctx, &bio, &start, &blocks, true));
    bio.bi_opf = 0; bio.op = 1;
    assert(!swapz_parallel_read_extent(&ctx, &bio, &start, &blocks, true));
    bio.op = REQ_OP_READ; maps[0].extent_blocks = 2;
    assert(!swapz_parallel_read_extent(&ctx, &bio, &start, &blocks, true));
    maps[0].extent_blocks = 1; maps[0].start_block = 8;
    assert(!swapz_parallel_read_extent(&ctx, &bio, &start, &blocks, true));
    maps[0].start_block = 3;

    slot.engine.read_scratch = raw; slot.raw = true;
    swapz_read_slot_prepare(&slot, 3, 1);
    assert(!slot.raw && slot.bio_count == 0);
    slot.raw = true; slot.bio_count = 2; slot.bios[0] = slot.bios[1] = &bio;
    slot.read_pages = outputs;
    memset(outputs, 0, sizeof(outputs));
    assert(swapz_read_slot_run(&slot) == 0);
    assert(!memcmp(raw, outputs, sizeof(raw)));
    assert(!memcmp(raw, outputs + sizeof(raw), sizeof(raw)));
    assert(engine_reads == 0);
    /* A corrupt RAW page must fail through the real authority CRC verifier. */
    raw[101] ^= 1;
    assert(swapz_read_slot_run(&slot) == -EBADMSG);
    raw[101] ^= 1;
    classes[3] = 0;
    assert(swapz_read_slot_run(&slot) == -EUCLEAN);
    classes[3] = 1; maps[0].raw = 0;
    assert(swapz_read_slot_run(&slot) == -ESTALE);
    maps[0].raw = 1; maps[0].start_block = 4;
    assert(swapz_read_slot_run(&slot) == -ESTALE);
    maps[0].start_block = 3;
    slot.extent_blocks = 2; maps[0].extent_blocks = 2;
    assert(swapz_read_slot_run(&slot) == -EUCLEAN);
    slot.extent_blocks = maps[0].extent_blocks = 1;

    /* Lower failure joins once and publishes no successful physical work. */
    slot.lower_done.done = 1; slot.lower_submitted = true; slot.lower_error = -EIO;
    slot.lower_blocks = 1; slot.lower_start_ns = 1; slot.lower_end_ns = 3;
    assert(swapz_finish_read_slot_range(&slot) == -EIO);
    assert(!slot.lower_submitted && !slot.physical_read_reqs && seeds == 0);
    slot.lower_submitted = true; slot.lower_error = 0;
    assert(swapz_finish_read_slot_range(&slot) == 0);
    assert(slot.physical_read_reqs == 1 && slot.physical_read_bytes == 4096);
    assert(seeds == 0 && waits == 2);
    slot.raw = false; slot.lower_submitted = true;
    assert(swapz_finish_read_slot_range(&slot) == 0 && seeds == 1);
    return 0;
}
'''
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            (path / "probe.c").write_text(source)
            subprocess.run(["cc", "-std=c11", "-O1", "-Wall", "-Wextra", "-Werror",
                            "-I", str(ROOT / "src/kernel"), str(path / "probe.c"),
                            str(ROOT / "src/kernel/authority.c"),
                            str(ROOT / "src/kernel/codec.c"), "-o", str(path / "probe")],
                           check=True, capture_output=True, text=True)
            subprocess.run([str(path / "probe")], check=True)
        concurrent = body("swapz_try_concurrent_read_slots")
        self.assertRegex(concurrent,
                         r"if \(!slot->raw\)\s+swapz_engine_prime_read_slot")
        self.assertRegex(concurrent,
                         r"if \(!slot->raw\)\s+swapz_engine_absorb_read_slot")

    def test_rejected_read_batches_charge_single_bio_quantum(self):
        import subprocess
        import tempfile

        worker = body("swapz_worker_pass")
        start = worker.index("unsigned int processed_bios = 1;")
        end = worker.index("entry = list_first_entry(&local,", start)
        # Execute the real dispatch selection, including the success gotos.
        # A rejected probe owns no BIOs; its output count is not authoritative.
        dispatch = worker[start:end]
        source = r'''
#include <assert.h>
#include <stdbool.h>
struct probe {
    unsigned int batch, slots, rejected, slot_calls, batch_calls, op;
};
/* The real dispatch source includes observational ID178 READ timing only;
 * this probe verifies the unchanged BIO quantum and reject/success gotos. */
typedef unsigned long long u64;
static u64 ktime_get_ns(void) { return 1; }
static void swapz_lane_gap_note_owner_read(struct probe *ctx,
                                            u64 start, u64 end, unsigned int count)
{ (void)ctx; (void)start; (void)end; (void)count; }
struct bio { unsigned int op; };
struct swapz_bio_ref { struct bio *bio; };
#define REQ_OP_READ 0U
#define bio_op(bio) ((bio)->op)
#define list_first_entry(head, type, member) ((type *)(head))
static bool swapz_try_parallel_read_batch(struct probe *ctx, void *local,
                                        unsigned int remaining,
                                        unsigned int *processed)
{
    (void)local; (void)remaining;
    ctx->batch_calls++;
    *processed = ctx->batch ? ctx->batch : ctx->rejected;
    return ctx->batch != 0;
}
static bool swapz_try_concurrent_read_slots(struct probe *ctx, void *local,
                                          unsigned int remaining,
                                          unsigned int *processed)
{
    (void)local; (void)remaining;
    ctx->slot_calls++;
    *processed = ctx->slots ? ctx->slots : ctx->rejected;
    return ctx->slots != 0;
}
static unsigned int charge(struct probe *ctx, unsigned int remaining)
{
    struct bio bio = {ctx->op};
    struct swapz_bio_ref local = {&bio};
DISPATCH
    return processed_bios;
processed_bio:
    return processed_bios;
}
int main(void)
{
    struct probe ctx = {0};
    unsigned int remaining, completed = 0, count;
    assert(charge(&ctx, 64) == 1); /* coalescer clears count on rejection */
    ctx.rejected = 37;
    assert(charge(&ctx, 64) == 1); /* any rejected speculative output */
    ctx.batch = 5; ctx.slot_calls = 0;
    assert(charge(&ctx, 64) == 5 && ctx.slot_calls == 0);
    ctx.batch = 0; ctx.slots = 3;
    assert(charge(&ctx, 64) == 3);
    ctx.batch = 5; ctx.slot_calls = 0; ctx.batch_calls = 0;
    assert(charge(&ctx, 1) == 1);
    assert(ctx.batch_calls == 0 && ctx.slot_calls == 0);
    ctx.op = 1; ctx.batch = 5; ctx.slots = 3;
    ctx.batch_calls = 0; ctx.slot_calls = 0;
    assert(charge(&ctx, 64) == 1);
    assert(ctx.batch_calls == 0 && ctx.slot_calls == 0);
    ctx.op = REQ_OP_READ; ctx.batch = 0; ctx.slots = 0;
    for (remaining = 64; remaining; remaining -= count) {
        count = charge(&ctx, remaining);
        assert(count == 1 && count <= remaining);
        completed += count;
    }
    assert(completed == 64);
    return 0;
}
'''.replace("DISPATCH", dispatch)
        with tempfile.TemporaryDirectory(prefix="swapz-quantum-") as temp:
            binary = Path(temp) / "quantum"
            compiled = subprocess.run(
                ["cc", "-std=c11", "-Wall", "-Wextra", "-Werror", "-x", "c",
                 "-", "-o", str(binary)], input=source, text=True,
                capture_output=True, timeout=HANG_GUARD_SECONDS)
            self.assertEqual(compiled.returncode, 0, compiled.stderr)
            executed = subprocess.run([str(binary)], cwd=temp,
                                      capture_output=True, text=True, timeout=HANG_GUARD_SECONDS)
            self.assertEqual(executed.returncode, 0, executed.stderr)

    def test_authority_shared_release_cursor_avoids_kernel_current_macro(self):
        authority = (ROOT / "src/kernel/authority.c").read_text()
        release = source_body("swapz_verify_shared_extent_release", authority)
        self.assertIn("swapz_u32 current_logical, last_logical = none, visited_pages = 0;", release)
        self.assertIn("while (current_logical != none)", release)
        self.assertNotIn("swapz_u32 current, last", release)
        self.assertNotIn("while (current != none)", release)
        # Production release is bounded by its segment; only callers without
        # page lists reach the full-map scan. Reuse keeps the full proof.
        listed, unlisted = release.split("return 0;\n\t}\n", 1)
        self.assertIn("if (found != expected_references)", listed)
        self.assertNotIn("logical < a->logical_pages", listed)
        self.assertIn("logical < a->logical_pages", unlisted)
        for owner in ("swapz_prove_dead_segment",
                      "swapz_verify_recovery_victim_dead_for_transition"):
            self.assertIn("swapz_require_dead_proof(",
                          source_body(owner, authority))
        # Removing mappings erases nothing. It checks the segment's own list and
        # leaves the full-map proof to reuse and TRIM.
        for owner in ("swapz_discard_page", "swapz_finish_single",
                      "swapz_finish"):
            owner_body = source_body(owner, authority)
            self.assertIn("swapz_verify_final_segment_maps(", owner_body)
            self.assertNotIn("swapz_verify_segment_authoritative_maps(",
                             owner_body)
        # Without shared proofs, both helpers keep the scan for one segment.
        for helper in ("swapz_require_dead_proof",
                       "swapz_verify_final_segment_maps"):
            helper_body = source_body(helper, authority)
            self.assertLess(
                helper_body.index("if (!a->segment_proven_dead)"),
                helper_body.index("swapz_verify_segment_authoritative_maps("))
        # Opening a segment withdraws its proof before anything is staged.
        claim = source_body("swapz_claim_dead_segment", authority)
        self.assertLess(claim.index("a->segment_proven_dead[segment] = 0"),
                        claim.index("a->open_segment = segment"))

    def test_raw_crc_protection_and_gc_relocation(self):
        auth = (ROOT / "src/kernel/authority.c").read_text()
        auth_h = (ROOT / "src/kernel/authority.h").read_text()
        engine = (ROOT / "src/kernel/engine.c").read_text()
        dm = (ROOT / "src/kernel/dm-target.c").read_text()
        self.assertIn("raw_crc32c", auth_h)
        self.assertIn("_Static_assert(sizeof(struct swapz_map) == 20", auth_h)
        self.assertIn("extent_sequence_delta", auth_h)
        self.assertIn("segment_sequence_base", auth_h)
        self.assertIn("swapz_enable_extent_sequence_index(", dm)
        self.assertIn("kvfree(ctx->extent_sequence_delta)", dm)
        self.assertIn("kvfree(ctx->segment_sequence_base)", dm)
        sequence_delta = source_body("swapz_extent_sequence_delta_for", auth)
        self.assertIn("sequence - base > (swapz_u8)~0U", sequence_delta)
        sequence_reset = source_body("swapz_claim_dead_segment", auth)
        self.assertIn("extent_sequence_delta + start", sequence_reset)
        self.assertIn("segment_sequence_base[segment] = 0", sequence_reset)
        self.assertIn("swapz_verify_raw(", auth)
        self.assertIn("swapz_crc32c_bytes(raw_page, SWAPZ_BLOCK_BYTES)", auth)
        engine_read = source_body("swapz_engine_read_page", engine)
        observed_authority = source_body(
            "swapz_read_observed_authority", auth)
        self.assertLess(engine_read.index("observed.raw"),
                        engine_read.index("observed.payload_offset"))
        self.assertLess(observed_authority.index("current_map->raw"),
                        observed_authority.index("current_map->payload_offset"))
        self.assertIn("swapz_verify_raw(&ctx->authority, logical, ctx->read_page)",
                      body("swapz_read"))
        self.assertIn("swapz_verify_raw(&ctx->authority, logical, ctx->input_page)",
                      body("swapz_gc_move_raw"))

    def test_gc_explicitly_forbids_paused_open_and_victim(self):
        authority = (ROOT / "src/kernel/authority.c").read_text()
        gc = body("swapz_gc_compact_one_inner")
        begin = source_body("swapz_gc_begin_rotation", authority)
        commit = source_body("swapz_gc_commit_rotation", authority)
        roll_forward = source_body("swapz_gc_roll_forward_rotation", authority)
        advance = source_body("swapz_gc_advance_rotation_destination", authority)
        eligible = source_body("swapz_dead_segment_eligible", authority)
        recovery = body("swapz_gc_recovery_validate")
        recovery_advance = body("swapz_gc_recovery_advance_destination")
        self.assertIn("a->gc_forbidden_open = a->open_segment", begin)
        self.assertIn("a->gc_forbidden_victim = victim", begin)
        self.assertIn("segment == a->gc_forbidden_open", eligible)
        self.assertIn("segment == a->gc_forbidden_victim", eligible)
        self.assertIn("victim != a->gc_forbidden_victim", commit)
        self.assertIn("dest == a->gc_forbidden_open", commit)
        self.assertIn(
            "a->gc_forbidden_victim != recovery->victim", recovery)
        self.assertIn(
            "a->gc_forbidden_open != recovery->forbidden_open", recovery)
        self.assertIn("swapz_gc_begin_rotation(a, victim)", gc)
        self.assertIn("swapz_gc_recovery_roll_forward(ctx)", gc)
        self.assertIn("swapz_gc_commit_rotation(a, victim)", gc)
        self.assertIn(
            "swapz_claim_dead_segment(a, evacuated_victim, probe_start)",
            roll_forward)
        self.assertIn(
            "a->segment_foreground[exhausted_destination] = 1",
            roll_forward)
        self.assertIn(
            "a->segment_foreground[evacuated_victim] = 0",
            roll_forward)
        self.assertIn(
            "a->gc_forbidden_victim = exhausted_destination",
            roll_forward)
        self.assertIn("a->gc_destination = evacuated_victim", roll_forward)
        self.assertIn(
            "swapz_verify_recovery_victim_dead(a, segment, 1)", advance)
        self.assertLess(
            advance.index("swapz_claim_dead_segment(a, segment, probe_start)"),
            advance.index("a->segment_foreground[blocked_destination] = 1"))
        self.assertIn("segment == blocked_destination", advance)
        self.assertIn("a->gc_destination = segment", advance)
        self.assertIn(
            "swapz_gc_advance_rotation_destination(", recovery_advance)
        self.assertIn(
            "recovery->destination = a->gc_destination", recovery_advance)
        self.assertIn("goto retry_relocation", gc)
        self.assertIn("recovery_rebound", gc)
        self.assertIn("error = -EUCLEAN", gc)
        self.assertIn("swapz_enable_segment_rotation(&ctx->authority", body("swapz_ctr"))
        self.assertIn("!ctx->segment_roles[segment]", body("swapz_gc_choose_victim"))
        self.assertIn("a->segment_foreground[dest] = 1", commit)
        self.assertIn("a->segment_foreground[victim] = 0", commit)

    def test_optional_write_verify_before_raw_publication(self):
        ctor = body("swapz_ctr")
        verifier = body("swapz_verify_raw_write")
        for name in ("swapz_gc_move_raw", "swapz_raw_write"):
            raw = body(name)
            self.assertLess(raw.index("swapz_verify_raw_write(ctx"),
                            raw.index("swapz_finish_raw(&ctx->authority"))
        self.assertIn("engine.verify_after_write = verify", ctor)
        self.assertIn("verify > 1U", ctor)
        self.assertIn("if (!ctx->engine.verify_after_write)", verifier)
        self.assertIn("return memcmp(", verifier)
        self.assertIn("-EBADMSG", verifier)

    def test_attempted_and_completed_lower_io_are_distinct(self):
        lower = body("swapz_lower")
        self.assertLess(lower.index("ctx->lower_write_submitted_reqs++"),
                        lower.index("error = swapz_dm_io(&req"))
        self.assertLess(lower.index("error = swapz_dm_io(&req"),
                        lower.index("ctx->physical_write_reqs++"))
        self.assertIn("one_page_windows", body("swapz_flush_window"))
        self.assertIn("worker_requeues", body("swapz_worker_pass"))

    def test_online_batching_bounded_and_barrier_first(self):
        admitted = body("swapz_map")
        ctor = body("swapz_ctr")
        drain = body("swapz_drain")
        worker = body("swapz_worker_pass")
        self.assertNotIn("msecs_to_jiffies", admitted)
        self.assertIn("REQ_PREFLUSH | REQ_FUA", admitted)
        self.assertIn("bio_op(bio) != REQ_OP_WRITE", admitted)
        self.assertIn("queue_delayed_work(ctx->workqueue", admitted)
        self.assertIn("mod_delayed_work(ctx->workqueue", admitted)
        self.assertIn("INIT_DELAYED_WORK(&ctx->worker", ctor)
        self.assertIn("ctx->window_size_counts[count]++", body("swapz_flush_window"))
        self.assertIn("ctx->one_page_close_reasons[close_reason]++",
                      body("swapz_flush_window"))
        self.assertIn("win1_read_conflict=%llu win1_read_unrelated=%llu",
                      body("swapz_status"))
        self.assertIn("win1_deadline=%llu win1_pack_ready=%llu",
                      body("swapz_status"))
        for field in ("win1_pack_tail_target=%llu",
                      "win1_pack_read_bypass=%llu",
                      "win1_pack_wave_interrupted=%llu"):
            self.assertIn(field, body("swapz_status"))
        flush = body("swapz_flush_window")
        self.assertIn("win1_pack_tail_target = count == 1U", flush)
        self.assertIn("ctx->retained_tail_target == 1U", flush)
        self.assertIn("win1_pack_read_bypass = count == 1U", flush)
        self.assertIn("ctx->retained_window_read_bypasses", flush)
        self.assertIn("win1_pack_wave_interrupted = count == 1U", flush)
        self.assertIn("ctx->retained_wave_interrupted", flush)
        self.assertIn("ctx->win1_pack_tail_target++", flush)
        self.assertIn("ctx->win1_pack_read_bypass++", flush)
        self.assertIn("ctx->win1_pack_wave_interrupted++", flush)
        self.assertIn("ctx->window_bins[0]++", body("swapz_flush_window"))
        self.assertIn("ctx->window_bins[5]++", body("swapz_flush_window"))
        self.assertIn("gc_read_reqs=%llu gc_write_reqs=%llu", DM)
        self.assertIn("ctx->gc_read_reqs += ctx->physical_read_reqs - before_read_reqs",
                      body("swapz_gc_compact_one_inner"))
        self.assertIn("flush_delayed_work(&ctx->worker)", drain)
        self.assertLess(worker.index("swapz_flush_window(ctx)"),
                        worker.index("list_splice_init(&local, &ctx->incoming)"))

    def test_gc_uses_committed_actual_payload_lengths(self):
        authority = (ROOT / "src/kernel/authority.c").read_text()
        self.assertIn("payload_lengths[index] = decoded.payload_length", authority)
        self.assertIn(".payload_length = payload_lengths[index]", authority)
        self.assertIn(".payload_length = SWAPZ_BLOCK_BYTES", authority)
        self.assertIn("peeked->payload_length != current_map->payload_length", authority)
        self.assertIn("ctx->gc_cost_policy", body("swapz_gc_choose_victim"))
        self.assertIn("gc_selected_live_bytes", body("swapz_gc_choose_victim"))
        # READ coalescing telemetry may appear in global status; GC cost must
        # still expose no synthetic/coalesced GC-byte estimator.
        self.assertNotIn("gc_coalesc", body("swapz_status"))

    def test_worker_close_reasons_cover_dependencies_and_control(self):
        flush = body("swapz_flush_window")
        write = body("swapz_accept_write")
        process = body("swapz_process")
        worker = body("swapz_worker_pass")
        status = body("swapz_status")
        # The implementation snapshots the primary reason before resetting
        # next_window_close so the singleton cross-tab and legacy marginal
        # counter must index the same captured value.
        self.assertIn("ctx->window_close_reasons[close_reason]++", flush)
        self.assertIn("ctx->next_window_close = SWAPZ_CLOSE_UNKNOWN", flush)
        self.assertLess(flush.index("if (!count)"),
                        flush.index("ctx->window_close_reasons[close_reason]++"))
        self.assertIn("ctx->window_gc_pressure++", flush)
        for cause in ("FULL", "DUPLICATE", "ZERO", "FUA", "RAW"):
            self.assertIn("SWAPZ_CLOSE_" + cause, write)
        for cause in ("PREFLUSH", "READ_CONFLICT", "READ_UNRELATED", "DISCARD"):
            self.assertIn("SWAPZ_CLOSE_" + cause, process)
        for cause in ("QUANTUM", "IDLE", "SHUTDOWN"):
            self.assertIn("SWAPZ_CLOSE_" + cause, worker)
        for status_key in ("close_unknown", "close_full", "close_duplicate",
                           "close_zero", "close_fua", "close_raw",
                           "close_read_conflict", "close_read_unrelated",
                           "close_discard", "close_preflush", "close_quantum",
                           "close_idle", "close_shutdown", "close_other",
                           "window_gc_pressure"):
            self.assertIn(status_key + "=%llu", status)
        self.assertIn("swapz_flush_window(ctx)", process)
        self.assertIn("swapz_flush_window(ctx)", worker)

    def test_alpha10_open_age_counts_one_per_window_before_io(self):
        admitted = body("swapz_window_admit_clock")
        flush = body("swapz_flush_window")
        write = body("swapz_accept_write")
        status = body("swapz_status")
        self.assertIn("if (!ctx->batch_count)", admitted)
        self.assertIn("ctx->window_first_ns = ktime_get_ns()", admitted)
        self.assertEqual(write.count("swapz_window_admit_clock(ctx)"), 2)
        self.assertIn("end_ns = ktime_get_ns()", flush)
        self.assertIn("ctx->window_first_ns = 0", flush)
        self.assertLess(flush.index("ctx->window_age_sum_ns += open_age_ns"),
                        flush.index("swapz_order_window(ctx)"))
        for counter in ("window_age_le_100us++",
                        "window_age_101_1000us++", "window_age_gt_1000us++"):
            self.assertIn(counter, flush)
        for field in ("age_le100us", "age_101_1000us", "age_gt1000us",
                      "age_sum_ns", "age_max_ns"):
            self.assertIn(field + "=%llu", status)
        self.assertIn("#include <linux/ktime.h>", DM)

    def test_alpha20_worker_restores_finite_snapshot_requeue(self):
        worker = body("swapz_worker_pass")
        header = (ROOT / "src/kernel/window-policy.h").read_text()
        status = body("swapz_status")
        self.assertIn("for (;;)", worker)
        self.assertIn("remaining = SWAPZ_WORK_QUANTUM_BIOS;", worker)
        self.assertLess(worker.index("for (;;)"),
                        worker.index("remaining = SWAPZ_WORK_QUANTUM_BIOS;"))
        self.assertIn("while (remaining && !list_empty(&local))", worker)
        self.assertIn("remaining -= processed_bios", worker)
        self.assertIn("unsigned int processed_bios = 1", worker)
        self.assertIn("list_splice_tail_init(&ctx->incoming, &local)", worker)
        self.assertIn("list_splice_init(&local, &ctx->incoming)", worker)
        self.assertIn("if (ctx->accepting) {", worker)
        self.assertIn("ctx->worker_requeues++", worker)
        self.assertIn("mod_delayed_work(ctx->workqueue, &ctx->worker, 0)", worker)
        self.assertLess(worker.index("list_splice_init(&local, &ctx->incoming)"),
                        worker.index("ctx->worker_requeues++"))
        self.assertIn("cond_resched();", worker)
        self.assertNotIn("swapz_worker_can_inline_drain", worker)
        self.assertNotIn("swapz_worker_can_inline_drain", header)
        self.assertNotIn("worker_inline_drains", status)
        self.assertIn("hrtimer_cancel(&ctx->retention_timer)", body("swapz_drain"))
        self.assertIn("drain_workqueue(ctx->workqueue)", body("swapz_drain"))
        self.assertIn("swapz_flush_window(ctx)", worker)

    def test_retained_burst_target_learns_only_from_admitted_tail(self):
        flush = body("swapz_flush_window")
        worker = body("swapz_worker_pass")
        sample = body("swapz_sample_pack_tail_locked")
        status = body("swapz_status")
        policy = (ROOT / "src/kernel/window-policy.h").read_text()
        self.assertIn("swapz_window_initial_burst_target", policy)
        self.assertIn("swapz_window_grow_burst_target", policy)
        self.assertIn("swapz_window_shrink_burst_target", policy)
        self.assertIn("swapz_window_burst_close_ready", policy)
        self.assertIn("ctx->retained_chain_completed", flush)
        self.assertIn("if (chain_continues)", flush)
        self.assertIn("unsigned int chain = packed_close ?", flush)
        self.assertIn("count : (unsigned int)ctx->retained_chain_completed + count", flush)
        self.assertIn("ctx->pack_close_pending_tail_sample = packed_close", flush)
        self.assertIn("list_for_each_entry(entry, local, list)", sample)
        self.assertIn("list_for_each_entry(entry, &ctx->incoming, list)", sample)
        self.assertLess(sample.index("list_for_each_entry(entry, local, list)"),
                        sample.index("list_for_each_entry(entry, &ctx->incoming, list)"))
        self.assertIn("swapz_plain_retained_write(entry->bio)", sample)
        self.assertIn("if (!ctx->pack_close_pending_tail_sample)", sample)
        self.assertIn("if (swapz_has_inflight(ctx))", sample)
        self.assertLess(sample.index("if (swapz_has_inflight(ctx))"),
                        sample.index("room = ctx->retained_chain_completed"))
        self.assertIn("staged_tail = min_t(swapz_u8, ctx->batch_count, room)", sample)
        self.assertLess(sample.index("staged_tail = min_t(swapz_u8, ctx->batch_count, room)"),
                        sample.index("list_for_each_entry(entry, local, list)"))
        self.assertIn("queued_tail++", sample)
        self.assertIn("ctx->retained_chain_completed,\n\t\t\tstaged_tail, ctx->max_window", sample)
        self.assertNotIn("ctx->retained_chain_completed,\n\t\t\ttail, ctx->max_window", sample)
        self.assertNotIn("swapz_window_post_pack_sample_ready", policy)
        self.assertNotIn("swapz_window_post_pack_learning_tail", policy)
        self.assertNotIn("swapz_window_post_pack_close_target", policy)
        self.assertNotIn("base_completed", sample)
        self.assertIn("if (tail == 1U)", sample)
        self.assertIn("ctx->retained_tail_target = 0", sample)
        self.assertIn("ctx->single_tail_deferrals++", sample)
        self.assertIn("ctx->retained_single_tail_deferred = true", sample)
        self.assertIn("ctx->single_tail_other_clears++", sample)
        self.assertIn("tail, queued_tail,", sample)
        self.assertIn("swapz_window_sampled_tail_target(", policy)
        self.assertIn("tail < SWAPZ_WINDOW_DRY_PACK_MIN_RECORDS", policy)
        self.assertIn("ctx->retained_single_tail_deferred = false", sample)
        self.assertNotIn("ctx->single_pack_deferred && !ctx->retained_tail_target", sample)
        map_body = body("swapz_map")
        process_body = body("swapz_process")
        parallel_slots = body("swapz_try_concurrent_read_slots")
        parallel_batch = body("swapz_try_parallel_read_batch")
        self.assertNotIn("closed_small_tail_target", DM)
        self.assertNotIn("closed_small_tail_deadline_ns", DM)
        self.assertNotIn("swapz_note_closed_small_tail_companion_locked", DM)
        self.assertNotIn("swapz_arm_closed_small_tail_observation", DM)
        self.assertNotIn("suppressed_tail_", DM)
        self.assertNotIn("SWAPZ_SUPPRESSED_TAIL_RESUBMIT_NS", policy)
        self.assertIn("!prefix_open || saw_independent_read", sample)
        self.assertIn("queued_tail && ctx->retained_wave_read_seen", sample)
        self.assertIn("scan_truncated ? 0 :", sample)
        self.assertIn("scanned_bios++ >= SWAPZ_WORK_QUANTUM_BIOS", sample)
        self.assertIn("swapz_tail_read_is_independent_locked(", sample)
        independent = body("swapz_tail_read_is_independent_locked")
        self.assertIn("ctx->batch[index].logical == logical", independent)
        self.assertIn("queued_writes[index] == logical", independent)
        self.assertIn("bio_sectors(bio) != SWAPZ_SECTORS", independent)
        self.assertIn("ctx->authority.batch_pending", independent)
        self.assertNotIn("ctx->retained_wave_read_seen = true", sample)
        self.assertIn("prefix_open = false", sample)
        self.assertIn("ctx->retained_wave_read_seen = true", process_body)
        self.assertIn("ctx->retained_wave_read_seen = true", parallel_slots)
        self.assertIn("ctx->retained_wave_read_seen = true", parallel_batch)
        self.assertNotIn("retained_wave_read_seen", map_body)
        replay = (ROOT / "tests/runtime/benchmark/io-replay.py").read_text()
        runner = (ROOT / "tests/tools/run-tests.py").read_text()
        self.assertNotIn("SUPPRESSED_TAIL_FIELDS", replay)
        self.assertNotIn("SUPPRESSED_TAIL_FIELDS", runner)
        self.assertNotIn("suppressed_tail_", replay)
        self.assertNotIn("suppressed_tail_", runner)
        for field in ("pack_close_tail_target_2", "pack_close_tail_target_3",
                      "pack_close_tail_target_4"):
            self.assertIn(field + "=%llu", status)
            self.assertIn("ctx->" + field, status)
            self.assertIn(f'"{field}"', replay)
            self.assertIn(f'"{field}"', runner)
        self.assertIn("swapz_sample_pack_tail_locked(ctx, &local)", worker)
        top_finalize = worker.index("while (swapz_has_inflight(ctx))")
        top_sample = worker.index("swapz_sample_pack_tail_locked(ctx, &local)",
                                  top_finalize)
        top_splice = worker.index("list_splice_init(&ctx->incoming, &local)",
                                  top_sample)
        self.assertLess(top_sample, top_splice)
        processed = worker.index("processed_bio:")
        processed_finalize = worker.index(
            "swapz_finalize_inflight_write(ctx, false)", processed)
        processed_sample = worker.index(
            "swapz_sample_pack_tail_locked(ctx, &local)", processed_finalize)
        processed_tail = worker.index(
            "if (remaining > 1U && list_empty(&local))", processed_sample)
        self.assertLess(processed_finalize, processed_sample)
        self.assertLess(processed_sample, processed_tail)
        self.assertIn("if (!ctx->batch_count && !swapz_has_inflight(ctx))", worker)
        self.assertIn("swapz_window_shrink_burst_target(", worker)
        self.assertNotIn("!ctx->retained_chain_completed", worker)
        close_ready = body("swapz_retained_pack_close_ready")
        service_dry = body("swapz_service_proven_dry_pack")
        self.assertNotIn("swapz_retained_target_close_ready", DM)
        self.assertIn("swapz_window_service_close_ready(", service_dry)
        self.assertIn("swapz_window_service_close_ready(", policy)
        self.assertNotIn("pack_close_pending_tail_sample", close_ready)
        self.assertIn("ctx->retained_single_tail_deferred && ctx->batch_count == 1U",
                      close_ready)
        self.assertIn("swapz_service_proven_dry_pack(ctx)", close_ready)
        self.assertIn("ctx->batch_count", service_dry)
        self.assertIn("ctx->retained_chain_completed", service_dry)
        self.assertIn("ctx->retained_window_read_bypasses", service_dry)
        self.assertIn("ctx->retained_wave_interrupted", service_dry)
        self.assertIn("swapz_window_post_pack_read_boundary_ready(", service_dry)
        self.assertIn("ctx->retained_post_pack_read_boundary", service_dry)
        boundary_observer = body("swapz_note_post_pack_read_boundary")
        admit_clock = body("swapz_window_admit_clock")
        self.assertIn("ctx->retained_post_pack_read_boundary = true;",
                      boundary_observer)
        self.assertIn("swapz_window_post_pack_read_boundary_observed(",
                      boundary_observer)
        self.assertNotIn("pack_close_pending_tail_sample", boundary_observer)
        self.assertIn("ctx->retained_post_pack_read_boundary = false;",
                      admit_clock)
        self.assertIn("ctx->retained_post_pack_read_boundary = false;",
                      body("swapz_flush_window"))
        self.assertIn("swapz_note_post_pack_read_boundary(ctx);", process_body)
        self.assertIn("swapz_note_post_pack_read_boundary(ctx);", parallel_slots)
        self.assertIn("swapz_note_post_pack_read_boundary(ctx);", parallel_batch)
        self.assertLess(parallel_slots.rfind("if (batch_error)"),
                        parallel_slots.rfind("swapz_note_post_pack_read_boundary(ctx)"))
        self.assertLess(parallel_batch.rfind("if (batch_error)"),
                        parallel_batch.rfind("swapz_note_post_pack_read_boundary(ctx)"))
        boundary_policy = source_body(
            "swapz_window_post_pack_read_boundary_ready", policy)
        self.assertIn("read_serviced_after_tail && !tail_sample_pending",
                      boundary_policy)
        self.assertIn("count < SWAPZ_WINDOW_DRY_PACK_MIN_RECORDS",
                      boundary_policy)
        self.assertIn("!swapz_has_inflight(ctx)", service_dry)
        service_policy = source_body("swapz_window_service_close_ready", policy)
        self.assertIn("if (count < 2U || sampled_tail_target)", service_policy)
        self.assertIn("count >= SWAPZ_WINDOW_DRY_PACK_MIN_RECORDS && lower_idle", service_policy)
        self.assertIn("if (!valid_pack)", service_policy)
        self.assertLess(service_policy.index("if (count < 2U || sampled_tail_target)"),
                        service_policy.index("count >= SWAPZ_WINDOW_DRY_PACK_MIN_RECORDS && lower_idle"))
        self.assertIn("count < SWAPZ_WINDOW_DRY_PACK_MIN_RECORDS",
                      service_policy)
        self.assertIn("return read_bypasses || wave_interrupted",
                      service_policy)
        self.assertIn("return chain_completed || read_bypasses", service_policy)
        self.assertIn("swapz_window_burst_close_ready(", close_ready)
        self.assertIn("retained_burst_target=%u", status)
        self.assertIn("#define SWAPZ_WINDOW_DRY_PACK_MIN_RECORDS 4U", policy)
        self.assertIn("int has_valid_pack", policy)
        self.assertIn("next_local_is_plain_write || admitted_tail_target", policy)
        self.assertIn("count >= SWAPZ_WINDOW_DRY_PACK_MIN_RECORDS", policy)
        self.assertIn("if (count < 2U)", policy)
        accept = body("swapz_accept_write")
        companion = body("swapz_resolve_single_tail_companion")
        self.assertIn("swapz_resolve_single_tail_companion(ctx)", accept)
        self.assertIn("ctx->single_tail_companions++", companion)
        self.assertIn("ctx->retained_single_tail_deferred = false", companion)
        self.assertIn("bool deferred_single_tail = ctx->retained_single_tail_deferred", flush)
        self.assertIn("ctx->win1_deadline_deferred_tail++", flush)
        self.assertIn("ctx->win1_idle_deferred_tail++", flush)
        self.assertIn("ctx->single_tail_other_clears++", flush)
        self.assertIn("ctx->single_tail_other_clears++", worker)
        for field in ("single_tail_deferrals", "single_tail_companions",
                      "win1_deadline_deferred_tail", "win1_idle_deferred_tail",
                      "single_tail_other_clears"):
            self.assertIn(field + "=%llu", status)
            self.assertIn("ctx->" + field, status)
        terminal = body("swapz_account_single_tail_terminal")
        finalize = body("swapz_finalize_inflight_write")
        process = body("swapz_process")
        parallel_batch = body("swapz_try_parallel_read_batch")
        self.assertIn("ctx->single_tail_deferred_start_ns = ktime_get_ns()", sample)
        self.assertNotIn("SWAPZ_SINGLE_TAIL_CUTOFF_NS", DM)
        self.assertNotIn("swapz_window_single_tail_deadline_ns(", DM)
        self.assertNotIn("single_tail_age_cutoff_closes", DM)
        self.assertNotIn("single_tail_cutoff_late_companions", DM)
        self.assertNotIn("single_tail_cutoff_original_deadline_ns", DM)
        deadline = body("swapz_first_record_deadline_ns")
        self.assertIn("swapz_window_retention_deadline_ns(", deadline)
        self.assertNotIn("single_tail_deferred_start_ns", deadline)
        self.assertNotIn("single_tail_deferred_start_ns",
                         body("swapz_retention_deadline_ns"))
        self.assertIn("!ctx->retained_single_tail_deferred", worker)
        self.assertIn("ctx->single_tail_lower_done_seen = false", sample)
        self.assertIn("ctx->single_tail_read_bypass_seen = false", sample)
        self.assertIn("elapsed <= 250000ULL", terminal)
        self.assertIn("elapsed <= 500000ULL", terminal)
        self.assertIn("elapsed <= 1000000ULL", terminal)
        self.assertIn("elapsed <= 1250000ULL", terminal)
        self.assertIn("elapsed <= 1500000ULL", terminal)
        self.assertIn("elapsed <= 1750000ULL", terminal)
        self.assertIn("single_tail_companion_age_1001_1250us", terminal)
        self.assertIn("single_tail_companion_age_1251_1500us", terminal)
        self.assertIn("single_tail_companion_age_1501_1750us", terminal)
        self.assertIn("single_tail_companion_age_gt1750us", terminal)
        self.assertIn("single_tail_companion_after_lower_done", terminal)
        self.assertIn("single_tail_deadline_after_read_bypass", terminal)
        self.assertIn("single_tail_deadline_after_both", terminal)
        self.assertIn("ctx->single_tail_lower_done_seen = true", finalize)
        self.assertIn("swapz_note_single_tail_read_bypass(ctx)", process)
        self.assertIn("swapz_note_single_tail_read_bypass(ctx)", parallel_batch)
        for label, member in (
                ("single_tail_comp_age_le250us", "single_tail_companion_age_le250us"),
                ("single_tail_comp_age_251_500us", "single_tail_companion_age_251_500us"),
                ("single_tail_comp_age_501_1000us", "single_tail_companion_age_501_1000us"),
                ("single_tail_comp_age_gt1000us", "single_tail_companion_age_gt1000us"),
                ("single_tail_comp_age_1001_1250us", "single_tail_companion_age_1001_1250us"),
                ("single_tail_comp_age_1251_1500us", "single_tail_companion_age_1251_1500us"),
                ("single_tail_comp_age_1501_1750us", "single_tail_companion_age_1501_1750us"),
                ("single_tail_comp_age_gt1750us", "single_tail_companion_age_gt1750us"),
                ("single_tail_deadline_age_le250us", "single_tail_deadline_age_le250us"),
                ("single_tail_deadline_age_251_500us", "single_tail_deadline_age_251_500us"),
                ("single_tail_deadline_age_501_1000us", "single_tail_deadline_age_501_1000us"),
                ("single_tail_deadline_age_gt1000us", "single_tail_deadline_age_gt1000us"),
                ("single_tail_comp_after_lower_done", "single_tail_companion_after_lower_done"),
                ("single_tail_comp_after_read_bypass", "single_tail_companion_after_read_bypass"),
                ("single_tail_comp_after_both", "single_tail_companion_after_both"),
                ("single_tail_deadline_after_lower_done", "single_tail_deadline_after_lower_done"),
                ("single_tail_deadline_after_read_bypass", "single_tail_deadline_after_read_bypass"),
                ("single_tail_deadline_after_both", "single_tail_deadline_after_both")):
            self.assertIn(label + "=%llu", status)
            self.assertIn("ctx->" + member, status)

    def test_worker_wall_and_scheduler_cpu_attribution_are_separate(self):
        policy = (ROOT / "src/kernel/window-policy.h").read_text()
        lower = body("swapz_lower")
        accept = body("swapz_accept_write")
        compressor = body("swapz_compress_page")
        read = body("swapz_read")
        flush = body("swapz_flush_window")
        producer = body("swapz_preparation_worker")
        worker = body("swapz_worker_pass")
        status = body("swapz_status")
        totals = body("swapz_preparation_totals_snapshot")
        engine_prepare = source_body("swapz_engine_prepare_batched_run", ENGINE)
        engine_complete = source_body("swapz_engine_complete_batched_run", ENGINE)
        self.assertIn("static inline unsigned long long swapz_elapsed_ns", policy)
        self.assertIn("end_ns >= start_ns ? end_ns - start_ns : 0", policy)
        self.assertIn("section_start = ktime_get_ns();", lower)
        self.assertLess(lower.index("section_start = ktime_get_ns();"),
                        lower.index("error = swapz_dm_io("))
        self.assertIn("ctx->lower_read_wall_ns +=", lower)
        self.assertIn("ctx->lower_write_wall_ns +=", lower)
        self.assertIn("swapz_compress_page(", accept)
        self.assertIn("*lz4_wall_ns += swapz_elapsed_ns", compressor)
        self.assertIn("ctx->decode_wall_ns +=", read)
        self.assertIn("ctx->window_sort_wall_ns +=", flush)
        self.assertIn("ctx->window_commit_wall_ns +=", flush)
        self.assertIn("e->plan_wall_ns +=", engine_prepare)
        self.assertIn("e->publish_wall_ns +=", engine_complete)
        compact = body("swapz_gc_compact_one")
        self.assertIn("ctx->gc_wall_ns +=", compact)
        self.assertIn("#include <linux/sched.h>", DM)
        self.assertNotIn("#include <linux/sched/cputime.h>", DM)
        self.assertNotIn("task_cputime_adjusted(current", DM)
        cpu_sample = body("swapz_worker_cpu_sample")
        self.assertIn("READ_ONCE(current->se.sum_exec_runtime)", cpu_sample)
        self.assertIn("cpu_start_ns = swapz_worker_cpu_sample()", producer)
        self.assertIn("cpu_start_ns = swapz_worker_cpu_sample()", worker)
        self.assertIn("lane->worker_cpu_ns +=", producer)
        self.assertIn("ctx->ordered_worker_cpu_ns", worker)
        self.assertIn("READ_ONCE(lane->worker_cpu_ns)", totals)
        self.assertNotIn("swapz_read_slot_worker", DM)
        self.assertNotIn("read_worker_cpu_ns +=", DM)
        self.assertIn("prep_worker_wall_ns=%llu", status)
        self.assertIn("prep_worker_cpu_ns=%llu", status)
        self.assertIn("prep->worker_wall_ns", status)
        self.assertIn("prep->worker_cpu_ns", status)
        for key in ("lz4_wall_ns", "decode_wall_ns", "read_copy_wall_ns",
                    "read_copy_bytes", "read_engine_nonio_wall_ns",
                    "window_sort_wall_ns", "window_commit_wall_ns",
                    "window_commit_nonio_wall_ns", "engine_plan_wall_ns",
                    "engine_pack_wall_ns", "engine_publish_wall_ns",
                    "engine_publish_crc_wall_ns",
                    "lower_read_wall_ns", "lower_write_wall_ns",
                    "ordered_worker_wall_ns", "ordered_worker_cpu_ns",
                    "read_worker_cpu_ns", "gc_wall_ns",
                    "gc_choose_wall_ns", "gc_choose_calls",
                    "gc_choose_map_entries", "gc_choose_segment_entries",
                    "gc_relocation_map_entries", "ordered_crc_wall_ns",
                    "prep_lower_write_samples",
                    "prep_lower_write_start_queued",
                    "prep_lower_write_start_nonempty",
                    "prep_lower_write_end_queued",
                    "prep_lower_write_end_nonempty"):
            self.assertIn(key + "=%llu", status)
        self.assertIn("engine_publish_auth_wall_ns=%llu", status)
        self.assertIn("prep_crc_wall_ns=%llu", status)
        self.assertIn("prep->crc_wall_ns", status)

    def test_id61_native_gc_scan_scaling_is_bounded_and_reported(self):
        scale = (ROOT / "tests/runtime/native/gc/scan-scaling.c").read_text()
        suites = (ROOT / "tests/suites/Makefile").read_text()
        runner = (ROOT / "tests/tools/run-tests.py").read_text()
        # The reporter now uses one globally numbered table for all phases.
        self.assertIn("class QualificationProgressTable:", runner)
        self.assertIn("progress_table = QualificationProgressTable()", runner)
        self.assertIn('emit_progress_row("Loaded",', runner)
        self.assertIn('progress_table=progress_table', runner)
        self.assertIn("subprocess.Popen(", runner)
        self.assertIn(
            "def loaded_progress_line(line, *, negative_case=None):", runner)
        self.assertIn("progress = loaded_progress_line(", runner)
        self.assertIn("negative_case=negative_case)", runner)
        self.assertIn("authenticated_primary_negative_refusal_indices(",
                      runner)
        self.assertIn("LOADED_PHASE_PASS_MARKERS", runner)
        self.assertIn("loaded_phase_table_row(", runner)
        self.assertNotIn('sys.stdout.write("       " + progress + "\\n")', runner)
        self.assertNotIn('sys.stdout.write("       " + line)', runner)
        authority = (ROOT / "src/kernel/authority.h").read_text()

        self.assertIn(
            "262144U, 1048576U, 4194304U, 27080192U", scale)
        self.assertIn("legacy_score_scan", scale)
        self.assertIn("incremental_select", scale)
        self.assertIn("relocation_scan", scale)
        self.assertIn("SWAPZ_GC_SCAN_SCALE_EVIDENCE=", scale)
        self.assertIn("gc-scan-scaling", suites)
        self.assertIn("def parse_gc_scan_scale_evidence", runner)
        self.assertIn("OFFLINE_NATIVE_GC_SCALE_ONLY", runner)
        self.assertNotIn("reverse_index", authority)
        self.assertNotIn("logical_backref", authority)

    def test_id63_read_coalescing_is_cache_coherent(self):
        header = (ROOT / "src/kernel/engine.h").read_text()
        engine = (ROOT / "src/kernel/engine.c").read_text()
        batch = body("swapz_try_parallel_read_batch")
        slot_run = body("swapz_read_slot_run")
        lower = body("swapz_parallel_lower_read")
        invalidation = body("swapz_invalidate_read_caches")
        ctor = body("swapz_ctr")
        freeing = body("swapz_free")
        status = body("swapz_status")

        self.assertIn("#define SWAPZ_PARALLEL_READ_SLOTS (2U * SWAPZ_MAX_BLOCKS)", header)
        self.assertIn("#define SWAPZ_READ_EXTENT_CACHE_ENTRIES 16U", header)
        self.assertIn("read_extent_cache", header)
        self.assertIn("swapz_engine_prime_read_slot", header)
        self.assertIn("swapz_engine_absorb_read_slot", header)
        self.assertIn("swapz_engine_required_read_range", header)
        self.assertIn("swapz_engine_required_read_range_cached", header)
        self.assertIn("swapz_engine_coalesced_span", header)
        self.assertIn("swapz_engine_coalesce_read_chain", header)
        self.assertIn("swapz_engine_coalesce_read_pair", header)
        self.assertIn("read_coalesced_block_mask", header)
        self.assertIn("struct swapz_read_slot", DM)
        self.assertIn("struct swapz_engine engine;", DM)
        self.assertIn("struct bio *bios[SWAPZ_MAX_RECORDS]", DM)
        self.assertIn("u8 *read_pages", DM)
        self.assertNotIn("read_workqueue", DM)
        self.assertNotIn("swapz_read_slot_worker", DM)
        self.assertIn("SWAPZ_MERGE_READ_COUNTER(physical_read_blocks)", engine)
        self.assertIn("swapz_read_extent_lru_lookup", engine)
        self.assertIn("swapz_read_extent_lru_commit", engine)
        self.assertIn("swapz_engine_prime_read_slot", engine)
        self.assertIn("swapz_engine_absorb_read_slot", engine)
        self.assertIn("int swapz_engine_required_read_range", engine)
        self.assertIn("int swapz_engine_required_read_range_cached", engine)
        self.assertIn("int swapz_engine_coalesced_span", engine)
        self.assertIn("int swapz_engine_coalesce_read_chain", engine)
        self.assertIn("int swapz_engine_coalesce_read_pair", engine)
        self.assertIn("engine->read_coalesced_block_mask", engine)
        self.assertIn("read_extent_lru_valid",
                      source_body("swapz_engine_invalidate_read_cache", engine))
        self.assertIn("!ctx->read_grouping_enabled", batch)
        self.assertIn("!ctx->read_coalescing_enabled", batch)
        self.assertLess(batch.index("!ctx->read_coalescing_enabled"),
                        batch.index("head_range_error = swapz_engine_required_read_range_cached("))
        self.assertLess(batch.index("!ctx->read_coalescing_enabled"),
                        batch.index("swapz_adjacent_extent_chain_candidate("))
        self.assertIn("list_for_each_entry(entry, local, list)", batch)
        self.assertIn("swapz_read_can_parallel(ctx, entry->bio)", batch)
        self.assertIn("swapz_parallel_read_extent", batch)
        self.assertIn("swapz_adjacent_extent_chain_candidate(", batch)
        self.assertIn("swapz_engine_required_read_range_cached(", batch)
        self.assertIn("head_range_error = swapz_engine_required_read_range_cached(", batch)
        self.assertIn("if (!head_range_error && !head_blocks)", batch)
        self.assertLess(
            batch.index("head_range_error = swapz_engine_required_read_range_cached("),
            batch.index("swapz_adjacent_extent_chain_candidate("))
        self.assertIn("swapz_engine_prime_read_slot(&ctx->engine", batch)
        self.assertIn("swapz_engine_coalesce_read_chain(", batch)
        self.assertIn("covered_prefix++", batch)
        self.assertIn("if (covered_prefix != prefix &&", batch)
        self.assertLess(batch.index("if (covered_prefix != prefix &&"),
                        batch.index("swapz_engine_coalesce_read_chain("))
        self.assertIn("execute_count = chain_last - chain_first + 1U", batch)
        self.assertIn("if (execute_count != chain_count)", batch)
        self.assertLess(batch.index("if (execute_count != chain_count)"),
                        batch.index("swapz_engine_coalesce_read_chain("))
        self.assertIn("parallel_read_coalesced_reqs_saved += execute_count - 1U", batch)
        self.assertIn("ctx->read_pages_store +", batch)
        self.assertLess(batch.index("swapz_engine_required_read_range_cached("),
                        batch.index("swapz_engine_prime_read_slot(&ctx->engine"))
        self.assertLess(batch.index("chain_last == chain_first"),
                        batch.index("swapz_engine_prime_read_slot(&ctx->engine"))
        self.assertLess(batch.index("swapz_engine_prime_read_slot(&ctx->engine"),
                        batch.index("list_del_init(&entry->list)"))
        self.assertNotIn("queue_work(ctx->read_workqueue", batch)
        self.assertNotIn("wait_for_completion(", batch)
        self.assertNotIn("flush_work(", batch)
        self.assertIn("slot->error = swapz_read_slot_run(slot)", batch)
        self.assertIn("swapz_engine_absorb_read_slot", body("swapz_merge_read_slot"))
        self.assertIn("*processed_out = selected", batch)
        self.assertIn("swapz_copy_bio_accounted(", batch)
        self.assertIn("swapz_complete(slot->bios[index]", batch)
        success_complete = batch.rindex("swapz_complete(slot->bios[index], 0)")
        success_absorb = batch.rindex("swapz_engine_absorb_read_slot(")
        # A slot may ACK after its own generation/CRC validation and copy.
        # Later unrelated slot failure must only fail BIOs still worker-owned.
        self.assertLess(batch.index("slot->error = swapz_read_slot_run(slot)"),
                        success_complete)
        self.assertIn("slot->bios[index] = NULL", batch)
        self.assertIn("if (slot->bios[index])", batch)
        self.assertLess(success_complete, success_absorb)
        self.assertNotIn("swapz_complete(", slot_run)
        self.assertNotIn("swapz_finish(", slot_run)
        self.assertNotIn("swapz_stage(", slot_run)
        self.assertIn("for (index = 0; index < slot->bio_count; ++index)", slot_run)
        self.assertIn("REQ_OP_READ | REQ_SWAP | REQ_SYNC", lower)
        self.assertNotIn("ctx->physical_read_reqs++", lower)
        self.assertIn("slot->physical_read_reqs++", lower)
        self.assertIn("swapz_engine_invalidate_read_cache(&ctx->engine)", invalidation)
        self.assertIn("swapz_engine_invalidate_read_cache(&ctx->read_slots[slot].engine)",
                      invalidation)
        self.assertNotIn("module_param_named(parallel_reads,", DM)
        self.assertNotIn("static bool swapz_parallel_reads", DM)
        self.assertIn("static bool swapz_read_coalesce = true;", DM)
        self.assertIn("module_param_named(read_coalesce, swapz_read_coalesce, bool, 0444)", DM)
        self.assertNotIn("module_param_named(read_coalesce_max_blocks,", DM)
        self.assertNotIn("module_param_named(k1_allow_after_read_bypass,", DM)
        self.assertIn("k1_allow_after_read_bypass=0", status)
        self.assertIn("module_param_named(invalidate_cache_on_write_admit,", DM)
        self.assertIn("ctx->read_grouping_enabled = true;", ctor)
        self.assertIn("ctx->read_coalescing_enabled = swapz_read_coalesce;", ctor)
        self.assertNotIn("ctx->read_coalesce_max_blocks", DM)
        self.assertIn("#define SWAPZ_READ_COALESCE_MAX_BLOCKS (2U * SWAPZ_MAX_BLOCKS)", DM)
        self.assertNotIn("bdev_get_queue(ctx->backing->bdev)->nr_requests > 1U", ctor)
        self.assertIn("if (ctx->read_grouping_enabled)", ctor)
        self.assertIn("SWAPZ_READ_EXTENT_CACHE_ENTRIES * SWAPZ_MAX_EXTENT_BYTES", ctor)
        self.assertNotIn('"swapz-read"', ctor)
        self.assertIn("slot->engine.read_scratch = vzalloc(SWAPZ_MAX_EXTENT_BYTES)", ctor)
        self.assertIn("ctx->read_pages_store =", ctor)
        self.assertNotIn("slot->read_pages = vzalloc(", ctor)
        self.assertIn("vfree(ctx->engine.read_extent_cache)", freeing)
        self.assertIn("vfree(ctx->read_pages_store)", freeing)
        self.assertNotIn("vfree(ctx->read_slots[slot].read_pages)", freeing)
        self.assertIn("read_worker_cpu_ns=%llu", status)
        self.assertIn("read_grouping_enabled=%u", status)
        self.assertIn("read_coalescing_enabled=%u", status)
        self.assertIn("parallel_reads_enabled=%u", status)
        self.assertIn("parallel_read_pairs=%llu", status)
        self.assertIn("parallel_read_same_extent_pairs=%llu", status)
        self.assertIn("parallel_read_async_batches=%llu", status)
        self.assertIn("parallel_read_async_slots=%llu", status)
        self.assertIn("parallel_read_distinct_extent_pairs=%llu", status)
        self.assertIn("parallel_read_adjacent_extent_pairs=%llu", status)
        self.assertIn("parallel_read_adjacent_extent_blocks=%llu", status)
        self.assertIn("parallel_read_coalesced_pairs=%llu", status)
        self.assertIn("parallel_read_coalesced_reqs_saved=%llu", status)
        self.assertIn("parallel_read_coalesced_blocks=%llu", status)
        self.assertIn("parallel_read_coalesce_extra_blocks=%llu", status)
        for field in (
                "parallel_read_coalesce_skip_cached",
                "parallel_read_coalesce_skip_noncontig_slot",
                "parallel_read_coalesce_skip_gap",
                "parallel_read_coalesce_skip_other"):
            self.assertIn(field + "=%llu", status)

        pair = (ROOT / "tests/tools/benchmark-owned-pair.sh").read_text()
        loaded = (ROOT / "tests/tools/test-loaded.sh").read_text()
        runner = (ROOT / "tests/tools/run-tests.py").read_text()
        self.assertNotIn("--parallel-reads", pair)
        self.assertIn("--read-coalesce 0|1", pair)
        self.assertNotIn("--read-coalesce-max-blocks", pair)
        self.assertNotIn("--k1-allow-after-read-bypass", pair)
        self.assertNotIn("$K1_ALLOW_AFTER_READ_BYPASS", pair)
        self.assertIn("--invalidate-cache-on-write-admit 0|1", pair)
        self.assertIn("PARALLEL_READS=1", pair)
        self.assertNotIn("$PARALLEL_READS", pair)
        self.assertIn('"read_coalesce=$READ_COALESCE"', pair)
        self.assertIn("read_coalesce_max_blocks=8", pair)
        self.assertIn("k1_allow_after_read_bypass=0", pair)
        self.assertIn('"invalidate_cache_on_write_admit=$INVALIDATE_CACHE_ON_WRITE_ADMIT"', pair)
        self.assertIn("expected_grouping=1", pair)
        self.assertIn("expected_coalescing=$READ_COALESCE", pair)
        self.assertIn("expected_parallel=1", pair)
        self.assertIn("parallel_reads_enabled=$expected_parallel", pair)
        self.assertNotIn('for parallel_reads in "${directional_modes[@]}"', loaded)
        self.assertNotIn("START_BURST_GUARD_AB=", loaded)
        self.assertNotIn("PASS_BURST_GUARD_AB=", loaded)
        self.assertNotIn("--guard-inflight-zero-shrink", pair)
        self.assertIn("guard_inflight_zero_shrink=0", pair)
        self.assertNotIn("START_PARALLEL_READ_AB=", loaded)
        self.assertNotIn("PASS_PARALLEL_READ_AB=", loaded)
        self.assertNotIn('for parallel_reads in "${confirmation_modes[@]}"', loaded)
        self.assertNotIn('--parallel-reads "$parallel_reads"', loaded)
        self.assertNotIn("START_SD_READ_GROUPING_AB=", loaded)
        self.assertIn("START_READ_COALESCE_AB=", loaded)
        self.assertIn('for read_coalesce in "${confirmation_modes[@]}"', loaded)
        self.assertIn("START_SD_READ_COALESCE_AB=", loaded)
        self.assertIn("--lower-mbps 10 --hw-queue-depth 1 --completion-nsec 1000000",
                      loaded)
        self.assertIn("def parse_parallel_read_ab", runner)
        self.assertIn("def parallel_read_ab_verdict", runner)
        self.assertIn("PASS_PARALLEL_READ_AB_EVIDENCE", runner)
        self.assertIn("parallel_read_async_batches", runner)
        self.assertIn("parallel_read_async_slots", runner)
        self.assertNotIn("PASS_PARALLEL_READ_DIRECTIONAL_CONTROL", runner)
        self.assertNotIn("def parse_burst_guard_ab", runner)
        self.assertNotIn("PASS_BURST_GUARD_AB_CONFIRMATION", runner)
        self.assertIn("def parse_read_coalesce_ab", runner)
        self.assertIn("PASS_READ_COALESCE_AB_CONFIRMATION", runner)
        self.assertNotIn("def parse_sd_read_grouping_ab", runner)
        self.assertNotIn("PASS_SD_READ_GROUPING_DIRECTIONAL_CONTROL", runner)
        self.assertIn("def parse_sd_read_coalesce_ab", runner)
        self.assertIn("PASS_SD_READ_COALESCE_AB_CONFIRMATION", runner)
        self.assertIn("def parse_k1_read_bypass_ab", runner)
        self.assertIn("PASS_K1_READ_BYPASS_AB_EVIDENCE", runner)
        self.assertIn("def parse_read_coalesce_cap_ab", runner)
        self.assertIn("PASS_READ_COALESCE_CAP_EVIDENCE", runner)
        self.assertNotIn("START_K1_READ_BYPASS_AB=", loaded)
        self.assertNotIn("--k1-allow-after-read-bypass", loaded)
        self.assertIn("--async-prepare", loaded)
        self.assertNotIn("START_READ_COALESCE_CAP_AB=", loaded)
        self.assertNotIn("START_DELTA64_RESCUE=", loaded)
        self.assertNotIn("PASS_DELTA64_RESCUE=", loaded)
        self.assertNotIn("--delta64-lz4-acceleration", loaded)
        self.assertNotIn("--delta64-prepare-workers", loaded)
        compressor = body("swapz_compress_page")
        producer = body("swapz_preparation_worker")
        ordered = body("swapz_accept_write")
        self.assertIn("swapz_compress_prepared_page(", producer)
        self.assertIn("swapz_compress_page(", body("swapz_compress_prepared_page"))
        self.assertIn("swapz_compress_page(", ordered)
        self.assertIn("swapz_predict_delta64_sample_score(input)", compressor)
        self.assertIn("candidate <= (int)SWAPZ_PREDICTOR_RESCUE_MIN_LENGTH",
                      compressor)
        self.assertIn("stats->direct_adopted++", compressor)
        self.assertIn("stats->first_lz4_skipped++", compressor)
        self.assertNotIn("START_WRITE_PIPELINE_DEPTH=", loaded)
        self.assertNotIn("PASS_WRITE_PIPELINE_DEPTH=", loaded)
        self.assertNotIn("--write-pipeline-depth", loaded)
        self.assertIn("def parse_write_pipeline_depth", runner)
        self.assertIn("PASS_WRITE_PIPELINE_DEPTH_EVIDENCE", runner)
        self.assertNotIn("read_coalesce_cap_sequence=", loaded)
        self.assertIn("CONFIRMATION_SEQUENCE = (0, 1, 1, 0, 0, 1, 1, 0, 0, 1)",
                      runner)
        self.assertNotIn("DIRECTIONAL_SEQUENCE =", runner)
        self.assertIn("def paired_ci95", runner)
        self.assertIn('"parallel_read_pairs",', runner)
        self.assertIn('p["kernel_read_path"][field]', runner)
        self.assertIn("parallel_read_coalesced_reqs_saved", runner)
        self.assertIn("parallel_read_coalesce_extra_blocks", runner)
        self.assertIn('"seq MB/s"', runner)
        self.assertIn('"rnd MB/s"', runner)
        self.assertNotIn('not row["read_coalesce"] and kernel["parallel_read_pairs"]',
                         runner)

        concurrent = body("swapz_try_concurrent_read_slots")
        submit_read = body("swapz_submit_read_slot_range")
        done_read = body("swapz_async_lower_read_done")
        finish_read = body("swapz_finish_read_slot_range")
        self.assertIn("missing_slots < 2U", concurrent)
        self.assertNotIn("parallel_reads_enabled", concurrent)
        self.assertNotIn("!ctx->read_coalescing_enabled", concurrent)
        self.assertIn("ctx->retain_ms &&", concurrent)
        self.assertIn("swapz_plain_retained_write(bio)", concurrent)
        self.assertIn("ctx->batch_count && ctx->retain_ms", concurrent)
        self.assertNotIn(
            "(ctx->batch_count || skipped_write_count) && ctx->retain_ms",
            concurrent)
        self.assertNotIn("swapz_lower_read_overlap_begin(ctx)", concurrent)
        self.assertNotIn("swapz_lower_read_overlap_end(ctx)", concurrent)
        self.assertIn("skipped_writes[SWAPZ_MAX_RECORDS]", concurrent)
        self.assertIn("skipped_write_count", concurrent)
        self.assertIn("write_conflict", concurrent)
        self.assertIn("skipped_writes[write_index] == logical", concurrent)
        self.assertIn("entry = list_first_entry(local, struct swapz_bio_ref, list)",
                      concurrent)
        self.assertIn("if (bio_op(entry->bio) != REQ_OP_READ)", concurrent)
        self.assertNotIn(
            "else if (ctx->retain_ms && ctx->worker_has_immediate_followup)",
            concurrent)
        self.assertIn(".fn = swapz_async_lower_read_done", submit_read)
        self.assertIn(".context = slot", submit_read)
        self.assertIn("complete(&slot->lower_done)", done_read)
        self.assertNotIn("swapz_complete(", done_read)
        self.assertNotIn("swapz_engine_absorb_read_slot", done_read)
        self.assertIn("wait_for_completion(&slot->lower_done)", finish_read)
        self.assertIn("swapz_engine_seed_read_range", finish_read)
        self.assertLess(concurrent.index("swapz_submit_read_slot_range("),
                        concurrent.index("swapz_finish_read_slot_range("))
        self.assertLess(concurrent.index("swapz_complete(slot->bios[index], 0)"),
                        concurrent.index("swapz_engine_absorb_read_slot"))
        self.assertIn("slot->bios[index] = NULL", concurrent)

    def test_id67_delta64_is_single_candidate_with_arch_dispatch(self):
        predictor = (ROOT / "src/kernel/predictor.h").read_text()
        internal = (ROOT / "src/kernel/predictor-internal.h").read_text()
        dispatch = (ROOT / "src/kernel/predictor.c").read_text()
        route = (ROOT / "src/kernel/predictor-route.h").read_text()
        sse2 = (ROOT / "src/kernel/predictor-sse2.c").read_text()
        avx2 = (ROOT / "src/kernel/predictor-avx2.c").read_text()
        avx512 = (ROOT / "src/kernel/predictor-avx512.c").read_text()
        neon = (ROOT / "src/kernel/predictor-neon.c").read_text()
        qualification = (
            ROOT / "tests/runtime/native/codec/predictor-qualification.c").read_text()
        suites = (ROOT / "tests/suites/Makefile").read_text()
        kbuild = (ROOT / "src/kernel/Makefile").read_text()
        runner = (ROOT / "tests/tools/run-tests.py").read_text()
        workflow = (ROOT / ".github/workflows/product-codec.yml").read_text()
        authority = (ROOT / "src/kernel/authority.c").read_text()
        codec = (ROOT / "src/kernel/codec.c").read_text()
        engine = (ROOT / "src/kernel/engine.c").read_text()

        for retired in ("swapz_predict_cl_delta32x2",
                        "swapz_predict_cl_bytedelta8",
                        "swapz_predict_delta32",
                        "swapz_predict_delta64_512",
                        "swapz_predict_xor64"):
            self.assertNotIn(retired, predictor)
            self.assertNotIn(retired, internal)
            self.assertNotIn(retired, qualification)

        self.assertIn("swapz_predict_delta64_sample_score", predictor)
        self.assertIn("swapz_predict_delta64", predictor)
        self.assertIn("swapz_unpredict_delta64", predictor)
        self.assertIn("swapz_predict_delta64_scalar", internal)
        self.assertIn("swapz_predict_delta64_sample_score_scalar", internal)
        self.assertIn("SWAPZ_PREDICTOR_STAGE1_PAIRS 8U", predictor)
        self.assertIn("SWAPZ_PREDICTOR_SAMPLE_PAIRS 32U", predictor)
        self.assertIn("SWAPZ_PREDICTOR_SAMPLE_PHASE_BYTES 16U", predictor)
        self.assertIn("SWAPZ_PREDICTOR_SAMPLE_PHASE_STEP 2U", predictor)
        self.assertIn("SWAPZ_PREDICTOR_SUBPAGE_LANES", predictor)
        self.assertIn("SWAPZ_PREDICTOR_SAMPLE_PHASES", predictor)
        self.assertIn("for (step = 1U; step < SWAPZ_PREDICTOR_SUBPAGE_LANES;",
                      dispatch)
        self.assertNotIn("if (lane == subpage % SWAPZ_PREDICTOR_SUBPAGE_LANES)",
                         dispatch)

        self.assertIn("DEFINE_STATIC_CALL", dispatch)
        self.assertIn("static_call_update", dispatch)
        self.assertIn("kernel_fpu_begin()", dispatch)
        self.assertNotIn("swapz_predictor_score_call", dispatch)
        self.assertIn("return swapz_predict_delta64_sample_score_scalar(input);",
                      dispatch)
        self.assertIn("kernel_fpu_end()", dispatch)
        self.assertIn("SWAPZ_X86_INVERSE_WRAPPER(avx512)", dispatch)
        self.assertIn(
            "static_call_update(swapz_predictor_inverse_call, swapz_unpredict_avx512)",
            dispatch)
        self.assertIn(
            "swapz_unpredict_impl = swapz_unpredict_delta64_avx512",
            dispatch)
        self.assertIn("X86_FEATURE_AVX512F", dispatch)
        self.assertIn("XFEATURE_MASK_AVX512", dispatch)
        self.assertIn("X86_FEATURE_AVX2", dispatch)
        self.assertIn("XFEATURE_MASK_YMM", dispatch)
        self.assertIn("X86_FEATURE_XMM2", dispatch)
        self.assertIn("kernel_fpu_available()", dispatch)
        self.assertIn('"avx512"', dispatch)
        self.assertIn('"avx2"', dispatch)
        self.assertIn('"sse2"', dispatch)
        self.assertIn('"neon"', dispatch)
        self.assertIn("__builtin_cpu_supports(\"avx512f\")", dispatch)
        self.assertIn("__builtin_cpu_supports(\"avx2\")", dispatch)

        self.assertIn("__attribute__((vector_size(16)))", sse2)
        self.assertIn("2U * SWAPZ_PREDICTOR_U64_BYTES", sse2)
        self.assertIn("__attribute__((vector_size(32)))", avx2)
        self.assertIn("__attribute__((vector_size(64)))", avx512)
        self.assertIn("valignq", avx512)
        self.assertIn("vpslldq", avx2)
        self.assertIn("vpermq", avx2)
        for source, function in (
                (sse2, "swapz_unpredict_delta64_sse2"),
                (avx2, "swapz_unpredict_delta64_avx2"),
                (avx512, "swapz_unpredict_delta64_avx512")):
            inverse = source_body(function, source)
            self.assertIn("swapz_u32 offset = 0;", inverse)
            self.assertIn("step_pair = step0 + step1;", inverse)
            self.assertNotIn("base += step0;", inverse)
            self.assertNotIn("base += step1;", inverse)
        avx512_inverse = source_body("swapz_unpredict_delta64_avx512", avx512)
        self.assertIn("shifted0", avx512_inverse)
        self.assertIn("shifted1", avx512_inverse)
        self.assertNotIn("__asm__ volatile", avx512_inverse)
        self.assertIn("Advanced SIMD/NEON", neon)
        self.assertIn("__attribute__((vector_size(16)))", neon)
        for retired_score in (
                "swapz_predict_delta64_sample_score_sse2",
                "swapz_predict_delta64_sample_score_avx2",
                "swapz_predict_delta64_sample_score_avx512",
                "swapz_predict_delta64_sample_score_neon"):
            self.assertNotIn(retired_score, internal)
            self.assertNotIn(retired_score, sse2 + avx2 + avx512 + neon)

        self.assertIn("predictor.o", kbuild)
        self.assertIn("predictor-sse2.o predictor-avx2.o predictor-avx512.o",
                      kbuild)
        self.assertIn("CFLAGS_predictor-avx2.o += $(CC_FLAGS_FPU) -mavx2",
                      kbuild)
        self.assertIn("CFLAGS_REMOVE_predictor-avx2.o", kbuild)
        self.assertIn("CFLAGS_predictor-avx512.o += $(CC_FLAGS_FPU) -mavx512f",
                      kbuild)
        self.assertIn("CFLAGS_REMOVE_predictor-avx512.o", kbuild)
        self.assertIn("predictor-neon.o", kbuild)
        self.assertIn("CFLAGS_REMOVE_predictor-neon.o += $(CC_FLAGS_NO_FPU)",
                      kbuild)

        self.assertIn("PREDICTOR_TRANSFORM_NAMES = (\"delta64\",)", runner)
        self.assertIn("PREDICTOR_BACKENDS", runner)
        self.assertIn("swapz_predictor_init()", qualification)
        self.assertIn("swapz_predictor_transform_backend_name()", qualification)
        self.assertIn("swapz_predictor_inverse_backend_name()", qualification)
        compressor = body("swapz_compress_page")
        self.assertIn("swapz_predict_delta64_sample_score", compressor)
        self.assertIn("swapz_delta64_route_init", compressor)
        self.assertIn("swapz_delta64_candidate_smaller", compressor)
        self.assertIn("swapz_delta64_candidate_adoptable", compressor)
        self.assertIn("swapz_engine_next_uniform_pack_limit", route)
        self.assertIn("SWAPZ_PREDICTOR_PRODUCTION_THRESHOLD", route)
        self.assertIn("SWAPZ_PREDICTOR_PACK_THRESHOLD", route)
        self.assertIn("SWAPZ_PREDICTOR_RESCUE_MIN_LENGTH", route)
        self.assertIn("baseline_length <= 0", route)
        self.assertIn("candidate_length <= (int)route->pack_limit", route)
        self.assertIn("swapz_predict_delta64", compressor)
        self.assertIn("LZ4_compress_fast", compressor)
        self.assertIn("swapz_unpredict_delta64", DM)
        predictor_header = (ROOT / "src/kernel/predictor.h").read_text()
        codec_header = (ROOT / "src/kernel/codec.h").read_text()
        authority_header = (ROOT / "src/kernel/authority.h").read_text()
        self.assertIn("SWAPZ_PREDICTOR_PRODUCTION_THRESHOLD 24U",
                      predictor_header)
        self.assertIn("SWAPZ_PREDICTOR_PACK_THRESHOLD 16U",
                      predictor_header)
        self.assertIn("SWAPZ_RECORD_DELTA64_FLAG 0x8000U", codec_header)
        self.assertIn("SWAPZ_ENCODING_DELTA64 1U", codec_header)
        self.assertNotIn("SWAPZ_VERSION", codec_header)
        self.assertIn("swapz_map_pack_record_index", authority_header)
        self.assertIn("swapz_map_encoding", authority_header)
        self.assertIn("swapz_predict_delta64_scalar(page, scalar_transform_page)",
                      qualification)
        self.assertIn("swapz_predict_delta64_sample_score_scalar(page)",
                      qualification)
        self.assertIn("evaluate_sampling_controls", qualification)
        self.assertIn("repeated_512b_headers", qualification)
        self.assertIn("lane1_only_signal", qualification)
        self.assertIn("evaluate_route_controls", qualification)
        self.assertIn("production_route", qualification)
        self.assertIn('#include "predictor-route.h"', DM)
        self.assertIn("routed_blocks_saved", qualification)
        self.assertIn("benchmark_classifier", qualification)
        self.assertIn("scalar_ns_per_page", qualification)
        self.assertIn("scalar_transform_ns_per_page", qualification)
        self.assertIn("scalar_inverse_ns_per_page", qualification)
        self.assertIn("backend_benchmarks", qualification)
        self.assertIn("routed_cpu_ns_per_page", qualification)
        self.assertIn("ns_per_saved_block", qualification)
        self.assertIn("TRANSFORM_BENCH_REPEATS 64U", qualification)
        self.assertIn("-msse2 -c $(KERNEL)/predictor-sse2.c", suites)
        self.assertIn("-mavx2 -c $(KERNEL)/predictor-avx2.c", suites)
        self.assertIn("-mavx512f -c $(KERNEL)/predictor-avx512.c", suites)
        rootless = (ROOT / "tests/tools/test-rootless.sh").read_text()
        self.assertIn("predictor-sse2.disasm", rootless)
        self.assertIn("predictor-avx2.disasm", rootless)
        self.assertIn("predictor-avx512.disasm", rootless)
        self.assertNotIn("objdump -d build/tests/native/predictor-sse2.o |",
                         rootless)
        self.assertIn("liblz4-dev", workflow)
        self.assertIn("ubuntu-24.04-arm", workflow)
        self.assertIn("arch: arm64", workflow)
        self.assertIn("runs-on: ${{ matrix.runner }}", workflow)

        self.assertIn('#include "predictor.h"', DM)
        init_start = DM.index("static int __init swapz_dm_init")
        init_end = DM.index("static void __exit swapz_dm_exit", init_start)
        init = DM[init_start:init_end]
        self.assertIn("swapz_predictor_init()", init)
        # Rescue writes DELTA64_SHUF8 only; plain DELTA64 stays decodable.
        self.assertIn("swapz_predict_delta64_shuf8(input, candidate_output,", DM)
        self.assertNotIn("swapz_predict_delta64(input", DM)
        self.assertEqual(DM.count("*encoding = SWAPZ_ENCODING_DELTA64_SHUF8;"), 2)
        self.assertNotIn("*encoding = SWAPZ_ENCODING_DELTA64;", DM)
        self.assertEqual(DM.count("swapz_unpredict_delta64_shuf8("), 2)
        self.assertEqual(DM.count("ctx->read_compressed,\n\t\t\t\t\t\t\t      ctx->read_page"), 1)
        self.assertIn("SWAPZ_RECORD_SHUF8_FLAG 0x4000U", (ROOT / "src/kernel/codec.h").read_text())
        self.assertIn("SWAPZ_RECORD_LENGTH_MASK 0x3fffU", (ROOT / "src/kernel/codec.h").read_text())
        self.assertIn("return SWAPZ_ENCODING_INVALID;", codec)
        self.assertIn("!swapz_encoding_valid(out->encoding)", codec)
        self.assertIn("SWAPZ_MAP_SHUF8_FLAG 0x40U", authority_header := (ROOT / "src/kernel/authority.h").read_text())
        shuffle_header = (ROOT / "src/kernel/predictor-shuffle.h").read_text()
        self.assertNotIn("__asm__", shuffle_header)
        for isa in ("sse2", "avx2", "avx512", "neon"):
            unit = (ROOT / f"src/kernel/predictor-{isa}.c").read_text()
            self.assertIn('#include "predictor-shuffle.h"', unit)
            self.assertIn(f"void swapz_shuffle8_{isa}(", unit)
        predictor_src = (ROOT / "src/kernel/predictor.c").read_text()
        for tier in ("avx512", "avx2", "sse2", "neon_guarded"):
            self.assertIn(f"swapz_predict_shuf8_{tier})", predictor_src.replace("\n\t\t\t\t   ", ""))
        self.assertNotIn('#include "predictor.h"', authority)
        self.assertNotIn('#include "predictor.h"', codec)
        self.assertNotIn('#include "predictor.h"', engine)
        self.assertNotIn("payload_filter", codec)
        self.assertNotIn("policy_length", DM)

    def test_id64_is_retired_after_completion_aware_zero_tail_sampling(self):
        policy = (ROOT / "src/kernel/window-policy.h").read_text()
        pair = (ROOT / "tests/tools/benchmark-owned-pair.sh").read_text()
        loaded = (ROOT / "tests/tools/test-loaded.sh").read_text()
        worker = body("swapz_worker_pass")
        flush = body("swapz_flush_window")
        status = body("swapz_status")
        self.assertNotIn("module_param_named(guard_inflight_zero_shrink", DM)
        self.assertNotIn("swapz_window_guard_burst_target_shrink", policy)
        self.assertNotIn("ctx->burst_shrink_inflight_zero_skips++", worker)
        self.assertNotIn("ctx->last_pack_tail_zero_inflight", DM)
        self.assertNotIn("ctx->burst_shrink_after_inflight_zero++", worker)
        self.assertIn("if (swapz_has_inflight(ctx))",
                      body("swapz_sample_pack_tail_locked"))
        self.assertIn("guard_inflight_zero_shrink=%u", status)
        self.assertIn("burst_shrink_inflight_zero_skips=%llu", status)
        self.assertIn("burst_shrink_after_inflight_zero=%llu", status)
        self.assertNotIn("--guard-inflight-zero-shrink", pair)
        self.assertNotIn("START_BURST_GUARD_AB=", loaded)
        detach_start = flush.index("async_detach_ready =")
        detach_end = flush.index("/*", detach_start)
        detach = flush[detach_start:detach_end]
        self.assertIn(
            "(count > SWAPZ_WINDOW_DRY_PACK_MIN_RECORDS ||", detach)
        self.assertIn("READ_ONCE(ctx->preparation_queued) > 0U", detach)
        self.assertIn("close_reason == SWAPZ_CLOSE_PACK_READY", detach)
        self.assertIn("close_reason == SWAPZ_CLOSE_IDLE", detach)
        self.assertIn("close_reason == SWAPZ_CLOSE_DEADLINE", detach)
        self.assertNotIn("count > 1U && !needs_fua", detach)

    def test_alpha17_uniform_compressed_windows_skip_greedy_reordering(self):
        policy = (ROOT / "src/kernel/window-policy.h").read_text()
        reorder = body("swapz_order_window")
        greedy = body("swapz_order_window_greedy")
        flush = body("swapz_flush_window")
        self.assertIn("swapz_window_uniform_compressed(", policy)
        self.assertIn("!pending || !count || count > SWAPZ_MAX_RECORDS", policy)
        self.assertIn("pending[0].raw || !pending[0].length", policy)
        self.assertIn("pending[index].raw || pending[index].length != length",
                      policy)
        self.assertIn("swapz_window_uniform_compressed(ctx->batch", reorder)
        self.assertIn("ctx->planned_to_batch[position] = position", reorder)
        self.assertIn("swapz_order_window_greedy(ctx)", reorder)
        self.assertLess(reorder.index("swapz_order_window_greedy(ctx)"),
                        reorder.index("ctx->planned[position] ="))
        self.assertIn("ctx->used[largest] = 1", greedy)
        self.assertIn("ctx->planned_to_batch[position++] = (u8)largest",
                      greedy)
        self.assertIn("if (index != position)", reorder)
        self.assertIn("swapz_order_window(ctx)", flush)
        self.assertIn("swapz_engine_write_window_batched_read_cap", flush)

    def test_retention_timer_keeps_ordinary_pinned_deadline(self):
        policy = (ROOT / "src/kernel/window-policy.h").read_text()
        worker = body("swapz_worker_pass")
        status = body("swapz_status")
        self.assertIn("swapz_retention_timer_needs_arm(", policy)
        self.assertIn("swapz_window_timer_enabled(retain_ms) && !queued", policy)
        self.assertNotIn("swapz_retention_timer_needs_rearm(", policy)
        # A queued timer may move earlier (idle bound), never later.
        self.assertIn("ktime_to_ns(hrtimer_get_expires(", worker)
        self.assertIn("swapz_retention_deadline_ns(ctx)) {", worker)
        self.assertIn("Earlier only: never extend a queued deadline.", worker)
        self.assertIn("hrtimer_is_queued(&ctx->retention_timer)", worker)
        self.assertNotIn("swapz_effective_wait_deadline_ns", DM)
        self.assertIn("ns_to_ktime(swapz_retention_deadline_ns(ctx))", worker)
        self.assertLess(worker.index("hrtimer_is_queued(&ctx->retention_timer)"),
                        worker.index("hrtimer_start(&ctx->retention_timer"))
        self.assertIn("ctx->retain_timer_arms++", worker)
        self.assertIn("ctx->retain_timer_arm_skips++", worker)
        self.assertIn("HRTIMER_MODE_ABS", worker)
        self.assertIn("retain_timer_arm_skips=%llu", status)
        self.assertIn("ctx->retain_timer_arm_skips", status)
        self.assertIn("hrtimer_cancel(&ctx->retention_timer)", body("swapz_drain"))
        self.assertIn("hrtimer_cancel(&ctx->retention_timer)", body("swapz_free"))

    def test_alpha15_nonretained_hot_path_skips_unarmed_timer_cancel(self):
        window = (ROOT / "src/kernel/window-policy.h").read_text()
        flush = body("swapz_flush_window")
        worker = body("swapz_worker_pass")
        drain = body("swapz_drain")
        free = body("swapz_free")
        self.assertIn("static inline int swapz_window_timer_enabled", window)
        self.assertIn("return retain_ms != 0;", window)
        self.assertIn("if (swapz_window_timer_enabled(ctx->retain_ms))", flush)
        self.assertIn("hrtimer_cancel(&ctx->retention_timer);", flush)
        self.assertLess(
            flush.index("if (swapz_window_timer_enabled(ctx->retain_ms))"),
            flush.index("hrtimer_cancel(&ctx->retention_timer);"))
        self.assertIn("swapz_window_timer_enabled(ctx->retain_ms)", worker)
        self.assertIn("hrtimer_start(&ctx->retention_timer", worker)
        # Drain and free always cancel, even if admission was disabled.
        self.assertIn("hrtimer_cancel(&ctx->retention_timer);", drain)
        self.assertIn("hrtimer_cancel(&ctx->retention_timer);", free)

    def test_alpha21_geometry_early_closure_only_after_valid_admission(self):
        policy = (ROOT / "src/kernel/window-policy.h").read_text()
        writer = body("swapz_accept_write")
        flush = body("swapz_flush_window")
        status = body("swapz_status")
        self.assertIn("swapz_window_pack_ready(", policy)
        self.assertIn("extent_bytes += pending[i].length", policy)
        self.assertNotIn("sizeof(struct swapz_header)", policy)
        self.assertIn("static inline int swapz_window_compressed_extent_fits(", policy)
        compressed = source_body("swapz_window_compressed_extent_fits", policy)
        self.assertIn("pending[count - 1U].raw", compressed)
        self.assertIn("if (pending[i].raw)", compressed)
        self.assertIn("if (++compressed > compressed_target)", compressed)
        self.assertIn("extent_bytes = 0", compressed)
        self.assertIn("extent_bytes >", compressed)
        self.assertIn("return compressed == compressed_target", compressed)
        self.assertNotIn("sizeof(struct swapz_record)", compressed)
        self.assertIn("static inline int swapz_window_first_compressed_extent_fits(", policy)
        first = source_body("swapz_window_first_compressed_extent_fits", policy)
        self.assertIn("if (++compressed == compressed_target)", first)
        self.assertNotIn("sizeof(struct swapz_record)", first)
        self.assertIn("static inline int swapz_window_single_pack_ready(", policy)
        self.assertIn("static inline int swapz_window_prior_single_pack_ready(", policy)
        self.assertIn("static inline int swapz_window_pack_ready(", policy)
        single = source_body("swapz_window_single_pack_ready", policy)
        pack = source_body("swapz_window_pack_ready", policy)
        self.assertIn("if (count == 4U)", single)
        self.assertLess(single.index("if (count == 4U)"),
                        single.index("swapz_window_compressed_extent_fits("))
        self.assertIn("read_budget, 2U, 1U", single)
        self.assertNotIn("read_budget, 2U, 2U", single)
        self.assertIn("read_budget, 3U, 2U", single)
        self.assertIn("swapz_window_first_compressed_extent_fits(", single)
        self.assertNotIn("for (prefix", single)
        self.assertNotIn("read_budget, 4U", single)
        prior = source_body("swapz_window_prior_single_pack_ready", policy)
        self.assertIn("count <= SWAPZ_WINDOW_DRY_PACK_MIN_RECORDS", prior)
        self.assertIn("pending, count, 2U, 1U", prior)
        self.assertNotIn("pending, count, 2U, 2U", prior)
        self.assertIn("pending, count, 3U, 2U", prior)
        self.assertIn("read_budget, 4U, 2U", pack)
        self.assertIn("read_budget, 6U, 4U", pack)
        self.assertIn("swapz_window_compressed_extent_fits(", policy)
        self.assertIn("!retain_ms || read_budget || !pending", policy)
        self.assertIn("extent_blocks * SWAPZ_BLOCK_BYTES", policy)
        record_geometry = body("swapz_record_pack_geometry")
        self.assertIn("swapz_window_single_pack_ready(", record_geometry)
        self.assertIn("swapz_window_prior_single_pack_ready(", record_geometry)
        self.assertIn("swapz_window_pack_ready(", record_geometry)
        self.assertEqual(DM.count("swapz_record_pack_geometry(ctx)"), 2)
        self.assertLess(writer.index("if (bio->bi_opf & REQ_FUA)",
                                     writer.index("ctx->batch_count++")),
                        writer.rindex("swapz_record_pack_geometry(ctx)"))
        worker = body("swapz_worker_pass")
        # Admission records finite pack geometry only. Every PACK_READY close
        # is owned by the serialized worker after accepted-tail refresh.
        self.assertNotIn("ctx->next_window_close = SWAPZ_CLOSE_PACK_READY", writer)
        self.assertIn("swapz_close_worker_pack(ctx)", worker)
        self.assertNotIn("worker_followup_bios", DM)
        refresh = body("swapz_refresh_accepted_followup")
        self.assertIn("spin_lock_irqsave(&ctx->queue_lock, flags)", refresh)
        self.assertIn("!list_empty(&ctx->incoming)", refresh)
        self.assertIn("ctx->worker_has_immediate_followup = true", refresh)
        self.assertIn("swapz_refresh_accepted_followup(ctx)", writer)
        self.assertLess(writer.index("ctx->batch_count++"),
                        writer.index("swapz_refresh_accepted_followup(ctx)"))
        self.assertLess(writer.index("swapz_refresh_accepted_followup(ctx)"),
                        writer.rindex("swapz_record_pack_geometry(ctx)"))
        local_successor = worker.index("entry->list.next != &local")
        initial_refresh = worker.index("swapz_refresh_accepted_followup(ctx)",
                                       local_successor)
        list_delete = worker.index("list_del_init(&entry->list)")
        self.assertLess(local_successor, initial_refresh)
        self.assertLess(initial_refresh, list_delete)
        post_process = worker.index("swapz_process(ctx, entry->bio)")
        tail_guard = worker.index(
            "if (remaining > 1U && list_empty(&local))", post_process)
        tail_splice = worker.index(
            "list_splice_tail_init(&ctx->incoming, &local)", tail_guard)
        self.assertLess(post_process, tail_guard)
        self.assertLess(tail_guard, tail_splice)
        self.assertNotIn("!ctx->worker_has_immediate_followup",
                         worker[post_process:tail_guard])
        self.assertIn("ctx->accepted_burst_pack_ready = true", record_geometry)
        self.assertIn("ctx->accepted_burst_extensions++", record_geometry)
        self.assertIn("ctx->single_pack_deferred = true", record_geometry)
        self.assertNotIn("swapz_window_admission_burst_close_ready(", policy)
        self.assertNotIn("swapz_retained_target_close_ready", DM)
        self.assertNotIn("swapz_retained_pack_close_ready(ctx)", writer)
        ready = body("swapz_worker_pack_close_ready")
        close = body("swapz_close_worker_pack_cause")
        close_wrapper = body("swapz_close_worker_pack")
        self.assertIn("swapz_close_worker_pack_cause(ctx, SWAPZ_PACK_CLOSE_NONE)",
                      close_wrapper)
        self.assertIn("swapz_retained_pack_close_ready(ctx)", ready)
        self.assertIn("!ctx->worker_has_immediate_followup", ready)
        self.assertIn("!swapz_retention_expired(ctx)", ready)
        self.assertIn("SWAPZ_PACK_CLOSE_SERVICE_DRY", close)
        self.assertIn("SWAPZ_PACK_CLOSE_TAIL_TARGET", close)
        self.assertIn("SWAPZ_PACK_CLOSE_BURST_TARGET", close)
        self.assertIn("SWAPZ_BURST_CLOSE_WORKER", close)
        self.assertLess(worker.index("swapz_process(ctx, entry->bio)"),
                        worker.index("list_splice_tail_init(&ctx->incoming, &local)"))
        self.assertLess(worker.index("list_splice_tail_init(&ctx->incoming, &local)"),
                        worker.index("swapz_close_worker_pack(ctx)"))
        self.assertLess(worker.index("swapz_sample_pack_tail_locked(ctx, &local)"),
                        worker.index("list_splice_tail_init(&ctx->incoming, &local)"))
        post_finalize = worker.rindex("swapz_finalize_inflight_write(ctx, false)")
        post_sample = worker.index(
            "swapz_sample_pack_tail_locked(ctx, &local)", post_finalize)
        post_requeue = worker.index(
            "list_splice_init(&local, &ctx->incoming)", post_sample)
        post_ready = worker.index(
            "swapz_worker_pack_close_ready(ctx)", post_requeue)
        post_unlock = worker.index(
            "spin_unlock_irqrestore(&ctx->queue_lock, flags)", post_ready)
        post_close = worker.index("swapz_close_worker_pack(ctx)", post_unlock)
        timer_arm = worker.index("hrtimer_start(&ctx->retention_timer", post_close)
        self.assertLess(post_finalize, post_sample)
        self.assertLess(post_sample, post_requeue)
        self.assertLess(post_requeue, post_ready)
        self.assertLess(post_ready, post_unlock)
        self.assertLess(post_unlock, post_close)
        self.assertLess(post_close, timer_arm)
        self.assertLess(close.index("ctx->accepted_burst_tail_flushes++"),
                        close.index("swapz_flush_window(ctx)"))
        self.assertIn("ctx->accepted_burst_pack_ready = false", flush)
        self.assertIn("ctx->single_pack_deferred = false", flush)
        self.assertIn("ctx->single_pack_deferrals++", record_geometry)
        self.assertNotIn("ctx->packed_early_commits++", writer)
        self.assertIn("ctx->packed_early_commits++", close)
        self.assertIn("swapz_flush_window(ctx)", writer)
        self.assertIn("swapz_flush_window(ctx)", worker)
        self.assertIn("close_pack_ready=%llu", status)
        for field in ("pack_close_tail_target", "pack_close_tail_target_le4",
                      "pack_close_burst_target", "pack_close_service_dry",
                      "pack_close_burst_admission", "pack_close_burst_worker",
                      "pack_close_burst_target_le4", "pack_close_burst_target_5_8",
                      "pack_close_burst_target_9_16", "pack_close_burst_target_17_64",
                      "pack_close_burst_count_le4", "pack_close_burst_count_5_8",
                      "pack_close_burst_count_9_16", "pack_close_burst_count_17_64",
                      "pack_close_burst_overshoot",
                      "pack_tail_samples", "pack_tail_zero_inflight",
                      "pack_tail_zero_idle", "pack_tail_one_inflight",
                      "pack_tail_one_idle", "pack_tail_many_inflight",
                      "pack_tail_many_idle", "burst_target_grows",
                      "burst_target_shrinks",
                      "burst_shrink_after_read_bypass",
                      "burst_shrink_other",
                      "burst_shrink_target_le8",
                      "burst_shrink_target_9_32",
                      "burst_shrink_target_gt32",
                      "k1_ready_wait_windows", "k1_ready_wait_records",
                      "k1_ready_wait_wall_ns", "k1_ready_wait_max_records",
                      "k1_ready_wait_pack_ready", "k1_ready_wait_full",
                      "k1_ready_wait_deadline", "k1_ready_wait_fence",
                      "k1_ready_wait_other"):
            self.assertIn(field + "=%llu", status)
            self.assertIn("ctx->" + field, status)
        for retired in ("burst_shrink_inflight_zero_skips",
                        "burst_shrink_after_inflight_zero"):
            self.assertIn(retired + "=%llu", status)
            self.assertNotIn("ctx->" + retired, DM)
        self.assertNotIn("SWAPZ_PACK_CLOSE_TAIL_TARGET", writer)
        self.assertNotIn("SWAPZ_PACK_CLOSE_BURST_TARGET", writer)
        self.assertIn("SWAPZ_PACK_CLOSE_SERVICE_DRY", close)
        self.assertIn("pack_close_cause", flush)
        self.assertIn("ctx->pack_close_tail_target++", flush)
        self.assertIn("ctx->pack_close_tail_target_le4++", flush)
        self.assertIn("ctx->pack_close_burst_target++", flush)
        self.assertIn("ctx->pack_close_service_dry++", flush)
        self.assertIn("ctx->pack_close_burst_admission++", flush)
        self.assertIn("ctx->pack_close_burst_worker++", flush)
        self.assertIn("ctx->pack_close_burst_target_le4++", flush)
        self.assertIn("ctx->pack_close_burst_count_le4++", flush)
        self.assertIn("ctx->pack_close_burst_overshoot++", flush)
        sample = body("swapz_sample_pack_tail_locked")
        self.assertIn("swapz_has_inflight(ctx)", sample)
        self.assertNotIn("ctx->inflight_write", sample)
        # Sampling is completion-only: the direct K1 guard returns before
        # accounting, so the historical inflight sample buckets stay passive.
        self.assertLess(sample.index("if (swapz_has_inflight(ctx))"),
                        sample.index("ctx->pack_tail_samples++"))
        self.assertIn("ctx->pack_tail_samples++", sample)
        for field in ("pack_tail_zero_idle", "pack_tail_one_idle",
                      "pack_tail_many_idle", "burst_target_grows"):
            self.assertIn("ctx->" + field + "++", sample)
        for field in ("pack_tail_one_inflight", "pack_tail_many_inflight"):
            self.assertNotIn("ctx->" + field + "++", sample)
        self.assertNotIn("ctx->pack_tail_zero_inflight++", sample)
        self.assertNotIn("swapz_window_guard_burst_target_shrink(", worker)
        self.assertNotIn("ctx->burst_shrink_inflight_zero_skips++", worker)
        self.assertNotIn("ctx->last_pack_tail_zero_inflight", DM)
        self.assertNotIn("ctx->burst_shrink_after_inflight_zero++", worker)
        self.assertIn("ctx->burst_shrink_after_read_bypass++", worker)
        self.assertIn("ctx->burst_shrink_other++", worker)
        self.assertIn("ctx->burst_shrink_target_le8++", worker)
        self.assertIn("ctx->burst_shrink_target_9_32++", worker)
        self.assertIn("ctx->burst_shrink_target_gt32++", worker)
        self.assertNotIn("pack_tail_zero_deferred", DM)
        self.assertNotIn("pack_ready_busy_deferrals", DM)
        self.assertNotIn("hold_zero_after_finalize", DM)
        self.assertNotIn("swapz_inflight_write_busy", DM)
        self.assertIn("ctx->k1_ready_wait_windows++", flush)
        self.assertIn("head && !completion_done(&head->lower_done)", flush)
        self.assertIn("SWAPZ_WRITE_PIPELINE_DEPTH == 1U", flush)
        self.assertNotIn("ctx->write_pipeline_depth", DM)
        self.assertIn("ctx->pipeline_finalize_wait_wall_ns", flush)
        self.assertNotIn("SWAPZ_BURST_CLOSE_ADMISSION", writer)
        self.assertIn("SWAPZ_BURST_CLOSE_WORKER", close)
        self.assertNotIn("ctx->next_burst_close_target =", writer)
        self.assertIn("ctx->next_burst_close_target =", close)
        self.assertIn("packed_early_commits=%llu", status)
        self.assertIn("single_pack_deferrals=%llu accepted_burst_extensions=%llu", status)
        self.assertIn("accepted_burst_tail_flushes=%llu", status)
        self.assertIn("accepted_burst_read_caps=%llu", status)
        self.assertIn("bool accepted_burst_extended = ctx->accepted_burst_pack_ready", flush)
        self.assertIn("swapz_u8 planning_read_cap = ctx->engine.max_read_blocks_per_record", flush)
        self.assertIn("if (accepted_burst_extended && !planning_read_cap)", flush)
        self.assertIn("planning_read_cap = 2U", flush)
        self.assertIn("ctx->accepted_burst_read_caps++", flush)
        self.assertIn("swapz_engine_write_window_batched_read_cap(&ctx->engine", flush)
        self.assertIn("planning_read_cap);", flush)
        self.assertNotIn("swapz_engine_plan_stats(", flush)
        self.assertNotIn("cap3", flush)
        self.assertIn("ctx->window_close_reasons[close_reason]++", flush)

    def test_dead_segment_trim_is_post_deadness_and_advisory(self):
        authority = (ROOT / "src/kernel/authority.c").read_text()
        claim = source_body("swapz_claim_dead_segment", authority)
        proof = source_body("swapz_prove_dead_segment", authority)
        gc = body("swapz_gc_compact_one_inner")
        retire = body("swapz_retire_dead_segment")
        send = body("swapz_trim_send")
        status = body("swapz_status")
        self.assertIn("a->dead_segment_recycle", authority)
        map_validation = proof.index("swapz_require_dead_proof(")
        self.assertLess(map_validation, proof.index("if (proof_error)"))
        self.assertIn("if (proof_error)\n\t\t\treturn -EUCLEAN;", proof)
        self.assertNotIn("a->dead_segment_recycle", proof)
        self.assertNotIn("memset(a->extent_classes + start", proof)
        proof_call = claim.index("proof_error = swapz_prove_dead_segment(a, segment, &proof)")
        proof_refusal = claim.index("if (proof_error)\n\t\treturn swapz_finish_alloc_probe(a, probe_start, proof_error);")
        recycle = claim.index(
            "if (reclaim_required && a->dead_segment_recycle)")
        descriptor_clear = claim.index("memset(a->extent_classes + start")
        self.assertLess(proof_call, proof_refusal)
        self.assertLess(proof_refusal, recycle)
        self.assertLess(recycle, descriptor_clear)
        self.assertIn("swapz_gc_commit_rotation(a, victim)", gc)
        self.assertLess(gc.index("swapz_gc_commit_rotation(a, victim)"),
                        gc.index("swapz_retire_dead_segment(ctx, victim)"))
        self.assertIn("a->active_start / SWAPZ_SEGMENT_BLOCKS == segment", retire)
        self.assertIn("a->batch_segment == segment", retire)
        self.assertIn("swapz_inflight_uses_segment(ctx, segment)", retire)
        self.assertIn("blkdev_issue_discard(ctx->backing->bdev", send)
        self.assertIn("error == -EOPNOTSUPP", send)
        for field in ("segment_discards_eligible", "segment_discards_issued",
                      "segment_discards_completed", "segment_discards_unsupported",
                      "segment_discards_failed", "segment_discard_sectors",
                      "segment_discard_wall_ns"):
            self.assertIn(field + "=%llu", status)

    def test_timed_window_telemetry_uses_measurement_snapshots(self):
        replay = (ROOT / "tests/runtime/benchmark/io-replay.py").read_text()
        runner = (ROOT / "tests/tools/run-tests.py").read_text()
        self.assertIn("WINDOW_INTERVAL_FIELDS", replay)
        self.assertIn("KERNEL_WRITE_COUNTER_FIELDS", replay)
        self.assertIn(
            'KERNEL_WRITE_GAUGE_FIELDS = (',
            replay)
        self.assertIn("counters[key] = after[key]", replay)
        self.assertIn('before["delta64_rescue"] != after["delta64_rescue"]', replay)
        self.assertIn('after["delta64_rescue"] not in (0, 1)', replay)
        self.assertIn('if not after["delta64_rescue"] and any(', replay)
        self.assertIn("TIMED_WINDOW_COUNTER_FIELDS", runner)
        self.assertIn("def timed_window_error", runner)
        self.assertIn("PACK_CLOSE_PRIMARY_FIELDS", runner)
        self.assertIn("BURST_CLOSE_DETAIL_FIELDS", runner)
        self.assertIn("TAIL_SAMPLE_FIELDS", runner)
        self.assertIn("burst_shrink_inflight_zero_skips", runner)
        self.assertIn("burst_shrink_after_inflight_zero", runner)
        self.assertIn("parallel_read_coalesce_skip_noncontig_slot", runner)
        self.assertIn("K1_READY_WAIT_FIELDS", runner)
        self.assertIn("burst_close_detail_delta_paired_95pct_ci", runner)
        self.assertIn("Mixed burst-close split", runner)
        self.assertIn("Mixed post-PACK tail samples", runner)
        self.assertIn("K=1 ready wait win/records/ms", runner)
        self.assertIn("pack_close_burst_admission", replay)
        self.assertIn("pack_tail_zero_inflight", replay)
        self.assertIn("k1_ready_wait_windows", replay)
        self.assertIn("pipeline_finalize_wait_wall_ns", replay)
        self.assertIn("accepted_work_lower_idle_events", replay)
        self.assertIn("accepted_work_lower_idle_ns", replay)
        self.assertIn("accepted_work_lower_idle_undersized_batch_ns", replay)
        self.assertIn("accepted_work_lower_idle_worker_unscheduled_ns", replay)
        self.assertIn("accepted_work_lower_idle_preparing_head_ns", replay)
        self.assertIn("accepted_work_lower_idle_no_ready_work_ns", replay)
        self.assertIn("accepted_work_lower_idle_post_lower_ns", replay)
        self.assertIn("inconsistent accepted lower-idle attribution", replay)
        self.assertIn("inconsistent accepted lower-idle attribution", runner)
        for field in ("write_admit_worker_samples",
                      "write_admit_worker_wall_ns", "sync4_windows",
                      "sync4_wall_ns", "sync4_lower_write_ns",
                      "sync4_nonio_ns", "sync4_reissue_samples",
                      "sync4_reissue_gap_ns"):
            self.assertIn(field, replay)
            self.assertIn(field, runner)
        self.assertIn("inconsistent synchronous four-record attribution", replay)
        self.assertIn("pack_close_burst_target_5_8", replay)
        self.assertIn("single_tail_comp_age_1001_1250us", runner)
        self.assertIn("ordered_worker_cpu_ns", runner)
        self.assertIn("read_worker_cpu_ns", runner)
        self.assertIn('"kernel_write_path": obj.get("kernel_write_path")',
                      runner)
        self.assertIn(
            "Full-process status includes prefill/warmup/post-mixed work",
            runner)
        self.assertIn(
            "Never use full-process window counters for the QD pilot", runner)
        fast = (ROOT / "tests/tools/fast-test.py").read_text()
        self.assertIn('"sata-mixed", "nvme4-mixed", "nvme5-mixed"', fast)
        self.assertIn('"fast-mixed", "fast-w4", "fast-w8"', fast)
        self.assertIn('os.environ.get("REPEAT", "3")', fast)
        self.assertIn("K=1 critical-path profile", fast)
        dm = (ROOT / "src/kernel/dm-target.c").read_text()
        self.assertIn("entry->admitted_ns = ktime_get_ns()", dm)
        self.assertIn("ctx->write_admit_worker_samples++", dm)
        self.assertIn("ctx->sync4_windows++", dm)
        self.assertIn("sync4_reissue_gap_ns", dm)

    def test_id114_measurement_epoch_breaks_warmup_sync4_link_only(self):
        import subprocess
        import tempfile

        replay = (ROOT / "tests/runtime/benchmark/io-replay.py").read_text()
        dm = (ROOT / "src/kernel/dm-target.c").read_text()
        message = body("swapz_message")
        self.assertIn('strcmp(argv[0], "profile_epoch")', message)
        self.assertIn("unsigned int sz = 0;", message)
        self.assertIn("WRITE_ONCE(ctx->sync4_last_done_ns, 0)", message)
        self.assertNotIn("sync4_windows =", message)
        self.assertIn(".message = swapz_message", dm)
        self.assertIn("def kernel_write_profile_epoch", replay)
        self.assertGreaterEqual(
            replay.count("kernel_write_profile_epoch(path, identity)"), 3)
        self.assertIn('"dmsetup", "message", str(path), "0", "profile_epoch"', replay)
        self.assertIn("profile_epoch=1", replay)

        # Execute the production callback. DM only exports a message reply
        # when the callback returns 1; success-without-output (0) loses it.
        source = r'''
#include <assert.h>
#include <errno.h>
#include <stdio.h>
#include <string.h>
#include <stdbool.h>
typedef unsigned long long atomic64_t;
static void atomic64_inc(atomic64_t *value) { ++*value; }
struct swapz_dm {
    unsigned long long sync4_last_done_ns;
    unsigned long long sync4_windows;
    bool lane_prev_valid;
    atomic64_t lane_profile_epoch;
};
struct dm_target { void *private; };
#define WRITE_ONCE(value, new_value) ((value) = (new_value))
#define DMEMIT(...) (sz += snprintf(result + sz, maxlen - sz, __VA_ARGS__))
static int swapz_message(struct dm_target *ti, unsigned int argc, char **argv,
                         char *result, unsigned int maxlen)
{CALLBACK}
int main(void)
{
    struct swapz_dm ctx = {
        .sync4_last_done_ns = 123,
        .sync4_windows = 7,
        .lane_prev_valid = true,
        .lane_profile_epoch = 9,
    };
    struct dm_target ti = {&ctx};
    char *valid[] = {"profile_epoch"};
    char *invalid[] = {"unknown"};
    char result[64] = "unchanged";

    assert(swapz_message(&ti, 0, NULL, result, sizeof(result)) == -EINVAL);
    assert(swapz_message(&ti, 2, valid, result, sizeof(result)) == -EINVAL);
    assert(swapz_message(&ti, 1, invalid, result, sizeof(result)) == -EINVAL);
    assert(ctx.sync4_last_done_ns == 123 && ctx.sync4_windows == 7);
    assert(ctx.lane_prev_valid && ctx.lane_profile_epoch == 9);
    assert(!strcmp(result, "unchanged"));
    assert(swapz_message(&ti, 1, valid, result, sizeof(result)) == 1);
    assert(!strcmp(result, "profile_epoch=1"));
    assert(ctx.sync4_last_done_ns == 0 && ctx.sync4_windows == 7);
    assert(!ctx.lane_prev_valid && ctx.lane_profile_epoch == 10);
    return 0;
}
'''.replace("CALLBACK", message)
        with tempfile.TemporaryDirectory(prefix="swapz-message-") as temp:
            binary = Path(temp) / "message"
            compiled = subprocess.run(
                ["cc", "-std=c11", "-Wall", "-Wextra", "-Werror", "-x", "c",
                 "-", "-o", str(binary)], input=source, text=True,
                capture_output=True, timeout=HANG_GUARD_SECONDS)
            self.assertEqual(compiled.returncode, 0, compiled.stderr)
            executed = subprocess.run([str(binary)], cwd=temp,
                                      capture_output=True, text=True, timeout=HANG_GUARD_SECONDS)
            self.assertEqual(executed.returncode, 0, executed.stderr)

    def test_alpha12_retention_has_absolute_timer_and_drain(self):
        deadline = body("swapz_first_record_deadline_ns")
        effective = body("swapz_retention_deadline_ns")
        expiry = body("swapz_retention_expired")
        wake = body("swapz_retention_wake")
        process = body("swapz_process")
        worker = body("swapz_worker_pass")
        flush = body("swapz_flush_window")
        mapping = body("swapz_map")
        drain = body("swapz_drain")
        ctr = body("swapz_ctr")
        status = body("swapz_status")
        self.assertIn("ctx->window_first_ns", deadline)
        self.assertIn("swapz_window_retention_deadline_ns", deadline)
        # The device-relative idle bound may only make the first-record
        # deadline earlier while no lower WRITE is in flight.
        self.assertIn("swapz_first_record_deadline_ns(ctx)", effective)
        self.assertIn("swapz_window_effective_deadline_ns(", effective)
        self.assertIn("swapz_window_idle_bound_ns(ctx->lower_write_service_ewma_ns",
                      effective)
        self.assertIn("swapz_has_inflight(ctx) ? 0 :", effective)
        self.assertIn("ctx->accepted_work_lower_idle_start_ns", effective)
        self.assertNotIn("swapz_window_single_tail_deadline_ns", deadline)
        self.assertNotIn("SWAPZ_SINGLE_TAIL_CUTOFF_NS", DM)
        self.assertNotIn("single_tail_deferred_start_ns", deadline)
        self.assertIn("swapz_window_deadline_expired", expiry)
        self.assertIn("swapz_retention_deadline_ns(ctx)", expiry)
        self.assertIn("ktime_get_ns()", expiry)
        self.assertNotIn("nsecs_to_jiffies64", DM)
        self.assertNotIn("swapz_retention_delay", DM)
        self.assertIn("hrtimer_start(&ctx->retention_timer", worker)
        self.assertIn("swapz_retention_timer_needs_arm(", worker)
        self.assertIn("ns_to_ktime(swapz_retention_deadline_ns(ctx))",
                      worker)
        self.assertIn("HRTIMER_MODE_ABS", worker)
        self.assertIn("spin_lock_irqsave(&ctx->queue_lock", wake)
        self.assertIn("if (ctx->accepting)", wake)
        self.assertIn("mod_delayed_work(ctx->workqueue, &ctx->worker, 0)", wake)
        self.assertIn("return HRTIMER_NORESTART", wake)
        for forbidden in ("swapz_flush_window(", "swapz_complete(", "swapz_lower(",
                          "ctx->batch", "ctx->authority", "ctx->window_first_ns"):
            self.assertNotIn(forbidden, wake)
        self.assertIn("SWAPZ_CLOSE_DEADLINE", process)
        before_deadline = process.index("ctx->deadline_before_bio++")
        before_gate = process.rfind("!ctx->worker_has_immediate_followup",
                                    0, before_deadline)
        self.assertGreaterEqual(before_gate, 0)
        after_deadline = process.index("ctx->deadline_after_read++")
        after_gate = process.rfind("!ctx->worker_has_immediate_followup",
                                   before_deadline, after_deadline)
        self.assertGreater(after_gate, before_deadline)
        self.assertIn("ctx->deadline_worker_with_local++", worker)
        self.assertIn("ctx->deadline_worker_empty++", worker)
        self.assertIn("!list_empty(&local)", worker)
        self.assertIn("#define SWAPZ_SINGLETON_DEADLINE_STREAK 2U", DM)
        self.assertIn("ctx->singleton_deadline_streak++", worker)
        self.assertIn("ctx->singleton_fast_close = true", worker)
        self.assertIn("ctx->singleton_fast_close = false", worker)
        self.assertIn("ctx->singleton_fast_close && ctx->batch_count == 1U",
                      worker)
        learned_close = worker.index(
            "ctx->singleton_fast_close && ctx->batch_count == 1U")
        timer_arm = worker.index("hrtimer_start(&ctx->retention_timer",
                                 learned_close)
        self.assertLess(learned_close, timer_arm)
        self.assertIn("ctx->next_window_close = SWAPZ_CLOSE_IDLE",
                      worker[learned_close:timer_arm])
        self.assertIn("ctx->singleton_deadline_streak = 0", flush)
        self.assertIn("ctx->singleton_fast_close = false", flush)
        self.assertIn("bool ordering_boundary =", flush)
        ordering_start = flush.index("bool ordering_boundary =")
        hard_start = flush.index("bool hard_boundary =")
        ordering_reset = flush.index("if (ordering_boundary)")
        empty_flush = flush.index("if (!count)")
        self.assertLess(ordering_start, hard_start)
        self.assertLess(ordering_reset, empty_flush)
        ordering_definition = flush[ordering_start:hard_start]
        for reason in ("SWAPZ_CLOSE_FUA", "SWAPZ_CLOSE_PREFLUSH",
                       "SWAPZ_CLOSE_DISCARD", "SWAPZ_CLOSE_SHUTDOWN",
                       "SWAPZ_CLOSE_OTHER"):
            self.assertIn(reason, ordering_definition)
        self.assertNotIn("SWAPZ_CLOSE_IDLE", ordering_definition)
        self.assertNotIn("SWAPZ_CLOSE_DEADLINE", ordering_definition)
        ordering_reset_block = flush[ordering_reset:empty_flush]
        self.assertIn("ctx->singleton_deadline_streak = 0",
                      ordering_reset_block)
        self.assertIn("ctx->singleton_fast_close = false",
                      ordering_reset_block)
        self.assertIn("swapz_flush_window(ctx)", process)
        self.assertIn("ctx->retain_worker_passes++", worker)
        self.assertIn("ctx->retain_timer_arms++", worker)
        self.assertIn("SWAPZ_CLOSE_SHUTDOWN", worker)
        self.assertIn("ctx->batch_count >= ctx->max_window", worker)
        self.assertIn("mod_delayed_work(ctx->workqueue, &ctx->worker, 0)", mapping)
        self.assertIn("WRITE_ONCE(ctx->accepting, false)", drain)
        self.assertLess(drain.index("WRITE_ONCE(ctx->accepting, false)"),
                        drain.index("hrtimer_cancel(&ctx->retention_timer)"))
        self.assertLess(drain.index("spin_unlock_irqrestore"),
                        drain.index("hrtimer_cancel(&ctx->retention_timer)"))
        self.assertLess(drain.index("hrtimer_cancel(&ctx->retention_timer)"),
                        drain.index("flush_delayed_work(&ctx->worker)"))
        freeing = body("swapz_free")
        self.assertLess(freeing.index("hrtimer_cancel(&ctx->retention_timer)"),
                        freeing.index("destroy_workqueue(ctx->workqueue)"))
        self.assertLess(ctr.index("hrtimer_setup(&ctx->retention_timer"),
                        ctr.index("error = dm_get_device("))
        self.assertIn("KERNEL_VERSION(6, 13, 0)", ctr)
        self.assertIn("hrtimer_init(&ctx->retention_timer", ctr)
        self.assertIn("flush_delayed_work(&ctx->worker)", drain)
        self.assertIn("drain_workqueue(ctx->workqueue)", drain)
        self.assertIn("argc > 11", ctr)
        self.assertIn("retain > SWAPZ_NULLBLK_TEST_MAX_RETAIN_MS", ctr)
        self.assertIn("!is_nullb && retain > SWAPZ_MAX_RETAIN_MS", ctr)
        self.assertIn("ctx->retain_ms = retain", ctr)
        for field in ("retain_ms=%u", "retain_passes=%llu",
                      "retain_timer_arms=%llu", "close_deadline=%llu",
                      "deadline_before_bio=%llu",
                      "deadline_after_read=%llu",
                      "deadline_worker_with_local=%llu",
                      "deadline_worker_empty=%llu"):
            self.assertIn(field, status)
        self.assertIn("SWAPZ_CLOSE_DEADLINE", DM)
        self.assertIn("if (bio->bi_opf & REQ_FUA)", body("swapz_accept_write"))

    def test_retained_writes_prepare_before_the_deadline(self):
        mapping = body("swapz_map")
        self.assertIn("!bio_sectors(bio) || ctx->retain_ms", mapping)
        self.assertLess(mapping.index("!bio_sectors(bio) || ctx->retain_ms"),
                        mapping.index("mod_delayed_work(ctx->workqueue, &ctx->worker, 0)"))
        self.assertIn("queue_delayed_work(ctx->workqueue, &ctx->worker, 0)", mapping)
        self.assertNotIn("msecs_to_jiffies", mapping)
        self.assertNotIn("window_first_ns", mapping)
        self.assertNotIn("hrtimer_start", mapping)

    def test_retained_reads_require_independence_and_abort_on_failure(self):
        self.assertNotIn("swapz_read_is_independentstatic bool", DM)
        independent = body("swapz_read_is_independent")
        process = body("swapz_process")
        flush = body("swapz_flush_window")
        for fence in ("!READ_ONCE(ctx->accepting)", "ctx->failed",
                      "ctx->authority.in_flight", "ctx->authority.batch_replaying",
                      "REQ_PREFLUSH | REQ_FUA"):
            self.assertIn(fence, independent)
        self.assertIn("ctx->authority.batch_pending && !inflight_active", independent)
        run_fence = body("swapz_inflight_run_touches_logical")
        self.assertIn(
            "ctx->authority.batch_pending != run->extent_count", run_fence)
        self.assertIn("struct swapz_inflight_write *inflight = &ctx->inflight_write",
                      run_fence)
        self.assertNotIn("slot_index", run_fence)
        self.assertIn("tx->records[record].logical_page == logical", run_fence)
        self.assertIn("swapz_inflight_run_touches_logical(ctx, logical)", independent)
        self.assertIn("swapz_window_read_independent(ctx->batch, ctx->batch_count",
                      independent)
        self.assertIn("logical, ctx->retain_ms, blocked", independent)
        # A dispatched K=1 run with no open window must not force a drain:
        # only an empty batch with an idle lane stays a dependency.
        self.assertIn("(!ctx->batch_count && !inflight_active)", independent)
        self.assertNotIn("!ctx->retain_ms || !ctx->batch_count ||", independent)
        self.assertLess(independent.index("if (!ctx->batch_count)\n\t\treturn !blocked;"),
                        independent.index("swapz_window_read_independent("))
        independent_read = process.index(
            "if (op == REQ_OP_READ && swapz_read_is_independent(ctx, bio))")
        bypass = process[independent_read:
                         process.index("if (op != REQ_OP_WRITE ||",
                                       independent_read)]
        self.assertIn("swapz_read_is_independent(ctx, bio)", bypass)
        self.assertIn("ctx->retained_wave_read_seen = true", bypass)
        read_position = bypass.index("error = swapz_read(ctx, bio);")
        self.assertLess(read_position,
                        bypass.index("ctx->retained_wave_read_seen = true"))
        self.assertLess(read_position,
                        bypass.index('swapz_fail_at(ctx, error, "read"'))
        self.assertIn('"independent-read"', bypass)
        self.assertLess(bypass.index('swapz_fail_at(ctx, error, "read"'),
                        bypass.index("swapz_flush_window(ctx)"))
        self.assertIn("u64 read_start_ns = ktime_get_ns()", bypass)
        self.assertIn("u64 lower_reqs_before = ctx->lower_read_submitted_reqs", bypass)
        self.assertIn("u64 read_end_ns = ktime_get_ns()", bypass)
        self.assertIn("bool had_lower_io =", bypass)
        self.assertIn("ctx->lower_read_submitted_reqs != lower_reqs_before", bypass)
        self.assertIn("if (had_lower_io && ctx->batch_count)", bypass)
        self.assertIn("swapz_note_single_tail_read_bypass(ctx)", bypass)
        self.assertIn("ctx->window_first_ns += read_elapsed", bypass)
        self.assertIn("ctx->window_first_ns = read_end_ns", bypass)
        had_lower_io = bypass.index("if (had_lower_io && ctx->batch_count)")
        wave_read_seen = bypass.index("ctx->retained_wave_read_seen = true")
        note_bypass = bypass.index("swapz_note_single_tail_read_bypass(ctx)")
        service_shift = bypass.index("ctx->window_first_ns += read_elapsed")
        completion = bypass.index("swapz_complete(bio, error)")
        self.assertLess(read_position, had_lower_io)
        self.assertLess(wave_read_seen, had_lower_io)
        self.assertLess(had_lower_io, note_bypass)
        self.assertIn("ctx->batch_count || ctx->retained_chain_completed", bypass)
        self.assertLess(note_bypass, service_shift)
        self.assertLess(service_shift, completion)
        # An empty batch has a zero (always expired) deadline; never turn a
        # dispatched-run READ into an empty flush that waits for the lane.
        self.assertIn("if (!error && ctx->batch_count &&\n\t\t    "
                      "!ctx->worker_has_immediate_followup &&", bypass)
        deadline_gate = bypass.index("!ctx->worker_has_immediate_followup",
                                     completion)
        deadline_expiry = bypass.index("swapz_retention_expired(ctx)",
                                       deadline_gate)
        self.assertLess(completion, deadline_gate)
        self.assertLess(deadline_gate, deadline_expiry)
        self.assertLess(flush.index("if (!count)"),
                        flush.index("ctx->single_pack_deferred = false"))
        batch_reset = flush.index("ctx->batch_count = 0;")
        wave_read_reset = flush.index(
            "ctx->retained_wave_read_seen = false;", batch_reset)
        self.assertLess(batch_reset, wave_read_reset)
        self.assertIn("error || committed != count || !chain_continues", flush)
        self.assertIn("ctx->retained_wave_interrupted", flush)
        reset_pos = flush.rindex("ctx->retained_window_read_bypasses = 0;")
        policy_pos = flush.rindex("if (!ctx->retain_ms")
        self.assertLess(reset_pos, policy_pos)
        evidence_reset = flush[policy_pos:flush.rindex("return 0;")]
        self.assertIn("packed_close && !ctx->worker_has_immediate_followup",
                      evidence_reset)
        self.assertIn("close_reason == SWAPZ_CLOSE_DUPLICATE", evidence_reset)
        self.assertIn("ctx->retained_wave_interrupted = false", evidence_reset)
        self.assertIn("swapz_refresh_accepted_followup(ctx)", process)
        normal_read = process[process.index("case REQ_OP_READ:"):
                              process.index("case REQ_OP_DISCARD:")]
        self.assertEqual(normal_read.count("error = swapz_read(ctx, bio);"), 1)
        self.assertIn("swapz_refresh_accepted_followup(ctx)", normal_read)
        self.assertNotIn("ctx->retained_window_read_bypasses++", normal_read)
        self.assertNotIn("swapz_note_single_tail_read_bypass(ctx)", normal_read)
        abort = flush[flush.index("if (smp_load_acquire(&ctx->failed))"):
                      flush.index("swapz_order_window(ctx)")]
        self.assertIn("swapz_complete(ctx->batch[index].bio, error)", abort)
        self.assertIn("goto accounted;", abort)
        self.assertNotIn("planned_to_batch", abort)
        self.assertNotIn("swapz_engine_write", abort)
        self.assertLess(flush.index("accounted:"), flush.index("ctx->batch_count = 0"))
        self.assertIn("retained_read_bypasses=%llu", body("swapz_status"))

    def test_id61_foreground_gc_pressure_evidence_is_observational(self):
        choose = body("swapz_gc_choose_victim")
        compact_inner = body("swapz_gc_compact_one_inner")
        compact = body("swapz_gc_compact_one")
        status = body("swapz_status")
        deploy = (ROOT / "tests/tools/deploy-nullblk.sh").read_text()
        oracle = (ROOT / "tests/tools/device-roundtrip.c").read_text()
        runner = (ROOT / "tests/tools/run-tests.py").read_text()
        ctor = body("swapz_ctr")

        self.assertIn("ctx->gc_choose_calls++", choose)
        self.assertNotIn("ctx->gc_choose_map_entries++", choose)
        self.assertIn("ctx->segment_mapped_pages[segment]", choose)
        self.assertIn("ctx->gc_scores[segment]", choose)
        self.assertNotIn("balance_segment_opens", choose)
        self.assertNotIn("programs < best_programs", choose)
        self.assertIn("swapz_enable_segment_gc_accounting", ctor)
        self.assertIn("ctx->gc_choose_segment_entries++", choose)
        self.assertIn("ctx->gc_relocation_map_entries++", compact_inner)
        self.assertIn("a->segment_first_page[victim]", compact_inner)
        self.assertIn("next = swapz_page_next(a, logical)", compact_inner)
        self.assertLess(
            compact_inner.index("next = swapz_page_next(a, logical)"),
            compact_inner.index("swapz_gc_relocate_one(ctx, victim, logical)"))
        self.assertIn("visited_victim_pages >= expected_victim_pages", compact_inner)
        self.assertIn("visited_victim_pages != expected_victim_pages", compact_inner)
        self.assertIn("ctx->gc_choose_wall_ns +=", compact_inner)
        self.assertIn("ctx->gc_wall_ns +=", compact)
        self.assertIn("swapz_gc_compact_one_inner(ctx)", compact)
        for name in (
                "gc_choose_wall_ns", "gc_choose_calls",
                "gc_choose_map_entries", "gc_choose_segment_entries",
                "gc_relocation_map_entries"):
            self.assertIn(name + "=%llu", status)
            self.assertIn("ctx->" + name, status)

        self.assertIn("GC_PRESSURE_ROUND=", oracle)
        self.assertIn("CLOCK_MONOTONIC", oracle)
        self.assertIn("write_p99_ns", oracle)
        self.assertIn("PASS_LOADED_GC_PRESSURE=", deploy)
        self.assertIn("gc_fraction_ppm", deploy)
        self.assertIn("gc_choose_map_entries == 0", deploy)
        self.assertIn("gc_relocation_map_entries == gc_pages", deploy)
        self.assertIn('"gc_pressure": re.compile(', runner)
        self.assertIn('"gc_fraction_ppm": gc_fraction_ppm', runner)
        self.assertIn('"gc_no_headroom_skips": gc_no_headroom_skips', runner)

        # This phase measures the current foreground collector only. It does
        # not add a background worker or alter victim scoring/allocation.
        self.assertNotIn("gc_workqueue", DM)
        self.assertNotIn("queue_work(ctx->gc", DM)
        self.assertNotIn("kthread", compact_inner)

    def test_gc_status_is_truthful(self):
        self.assertIn("mode=alpha-live-gc", body("swapz_status"))
        self.assertNotIn("mode=alpha-no-gc", body("swapz_status"))
        self.assertIn("experimental live GC", DM)

    def test_first_physical_psi_refusal_reports_pending_lower_io_without_locking_owner(self):
        kernel_status = body("swapz_status")
        synchronous_write = body("swapz_lower")
        asynchronous_write = body("swapz_submit_inflight_write")
        kernel = DM
        self.assertIn("atomic64_t sync_lower_write_started_ns;", kernel)
        self.assertIn(
            "atomic64_set(&ctx->sync_lower_write_started_ns, section_start);",
            synchronous_write)
        self.assertIn(
            "atomic64_set(&ctx->sync_lower_write_started_ns, 0);",
            synchronous_write)
        self.assertIn("inflight->lower_start_ns = ktime_get_ns();",
                      asynchronous_write)
        self.assertIn("work_busy(&ctx->worker.work)", kernel_status)
        self.assertIn("ordered_worker_running=%u", kernel_status)
        self.assertIn("ordered_worker_queued=%u", kernel_status)
        self.assertIn("lower_write_inflight=%u", kernel_status)
        self.assertIn("lower_write_age_ms=%llu", kernel_status)
        self.assertIn("ordered_queue_pending=%u", kernel_status)
        self.assertNotIn("mutex_lock(&ctx->ordered_owner)", kernel_status)
        self.assertNotIn("wait_for_completion(", kernel_status)

    def test_single_lower_write_owner_keeps_publication_on_ordered_worker(self):
        submit = body("swapz_submit_inflight_write")
        done = body("swapz_async_lower_write_done")
        finalize = body("swapz_finalize_inflight_write")
        flush = body("swapz_flush_window")
        worker = body("swapz_worker_pass")
        drain = body("swapz_drain")
        authority = (ROOT / "src/kernel/authority.c").read_text()
        engine = (ROOT / "src/kernel/engine.c").read_text()
        status = body("swapz_status")
        self.assertIn("#define SWAPZ_WRITE_PIPELINE_DEPTH 1U", DM)
        self.assertIn("struct swapz_inflight_write inflight_write;", DM)
        self.assertNotIn("inflight_writes[", DM)
        self.assertNotIn("module_param_named(write_pipeline_depth,", DM)
        self.assertNotIn("SWAPZ_PRODUCTION_WRITE_PIPELINE_DEPTH", DM)
        self.assertIn(".fn = swapz_async_lower_write_done", submit)
        self.assertIn(".context = inflight", submit)
        self.assertIn("DM_IO_VMA", submit)
        self.assertIn("complete(&inflight->lower_done)", done)
        self.assertNotIn("swapz_engine_complete_batched_run", done)
        self.assertNotIn("swapz_complete(", done)
        self.assertNotIn("bio_endio", done)
        self.assertIn("swapz_engine_complete_batched_run", finalize)
        self.assertIn(
            "lower_elapsed = swapz_elapsed_ns(inflight->lower_start_ns, lower_end)",
            finalize)
        self.assertIn("if (!lower_end || lower_end < inflight->lower_start_ns)",
                      finalize)
        self.assertIn("lower_error = -EUCLEAN", finalize)
        timestamp_guard = finalize[
            finalize.index("if (!lower_end || lower_end < inflight->lower_start_ns)"):
            finalize.index("ctx->lower_write_wall_ns +=")]
        self.assertNotIn("return", timestamp_guard)
        self.assertLess(
            finalize.index("if (!lower_end || lower_end < inflight->lower_start_ns)"),
            finalize.index("swapz_engine_complete_batched_run"))
        self.assertNotIn("ctx->inflight_head", DM)
        self.assertNotIn("ctx->inflight_tail", DM)
        self.assertNotIn("% SWAPZ_WRITE_PIPELINE_DEPTH", submit)
        self.assertNotIn("% SWAPZ_WRITE_PIPELINE_DEPTH", finalize)
        self.assertIn("ctx->pipeline_active_wall_ns +=", finalize)
        self.assertIn("ctx->pipeline_post_lower_wall_ns +=", finalize)
        self.assertIn("pipeline_post_lower_wall_ns=%llu", status)
        self.assertIn("swapz_complete(inflight->bios[index]", finalize)
        self.assertNotIn("swapz_write_pipeline_can_append", DM)
        self.assertNotIn("append_second", flush)
        self.assertIn("prepared == count", flush)
        self.assertIn("swapz_inflight_tail_slot(ctx)", flush)
        self.assertIn("swapz_engine_abort_batched_run_tail", flush)
        self.assertIn("detached_inflight->bios[index] = bio", flush)
        self.assertIn("swapz_finalize_all_inflight(ctx, true)", flush)
        self.assertIn("swapz_batch_abort_tail", authority)
        self.assertIn("!a->batch_pending || a->batch_consumed", authority)
        self.assertIn("swapz_engine_abort_batched_run_tail", engine)
        self.assertIn("initial_batch_pending ?", engine)
        self.assertIn("pipeline_collected_pages", DM)
        self.assertIn("write_pipeline_depth=%u pipeline_active_max=%u", status)
        self.assertIn("while (swapz_has_inflight(ctx))", worker)
        self.assertIn("while (swapz_has_inflight(ctx))", drain)

    def test_bvec_iterator_is_not_double_advanced_for_folio_slices(self):
        copy = body("swapz_copy_bio")
        direct = body("swapz_map_single_bio_input")
        self.assertIn("bio_for_each_segment(vec, bio, iter)", copy)
        self.assertIn("kmap_local_page(vec.bv_page)", copy)
        self.assertNotIn("nth_page(", copy)
        self.assertIn("bio_for_each_segment(vec, bio, iter)", direct)
        self.assertNotIn("nth_page(", direct)

    def test_compound_and_segmented_bio_qualification_is_contract_covered(self):
        oracle = (ROOT / "tests/tools/device-roundtrip.c").read_text()
        deploy = (ROOT / "tests/tools/deploy-nullblk.sh").read_text()
        status = body("swapz_status")
        mapper = body("swapz_map")
        self.assertIn("--segmented-write-series", oracle)
        self.assertIn("--segmented-verify-series", oracle)
        self.assertIn("--thp-write-series", oracle)
        self.assertIn("--thp-verify-series", oracle)
        self.assertIn("series_thp", oracle)
        self.assertIn("#ifndef MADV_COLLAPSE", oracle)
        self.assertIn("if (collapse_huge_page(thp_buf, thp_size)) {", oracle)
        collapse = oracle.split("static int collapse_huge_page(", 1)[1].split(
            "\n}\n", 1)[0]
        self.assertIn("madvise(address, size, MADV_COLLAPSE)", collapse)
        # Bounded, only for a shortage, and never a silent success.
        self.assertIn("errno != ENOMEM && errno != EAGAIN && errno != EBUSY",
                      collapse)
        self.assertIn("attempt == 200U)\n\t\t\treturn -1;", collapse)
        self.assertIn("START_LOADED_COMPOUND_BIO", deploy)
        self.assertIn("PASS_LOADED_COMPOUND_BIO=", deploy)
        self.assertIn("transfer_segmented", oracle)
        self.assertIn("series_segmented", oracle)
        self.assertIn("bio_compound_folio_pages", deploy)
        self.assertIn("bio_segments_gt1", deploy)
        self.assertIn("bio_nonzero_offset", deploy)
        self.assertIn("bio_copy_fallback_pages", deploy)
        self.assertIn("bio_compound_folio_pages=%llu", status)
        self.assertIn("bio_segments_gt1=%llu", status)
        self.assertIn("bio_segments_max=%u", status)
        self.assertIn("bio_nonzero_offset=%llu", status)
        self.assertIn("bio_copy_fallback_pages=%llu", status)
        self.assertRegex(
            status,
            r"ctx->ordered_copy_fallback_pages\s*\+\s*"
            r"prep->copy_fallback_pages\s*\+\s*"
            r"submitter->copy_fallback_pages")
        self.assertIn("PageCompound(vec.bv_page)", mapper)
        self.assertIn("folio_test_large(page_folio(vec.bv_page))", mapper)

    def test_async_lz4_preparation_overlaps_lower_io_without_publication(self):
        producer = body("swapz_preparation_worker")
        queue_helper = body("swapz_queue_preparation_workers")
        accept = body("swapz_accept_write")
        mapper = body("swapz_map")
        ordered = body("swapz_worker_pass")
        lower = body("swapz_lower")
        finish = body("swapz_complete")
        release = body("swapz_release_prepared")
        prepared_put = body("swapz_prepared_put")
        ctor = body("swapz_ctr")
        drain = body("swapz_drain")
        freeing = body("swapz_free")
        status = body("swapz_status")
        benchmark = (ROOT / "tests/tools/benchmark-owned-pair.sh").read_text()
        deploy = (ROOT / "tests/tools/deploy-nullblk.sh").read_text()
        runner = (ROOT / "tests/tools/run-tests.py").read_text()
        loaded = (ROOT / "tests/tools/test-loaded.sh").read_text()
        fixture = (ROOT / "tests/runtime/benchmark/anon-page-fixture.py").read_text()
        prep_slots = (ROOT / "src/kernel/preparation-slots.h").read_text()
        prep_slots_native = (
            ROOT / "tests/runtime/native/io/preparation-slots.c").read_text()

        self.assertRegex(DM, r"static\s+bool\s+swapz_async_prepare\s*=\s*true\s*;")
        self.assertIn(
            "module_param_named(async_prepare, swapz_async_prepare, bool, 0444);",
            DM)
        self.assertNotIn("module_param_named(delta64_prepare_workers,", DM)
        self.assertIn("#define SWAPZ_DELTA64_PREPARATION_WORKERS 1U", DM)
        self.assertIn("ctx->async_prepare = swapz_async_prepare", ctor)
        self.assertIn("ctx->preparation_worker_count =", ctor)
        self.assertIn("SWAPZ_DELTA64_PREPARATION_WORKERS", ctor)
        self.assertNotIn("swapz_delta64_prepare_workers", ctor)
        self.assertIn("INIT_WORK(&lane->work, swapz_preparation_worker)", ctor)
        # The ordered owner runs on the submitting CPU: a bound queue keeps
        # admission, K=1 completion and upper wakeups off idle remote CPUs.
        self.assertIn('"swapz", WQ_MEM_RECLAIM, 1', ctor)
        self.assertNotIn('"swapz", WQ_MEM_RECLAIM | WQ_UNBOUND', ctor)
        self.assertIn('"swapz-lz4", WQ_MEM_RECLAIM | WQ_UNBOUND,', ctor)
        self.assertIn("ctx->preparation_worker_count);", ctor)
        self.assertIn("ctx->preparation_pages = vzalloc(SWAPZ_MAX_RECORDS *", ctor)
        self.assertIn("ctx->preparation_lanes = kcalloc(", ctor)
        self.assertNotIn("lane->input_page = vzalloc", ctor)
        self.assertIn("lane->lz4_workmem = kvmalloc(LZ4_MEM_COMPRESS", ctor)
        self.assertIn("atomic64_set(&ctx->preparation_free_mask", ctor)
        self.assertRegex(DM, r"struct swapz_prepared_page \{[^}]+\} __aligned\(64\);")
        self.assertRegex(DM, r"struct swapz_preparation_lane \{[^}]+\};")
        self.assertIn("if (!READ_ONCE(ctx->preparation_queued))", producer)
        self.assertIn("swapz_preparation_claim_slot(&ctx->preparation_free_mask)",
                      producer)
        self.assertNotIn("mempool_", DM)
        self.assertNotRegex(DM, r"\bpreparation_slots\b")
        self.assertLess(producer.index("swapz_preparation_claim_slot("),
                        producer.index("spin_lock_irqsave(&ctx->queue_lock, flags)"))
        self.assertLess(producer.index("swapz_preparation_claim_slot("),
                        producer.index("list_del_init(&entry->preparation_list)"))
        self.assertIn("prepared->length = swapz_compress_prepared_page(", producer)
        self.assertIn("lane->lz4_workmem", producer)
        self.assertNotIn("lane->input_page", producer)
        self.assertIn("lane->predictor_page", producer)
        self.assertIn("&lane->delta64", producer)
        self.assertNotIn("ctx->preparation_lz4_workmem", producer)
        self.assertIn("atomic_read(&ctx->lower_write_active)", producer)
        self.assertIn("bool detached_lower_write;", producer)
        self.assertIn("bool lower_write_active;", producer)
        self.assertRegex(
            producer,
            r"detached_lower_write\s*=\s*lower_write_active\s*&&\s*"
            r"swapz_has_inflight\(ctx\);")
        self.assertIn("if (lower_write_active && !detached_lower_write)",
                      producer)
        self.assertRegex(
            producer,
            r"\(!detached_lower_write\s*&&\s*"
            r"!atomic_xchg\(&ctx->preparation_tail_credit, 0\)\)")
        self.assertIn("if (detached_lower_write)", producer)
        self.assertNotIn("lower_read_active", DM)
        self.assertNotIn("swapz_lower_read_overlap_begin", DM)
        self.assertNotIn("swapz_lower_read_overlap_end", DM)
        self.assertIn("list_first_entry(&ctx->preparation_incoming", producer)
        self.assertIn("list_last_entry(&ctx->preparation_incoming", producer)
        self.assertIn("list_is_singular(&ctx->preparation_incoming)", producer)
        self.assertNotIn("ctx->preparation_worker_count > 1U", producer)
        self.assertIn("SWAPZ_PREPARATION_TAIL_CLAIM_MIN", producer)
        self.assertNotIn("parallel_tail_claim", producer)
        self.assertIn("atomic_xchg(&ctx->preparation_tail_credit, 0)", producer)
        self.assertIn("ctx->preparation_producer_head_claims++", producer)
        self.assertIn("ctx->preparation_producer_tail_claims++", producer)
        self.assertIn("complete_all(&entry->preparation_snapshot_ready)", producer)
        self.assertNotIn("complete(&entry->preparation_snapshot_ready)", DM)
        call = "complete_all(&entry->preparation_snapshot_ready);"
        producer_tail = producer[producer.rindex(call) + len(call):]
        self.assertNotIn("entry->", producer_tail)
        for forbidden in ("swapz_complete(", "swapz_finish(", "swapz_stage(",
                          "swapz_flush_window(", "dm_io(", "bio_endio(",
                          "swapz_engine_write_window"):
            self.assertNotIn(forbidden, producer)
        self.assertIn("for (lane = 0; lane < ctx->preparation_worker_count; ++lane)",
                      queue_helper)
        self.assertIn("queue_work(ctx->preparation_workqueue", queue_helper)
        self.assertIn("&ctx->preparation_lanes[lane].work", queue_helper)
        self.assertIn("swapz_queue_preparation_workers(ctx)", mapper)
        self.assertNotIn("lower_read_active", mapper)
        self.assertIn("swapz_queue_preparation_workers(ctx)", lower)
        self.assertIn("ctx->preparation_queued", lower)
        self.assertNotIn("swapz_lower_read_overlap_begin(ctx)", lower)
        self.assertNotIn("swapz_lower_read_overlap_end(ctx)", lower)
        self.assertIn("ctx->prep_lower_write_start_queued", lower)
        self.assertIn("ctx->prep_lower_write_end_queued", lower)
        self.assertIn("prep_lower_read_overlap_starts=%llu", status)
        self.assertIn("prep_lower_read_overlap_ns=%llu", status)
        self.assertRegex(status, r"prep->prepared_during_lower_write,\s*"
                         r"prep->lower_write_overlap_ns,\s*0ULL,\s*0ULL,")
        self.assertLess(lower.index("atomic_set(&ctx->lower_write_active, 1)"),
                        lower.index("swapz_queue_preparation_workers(ctx)"))
        self.assertLess(lower.index("swapz_queue_preparation_workers(ctx)"),
                        lower.index("error = swapz_dm_io("))
        self.assertIn("&entry->preparation_snapshot_ready", ordered)
        self.assertIn("entry->preparation_force_raw = true", ordered)
        self.assertIn("bool raw_pressure_hand_dispatchable;", ordered)
        self.assertIn("swapz_window_raw_pressure_hand_dispatchable(", ordered)
        # RAW for latency only when measured inline LZ4 costs more lower idle
        # than the extra RAW block costs lower service.
        self.assertRegex(ordered,
            r"ctx->batch_count >=\s*SWAPZ_WINDOW_DRY_PACK_MIN_RECORDS - 1U\s*&&"
            r"\s*raw_pressure_hand_dispatchable\s*&&"
            r"\s*swapz_window_raw_hand_pays\(\s*ctx->ordered_lz4_page_ewma_ns,"
            r"\s*ctx->lower_write_block_service_ewma_ns\)\s*&&"
            r"\s*!lower_write_busy && accepted_backlog")
        self.assertIn("ctx->preparation_ordered_raw++", ordered)
        self.assertIn("ctx->work_conserving_hand_records", ordered)
        self.assertIn("swapz_next_local_write_ready(ctx, &local)", ordered)
        self.assertIn("static bool swapz_next_local_write_ready", DM)
        self.assertIn("completion_done(&next_entry->preparation_snapshot_ready)", DM)
        self.assertIn("!list_empty(&entry->preparation_list)", ordered)
        self.assertIn("list_del_init(&entry->preparation_list)", ordered)
        self.assertIn("entry->preparation_inline = true", ordered)
        self.assertNotIn("defer_for_preparation", ordered)
        self.assertIn("bool lower_write_busy;", ordered)
        self.assertIn("lower_write_busy = swapz_has_inflight(ctx)", ordered)
        self.assertIn("!lower_write_busy && accepted_backlog", ordered)
        self.assertIn("ctx->batch_count <", ordered)
        self.assertIn("ctx->batch_count + ctx->preparation_queued >=", ordered)
        self.assertIn("swapz_window_work_conserving_close_ready(", ordered)
        dry_pack_call = re.compile(
            r"swapz_window_work_conserving_close_ready\(\s*ctx->retain_ms,\s*"
            r"ctx->single_pack_deferred \|\|\s*"
            r"ctx->accepted_burst_pack_ready,")
        self.assertEqual(len(dry_pack_call.findall(ordered)), 2)
        self.assertIn("ctx->batch_count >= ctx->work_conserving_hand_records",
                      ordered)
        self.assertIn("if (list_empty(&ctx->incoming))", ordered)
        self.assertIn("swapz_local_head_is_plain_write(&local)", ordered)
        self.assertIn("swapz_close_worker_pack_cause(", ordered)
        self.assertIn("queue_work() is only a request, not an ownership", ordered)
        self.assertIn("swapz_preparation_read_state(", ordered)
        self.assertIn("atomic_read_acquire(state)", prep_slots)
        self.assertIn("memory_order_relaxed", prep_slots_native)
        self.assertIn("static int atomic_read_acquire(", prep_slots_native)
        # A failed conditional kernel RMW does not guarantee acquire ordering.
        # Keep the native shim honest so it cannot conceal the READY race.
        raw_cas_shim = source_body("atomic_cmpxchg", prep_slots_native)
        self.assertIn("memory_order_seq_cst, memory_order_relaxed", raw_cas_shim)
        self.assertNotIn("memory_order_acquire", raw_cas_shim)
        self.assertIn("test_ready_publication_wins_raw_cas", prep_slots_native)
        self.assertNotIn("ordered_worker_busy", DM)
        self.assertIn("atomic_set(&ctx->preparation_tail_credit, 1)", ordered)
        self.assertIn("atomic_set(&ctx->preparation_tail_credit, 0)", ordered)
        self.assertIn("bool inline_preparation = false", ordered)
        self.assertIn("inline_preparation = true", ordered)
        self.assertIn("ctx->preparation_ordered_inline++", ordered)
        self.assertIn("ctx->preparation_ordered_handoffs++", ordered)
        self.assertIn("ctx->preparation_ordered_waits++", ordered)
        self.assertIn("wait_for_completion(&entry->preparation_snapshot_ready)", ordered)
        self.assertIn("prepared = READ_ONCE(entry->prepared_page);", ordered)
        self.assertEqual(ordered.count("swapz_process(ctx, entry->bio)"), 1)
        self.assertLess(ordered.index("wait_for_completion(&entry->preparation_snapshot_ready)"),
                        ordered.index("swapz_process(ctx, entry->bio)"))
        self.assertIn("prepared_async = ctx->async_prepare && !entry->preparation_inline",
                      accept)
        self.assertIn("prepared->bytes", accept)
        self.assertIn("entry->prepared_page->raw_bytes", accept)
        self.assertIn("swapz_preparation_select_raw(&prepared->state)", accept)
        self.assertGreaterEqual(
            accept.count("ctx->work_conserving_window = true"), 4)
        self.assertIn("accepted_work_lower_idle_events=%llu", status)
        self.assertIn("accepted_work_lower_idle_ns=%llu", status)
        self.assertIn("swapz_end_accepted_lower_idle(ctx", DM)
        self.assertIn("ctx->lz4_workmem", accept)
        self.assertIn("swapz_release_prepared(bio)", finish)
        self.assertLess(finish.index("swapz_release_prepared(bio)"),
                        finish.index("bio_endio(bio)"))
        self.assertIn("swapz_prepared_put(ctx, prepared)", release)
        self.assertIn("prepared - ctx->preparation_pages", prepared_put)
        self.assertIn("refcount_dec_and_test(&prepared->refs)", prepared_put)
        self.assertIn("drain_workqueue(ctx->preparation_workqueue)", drain)
        self.assertLess(drain.index("drain_workqueue(ctx->preparation_workqueue)"),
                        drain.index("drain_workqueue(ctx->workqueue)"))
        self.assertLess(drain.index("drain_workqueue(ctx->workqueue)"),
                        drain.rindex("drain_workqueue(ctx->preparation_workqueue)"))
        self.assertIn("cancel_work_sync(&ctx->preparation_lanes[prep_lane].work)",
                      freeing)
        self.assertIn("destroy_workqueue(ctx->preparation_workqueue)", freeing)
        self.assertIn("kvfree(ctx->preparation_lanes[prep_lane].lz4_workmem)",
                      freeing)
        self.assertIn("kfree(ctx->preparation_lanes)", freeing)
        self.assertIn("vfree(ctx->preparation_pages)", freeing)
        self.assertIn("ctx->lz4_wall_ns + prep->lz4_wall_ns", status)
        self.assertIn("prep->copy_wall_ns", status)
        self.assertIn("prep->worker_wall_ns", status)
        self.assertIn("prep->worker_cpu_ns", status)
        self.assertIn("delta64_prepare_workers=%u", status)
        self.assertIn("delta64_prepare_active_max=%u", status)
        self.assertIn("delta64_prepare_pages=%llu", status)
        self.assertIn("delta64_prepare_parallel_starts=%llu", status)
        self.assertIn("atomic_read(&ctx->preparation_workers_active_max)", status)
        self.assertNotIn("preparation_parallel_starts", DM)
        self.assertNotIn("atomic64_inc(", producer)
        self.assertIn("write_copy_wall_ns=%llu write_copy_bytes=%llu", status)
        self.assertIn("direct_lz4_input_pages=%llu", status)
        self.assertIn("static const u8 *swapz_map_single_bio_input", DM)
        self.assertIn("swapz_map_single_bio_input(entry->bio", producer)
        self.assertIn("swapz_memcpy_accounted(prepared->raw_bytes", producer)
        self.assertLess(
            producer.index("swapz_memcpy_accounted(prepared->raw_bytes"),
            producer.rindex("WRITE_ONCE(entry->prepared_page, prepared)"))
        self.assertLess(
            producer.rindex("WRITE_ONCE(entry->prepared_page, prepared)"),
            producer.rindex("complete_all(&entry->preparation_snapshot_ready)"))
        self.assertIn("async_prepare=%u delta64_prepare_workers=%u", status)
        self.assertNotIn('"delta64_rescue=$DELTA64_RESCUE"', benchmark)
        self.assertNotIn('"delta64_lz4_acceleration=$DELTA64_LZ4_ACCELERATION"',
                         benchmark)
        self.assertRegex(benchmark, r"(?m)^DELTA64_LZ4_ACCELERATION=4$")
        self.assertRegex(
            DM, r"static unsigned int swapz_delta64_lz4_acceleration =\s*"
            r"SWAPZ_LZ4_DELTA64_ACCELERATION_DEFAULT;")
        self.assertIn("PRODUCTION_DELTA64_LZ4_ACCELERATION = 4",
                      (ROOT / "tests/tools/run-tests.py").read_text())
        self.assertNotRegex(benchmark, r"(?m)^PARALLEL_READS=")
        self.assertNotIn("DELTA64_PARALLEL_READS", benchmark)
        self.assertNotIn("$DELTA64_PREPARE_WORKERS", benchmark)
        self.assertNotIn("--delta64-prepare-workers", benchmark)
        self.assertIn("expected_delta64_workers=$ASYNC_PREPARE", benchmark)
        self.assertIn("delta64_prepare_workers=$expected_delta64_workers", benchmark)
        self.assertNotIn("START_DELTA64_PREPARE_WORKERS=", loaded)
        self.assertNotIn("--weights delta64=100", loaded)
        self.assertIn('"delta64"', fixture)
        self.assertIn("def parse_delta64_prepare_sessions", runner)
        self.assertIn("PASS_DELTA64_PREPARE_AB", runner)
        self.assertIn("matched_value_pairs(sessions, \"workers\", 1, 2)", runner)
        self.assertIn("delta64_prepare_parallel_starts", runner)
        self.assertNotIn('for delta64_mode in "${confirmation_modes[@]}"', loaded)
        self.assertNotIn("for delta64_workers in 1 2 4", loaded)
        self.assertRegex(benchmark, r"(?m)^ASYNC_PREPARE=0$")
        self.assertIn("--async-prepare", benchmark)
        self.assertIn("async_prepare=1([[:space:]]|$)", deploy)
        self.assertIn('status_u64 "$packed_before" async_prepare', deploy)
        self.assertGreaterEqual(deploy.count('insmod "$MODULE"'), 2)
        self.assertIn("10:1000000:1:1|80:150000:1:64", benchmark)

    def test_loaded_privilege_boundary_preserves_git_metadata(self):
        deploy = (ROOT / "tests/tools/deploy-nullblk.sh").read_text()
        benchmark = (ROOT / "tests/tools/benchmark-owned-pair.sh").read_text()
        lifecycle = (
            ROOT / "tests/tools/qualify-primary-lifecycle-nullblk.sh").read_text()
        loaded = (ROOT / "tests/tools/test-loaded.sh").read_text()
        self.assertIn("git diff --cached --quiet", loaded)
        self.assertIn("assert_git_metadata_unchanged", loaded)
        self.assertIn("run_privileged()", loaded)
        self.assertIn("--validated-source", loaded)
        for script in (deploy, benchmark):
            self.assertIn("--validated-source", script)
            self.assertIn("VALIDATED_SOURCE", script)
            self.assertNotIn("GIT_OPTIONAL_LOCKS", script)
            self.assertNotIn("git branch --show-current", script)
            self.assertNotIn("git merge-base", script)
            self.assertNotIn("git rev-parse", script)
            self.assertNotRegex(script, r"(?m)^\s*git\s")
            self.assertNotIn("$(git ", script)
        self.assertIn("--validated-source", lifecycle)
        self.assertIn("SOURCE_HEAD", lifecycle)
        self.assertNotIn("GIT_OPTIONAL_LOCKS", lifecycle)
        self.assertNotIn("git rev-parse", lifecycle)
        self.assertNotIn("git diff", lifecycle)
        self.assertNotRegex(lifecycle, r"(?m)^\s*git\s")
        self.assertNotIn("$(git ", lifecycle)
        self.assertIn("${TMPDIR:-/tmp}/swapz-deploy.", deploy)
        self.assertIn("${TMPDIR:-/tmp}/swapz-benchmark.", benchmark)

    def test_retired_lz4_ab_is_not_an_overall_gate(self):
        runner = (ROOT / "tests/tools/run-tests.py").read_text()
        self.assertIn('def required_benchmark_gates_pass(benchmarks, tier="full"):', runner)
        self.assertIn('"PASS_BOUNDED_RAM_MATRIX"', runner)
        self.assertIn('"PASS_WRITE_SATURATION_EVIDENCE"', runner)
        self.assertNotIn(
            'lz4_sweep.get("overall") != "PASS_LZ4_ACCELERATION_AB"',
            runner)


    def test_id36_admission_inventory_and_phase_are_fail_closed(self):
        """The early observation is advisory; only a valid late 1 GiB sample admits."""
        import subprocess
        import tempfile

        pressure = (ROOT / "tests/tools/qualify-resource-pressure.sh").read_text()
        preflight = (ROOT / "tests/tools/loaded-preflight.sh").read_text()
        self.assertIn(
            "OBSERVED_ID36_EARLY_HOST_MEMORY=source:/proc/meminfo", preflight)
        self.assertIn("admission:no", preflight)
        self.assertIn("MIN_AVAILABLE_KIB=$((1024 * 1024))", pressure)
        self.assertIn(
            "MIN_AVAILABLE_BYTES=$((MIN_AVAILABLE_KIB * 1024))", pressure)
        self.assertIn("for admission_sample in 1 2 3 4 5; do", pressure)
        self.assertIn("if (( available_kib >= MIN_AVAILABLE_KIB )); then", pressure)
        self.assertIn("sleep 1", pressure)
        self.assertIn("ID36_PARENT_CGROUP_MEMORY=source:", pressure)
        self.assertIn("root-exempt root-exempt unbounded", pressure)
        self.assertNotIn("BLOCKED: ID36 parent cgroup budget below 896 MiB", pressure)
        self.assertIn(
            "BLOCKED: ID36 cgroup root lacks 1 GiB effective memory headroom",
            pressure)
        self.assertIn("BLOCKED: ID36 host lacks 1 GiB MemAvailable", pressure)
        self.assertLess(
            pressure.index("START_ID36_RESOURCE_PRESSURE=admission"),
            pressure.index('for admission_sample in 1 2 3 4 5; do'))
        start = pressure.index("read_host_memory_inventory() {")
        end = pressure.index("\n}\n", start) + 2
        helper = pressure[start:end].replace("/proc/meminfo", '"$1"')
        command = helper + "\nread_host_memory_inventory \"$1\"\n"
        sample = (
            "MemTotal: 3863624 kB\n"
            "MemAvailable: 894992 kB\n"
            "MemFree: 100000 kB\n"
            "Cached: 400000 kB\n"
            "SReclaimable: 90000 kB\n"
            "SwapTotal: 2097152 kB\n"
            "SwapFree: 1573076 kB\n"
        )
        with tempfile.TemporaryDirectory(prefix="swapz-id36-meminfo-") as folder:
            path = Path(folder) / "meminfo"

            def observe(contents):
                path.write_text(contents)
                return subprocess.run(
                    ["bash", "-c", command, "_", str(path)],
                    capture_output=True, text=True, timeout=HANG_GUARD_SECONDS)

            result = observe(sample)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(
                result.stdout.strip(),
                "3863624 894992 100000 400000 90000 2097152 1573076")
            for bad in (
                sample.replace("894992 kB", "894992 bytes"),
                sample.replace("894992 kB", "0894992 kB"),
                sample.replace("MemAvailable: 894992 kB\n", ""),
                sample + "MemAvailable: 894992 kB\n",
                sample.replace("894992 kB", "99999999999999999999 kB"),
            ):
                with self.subTest(bad=bad[-55:]):
                    self.assertNotEqual(observe(bad).returncode, 0)
            path.unlink()
            unavailable = subprocess.run(
                ["bash", "-c", command, "_", str(path)],
                capture_output=True, text=True, timeout=HANG_GUARD_SECONDS)
            self.assertNotEqual(unavailable.returncode, 0)

        cgroup_root_start = pressure.index("cgroup_root_exemption_proven() {")
        cgroup_root_end = pressure.index("\n}\n", cgroup_root_start) + 2
        cgroup_root_helper = pressure[cgroup_root_start:cgroup_root_end]
        cgroup_start = pressure.index("read_cgroup_root_memory_inventory() {")
        cgroup_end = pressure.index("\n}\n", cgroup_start) + 2
        cgroup_helper = pressure[cgroup_start:cgroup_end]
        cgroup_command = (
            "set -euo pipefail\nCGROUP_ROOT=$1\nCGROUP_MOUNTINFO=$2\n"
            "MIN_AVAILABLE_BYTES=$((1024 * 1024 * 1024))\n" +
            cgroup_root_helper + "\n" + cgroup_helper +
            "\nread_cgroup_root_memory_inventory\n")
        with tempfile.TemporaryDirectory(
                prefix="swapz-id36-cgroup-root-") as folder:
            root = Path(folder)
            mountinfo = root / "mountinfo"

            def cgroup_inventory():
                return subprocess.run(
                    ["bash", "-c", cgroup_command, "_", str(root),
                     str(mountinfo)],
                    capture_output=True, text=True, timeout=HANG_GUARD_SECONDS)

            mountinfo.write_text(
                f"29 23 0:26 /delegated {root} rw,nosuid - cgroup2 cgroup rw\n")
            result = cgroup_inventory()
            self.assertEqual(result.returncode, 2)
            self.assertIn("without verified cgroup v2 mount-root exemption",
                          result.stderr)

            mountinfo.write_text(
                f"29 23 0:26 / {root} rw,nosuid - cgroup2 cgroup rw\n")
            result = cgroup_inventory()
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(
                result.stdout.strip(), "root-exempt root-exempt unbounded")

            (root / "memory.max").write_text("max\n")
            (root / "memory.current").write_text("123\n")
            result = cgroup_inventory()
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), "max 123 unbounded")

            (root / "memory.max").write_text(str(2 * 1024 * 1024 * 1024) + "\n")
            (root / "memory.current").write_text(str(512 * 1024 * 1024) + "\n")
            result = cgroup_inventory()
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(
                result.stdout.strip(),
                f"{2 * 1024 * 1024 * 1024} {512 * 1024 * 1024} sufficient")

            # The same frozen 1 GiB floor also applies to a finite ancestor
            # budget so an environmental cgroup cap cannot become a later OOM.
            # One byte under the 1 GiB floor near 2^53 must stay BLOCKED.
            huge_current = 2**53 + 1
            huge_limit = huge_current + 1024**3 - 1
            (root / "memory.max").write_text(str(huge_limit) + "\n")
            (root / "memory.current").write_text(str(huge_current) + "\n")
            result = cgroup_inventory()
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(result.stdout.strip().endswith("insufficient"))

            (root / "memory.max").write_text(str(512 * 1024 * 1024) + "\n")
            (root / "memory.current").write_text("123\n")
            result = cgroup_inventory()
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(
                result.stdout.strip(),
                f"{512 * 1024 * 1024} 123 insufficient")

            for maximum, current in (
                    ("01\n", "123\n"),
                    ("max\n", "0123\n"),
                    ("garbage\n", "123\n"),
                    ("123\n", "124\n")):
                with self.subTest(maximum=maximum, current=current):
                    (root / "memory.max").write_text(maximum)
                    (root / "memory.current").write_text(current)
                    self.assertNotEqual(cgroup_inventory().returncode, 0)

            u64_max = (1 << 64) - 1
            (root / "memory.max").write_text(str(u64_max) + "\n")
            (root / "memory.current").write_text(
                str(u64_max - 2 * 1024**3) + "\n")
            result = cgroup_inventory()
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(result.stdout.strip().endswith("sufficient"))

            for maximum, current in (
                    (str(u64_max + 1) + "\n", "0\n"),
                    ("max\n", str(u64_max + 1) + "\n")):
                with self.subTest(maximum=maximum, current=current):
                    (root / "memory.max").write_text(maximum)
                    (root / "memory.current").write_text(current)
                    self.assertNotEqual(cgroup_inventory().returncode, 0)

            (root / "memory.max").write_text("max\n")
            (root / "memory.current").write_text("1" * 21 + "\n")
            self.assertNotEqual(cgroup_inventory().returncode, 0)

            (root / "memory.current").unlink()
            self.assertNotEqual(cgroup_inventory().returncode, 0)


    def test_id36_memory_events_and_cpu_psi_require_real_counters(self):
        """Missing OOM or PSI cannot masquerade as a healthy zero reading."""
        import subprocess
        import tempfile

        pressure = (ROOT / "tests/tools/qualify-resource-pressure.sh").read_text()
        start = pressure.index("read_memory_event_inventory() {")
        end = pressure.index("\n}\n", pressure.index("cpu_some_total() {")) + 2
        reader = pressure[start:end]
        command = ("set -euo pipefail\nCGROUP=$1\n" + reader +
                   "\nif [[ $2 == event ]]; then read_memory_event_inventory; "
                   "else cpu_some_total; fi\n")
        with tempfile.TemporaryDirectory(prefix="swapz-id36-events-") as folder:
            cgroup = Path(folder)
            events = cgroup / "memory.events"
            psi = cgroup / "cpu.pressure"
            healthy = (
                "low 0\nhigh 7\nmax 0\noom 0\noom_kill 0\n"
                "oom_group_kill 0\n"
            )
            cpu_healthy = (
                "some avg10=0.00 avg60=0.00 avg300=0.00 total=25\n"
                "full avg10=0.00 avg60=0.00 avg300=0.00 total=0\n"
            )

            def read(kind):
                return subprocess.run(
                    ["bash", "-c", command, "_", str(cgroup), kind],
                    capture_output=True, text=True, timeout=HANG_GUARD_SECONDS)

            events.write_text(healthy)
            psi.write_text(cpu_healthy)
            self.assertEqual(read("event").stdout.strip(), "7 0 0")
            self.assertEqual(read("psi").stdout.strip(), "25")
            for invalid in (
                healthy.replace("oom 0\n", ""),
                healthy + "oom 0\n",
                healthy.replace("high 7\n", ""),
                healthy.replace("oom_kill 0\n", ""),
                healthy.replace("oom 0", "oom -1"),
                healthy.replace("oom 0", "oom 00"),
                healthy.replace("oom 0", "oom 0 bytes"),
                healthy.replace("oom 0", "oom 1000000000000000000"),
            ):
                with self.subTest(events=invalid[-32:]):
                    events.write_text(invalid)
                    result = read("event")
                    self.assertEqual(result.returncode, 2)
                    self.assertIn("BLOCKED:", result.stderr)
            events.write_text(healthy)
            for invalid in (
                cpu_healthy.replace("total=25", "avg10=0.00"),
                cpu_healthy.replace("total=25", "total=bad"),
                cpu_healthy.replace("total=25", "total=25 total=25"),
                cpu_healthy.replace("some ", "full ", 1),
                cpu_healthy.replace("total=25", "total=1000000000000000000"),
            ):
                with self.subTest(psi=invalid[:45]):
                    psi.write_text(invalid)
                    result = read("psi")
                    self.assertEqual(result.returncode, 2)
                    self.assertIn("BLOCKED:", result.stderr)

    def test_id36_resource_pressure_is_bounded_and_owned(self):
        loaded = (ROOT / "tests/tools/test-loaded.sh").read_text()
        pressure = (ROOT / "tests/tools/qualify-resource-pressure.sh").read_text()
        benchmark = (ROOT / "tests/tools/benchmark-owned-pair.sh").read_text()
        helper = (ROOT / "tests/runtime/benchmark/resource-pressure.py").read_text()
        replay = (ROOT / "tests/runtime/benchmark/io-replay.py").read_text()
        rootless = (ROOT / "tests/tools/test-rootless.sh").read_text()
        runner = (ROOT / "tests/tools/run-tests.py").read_text()

        self.assertIn("qualify-resource-pressure.sh", loaded)
        self.assertIn("--validated-source \"$tested_source\"", loaded)
        self.assertIn("--shared-plan \"$shared_plan\"", loaded)
        self.assertIn("CGROUP_ROOT=/sys/fs/cgroup", pressure)
        self.assertIn("MEMORY_HEADROOM_BYTES=$((64 * 1024 * 1024))", pressure)
        self.assertIn("MEMORY_MAX_BYTES=$((896 * 1024 * 1024))", pressure)
        self.assertIn("MEMORY_HIGH_BYTES=$((pressure_current + MEMORY_HEADROOM_BYTES))", pressure)
        self.assertIn("PAIR_REPLAY_TIMEOUT_SECONDS=280", pressure)
        self.assertIn(
            "PAIR_OUTER_SLACK_SECONDS=$PAIR_REPLAY_TIMEOUT_SECONDS", pressure)
        self.assertIn(
            "PAIR_OUTER_SECONDS=$((PAIR_REPLAY_TIMEOUT_SECONDS * 2 + PAIR_OUTER_SLACK_SECONDS))",
            pressure)
        self.assertIn("memory.swap.max", pressure)
        self.assertIn("cpu_workers=$((online_cpus * 2))", pressure)
        self.assertIn("PRESSURE_MIB=576", pressure)
        self.assertIn("PRESSURE_RAMP_MIB=80", pressure)
        self.assertIn(
            "READY_PRESSURE_MIB=$((PRESSURE_MIB - PRESSURE_RAMP_MIB))",
            pressure)
        self.assertIn("PASS_ID36_RESOURCE_PRESSURE=", pressure)
        self.assertIn("high_delta > 0", pressure)
        self.assertIn("oom_ready == oom_start && oom_kill_ready == oom_kill_start", pressure)
        self.assertIn("oom_delta == 0 && oom_kill_delta == 0", pressure)
        self.assertIn("cpu_some_delta > 0", pressure)
        self.assertIn("--async-prepare --resource-pressure-short --shared-plan", pressure)
        self.assertIn('PRESSURE_ACTIVATE="$SESSION/pressure.activate"', pressure)
        self.assertIn('PRESSURE_ACTIVE="$SESSION/pressure.active"', pressure)
        self.assertIn('PAIR_READY="$SESSION/pair.ready"', pressure)
        self.assertIn('PAIR_GO="$SESSION/pair.go"', pressure)
        self.assertIn('PAIR_CGROUP_PROCESS_IDENTITY="$(capture_nested_child_identity', pressure)
        self.assertIn('wait_nested_child_stopped "$PAIR_CGROUP_PROCESS_PID"', pressure)
        self.assertLess(pressure.index(': > "$PRESSURE_ACTIVATE"'),
                        pressure.index(': > "$PAIR_GO"'))
        self.assertLess(
            pressure.index('verify_pair_cgroup_membership "$pair_cgroup_pid"'),
            pressure.index('python3 -B "$PRESSURE_SCRIPT"'))
        self.assertLess(pressure.index('[[ -s $PRESSURE_ACTIVE ]]'),
                        pressure.index(': > "$PAIR_GO"'))
        release_path = pressure.split('cpu_some_before="$(cpu_some_total)"', 1)[1]
        self.assertLess(release_path.index(': > "$PAIR_GO"'),
                        release_path.index('signal_nested_owned_child "$PAIR_CGROUP_PROCESS_PID"'))
        nested_identity = pressure.split(
            'nested_pair_identity_action() {', 1)[1].split(
                '# Return 0 only after signaling the exact captured process', 1)[0]
        self.assertIn('os.pidfd_open(parent_pid)', nested_identity)
        self.assertIn('os.pidfd_open(child_pid)', nested_identity)
        self.assertIn('signal.pidfd_send_signal(child_fd, signal_number)', nested_identity)
        self.assertIn('child_cleanup_status != 3 && child_cleanup_status != 5', pressure)
        self.assertIn("high_active > high_before", pressure)
        self.assertIn("SWAPZ_ID36_PAIR_READY", pressure)
        self.assertIn('SWAPZ_ID36_CGROUP="$CGROUP"', pressure)
        self.assertIn(
            'SWAPZ_ID36_REPLAY_TIMEOUT_SECONDS="$PAIR_REPLAY_TIMEOUT_SECONDS"',
            pressure)
        self.assertIn('ID36_CGROUP="${SWAPZ_ID36_CGROUP:-}"', benchmark)
        self.assertIn(
            'ID36_REPLAY_TIMEOUT_SECONDS="${SWAPZ_ID36_REPLAY_TIMEOUT_SECONDS:-}"',
            benchmark)
        self.assertIn('[[ $ID36_REPLAY_TIMEOUT_SECONDS == 280 ]]', benchmark)
        self.assertIn('REPLAY_TIMEOUT="${ID36_REPLAY_TIMEOUT_SECONDS}s"', benchmark)
        self.assertIn("PASS_ID36_NULLBLK_PREWARM", benchmark)
        self.assertIn("PASS_ID36_PAIR_CGROUP", benchmark)
        self.assertIn('> "$ID36_CGROUP/cgroup.procs"', benchmark)
        self.assertIn('grep -Fxq "$$" "$ID36_CGROUP/cgroup.procs"', benchmark)
        self.assertIn('ID36_PAIR_STOP="${SWAPZ_ID36_PAIR_STOP:-}"', benchmark)
        self.assertIn('[[ -e $ID36_PAIR_GO ]]', benchmark)
        self.assertIn('kill -STOP "$$"', benchmark)
        self.assertIn('ID36_PAIR_STOP == "$id36_pair_dir/pressure.stop"', benchmark)
        self.assertLess(benchmark.index("PASS_ID36_NULLBLK_PREWARM"),
                        benchmark.index('> "$ID36_CGROUP/cgroup.procs"'))
        self.assertNotIn('for _ in {1..1200}', benchmark)
        self.assertIn("pair_cgroup_pid=", pressure)
        membership = pressure.split(
            "verify_pair_cgroup_membership() {", 1)[1].split(
                "# Preserve a real child failure", 1)[0]
        self.assertIn(
            'verify_pair_cgroup_membership "$pair_cgroup_pid" || exit $?',
            pressure)
        self.assertIn('awk -v expected_pid="$expected_pid"', membership)
        self.assertIn('NR > 128 { malformed = 1; exit }', membership)
        self.assertRegex(
            membership,
            r'if\s*\(\$1\s*==\s*expected_pid\)\s*\+\+matches')
        self.assertIn('if (matches != 1)', membership)
        self.assertIn("for _ in {1..800}", pressure)
        self.assertIn('"${PAIR_OUTER_SECONDS}s"', pressure)
        self.assertIn(
            "run_privileged_bounded 960 tests/tools/qualify-resource-pressure.sh",
            loaded)
        self.assertIn("oflag=direct", benchmark)
        self.assertIn("--lower-mbps 80 --hw-queue-depth 64", pressure)
        self.assertIn('PAIR_LOG="$SESSION/pair.log"', pressure)
        self.assertIn('wait "$PAIR_PID"', pressure)
        self.assertIn("pair_rc=$?", pressure)
        self.assertNotIn("PIPESTATUS", pressure)
        self.assertIn("RESOURCE_PRESSURE_SHORT=0", benchmark)
        self.assertIn("--resource-pressure-short", benchmark)
        self.assertIn("WARMUP_OPS=128", benchmark)
        self.assertIn("MEASURE_OPS=2048", benchmark)
        # Keep the ID36 mixed trace in a fixed-lane native engine: allocations
        # in the old Python per-wave Future dispatcher are reclaim-throttled
        # under the deliberately exceeded cgroup memory.high watermark.
        pressure_mode = benchmark.split(
            "if (( RESOURCE_PRESSURE_SHORT )); then", 1)[1].split(
                "if (( WRITE_ONLY_QD )); then", 1)[0]
        self.assertIn("NATIVE_REPLAY=1", pressure_mode)
        self.assertIn("[[ -x build/tests/native/io-replay-native ]]", pressure_mode)
        self.assertIn("REPLAY_ARGS+=(--native-replay)", benchmark)
        native = (ROOT / "tests/runtime/benchmark/io-replay-native.c").read_text()
        self.assertIn("ctx.events = calloc(ctx.event_count,", native)
        self.assertIn("ctx.latencies = calloc(ctx.measure_ops,", native)
        self.assertIn("pthread_barrier_wait(&ctx->wave_barrier)", native)
        self.assertIn("pthread_create(&threads[index]", native)
        self.assertLess(native.index("ctx.events = calloc("),
                        native.index("pthread_create(&threads[index]"))
        self.assertIn('("persistent-write", "persistent-mixed") else "waves")', replay)
        self.assertIn("REPLAY_ARGS+=(--allocation-bounded-packed-read)", benchmark)
        self.assertIn("--allocation-bounded-packed-read", replay)
        self.assertIn("allocation_bounded=args.allocation_bounded_packed_read", replay)
        self.assertIn("pool.submit(persistent_lane_worker, lane)", replay)
        self.assertIn("image_hash.update(", replay)
        self.assertIn("jobs = [pool.submit(read_one, page, slot)", replay)
        self.assertIn('plan_dir="$SHARED_PLAN/plan-id36"', benchmark)
        # The ID36 manifest remains distinct even though both plans now
        # share a single preparation interpreter and fixture provenance.
        self.assertIn("def prepare_loaded_plan_variants(args):", replay)
        self.assertIn('(root / "plan-id36", 128, 2048)', replay)
        self.assertIn('--loaded-plan-variants', loaded)
        self.assertIn('--output-dir "$shared_plan"', loaded)
        self.assertNotIn("swapon", pressure)
        self.assertNotIn("allow_physical_backing", pressure)
        self.assertIn("mmap.mmap(", helper)
        self.assertIn("--ready-memory-mib", helper)
        self.assertIn("--activate-file", helper)
        self.assertIn("--active-file", helper)
        self.assertIn("multiprocessing.get_context(\"fork\")", helper)
        self.assertLess(helper.index("for worker in workers:"),
                        helper.index("pressure = mmap.mmap("))
        self.assertIn("started_workers.append(worker)", helper)
        self.assertIn("join_started_workers(started_workers, 2.0)", helper)
        self.assertIn("worker.terminate()", helper)
        self.assertIn("worker.kill()", helper)
        self.assertIn("os.nice(10)", helper)
        self.assertIn("worker.is_alive()", helper)
        self.assertIn("resource-pressure.py --help", rootless)
        self.assertIn('"id36": re.compile(', runner)
        self.assertIn("ID36 low-RAM/heavy-CPU evidence is incomplete", runner)

    def test_id36_failed_pair_pressure_stop_is_private_and_failure_only(self):
        """Execute the actual shell helper without cgroups or privileged devices."""
        import subprocess
        import tempfile

        benchmark = (ROOT / "tests/tools/benchmark-owned-pair.sh").read_text()
        start = benchmark.index("id36_release_failed_pair_pressure() {")
        end = benchmark.index("\n}\n", start) + 2
        helper = benchmark[start:end]
        script = ("set -euo pipefail\n"
                  "note() { :; }\n"
                  "RESOURCE_PRESSURE_SHORT=$1\n"
                  "id36_pair_dir=$2\n"
                  "ID36_PAIR_READY=$id36_pair_dir/pair.ready\n"
                  "ID36_PAIR_GO=$id36_pair_dir/pair.go\n" +
                  helper + "\n"
                  'id36_release_failed_pair_pressure "$3"\n')
        with tempfile.TemporaryDirectory(prefix="swapz-id36-stop-") as folder:
            private = Path(folder) / "owned"
            private.mkdir()
            (private / "pair.ready").write_text("pid=1\n")
            stop = private / "pressure.stop"

            def invoke(pressure, failed):
                result = subprocess.run(
                    ["bash", "-c", script, "_", str(pressure), str(private),
                     str(failed)],
                    capture_output=True, text=True, timeout=HANG_GUARD_SECONDS)
                self.assertEqual(result.returncode, 0, result.stderr)

            invoke(1, 0)
            self.assertFalse(stop.exists())
            invoke(0, 1)
            self.assertFalse(stop.exists())
            invoke(1, 1)
            self.assertTrue(stop.exists())
            stop.unlink()

            # Never follow an attacker-controlled stop-file symlink.
            foreign = Path(folder) / "foreign"
            foreign.write_text("unchanged\n")
            stop.symlink_to(foreign)
            invoke(1, 1)
            self.assertEqual(foreign.read_text(), "unchanged\n")
            stop.unlink()
            (private / "pair.ready").unlink()
            invoke(1, 1)
            self.assertFalse(stop.exists())

    def test_loaded_preflight_recovers_only_proven_stale_owned_mapping(self):
        preflight = (ROOT / "tests/tools/loaded-preflight.sh").read_text()
        pair = (ROOT / "tests/tools/benchmark-owned-pair.sh").read_text()
        loaded = (ROOT / "tests/tools/test-loaded.sh").read_text()
        rootless = (ROOT / "tests/tools/test-rootless.sh").read_text()
        recovery = preflight[preflight.index("swapz_map_list="):]
        self.assertIn('swapz_map_list="$(', preflight)
        self.assertIn("cannot enumerate pre-existing swapz mappings", preflight)
        self.assertIn("cannot parse pre-existing swapz mapping list", preflight)
        self.assertIn('[[ ${#swapz_maps[@]} == 1 ]]', preflight)
        self.assertIn('token="${owned_map#swapz-demo-}"', recovery)
        self.assertIn('is_hex16 "$token"', recovery)
        self.assertIn('"SWAPZ-TEST-$token-flushfault"', recovery)
        self.assertNotIn("BASH_REMATCH", recovery)
        self.assertIn("value !~ /[()[:space:]]/", recovery)
        self.assertIn('lower_index="${lower_name#nullb}"', recovery)
        self.assertIn('opens == 0', preflight)
        self.assertIn('memory_backed', preflight)
        self.assertIn("is_uint()", preflight)
        self.assertIn('""|0*|*[!0-9]*) return 1', preflight)
        self.assertIn("is_hex16()", preflight)
        # Reject regex token parsing in the cleanup path; an earlier,
        # anchored kernel-release validation is outside this recovery slice.
        self.assertNotIn("=~", recovery)
        # This is the sole arithmetic comparison. Its operand is parsed from
        # /proc/meminfo only after strict decimal and width validation, so
        # signs, leading zeroes, and oversized values never reach Bash math.
        self.assertEqual(preflight.count("(("), 1)
        self.assertIn("length($2) > 18", preflight)
        self.assertIn("elif (( early_available_kib < 1048576 )); then", preflight)
        self.assertIn('for attempt in {1..30}; do', recovery)
        self.assertIn("preflight_internal_error()", preflight)
        self.assertIn(
            "FAIL: loaded preflight internal command failed status=%s line=%s",
            preflight)
        self.assertIn(
            "trap 'rc=$?; preflight_internal_error \"$rc\" \"$LINENO\"' ERR",
            preflight)
        self.assertNotIn("BASH_COMMAND", preflight)
        self.assertLess(
            preflight.index("trap 'rc=$?; preflight_internal_error"),
            preflight.index("count_retained_unclaimed_nullb()"))
        self.assertIn("LOADED_PREFLIGHT_NULL_BLK=retained_unclaimed", preflight)
        self.assertIn('mapper_node="$(readlink -f "$mapper"', recovery)
        self.assertIn('mapper_dev="$(stat -Lc', recovery)
        self.assertIn('canonical_dev="$(stat -Lc', recovery)
        self.assertIn('$mapper_dev == "$canonical_dev"', recovery)
        # Device identity is insufficient to claim or kill holder processes.
        self.assertNotIn('fuser -k -TERM', recovery)
        self.assertNotIn('fuser -k -KILL', recovery)
        self.assertIn("reboot required before make test", recovery)
        self.assertIn("assert_owned_config_proof mapper_remove 1", recovery)
        self.assertIn("assert_owned_mapper_proof", recovery)
        self.assertIn("assert_mapper_is_only_lower_holder mapper_remove", recovery)
        self.assertIn('mapper_kernel_index="${mapper_kernel_name#dm-}"', recovery)
        self.assertIn('is_uint "$mapper_kernel_index"', recovery)
        self.assertIn('dmsetup deps -o devno "$owned_map"', recovery)
        self.assertIn('[[ $sysfs_devno == "$lower_devno" ]]', recovery)
        self.assertNotIn('[[ "$lower_token" == "$token" ]]', recovery)
        self.assertIn('exec {owned_config_fd}< "$owned_config"', recovery)
        self.assertIn(
            'exec {owned_power_fd}<> "/proc/$$/fd/$owned_config_fd/power"',
            recovery)
        self.assertIn("assert_owned_config_proof power_off 1", recovery)
        self.assertIn("assert_owned_config_proof config_remove 0", recovery)
        # Configfs attribute inode values can be regenerated on lookup:
        # validate the pinned descriptor's owner/type, not its inode number.
        self.assertIn("pinned_power_attribute invalid_type_or_owner", recovery)
        self.assertIn('[[ -f /proc/$$/fd/$owned_power_fd &&', recovery)
        self.assertIn("stat -Lc '%u'", recovery)
        self.assertNotIn("pinned_power_inode substituted", recovery)
        self.assertNotIn("owned_power_identity", recovery)
        self.assertIn("original_inode_index_attributes", recovery)
        self.assertIn("retained_state_action=", recovery)
        self.assertLess(
            recovery.index("canonical device identity changed"),
            recovery.index("assert_owned_config_proof mapper_remove 1"))
        self.assertLess(
            recovery.index('[[ -n $owned_config &&'),
            recovery.index("assert_owned_config_proof mapper_remove 1"))
        self.assertLess(
            recovery.index('lower="/dev/$lower_name"'),
            recovery.index("assert_owned_config_proof mapper_remove 1"))
        self.assertIn('dmsetup remove --retry "$uuid"', preflight)
        self.assertNotIn('dmsetup remove --retry "$owned_map"', preflight)
        self.assertIn('timeout --signal=TERM --kill-after=2s 10s', preflight)
        self.assertIn("run_privileged_bounded()", loaded)
        self.assertIn(
            "loaded preflight exited with shell/runtime status 2", loaded)
        self.assertIn("[[ -x tests/tools/loaded-preflight.sh ]]", rootless)
        # Private loaded helpers are shell scripts and are intentionally invoked
        # through bash; the watchdog must not add an executable-bit requirement.
        self.assertIn(
            'exec timeout --signal=TERM --kill-after=10s "${limit}s" bash "$@"',
            loaded)
        self.assertNotIn(
            'exec timeout --signal=TERM --kill-after=10s "${limit}s" "$@"',
            loaded)
        self.assertIn("run_privileged_bounded 60 tests/tools/loaded-preflight.sh",
                      loaded)
        self.assertIn("run_privileged_bounded 600 tests/tools/deploy-nullblk.sh",
                      loaded)
        self.assertIn(
            "run_privileged_bounded 14400 "
            "tests/tools/qualify-primary-lifecycle-nullblk.sh", loaded)
        self.assertIn("run_privileged_bounded 720 tests/tools/benchmark-owned-pair.sh",
                      loaded)
        self.assertIn("run_privileged_bounded 960 tests/tools/qualify-resource-pressure.sh",
                      loaded)
        self.assertNotIn('dmsetup remove --force', preflight)
        self.assertIn('dmsetup remove --retry "$DMNAME"', pair)
        self.assertIn('open_before_remove="$(dm_open_count)"', pair)
        self.assertIn('open_after_remove="$(dm_open_count)"', pair)
        self.assertIn("wait_for_retired_dm_holder_release", pair)
        self.assertIn("retired owned DM holder did not settle", pair)
        self.assertIn("unexpected holder appeared after owned DM removal", pair)
        self.assertIn("remove_owned_ram_config", pair)
        self.assertIn("owned RAM block device did not settle after power-off", pair)
        self.assertIn("settle_udev", pair)
        self.assertNotIn('dmsetup remove --force', pair)

    def test_owned_pair_cleanup_reads_remain_quiet_and_fail_closed(self):
        import tempfile

        pair = (ROOT / "tests/tools/benchmark-owned-pair.sh").read_text()
        for attribute in ("index", "power", "memory_backed"):
            fast_read = '$(< "${CONFIGS[i]}/' + attribute + '")'
            self.assertIn(fast_read, pair)
            self.assertNotIn('$(cat "${CONFIGS[i]}/' + attribute, pair)
        self.assertIn('$(< "/sys/block/${DISKS[i]}/dev")', pair)
        self.assertIn('$(readlink -f "/sys/dev/block/${DEVS[i]}")', pair)
        self.assertIn('$(devno "${LOWERS[i]}" 2>/dev/null)', pair)
        self.assertIn('QUARANTINED: backing identity/holders changed', pair)
        self.assertIn(']] 2>/dev/null; then', pair)

        # This is a standalone Bash semantics test; never source the
        # privileged cleanup handler or interact with actual block nodes.
        # Redirect the condition itself: $(< file 2>/dev/null) is NOT
        # equivalent to $(< file) and can silently return an empty value.
        shell = """
            set -u
            fixture=$1
            if [[ $(< "$fixture/index") != 7 ||
                  $(< "$fixture/power") != 1 ||
                  $(< "$fixture/memory_backed") != 1 ||
                  $(< "$fixture/dev") != 8:1 ]] 2>/dev/null; then
                printf '%s\\n' QUARANTINED
            else
                printf '%s\\n' OWNED
            fi
        """
        with tempfile.TemporaryDirectory() as directory:
            fixture = Path(directory)
            for name, value in (
                    ("index", "7\n"), ("power", "1\n"),
                    ("memory_backed", "1\n"), ("dev", "8:1\n")):
                (fixture / name).write_text(value)

            def evaluate():
                return subprocess.run(
                    ["bash", "-c", shell, "bash", str(fixture)],
                    capture_output=True, text=True, check=True, timeout=HANG_GUARD_SECONDS)

            accepted = evaluate()
            self.assertEqual(accepted.stdout, "OWNED\n")
            self.assertEqual(accepted.stderr, "")
            (fixture / "index").write_text("8\n")
            self.assertEqual(evaluate().stdout, "QUARANTINED\n")
            (fixture / "index").write_text("7\n")
            (fixture / "power").unlink()
            absent = evaluate()
            self.assertEqual(absent.stdout, "QUARANTINED\n")
            self.assertEqual(absent.stderr, "")

    def test_owned_ram_adaptive_poll_keeps_full_retry_budget(self):
        pair = (ROOT / "tests/tools/benchmark-owned-pair.sh").read_text()
        self.assertEqual(
            pair.count('owned_ram_poll_sleep "$attempt"'), 3)
        self.assertEqual(pair.count('owned_ram_poll_sleep "$n"'), 3)
        self.assertEqual(
            pair.count("for (( attempt=0; attempt<40; ++attempt )); do"), 3)
        self.assertEqual(
            pair.count("for (( n=0; n<60; ++n )); do"), 3)
        self.assertIn("settle_udev", pair)
        self.assertIn("unexpected_holder=1", pair)
        self.assertIn("return 2\n", pair)

        # Run only the extracted helper, with a mocked sleep function. Never
        # source the privileged harness or mutate actual host storage.
        start = pair.index("owned_ram_poll_sleep() {")
        end = pair.index("\n}\n", start) + 2
        helper = pair[start:end]
        for attempts, old_slow_probes in ((40, 30), (60, 50)):
            with self.subTest(attempts=attempts):
                shell = "\n".join((
                    helper,
                    "sleep() { printf '%s\\n' \"$1\"; }",
                    f"for (( attempt=0; attempt<{attempts}; ++attempt )); do",
                    'owned_ram_poll_sleep "$attempt"',
                    "done",
                ))
                output = subprocess.run(
                    ["bash", "-c", shell], check=True, capture_output=True,
                    text=True, timeout=HANG_GUARD_SECONDS).stdout.splitlines()
                self.assertEqual(output[:10], ["0.01"] * 10)
                self.assertEqual(output[10:], ["0.1"] * old_slow_probes)

    def test_deploy_owned_nullblk_reads_and_fast_poll_preserve_admission(self):
        deploy = (ROOT / "tests/tools/deploy-nullblk.sh").read_text()
        self.assertEqual(deploy.count("for i in {1..60}; do"), 3)
        self.assertEqual(
            deploy.count('swapz_owned_node_poll_sleep "$i"'), 3)
        self.assertIn('$(< "$sysfs_device/uuid")', deploy)
        self.assertIn('$(< "$sysfs_device/name")', deploy)
        self.assertIn('version="$(< src/kernel/VERSION)"', deploy)
        self.assertIn('SWAPS_BEFORE="$(< /proc/swaps)"', deploy)
        self.assertIn('swaps_after="$(< /proc/swaps)"', deploy)
        for attribute in (
                "queue_mode", "submit_queues", "hw_queue_depth", "irqmode",
                "completion_nsec", "memory_backed", "discard", "power", "index"):
            self.assertIn('$(< "$CONFIG/' + attribute + '")', deploy)
            self.assertNotIn('$(cat "$CONFIG/' + attribute + '")', deploy)
        self.assertIn('$(< "/sys/block/$DISK/dev")', deploy)
        self.assertIn('[[ "$NODEDEV" == "$DEVNO" ]]', deploy)
        self.assertIn('swapz_verify_owned_dm_node', deploy)
        self.assertIn('udevadm settle --timeout=10', deploy)
        self.assertIn('QUARANTINED: lower identity/holders changed', deploy)

        # Evaluate the original function under a mocked sleep, not by
        # sourcing this privileged script or touching actual block devices.
        start = deploy.index("swapz_owned_node_poll_sleep() {")
        end = deploy.index("\n}\n", start) + 2
        helper = deploy[start:end]
        shell = "\n".join((
            helper,
            "sleep() { printf '%s\\n' \"$1\"; }",
            "for i in {1..60}; do",
            'swapz_owned_node_poll_sleep "$i"',
            "done",
        ))
        result = subprocess.run(
            ["bash", "-c", shell], check=True,
            capture_output=True, text=True, timeout=HANG_GUARD_SECONDS)
        output = result.stdout.splitlines()
        self.assertEqual(output[:10], ["0.01"] * 10)
        self.assertEqual(output[10:], ["0.1"] * 50)

    def test_loaded_maximum_capacity_boundary_probe_is_owned_and_bounded(self):
        loaded = (ROOT / "tests/tools/test-loaded.sh").read_text()
        deploy = (ROOT / "tests/tools/deploy-nullblk.sh").read_text()
        self.assertIn('--validated-source "$tested_source" --max-boundary-probe', loaded)
        self.assertLess(
            loaded.index("--max-boundary-probe"),
            loaded.index("START_LOADED_OWNED_NULLBLK_SMOKE"))
        sizing_start = deploy.index("NULLBLK_SIZE_MIB=64")
        sizing_end = deploy.index("\nfi", sizing_start)
        sizing = deploy[sizing_start:sizing_end]
        self.assertIn("if (( MAX_BOUNDARY_PROBE )); then", sizing)
        self.assertIn("NULLBLK_SIZE_MIB=16383", sizing)

        self.assertIn("capacity_create_since_epoch=", deploy)
        self.assertIn("swapz_dm_constructor_kernel_reason", deploy)
        self.assertIn("kernel_reason=$capacity_create_reason", deploy)
        capacity_start = deploy.index(
            "if (( MAX_BOUNDARY_PROBE )); then\n\tMAX_LOGICAL_PAGES=3727616")
        capacity_end = deploy.index("\n\texit 0\nfi", capacity_start)
        capacity = deploy[capacity_start:capacity_end]
        for evidence in (
                "MAX_LOGICAL_PAGES=3727616",
                "MAX_LOGICAL_SECTORS=29820928",
                "MAX_LOGICAL_BYTES=15268315136",
                "EXPECTED_PHYSICAL_BLOCKS=4194048",
                "EXPECTED_SEGMENTS=16383",
                "blockdev --getsize64 \"/dev/mapper/$DMNAME\"",
                "logical_write physical_write physical_write_reqs",
                "physical_read physical_read_reqs",
                "capacity_logical_read_bytes=\"$(status_u64 \"$capacity_status\" logical_read)\"",
                "[[ \"$lower_stats_after\" == \"$lower_stats_before\" ]]",
                '"$ORACLE" "/dev/mapper/$DMNAME" --maximum-capacity-boundary "$UUID"',
                "boundary_logical_write_bytes == 8192",
                "boundary_logical_read_bytes >= 8192",
                "boundary_target_read_bytes == boundary_lower_read_bytes",
                "boundary_target_write_bytes == boundary_lower_write_bytes",
                'boundary_failed_count="$(status_u64 "$capacity_status_after_io" failed)"',
                "boundary_failed_count == 0",
                "dmsetup remove --retry \"$DMNAME\"",
                '--parallel-write-series 4096 "$round" "$3"',
                '--verify-series 4096 3 "$MAX_LOGICAL_BYTES"',
                "PASS_LOADED_MAXIMUM_CAPACITY="):
            self.assertIn(evidence, capacity)
        self.assertNotIn("logical_read; do", capacity)
        for forbidden in ("mkswap", "swapon", "swapoff", "dd "):
            self.assertNotIn(forbidden, capacity)
        roundtrip = (ROOT / "tests/tools/device-roundtrip.c").read_text()
        self.assertIn('"--maximum-capacity-boundary"', roundtrip)
        self.assertIn("MAX_CAPACITY_LOGICAL_PAGES = 3727616U", roundtrip)
        self.assertIn(
            "(uint64_t)MAX_CAPACITY_LOGICAL_PAGES * PAGE", roundtrip)
        self.assertNotIn("UINT64_C(15269363712)", roundtrip)
        self.assertIn("maximum_capacity_boundary_roundtrip", roundtrip)
        self.assertIn("verify_dm_uuid_exact", roundtrip)

    def test_loaded_constructor_failure_matrix_is_nullblk_only_and_mandatory(self):
        ctor = body("swapz_ctr")
        cleanup = body("swapz_free")
        deploy = (ROOT / "tests/tools/deploy-nullblk.sh").read_text()
        runner = (ROOT / "tests/tools/run-tests.py").read_text()

        self.assertIn("module_param_named(test_fail_constructor_stage", DM)
        self.assertIn("swapz_test_fail_constructor_stage, uint, 0444", DM)
        self.assertIn("module_param_cb(test_fail_constructor_hits", DM)
        constructor_injector = body("swapz_constructor_test_should_fail")
        self.assertIn(
            "atomic_inc(&swapz_test_fail_constructor_hits)",
            constructor_injector)
        self.assertIn(
            "Constructor fault injection is restricted to null_blk", ctor)
        self.assertIn("swapz_test_fail_constructor_stage >", ctor)
        self.assertIn(
            "SWAPZ_CONSTRUCTOR_FAIL_AFTER_PREPARATION_WORKQUEUE", ctor)
        for stage in (
                "SWAPZ_CONSTRUCTOR_FAIL_AFTER_BACKING",
                "SWAPZ_CONSTRUCTOR_FAIL_AFTER_IO_CLIENT",
                "SWAPZ_CONSTRUCTOR_FAIL_AFTER_AUTHORITY",
                "SWAPZ_CONSTRUCTOR_FAIL_AFTER_CORE_SCRATCH",
                "SWAPZ_CONSTRUCTOR_FAIL_AFTER_READ_SLOTS",
                "SWAPZ_CONSTRUCTOR_FAIL_AFTER_WORKQUEUE",
                "SWAPZ_CONSTRUCTOR_FAIL_AFTER_PREPARATION_SCRATCH",
                "SWAPZ_CONSTRUCTOR_FAIL_AFTER_PREPARATION_WORKQUEUE"):
            self.assertIn(stage, ctor)
        self.assertIn("swapz_free(ctx)", ctor)
        for release in (
                "destroy_workqueue(ctx->preparation_workqueue)",
                "destroy_workqueue(ctx->workqueue)",
                "dm_io_client_destroy(ctx->io_client)",
                "dm_put_device(ctx->target, ctx->backing)",
                "swapz_authority_release_chunks(&ctx->authority)",
                "swapz_map_reserve_drain(ctx)",
                "kvfree(ctx->map_chunks)",
                "kfree(ctx)"):
            self.assertIn(release, cleanup)

        self.assertIn("START_LOADED_CONSTRUCTOR_FAILURE_CLEANUP", deploy)
        self.assertIn("for constructor_stage in {1..8}; do", deploy)
        self.assertIn(
            'insmod "$MODULE" test_fail_constructor_stage="$constructor_stage"',
            deploy)
        self.assertIn(
            '[[ -z "$(ls -A "/sys/block/$DISK/holders" 2>/dev/null)" ]]',
            deploy)
        self.assertIn(
            '[[ "$constructor_lower_after" == "$constructor_lower_before" ]]',
            deploy)
        self.assertIn("parameters/test_fail_constructor_stage", deploy)
        self.assertIn("parameters/test_fail_constructor_hits", deploy)
        self.assertIn('"$constructor_hits" == 1', deploy)
        self.assertIn("rmmod dm_swapz ||", deploy)
        self.assertIn(
            "PASS_LOADED_CONSTRUCTOR_FAILURE_CLEANUP=stages:8 lower_io_delta:0",
            deploy)
        self.assertIn('"constructor_cleanup": re.compile(', runner)
        self.assertIn(
            "constructor_cleanup_stages != 8 or "
            "constructor_cleanup_lower_io_delta != 0",
            runner)

    def test_dkms_sandbox_does_not_depend_on_host_module_state(self):
        package = (ROOT / "packaging/package-dkms.sh").read_text()
        self.assertIn(
            'if [[ -z "$test_root" && "$action" == uninstall ]] &&',
            package)
        self.assertIn(
            '[[ -e /sys/module/dm_swapz || -e /sys/module/dm-swapz ]]',
            package)
        self.assertIn(
            'BLOCKED: loaded module; refusing DKMS removal',
            package)

    def test_owned_nullblk_smoke_qualifies_retained_synthetic_faults(self):
        deploy = (ROOT / "tests/tools/deploy-nullblk.sh").read_text()
        # These are deliberately pre-submission injections on the already
        # authenticated RAM null_blk lower, not claims about torn/device faults.
        self.assertIn('echo 2 > "$CONFIG/queue_mode"', deploy)
        self.assertIn('echo 1 > "$CONFIG/submit_queues"', deploy)
        self.assertIn('echo 1 > "$CONFIG/hw_queue_depth"', deploy)
        self.assertIn("PASS_RETAINED_SYNTHETIC_WRITE_FAULT=", deploy)
        self.assertIn("PASS_RETAINED_SYNTHETIC_FLUSH_FAULT=", deploy)
        self.assertIn('--table "0 32768 swapz $LOWER 0 64 1 2 0 1 1 2"', deploy)
        self.assertIn('--table "0 32768 swapz $LOWER 0 64 1 2 1 1 0 2"', deploy)
        self.assertIn('status_u64 "$write_fault_status_before" retain_ms', deploy)
        self.assertIn('status_u64 "$flush_fault_status_before" retain_ms', deploy)
        self.assertIn('write_fault_lower_after[6] == write_fault_lower_before[6]',
                      deploy)
        self.assertIn('status_u64 "$write_fault_status_after" write_fault_injected',
                      deploy)
        self.assertIn('status_u64 "$flush_fault_status_after" flush_injected',
                      deploy)
        self.assertIn('status_u64 "$flush_fault_status_after" flush_err', deploy)
        self.assertIn('flush_fault_lower_after[6] > flush_fault_lower_before[6]',
                      deploy)
        self.assertIn('if timeout --signal=TERM --kill-after=5s 20s dd', deploy)
        self.assertIn('swapz_verify_owned_dm_node() {', deploy)
        self.assertIn('stat -Lc \'%t:%T\' "$mapper_node"', deploy)
        self.assertIn('sysfs_device="/sys/dev/block/$node_dev/dm"', deploy)
        self.assertIn('"$(< "$sysfs_device/uuid")" == "$UUID"', deploy)
        self.assertIn('"$(< "$sysfs_device/name")" == "$DMNAME"', deploy)
        self.assertGreaterEqual(deploy.count('swapz_verify_owned_dm_node\n'), 7)
        self.assertLess(deploy.index('swapz_verify_owned_dm_node\n',
                                     deploy.index('START_LOADED_RETAINED_WRITE_FAULT')),
                        deploy.index('write_fault_status_before='))
        self.assertIn('write_fault_unexpected_status="$(dmsetup status "$DMNAME")"',
                      deploy)
        self.assertIn('status_u64 "$write_fault_unexpected_status" write_fault_calls',
                      deploy)
        self.assertIn('status_u64 "$write_fault_unexpected_status" write_fault_injected',
                      deploy)
        self.assertIn("PASS_LOADED_ORACLE_PROFILE=", deploy)
        self.assertIn("raw_writes == 64", deploy)
        self.assertIn("flush_ok == flush_calls", deploy)
        self.assertIn("START_LOADED_LIVE_GC", deploy)
        self.assertIn("--gc-stress 5", deploy)
        self.assertIn("gc_victims >= 2", deploy)
        self.assertIn("gc_rotations == gc_victims", deploy)
        self.assertIn("gc_victim != gc_destination", deploy)
        self.assertIn("PASS_LOADED_LIVE_GC=", deploy)
        self.assertIn("PASS_LOADED_GC_PRESSURE=", deploy)
        # These modes accept only a mapping named exactly SWAPZ-TEST-<token>.
        name = None
        strict_modes = []
        for line in deploy.splitlines():
            if match := re.fullmatch(r'\s*UUID="([^"]+)"', line):
                name = match.group(1)
            elif match := re.search(r' --(maximum-capacity-boundary|'
                                    r'gc-roll-forward-fault|full-device) '
                                    r'"\$UUID"', line):
                strict_modes.append(match.group(1))
                self.assertEqual(name, "SWAPZ-TEST-$TOKEN", line)
        self.assertEqual(sorted(strict_modes), [
            "full-device", "gc-roll-forward-fault",
            "maximum-capacity-boundary"])
        self.assertIn("PASS_LOADED_DISCARD_TRIM=", deploy)
        self.assertIn("--discard-pages 0 256", deploy)
        self.assertIn("--raw-write-series 4096", deploy)
        self.assertIn("trim_reuse_delta >= 1", deploy)
        self.assertIn('dmsetup remove --retry "$DMNAME"', deploy)
        self.assertIn("trim_open_before_remove=", deploy)
        self.assertIn("trim_open_after_remove=", deploy)
        self.assertIn("timeout --signal=TERM --kill-after=2s 10s", deploy)
        self.assertNotIn('dmsetup remove --force "$DMNAME"', deploy)
        self.assertIn("PASS_LOADED_PACKED_PLACEMENT=", deploy)
        self.assertNotIn('insmod "$MODULE" packed_placement=1', deploy)
        self.assertIn("packed_holes == 0 && packed_splits == 0", deploy)
        self.assertIn("tail_waste_fg == alignment_hole_fg", deploy)
        self.assertIn("tail_waste_gc == alignment_hole_gc", deploy)
        loaded = (ROOT / "tests/tools/test-loaded.sh").read_text()
        pair = (ROOT / "tests/tools/benchmark-owned-pair.sh").read_text()
        runner = (ROOT / "tests/tools/run-tests.py").read_text()
        self.assertNotIn("START_PACKED_PLACEMENT_REGIME=", loaded)
        self.assertNotIn("START_PACKED_PLACEMENT_AB=", loaded)
        self.assertNotIn("placement_modes=", loaded)
        self.assertNotIn("--packed-placement", pair)
        self.assertNotIn("PACKED_PLACEMENT", pair)
        self.assertNotIn("packed_placement_ab_verdict", runner)
        self.assertIn("GC_PRESSURE_ROUND=", (ROOT / "tests/tools/device-roundtrip.c").read_text())
        self.assertIn("START_LOADED_SUSPEND_DRAIN", deploy)
        self.assertIn('--table "0 32768 swapz $LOWER 0 64 1 2 0 1 0 64"', deploy)
        self.assertIn("SWAPZ_NULLBLK_TEST_MAX_RETAIN_MS 64U", DM)
        self.assertIn("SWAPZ_MAX_RETAIN_MS 4U", DM)
        self.assertIn("timer_arms > lifecycle_windows", deploy)
        self.assertIn('while kill -0 "$writer_pid" 2>/dev/null', deploy)
        self.assertNotIn("for i in {1..400}", deploy)
        self.assertLess(deploy.index('>"$SESSION/suspend-writer.log" 2>&1 &'),
                        deploy.index('while kill -0 "$writer_pid" 2>/dev/null'))
        self.assertIn('dmsetup suspend "$DMNAME"', deploy)
        self.assertIn('dmsetup resume "$DMNAME"', deploy)
        self.assertIn("observed_open:$open_window", deploy)
        self.assertIn("lifecycle_failed == 0", deploy)
        self.assertIn("PASS_LOADED_SUSPEND_DRAIN=", deploy)
        self.assertNotIn("shutdown_after > shutdown_before", deploy)
        self.assertIn("SUSPENDED=0", deploy)
        self.assertNotIn("dmsetup remove -f", deploy)
        self.assertNotIn("dmsetup remove --force", deploy)
        oracle = (ROOT / "tests/tools/device-roundtrip.c").read_text()
        self.assertIn("--write-series", oracle)
        self.assertIn("--verify-series", oracle)
        self.assertIn("--raw-write-series", oracle)
        self.assertIn("--raw-verify-series", oracle)
        self.assertIn("--discard-pages", oracle)
        self.assertIn("BLKDISCARD", oracle)
        self.assertIn("--gc-stress", oracle)
        self.assertIn("GC_PAGES = 4096", oracle)
        self.assertIn("gc_expected_round", oracle)
        self.assertIn("(page % 256U) < round", oracle)
        self.assertIn("offset < rounds - 1U ? offset : rounds - 1U", oracle)
        self.assertIn("LIVE_GC_EVIDENCE=", deploy)
        self.assertIn("dead_segment_reuses", deploy)
        self.assertIn("gc_no_headroom_skips", deploy)
        self.assertIn("open_flags &= ~O_SYNC", oracle)
        self.assertIn('const char *prefix = "/dev/mapper/swapz-demo-"', oracle)
        self.assertNotIn("tests/runtime/write-fault.sh", deploy)
        self.assertNotIn("tests/runtime/read-fault.sh", deploy)

    def test_cpu_and_cache_optimization_contracts(self):
        engine = (ROOT / "src/kernel/engine.c").read_text()
        engine_h = (ROOT / "src/kernel/engine.h").read_text()
        authority = (ROOT / "src/kernel/authority.c").read_text()
        authority_h = (ROOT / "src/kernel/authority.h").read_text()
        codec = (ROOT / "src/kernel/codec.c").read_text()
        predictor_sse2 = (ROOT / "src/kernel/predictor-sse2.c").read_text()
        predictor_qualification = (
            ROOT / "tests/runtime/native/codec/predictor-qualification.c"
        ).read_text()
        authority_benchmark = (
            ROOT / "tests/runtime/native/mapping/authority-throughput.c"
        ).read_text()
        producer = body("swapz_preparation_worker")
        accept = body("swapz_accept_write")
        compressor = body("swapz_compress_page")
        read = source_body("swapz_engine_read_page", engine)
        finish = source_body("swapz_finish", authority)
        gc_relocate = body("swapz_gc_relocate_one")
        gc_choose = body("swapz_gc_choose_victim")
        gc_sort = body("swapz_gc_sort")
        gc_commit = source_body("swapz_gc_commit_rotation", authority)
        inflight_touch = body("swapz_inflight_run_touches_logical")
        parallel_extent = body("swapz_parallel_read_extent")
        validate = source_body("swapz_validate", codec)
        metadata_validate = source_body("swapz_validate_metadata_crc", codec)
        append_crc = source_body("swapz_append_crc", codec)
        append_page = source_body("swapz_append_page", engine)
        stage_policy = source_body("swapz_stage_policy", authority)
        active = source_body("swapz_is_active", authority)
        complete_run = source_body("swapz_engine_complete_batched_run", engine)

        predictor_avx2 = (
            ROOT / "src/kernel/predictor-avx2.c"
        ).read_text()
        predictor_avx512 = (
            ROOT / "src/kernel/predictor-avx512.c"
        ).read_text()
        predictor_neon = (
            ROOT / "src/kernel/predictor-neon.c"
        ).read_text()
        predictor_dispatch = (
            ROOT / "src/kernel/predictor.c"
        ).read_text()

        # SIMD inverse scans keep their cross-vector carry in SIMD registers.
        # The local prefix/total is independent of the incoming base, allowing
        # OoO execution to overlap shuffle work across the two-way unroll.
        self.assertIn('shufpd $1', predictor_sse2)
        self.assertIn('pslldq $8', predictor_sse2)
        self.assertIn('pshufd $0xee', predictor_sse2)
        sse2_inverse = source_body("swapz_unpredict_delta64_sse2",
                                   predictor_sse2)
        self.assertIn("swapz_u32 offset = 0", sse2_inverse)
        self.assertIn("step_pair = step0 + step1", sse2_inverse)
        self.assertIn("base += step_pair", sse2_inverse)
        self.assertNotIn("base += step0", sse2_inverse)
        self.assertNotIn("previous = prefix.u64[1]", predictor_sse2)
        self.assertIn("#ifndef __KERNEL__", predictor_sse2)
        self.assertIn("swapz_predict_delta64_sse2_baseline", predictor_sse2)
        sse2_forward = source_body("swapz_predict_delta64_sse2", predictor_sse2)
        sse2_baseline = source_body(
            "swapz_predict_delta64_sse2_baseline", predictor_sse2)
        self.assertIn("2U * sizeof(swapz_u64x2)", sse2_forward)
        self.assertNotIn("2U * sizeof(swapz_u64x2)", sse2_baseline)
        self.assertNotIn("swapz_predict_delta64_sse2_baseline",
                         predictor_dispatch)
        self.assertIn("benchmark_sse2_forward_ab(count, sse2_forward_ab)",
                      predictor_qualification)
        self.assertIn("SAME_HOST_NATIVE_BASELINE_VS_PROMOTED_PRODUCTION",
                      predictor_qualification)
        self.assertNotIn(
            "input + offset - SWAPZ_PREDICTOR_U64_BYTES", predictor_sse2)

        avx2_inverse = source_body("swapz_unpredict_delta64_avx2",
                                   predictor_avx2)
        self.assertIn("swapz_u32 offset = 0", avx2_inverse)
        self.assertIn('vpermq $0xff', avx2_inverse)
        self.assertIn("step_pair = step0 + step1", avx2_inverse)
        self.assertIn("base += step_pair", avx2_inverse)
        self.assertNotIn("base += step0", avx2_inverse)
        self.assertNotIn("previous = prefix.u64[3]", predictor_avx2)

        avx512_forward = source_body(
            "swapz_predict_delta64_avx512", predictor_avx512)
        self.assertIn("previous_block = { 0 }", avx512_forward)
        self.assertIn("swapz_u32 offset = 0", avx512_forward)
        self.assertIn("2U * sizeof(swapz_u64x8)", avx512_forward)
        self.assertIn('valignq $7', avx512_forward)
        self.assertNotIn("swapz_predictor_store64(", avx512_forward)
        self.assertIn("2U * sizeof(swapz_u64x8)", predictor_avx512)
        avx512_inverse = source_body("swapz_unpredict_delta64_avx512",
                                     predictor_avx512)
        self.assertIn("swapz_u32 offset = 0", avx512_inverse)
        self.assertIn("step_pair = step0 + step1", avx512_inverse)
        self.assertIn("base += step_pair", avx512_inverse)
        self.assertNotIn("base += step0", avx512_inverse)
        self.assertNotIn("previous = prefix[7]", predictor_avx512)
        self.assertIn(
            "static_call_update(swapz_predictor_inverse_call, swapz_unpredict_avx2)",
            predictor_dispatch)
        self.assertIn(
            "swapz_unpredict_impl = swapz_unpredict_delta64_avx2",
            predictor_dispatch)
        neon_forward = source_body("swapz_predict_delta64_neon", predictor_neon)
        neon_inverse = source_body("swapz_unpredict_delta64_neon", predictor_neon)
        for neon_body in (neon_forward, neon_inverse):
            self.assertIn("swapz_u32 offset = 0", neon_body)
            self.assertNotIn("2U * sizeof(swapz_u64x2)", neon_body)
        # Forward: one 64-byte line per iteration, EXT predecessors from
        # registers (unaligned predecessor reloads measured slower).
        self.assertIn("4U * sizeof(swapz_u64x2)", neon_forward)
        self.assertIn("previous = { 0ULL, 0ULL }", neon_forward)
        self.assertIn('ext %0.16b', neon_forward)
        # Inverse: 16-word ZIP column scan; one carried add per 128 bytes.
        self.assertIn("8U * sizeof(swapz_u64x2)", neon_inverse)
        self.assertIn("base = { 0ULL, 0ULL }", neon_inverse)
        self.assertIn('"zip1 %0.2d, %1.2d, %2.2d"', predictor_neon)
        self.assertIn('"zip2 %0.2d, %1.2d, %2.2d"', predictor_neon)
        self.assertIn("SWAPZ_NEON_ZIP1(c0, q0, q4);", neon_inverse)
        self.assertIn('ext %0.16b', neon_inverse)
        self.assertIn('addp %0.2d', neon_inverse)
        self.assertIn("base += total;", neon_inverse)
        self.assertEqual(neon_inverse.count("base +="), 1)
        self.assertNotIn("ld4", predictor_neon)
        self.assertNotIn("dup %0.2d", neon_inverse)

        # Compressed reads derive their exact payload range from volatile RAM
        # mapping authority; no serialized extent descriptor or sequence field
        # is required before lower payload I/O.
        self.assertIn("observed.payload_offset", read)
        self.assertIn("observed.payload_length", read)
        self.assertIn("swapz_read_authoritative_payload(", read)
        self.assertNotIn("swapz_peek(", read)
        self.assertNotIn("swapz_lookup_validated_descriptor(", read)
        self.assertNotIn("metadata_sequence", read)
        self.assertIn("copy_mask = extent_mask &", read)
        self.assertIn("coalesced_mask &= (swapz_u8)~extent_mask", read)
        self.assertIn("copy_mask = block_mask &",
                      source_body("swapz_read_extent_lru_commit", engine))
        prime = source_body("swapz_engine_prime_read_slot", engine)
        self.assertIn("(swapz_u8)~master->read_coalesced_block_mask", prime)
        self.assertIn("copy_mask = extent_mask & (swapz_u8)~mask", prime)

        # Batched production planning consumes the uniqueness proof it already
        # paid for; the public planner still performs duplicate protection.
        self.assertIn("logical_pages_unique", engine)
        prepare = source_body("swapz_engine_prepare_batched_run", engine)
        self.assertIn("&extent_count, 1, 1,", prepare)
        public_plan = source_body("swapz_engine_plan_bounded", engine)
        self.assertIn("extent_count, 0, 0, 0", public_plan)
        planner = source_body("swapz_engine_plan_bounded_policy", engine)
        self.assertNotIn("cached_takes", planner)
        self.assertNotIn("cached_reads", planner)
        self.assertIn("swapz_u8 previous_take = 0", planner)
        self.assertIn("take == previous_take", planner)
        self.assertIn("swapz_u32 objectives[SWAPZ_MAX_RECORDS + 1U]", planner)
        self.assertNotIn("selected_class[", planner)
        self.assertNotIn("selected_count[", planner)
        self.assertIn("classes[index] = blocks", planner)
        self.assertIn("records_per_extent[index] = take", planner)
        self.assertEqual(planner.count("swapz_fit_count("), 2)
        boundary_recompute = planner.rindex("swapz_fit_count(")
        self.assertGreater(
            boundary_recompute,
            planner.index("if (prefer_large_ties &&"))
        fit = source_body("swapz_fit_count", engine)
        # The packing cursor already tracks remaining payload capacity.
        self.assertIn("swapz_u32 payload_start =", fit)
        self.assertIn("if (payload_start < page->length)", fit)
        self.assertIn("payload_start = offset", fit)
        self.assertNotIn("swapz_u32 remaining = payload_start", fit)
        self.assertIn("record_reads = last - first + 1U", fit)
        self.assertNotIn("sizeof(struct swapz_header)", fit)
        self.assertNotIn("sizeof(struct swapz_record)", fit)
        batched_write = source_body(
            "swapz_engine_write_window_batched_read_cap", engine)
        self.assertIn("run.bytes = e->bulk_scratch", batched_write)
        self.assertIn("for (index = count; index > 0; --index)", batched_write)
        self.assertNotIn("run = (struct swapz_io_run)", batched_write)

        # Publication preflight is local/bounded and does not mutate+restore
        # global GC arrays or apply per-record GC transitions in phase 2.
        self.assertIn("struct swapz_finish_extent_delta", authority_h)
        self.assertIn("finish_segment_deltas[SWAPZ_MAX_RECORDS]", authority_h)
        self.assertNotIn("swapz_gc_account_batch_preflight", authority)
        self.assertIn("swapz_finish_extent_delta_get", finish)
        self.assertIn("swapz_finish_segment_delta_get", finish)
        self.assertNotIn("swapz_gc_account_transition_apply", finish)
        self.assertNotIn("swapz_gc_account_costs(a, old", finish)
        self.assertIn("swapz_gc_live_byte_cost(old)", finish)
        self.assertEqual(
            authority.count("for (index = *count; index > 0; --index)"), 2)
        self.assertIn(
            "finish_extent_deltas[index - 1U].start_block == start_block",
            authority)
        self.assertIn(
            "finish_segment_deltas[index - 1U].segment == segment",
            authority)

        # Cheap rejection must remain fail-closed: map/type checks may precede
        # dependency scans, but every mapped candidate still scans dependencies.
        self.assertLess(parallel_extent.index("bio_op(bio) != REQ_OP_READ"),
                        parallel_extent.index("swapz_read_can_parallel"))
        self.assertLess(parallel_extent.index("swapz_parallel_read_extent_mapped"),
                        parallel_extent.index("swapz_read_can_parallel"))
        self.assertIn(
            "ctx->authority.batch_pending != run->extent_count",
            inflight_touch)
        self.assertIn("return false;", inflight_touch)
        self.assertIn("payload_first == 0U", read)
        self.assertIn("engine->read_metadata_cache", read)
        self.assertNotIn("cached_metadata", read)

        # Packed payloads are stored back-to-back from bytes_total downward.
        # Exact adjacency plus bounded 16-bit fields makes the removed explicit
        # bytes_total subtraction checks redundant without weakening validation.
        self.assertIn("start + length != previous_end", validate)
        self.assertNotIn("start > bytes_total", validate)
        self.assertNotIn("length > bytes_total - start", validate)

        # Kernel publication accepts only explicitly marked payload-only
        # compressed transactions. Legacy serialized validation remains only
        # in userspace fixtures and is not production authority.
        self.assertIn("data_only = tx->compressed_data_only != 0", finish)
        self.assertIn("#ifdef __KERNEL__", finish)
        self.assertIn("if (!data_only)", finish)
        self.assertIn("error = -EUCLEAN", finish)
        self.assertIn("record->compressed_metadata_bound", finish)
        self.assertIn("previous_end = decoded.payload_offset", finish)
        self.assertIn("swapz_record_logical_le", validate)
        self.assertNotIn("swapz_record_logical_le", metadata_validate)

        # Window-wide uniqueness may skip only redundant quadratic scans.
        # Generic codec/stage entry points retain duplicate defense, while
        # range/generation checks remain in the unique staging policy.
        self.assertIn("if (!logical_page_unique)", append_crc)
        self.assertIn("swapz_ram_extent_append_prehashed", append_page)
        self.assertIn("swapz_ram_extent_begin_unique", prepare)
        self.assertIn("swapz_mark_compressed_data_only", prepare)
        self.assertIn("swapz_stage_batch_unique", prepare)
        self.assertIn("page >= a->logical_pages", stage_policy)
        self.assertIn("generation == ~(swapz_u32)0", stage_policy)
        self.assertIn("if (!logical_pages_unique)", stage_policy)

        # A resumed batch may finish through only the authenticated
        # authority-owned snapshot; external handles still compare records.
        self.assertIn("tx == &a->active_tx", active)
        self.assertIn("active_tx = &e->authority->active_tx", complete_run)
        self.assertLess(complete_run.index("swapz_batch_resume"),
                        complete_run.index("active_tx = &e->authority->active_tx"))
        self.assertIn("e->authority, active_tx", complete_run)
        self.assertIn(r'\"validate64_full\"', authority_benchmark)
        self.assertIn(r'\"validate64_metadata_crc\"', authority_benchmark)
        self.assertIn(r'\"append64_checked\"', authority_benchmark)
        self.assertIn(r'\"append64_unique\"', authority_benchmark)

        # First-pass LZ4 can be qualified at 1/2/3/4 without changing the
        # delta64 rescue LZ4 setting. Zero recognition stays inside the shared
        # compressor so producer and ordered paths cannot diverge.
        self.assertNotIn("module_param_named(lz4_acceleration,", DM)
        predictor_header = (ROOT / "src/kernel/predictor.h").read_text()
        self.assertIn("SWAPZ_LZ4_ORDINARY_ACCELERATION_DEFAULT 1U",
                      predictor_header)
        self.assertIn("SWAPZ_LZ4_DELTA64_ACCELERATION_DEFAULT 4U",
                      predictor_header)
        self.assertNotIn("#define SWAPZ_ORDINARY_LZ4_ACCELERATION", DM)
        self.assertNotIn("ctx->lz4_acceleration", DM)
        self.assertIn("SWAPZ_LZ4_ORDINARY_ACCELERATION_DEFAULT", compressor)
        self.assertIn("ctx->delta64_lz4_acceleration", compressor)
        high_score_start = compressor.index("if (high_score)")
        ordinary_start = compressor.index("\nordinary:")
        high_score = compressor[high_score_start:ordinary_start]
        self.assertIn(
            "LZ4_compress_fast(\n\t\t\t\ttransform_scratch, output,",
            high_score)
        self.assertNotIn("memcpy(output, candidate_output", high_score)
        self.assertIn("memcpy(candidate_output, output, (size_t)candidate)",
                      high_score)
        self.assertIn("prepared->length = swapz_compress_prepared_page(", producer)
        self.assertIn("length = swapz_compress_page(", accept)
        self.assertIn("prepared->length > 0 && !prepared->zero", producer)
        self.assertIn("if (!prepared->zero)", accept)
        self.assertIn("prepared_async ? entry->prepared_page->zero : inline_zero",
                      accept)
        self.assertIn("length > 0 && !inline_zero", accept)

        # Production transform telemetry includes the dispatched SIMD wrapper;
        # native qualification continues to report the raw backend separately.
        self.assertIn("stats->transform_wall_ns", compressor)
        self.assertIn("stats->transform_calls++", compressor)
        self.assertIn("delta64_transform_wall_ns=%llu", body("swapz_status"))
        self.assertIn(r'\"lz4_acceleration_sweep\"', predictor_qualification)
        self.assertIn("1U, 2U, 3U, 4U", predictor_qualification)
        self.assertIn("planner_length_totals(", predictor_qualification)
        self.assertIn("LZ4_decompress_safe(", predictor_qualification)

        # ID63 may actively merge 2..8 exact contiguous missing ranges while
        # the full-extent 3+ counters remain conservative opportunity evidence.
        batch = body("swapz_try_parallel_read_batch")
        self.assertIn("swapz_adjacent_extent_chain_candidate(", batch)
        self.assertIn("swapz_engine_coalesce_read_chain(", batch)
        self.assertIn("parallel_read_adjacent_chain_3plus++", batch)
        self.assertIn("parallel_read_adjacent_chain_extent_max=%llu",
                      body("swapz_status"))
        self.assertIn("parallel_read_adjacent_chain_blocks_max=%llu",
                      body("swapz_status"))

        # Reuse already verified survivor CRCs and preserve circular allocator
        # fairness across successful GC rotations and equal-cost victim ties.
        self.assertIn("read_validated_payload_crc32c", engine_h)
        self.assertIn(
            "engine->read_validated_payload_crc32c = observed.payload_crc32c", read)
        self.assertIn("ctx->engine.read_validated_payload_crc32c", gc_relocate)
        self.assertIn("start_probe = ctx->authority.next_segment_probe", gc_choose)
        self.assertIn("segment = start_probe % ctx->segment_count", gc_choose)
        self.assertIn(
            "segment = segment + 1U == ctx->segment_count", gc_choose)
        self.assertNotIn(
            "(start_probe + scan) % ctx->segment_count", gc_choose)
        self.assertNotIn("next_segment_probe = (victim + 1U)", gc_commit)
        self.assertIn("swapz_window_uniform_compressed", gc_sort)

        pair = (ROOT / "tests/tools/benchmark-owned-pair.sh").read_text()
        loaded = (ROOT / "tests/tools/test-loaded.sh").read_text()
        replay = (ROOT / "tests/runtime/benchmark/io-replay.py").read_text()
        runner = (ROOT / "tests/tools/run-tests.py").read_text()
        self.assertNotIn("--lz4-acceleration", pair)
        self.assertIn("lz4_acceleration=1", pair)
        self.assertNotIn('for acceleration_mode in "${confirmation_modes[@]}"', loaded)
        self.assertNotIn("START_LZ4_ACCELERATION=", loaded)
        self.assertIn('"lz4_acceleration"', replay)
        self.assertIn("delta64_transform_wall_ns", replay)
        self.assertIn("kernel_read_before = kernel_read_snapshot(path, identity)",
                      replay)
        self.assertIn("kernel_read_after = kernel_read_snapshot(path, identity)",
                      replay)
        self.assertIn('"kernel_read_path": kernel_read_delta(', replay)
        self.assertIn("LZ4_ACCELERATIONS = (1, 2, 3, 4)", runner)
        self.assertIn("PASS_LZ4_ACCELERATION_AB", runner)
        self.assertIn('matched_value_pairs(\n            sessions, "lz4_acceleration", 1, 4)', runner)

    def test_owned_ram_fixture_copy_reports_raw_class_in_one_process(self):
        pair = (ROOT / "tests/tools/benchmark-owned-pair.sh").read_text()
        helper = (ROOT / "tests/runtime/benchmark/private_memory.py").read_text()
        self.assertIn("--report-all-raw", pair)
        self.assertIn('case "$fixture_class" in', pair)
        self.assertIn("ALL_RAW_FIXTURE=0) ;;", pair)
        self.assertIn("ALL_RAW_FIXTURE=1)", pair)
        self.assertIn("PACKED_READ_OMITTED=all_raw_fixture", pair)
        self.assertNotIn("PYRAW", pair)
        self.assertIn('fixture_is_all_raw(args.destination)', helper)
        self.assertIn("type(raw_pages) is int and raw_pages == pages", helper)

    def test_owned_ram_config_reads_keep_full_verified_model(self):
        pair = (ROOT / "tests/tools/benchmark-owned-pair.sh").read_text()
        # Keep the original two-phase sysfs validation, but avoid spawning a
        # cat subprocess for every exact model attribute in every owned pair.
        for attribute in (
                "mbps", "completion_nsec", "irqmode", "queue_mode",
                "submit_queues", "hw_queue_depth"):
            self.assertEqual(
                pair.count('$(< "$config/' + attribute + '")'), 2,
                f"missing pre/post-power exact model check: {attribute}")
            self.assertNotIn('$(cat "$config/' + attribute + '")', pair)
        for attribute in ("memory_backed", "power", "index"):
            self.assertIn('$(< "$config/' + attribute + '")', pair)
        self.assertIn('$(< "/sys/block/$disk/dev")', pair)
        self.assertIn('version="$(< src/kernel/VERSION)"', pair)
        self.assertIn('SWAPS="$(< /proc/swaps)"', pair)
        self.assertIn('end_swaps="$(< /proc/swaps)"', pair)

    def test_fixed_owned_storage_models_use_native_replay(self):
        pair = (ROOT / "tests/tools/benchmark-owned-pair.sh").read_text()
        model_cases = pair.split(
            'case "$LOWER_MBPS:$COMPLETION_NSEC:$SUBMIT_QUEUES:$HW_QUEUE_DEPTH" in',
            1)[1].split("\nesac", 1)[0]
        self.assertRegex(
            model_cases,
            r"10:1000000:1:1\|80:150000:1:64\|100:500000:1:4")
        self.assertRegex(model_cases, r"12000:14000:4:64\)\s+NATIVE_REPLAY=1")
        self.assertIn(
            "if (( NATIVE_REPLAY )) && [[ ! -x build/tests/native/io-replay-native ]];",
            pair)
        self.assertIn('REPLAY_ARGS+=(--native-replay)', pair)

    def test_native_replay_uses_verified_fixed_binary_plan_layout(self):
        replay = (ROOT / "tests/runtime/benchmark/io-replay.py").read_text()
        native = (ROOT / "tests/runtime/benchmark/io-replay-native.c").read_text()
        tests = (ROOT / "tests/runtime/benchmark/io-replay-test.py").read_text()
        self.assertIn('struct.Struct("<IIBBBB")', replay)
        self.assertIn('struct.pack_into("<8sQ", encoded, 0, b"SWZPLAN",', replay)
        self.assertIn("del encoded_plan", replay)
        self.assertIn("type(item[\"page\"]) is not int", replay)
        self.assertIn("type(item[\"fixture\"]) is not int", replay)
        self.assertIn("type(lane) is not int", replay)
        self.assertIn("static int read_plan_bytes(", native)
        self.assertIn("static int load_plan(", native)
        self.assertIn('_Static_assert(sizeof(struct replay_event) == 12,', native)
        self.assertIn("plan_stat.st_size < 0", native)
        self.assertIn("event->reserved != 0", native)
        self.assertNotIn("sscanf(line,", native)
        self.assertIn(
            "def test_native_binary_plan_has_exact_bytes_and_rejects_corruption",
            tests)

    def test_cached_native_plan_preserves_per_arm_trace_authentication(self):
        replay = (ROOT / "tests/runtime/benchmark/io-replay.py").read_text()
        loaded = (ROOT / "tests/tools/test-loaded.sh").read_text()
        pair = (ROOT / "tests/tools/benchmark-owned-pair.sh").read_text()
        fixtures = (ROOT / "tests/runtime/benchmark/io-replay-test.py").read_text()
        self.assertIn("def encode_native_plan(trace, manifest):", replay)
        encoder = replay.split("def encode_native_plan(trace, manifest):", 1)[1].split(
            "\ndef open_verified_native_plan(", 1)[0]
        # Cached, validated geometry is local to this encoding call; keep
        # one type/range gate per record and the original exact 12-byte ABI.
        self.assertEqual(encoder.count('manifest["qd"]'), 1)
        self.assertEqual(encoder.count("record.size"), 1)
        self.assertIn("queue_depth = manifest[\"qd\"]", encoder)
        self.assertIn("record_bytes = record.size", encoder)
        self.assertIn("pack_record = record.pack_into", encoder)
        self.assertIn("logical_page = item[\"page\"]", encoder)
        self.assertIn("fixture_index = item[\"fixture\"]", encoder)
        self.assertIn("type(logical_page) is not int", encoder)
        self.assertIn("type(fixture_index) is not int", encoder)
        self.assertIn("type(lane) is not int", encoder)
        self.assertIn("pack_record(\n", encoder)
        self.assertIn("def open_verified_native_plan(trace_path, manifest, trace):",
                      replay)
        self.assertIn('manifest["native_plan_sha256"] = sha(encoded_plan)', replay)
        self.assertIn('cached_path = Path(trace_path).with_name("native-plan.bin")',
                      replay)
        self.assertIn("os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW", replay)
        self.assertIn("metadata.st_nlink != 1", replay)
        self.assertIn("record.iter_unpack(memoryview(encoded)[16:])", replay)
        self.assertIn("cached native plan differs from validated trace", replay)
        self.assertIn('if "native_plan_sha256" in manifest:', replay)
        self.assertIn("open_verified_native_plan(trace_path, manifest, trace)",
                      replay)
        self.assertIn("encode_native_plan(trace, manifest)", replay)
        self.assertIn("--loaded-plan-variants --cache-native-plan", loaded)
        self.assertIn('"$shared_plan/plan/native-plan.bin"', loaded)
        self.assertIn('"$shared_plan/plan-id36/native-plan.bin"', loaded)
        self.assertIn('cp -- "$plan_dir/native-plan.bin"', pair)
        self.assertIn(
            "def test_native_plan_cache_matches_legacy_and_rejects_substitutions",
            fixtures)
        self.assertIn(
            "def test_native_plan_cached_geometry_matches_reference_binary_bytes",
            fixtures)

    def test_loaded_mixed_and_pressure_plans_keep_independent_hashes(self):
        replay = (ROOT / "tests/runtime/benchmark/io-replay.py").read_text()
        loaded = (ROOT / "tests/tools/test-loaded.sh").read_text()
        fixtures = (ROOT / "tests/runtime/benchmark/io-replay-test.py").read_text()
        for token in (
                "def prepare_loaded_plan_variants(args):",
                'variants = (\n        (root / "plan", 1024, 16384),',
                '(root / "plan-id36", 128, 2048)',
                'variant = argparse.Namespace(**vars(args))',
                'variant.warmup_ops = warmup_ops',
                'variant.measure_ops = measure_ops',
                'prepare(variant)'):
            self.assertIn(token, replay)
        self.assertIn("--loaded-plan-variants", loaded)
        self.assertIn(
            '--fixture "$shared_plan/fixture.bin" --output-dir "$shared_plan"',
            loaded)
        self.assertNotIn('--output-dir "$shared_plan/plan-id36"', loaded)
        self.assertIn(
            "def test_loaded_qd32_batch_matches_both_independent_immutable_plans",
            fixtures)

    def test_write_qd_variants_preserve_separate_plan_hashes(self):
        replay = (ROOT / "tests/runtime/benchmark/io-replay.py").read_text()
        loaded = (ROOT / "tests/tools/test-loaded.sh").read_text()
        fixtures = (ROOT / "tests/runtime/benchmark/io-replay-test.py").read_text()
        for token in (
                "def prepare_write_qd_variants(args):",
                'for qd, path in variants:',
                'variant = argparse.Namespace(**vars(args))',
                'variant.qd = qd',
                'variant.output_dir = str(path)',
                'prepare(variant)'):
            self.assertIn(token, replay)
        self.assertIn('(1, 4, 8, 32)', replay)
        self.assertIn('--write-qd-variants', loaded)
        self.assertIn('--warmup-ops 256 --measure-ops 4096 --iops 0 --sustained-write',
                      loaded)
        self.assertIn(
            "def test_write_qd_batch_matches_individual_immutable_plans",
            fixtures)

    def test_immutable_fixture_opportunity_reuses_content_classification(self):
        replay = (ROOT / "tests/runtime/benchmark/io-replay.py").read_text()
        fixtures = (ROOT / "tests/runtime/benchmark/io-replay-test.py").read_text()
        function = replay.split("def workload_opportunity(", 1)[1].split(
            "\ndef prefill_fixture_index(", 1)[0]
        self.assertIn("content_id_by_payload = {}", function)
        self.assertIn("content_id_by_fixture_index = [None] * len(pages)",
                      function)
        self.assertIn("content_id = content_id_by_payload.get(payload)",
                      function)
        self.assertIn("resident_counts.append(0)", function)
        self.assertIn("same_filled_by_content_id.append(None)", function)
        self.assertIn("def is_nonzero_same_filled(content_id):", function)
        self.assertIn(
            "result = nonzero_same_filled_page(payload_by_content_id[content_id])",
            function)
        self.assertIn("if result is None:", function)
        self.assertIn("measured_content_ids.add(new_content_id)", function)
        self.assertIn("resident_counts[new_content_id] += 1", function)
        self.assertNotIn("resident.get(new, 0)", function)
        self.assertIn(
            "def test_workload_opportunity_classifies_each_distinct_payload_once",
            fixtures)
        self.assertIn(
            "def test_workload_opportunity_content_ids_preserve_byte_oracle",
            fixtures)

    def test_preparation_fixture_single_pass_keeps_replay_rehash(self):
        replay = (ROOT / "tests/runtime/benchmark/io-replay.py").read_text()
        tests = (ROOT / "tests/runtime/benchmark/io-replay-test.py").read_text()
        loader = replay.split("def read_preparation_fixture_pages(", 1)[1].split(
            "\ndef choose_slot(", 1)[0]
        generator = replay.split("def prepare(args):", 1)[1].split(
            "\ndef prepare_write_qd_variants(", 1)[0]
        replay_arm = replay.split("def replay(args):", 1)[1]
        self.assertIn("path = Path(path).resolve(strict=True)", loader)
        self.assertIn("page = stream.read(PAGE)", loader)
        self.assertIn("if len(page) != PAGE:", loader)
        self.assertIn("if stream.read(1):", loader)
        self.assertIn("digest.update(page)", loader)
        self.assertIn("return pages, digest.hexdigest()", loader)
        self.assertIn(
            "pages, fixture_hash = read_preparation_fixture_pages(args.fixture)",
            generator)
        self.assertIn("fixture_pages = len(pages)", generator)
        self.assertNotIn('with open(args.fixture, "rb")', generator)
        # Each replay arm still rehashes the on-disk bytes independently;
        # preparation's in-memory pages are never shared with either arm.
        self.assertIn("fixture_info(args.fixture)", replay_arm)
        self.assertIn(
            "def test_preparation_fixture_single_pass_hash_matches_exact_bytes",
            tests)
        self.assertIn(
            "def test_preparation_wave_fusion_keeps_legacy_trace_bytes_and_oracles",
            tests)

    def test_preparation_wave_fusion_preserves_legacy_canonical_hashes(self):
        replay = (ROOT / "tests/runtime/benchmark/io-replay.py").read_text()
        fixtures = (ROOT / "tests/runtime/benchmark/io-replay-test.py").read_text()
        generator = replay.split("def prepare(args):", 1)[1].split(
            "\ndef prepare_write_qd_variants(", 1)[0]
        self.assertIn("writer_lane_choices = args.writer_pages // args.qd",
                      generator)
        self.assertIn("reader_lane_choices = args.reader_pages // args.qd",
                      generator)
        # Exactly one local set is reused across independent waves. Clear
        # must precede the source-order admissions for each fresh wave.
        self.assertEqual(generator.count("used = set()"), 1)
        self.assertEqual(generator.count("used.clear()"), 1)
        self.assertLess(generator.index("used.clear()"),
                        generator.index("for pos in range(args.qd):"))
        self.assertIn('wave_phase = "warmup" if first < args.warmup_ops else "measure"',
                      generator)
        self.assertIn("wave_index = first // args.qd", generator)
        self.assertIn('"phase": wave_phase', generator)
        self.assertIn('"wave": wave_index', generator)
        self.assertIn("used.add(slot)", generator)
        self.assertIn("events.append(event)", generator)
        self.assertIn('if kind == "W":\n                latest[slot] = fi',
                      generator)
        self.assertLess(generator.index("used.add(slot)"),
                        generator.index("latest[slot] = fi"))
        self.assertNotIn("wave = []", generator)
        self.assertNotIn("events.extend(wave)", generator)
        self.assertNotIn("for item in wave:", generator)
        self.assertIn(
            "def test_preparation_wave_fusion_keeps_legacy_trace_bytes_and_oracles",
            fixtures)

    def test_wave_plan_validation_reuses_page_set_and_preserves_oracle(self):
        replay = (ROOT / "tests/runtime/benchmark/io-replay.py").read_text()
        fixtures = (ROOT / "tests/runtime/benchmark/io-replay-test.py").read_text()
        validator = replay.split("def check_plan(", 1)[1].split(
            "\ndef resolve_owned_nullblk(", 1)[0]
        self.assertIn("wave_pages = set()", validator)
        self.assertIn("wave_pages.clear()", validator)
        self.assertIn("for sequence in range(first, first + queue_depth):",
                      validator)
        self.assertIn("if page in wave_pages:", validator)
        self.assertIn("for position in range(queue_depth):", validator)
        self.assertIn("latest[page] = fixture_index", validator)
        self.assertNotIn("wave = rows[first:first +", validator)
        self.assertLess(validator.index("if page in wave_pages:"),
                        validator.index("latest[page] = fixture_index"))
        self.assertIn(
            "def test_wave_validation_keeps_duplicate_gate_and_latest_generation",
            fixtures)

    def test_plan_image_hashes_stream_and_prefill_readback_stays_exact(self):
        replay = (ROOT / "tests/runtime/benchmark/io-replay.py").read_text()
        tests = (ROOT / "tests/runtime/benchmark/io-replay-test.py").read_text()
        self.assertIn(
            "for page, fixture_index in enumerate(latest):", replay)
        self.assertIn(
            "prefill_digest.update(pages[page % fixture_pages])", replay)
        self.assertIn("post_digest.update(pages[fixture_index])", replay)
        self.assertNotIn('prefill_hash = sha(b"".join(', replay)
        self.assertNotIn('post_hash = sha(b"".join(', replay)
        prefill = replay.split("def replay(args):", 1)[1].split(
            'if prefill_digest.hexdigest() != mf["prefill_sha256"]:', 1)[0]
        self.assertIn("os.fsync(fd)", prefill)
        # Native opt-in hashes the checked expected pages once; the
        # unchanged Python fallback still performs one WRITE and one READ
        # pass, with a live reusable preadv iovec on every READ.
        self.assertEqual(
            prefill.count("for page in range(logical_pages):"), 3)
        python_fallback = prefill.split(
            "else:\n                bufmap = mmap.mmap(-1, PAGE)", 1)[1]
        self.assertEqual(
            python_fallback.count("for page in range(logical_pages):"), 2)
        self.assertIn('logical_pages = mf["logical_pages"]', prefill)
        self.assertIn(
            'prefill_stride = mf.get("prefill_fixture_stride", 1)', prefill)
        self.assertIn(
            'prefill_offset = mf.get("prefill_fixture_offset", 0)', prefill)
        self.assertEqual(
            prefill.count(
                "fixture_index = (page * prefill_stride + prefill_offset) % count"),
            3)
        self.assertEqual(
            python_fallback.count(
                "fixture_index = (page * prefill_stride + prefill_offset) % count"),
            2)
        self.assertNotIn("prefill_fixture_index(mf, page, count)", prefill)
        self.assertLess(
            prefill.index("run_native_prefill("),
            prefill.index("prefill_digest.update(chunks[fixture_index])"))
        self.assertLess(
            python_fallback.index(
                "full_read(fd, page, scratch, chunks[fixture_index], read_iov)"),
            python_fallback.index("prefill_digest.update(chunks[fixture_index])"))
        self.assertIn(
            "def test_streamed_plan_hashes_match_canonical_images_and_prefill_gate",
            tests)
        self.assertIn(
            "def test_prefill_mapping_cached_per_arm_preserves_all_page_oracles",
            tests)

    def test_latency_reporting_reuses_one_sort_per_operation_class(self):
        replay = (ROOT / "tests/runtime/benchmark/io-replay.py").read_text()
        fixtures = (ROOT / "tests/runtime/benchmark/io-replay-test.py").read_text()
        self.assertIn("def latency_percentiles(values):", replay)
        self.assertIn("ordered_values = sorted(values)", replay)
        self.assertIn(
            'read_p50_ns, read_p95_ns, read_p99_ns = latency_percentiles(samples["R"])',
            replay)
        self.assertIn(
            'write_p50_ns, write_p95_ns, write_p99_ns = latency_percentiles(samples["W"])',
            replay)
        self.assertNotIn("def percentile(values, fraction):", replay)
        self.assertIn(
            "def test_latency_percentiles_match_legacy_floor_index_with_one_sort",
            fixtures)

    def test_opt_in_native_prefill_preserves_checked_python_fallback(self):
        native = (ROOT / "tests/runtime/benchmark/io-replay-native.c").read_text()
        replay = (ROOT / "tests/runtime/benchmark/io-replay.py").read_text()
        tests = (ROOT / "tests/runtime/benchmark/io-replay-test.py").read_text()
        self.assertIn('argc == 7 && strcmp(argv[1], "prefill") == 0', native)
        self.assertIn("static int run_native_prefill(", native)
        self.assertIn("retry_pwrite(device_fd, expected,", native)
        self.assertIn("fsync(device_fd)", native)
        self.assertIn("retry_pread(device_fd, read_page,", native)
        self.assertIn("memcmp(read_page, expected, SWAPZ_REPLAY_PAGE_BYTES)", native)
        self.assertIn('puts("PREFILL_VERIFIED")', native)
        self.assertIn("PR_SET_PDEATHSIG", native)
        self.assertIn("mlockall(MCL_CURRENT | MCL_FUTURE)", native)
        self.assertIn('run.add_argument("--native-prefill"', replay)
        self.assertIn("if args.native_prefill and not args.native_replay:", replay)
        self.assertIn("if args.native_prefill:", replay)
        self.assertIn("run_native_prefill(", replay)
        self.assertIn("completed.stdout != \"PREFILL_VERIFIED\\n\"", replay)
        self.assertIn("os.fsync(fd)", replay)
        self.assertIn("full_read(fd, page, scratch, chunks[fixture_index], read_iov)",
                      replay)
        self.assertIn(
            "if prefill_digest.hexdigest() != mf[\"prefill_sha256\"]:",
            replay)
        self.assertIn(
            "def test_opt_in_native_prefill_matches_python_and_rejects_bad_descriptors",
            tests)

    def test_owned_pair_prefill_opt_in_is_bounded_and_symmetric(self):
        pair = (ROOT / "tests/tools/benchmark-owned-pair.sh").read_text()
        replay = (ROOT / "tests/runtime/benchmark/io-replay.py").read_text()
        loaded = (ROOT / "tests/tools/test-loaded.sh").read_text()
        tests = (ROOT / "tests/runtime/benchmark/io-replay-test.py").read_text()
        self.assertIn("NATIVE_PREFILL=0", pair)
        self.assertIn('''${!#} == --native-prefill''', pair)
        self.assertIn("NATIVE_PREFILL=1", pair)
        self.assertIn("REPLAY_ARGS+=(--native-prefill)", pair)
        self.assertEqual(pair.count("REPLAY_ARGS+=(--native-prefill)"), 1)
        self.assertIn('"PREFILL_ENGINE=native-c-opt-in"', pair.replace("'", '"'))
        self.assertIn('"PREFILL_ENGINE=python-default"', pair.replace("'", '"'))
        self.assertNotIn("--native-prefill", loaded)
        self.assertLess(pair.index("if (( NATIVE_PREFILL )) &&"),
                        pair.index('ROOT="$(cd --'))
        self.assertIn('"prefill_wall_s": round(', replay)
        self.assertIn('"prefill_engine": "native-c-opt-in"', replay)
        self.assertIn('"prefill_engine",', replay.split(
            "def compare(args):", 1)[1])
        self.assertIn('report["prefill_wall_s"]', tests)
        self.assertIn('report["prefill_engine"]', tests)

        # Extract and execute only the pure selector gate. Never source or
        # execute privileged code, or let a synthetic test create block nodes.
        guard = "if (( NATIVE_PREFILL )) &&" + pair.split(
            "if (( NATIVE_PREFILL )) &&", 1)[1].split("\nROOT=", 1)[0]
        options = {
            "NATIVE_PREFILL": 1, "RATE_MODE": "unpaced",
            "PROFILE": "medium", "IOPS": 0, "NATIVE_REPLAY": 1,
            "RESOURCE_PRESSURE_SHORT": 0, "LINEAR_CALIBRATION": 0,
        }

        def check_guard(values):
            assignments = " ".join(
                f"{key}={value}" for key, value in values.items())
            return subprocess.run(
                ["bash", "-c",
                 assignments + "\n" + guard + "\necho ADMITTED\n"],
                capture_output=True, text=True, timeout=HANG_GUARD_SECONDS)

        accepted = check_guard(options)
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        self.assertEqual(accepted.stdout, "ADMITTED\n")
        default = check_guard({**options, "NATIVE_PREFILL": 0,
                               "RATE_MODE": "paced"})
        self.assertEqual(default.returncode, 0, default.stderr)
        for name, invalid in (
                ("RATE_MODE", "paced"), ("PROFILE", "default"),
                ("IOPS", 100), ("NATIVE_REPLAY", 0),
                ("RESOURCE_PRESSURE_SHORT", 1), ("LINEAR_CALIBRATION", 1)):
            with self.subTest(name=name):
                blocked = check_guard({**options, name: invalid})
                self.assertEqual(blocked.returncode, 2)
                self.assertIn("BLOCKED: native prefill requires", blocked.stderr)
                self.assertNotIn("ADMITTED", blocked.stdout)

    def test_canonical_trace_batch_decode_keeps_strict_fallback(self):
        replay = (ROOT / "tests/runtime/benchmark/io-replay.py").read_text()
        tests = (ROOT / "tests/runtime/benchmark/io-replay-test.py").read_text()
        decoder = replay.split("def decode_trace_rows(", 1)[1].split(
            "\ndef prefill_fixture_index(", 1)[0]
        check = replay.split("def check_plan(", 1)[1].split(
            "\ndef resolve_owned_nullblk(", 1)[0]
        self.assertIn("CANONICAL_TRACE_LINE.fullmatch(line)", decoder)
        self.assertIn('lines = data.split(b"\\n")', decoder)
        self.assertIn('if lines[-1] == b"":', decoder)
        self.assertIn('json.loads(b"[" + b",".join(lines) + b"]")', decoder)
        self.assertIn(
            "return [json.loads(line) for line in data.splitlines()]", decoder)
        self.assertIn("rows = decode_trace_rows(data)", check)
        self.assertLess(
            check.index('if sha(data) != manifest["trace_sha256"]'),
            check.index("rows = decode_trace_rows(data)"))
        self.assertLess(
            check.index("rows = decode_trace_rows(data)"),
            check.index("wave_pages.clear()"))
        self.assertIn(
            "def test_checked_trace_batch_decoder_matches_per_line_json",
            tests)
        self.assertIn(
            "def test_preparation_wave_fusion_keeps_legacy_trace_bytes_and_oracles",
            tests)

    def test_canonical_trace_fast_encoding_keeps_legacy_byte_oracle(self):
        replay = (ROOT / "tests/runtime/benchmark/io-replay.py").read_text()
        tests = (ROOT / "tests/runtime/benchmark/io-replay-test.py").read_text()
        encoder = replay.split("def encode_canonical_trace(", 1)[1].split(
            "\ndef prefill_fixture_index(", 1)[0]
        prepare = replay.split("def prepare(args):", 1)[1].split(
            "\ndef prepare_write_qd_variants(", 1)[0]
        self.assertIn('if "lane" in event else ""', encoder)
        self.assertIn('f\'{{"fixture":{event["fixture"]}{lane_field},\'', encoder)
        self.assertIn('"op":"{event["op"]}"', encoder)
        self.assertIn('"phase":"{event["phase"]}"', encoder)
        self.assertIn('return "".join(lines).encode("ascii")', encoder)
        self.assertIn("trace_bytes = encode_canonical_trace(events)", prepare)
        self.assertIn('manifest = {"schema": SCHEMA', prepare)
        self.assertIn('"trace_sha256": sha(trace_bytes)', prepare)
        self.assertNotIn('json.dumps(e, sort_keys=True, separators=', prepare)
        self.assertIn(
            "def test_generated_jsonl_fast_encoder_is_exact_canonical_json",
            tests)
        self.assertIn(
            "def test_preparation_wave_fusion_keeps_legacy_trace_bytes_and_oracles",
            tests)

    def test_benchmark_dm_status_counters_use_one_exact_token_scan(self):
        replay = (ROOT / "tests/runtime/benchmark/io-replay.py").read_text()
        tests = (ROOT / "tests/runtime/benchmark/io-replay-test.py").read_text()
        self.assertIn("KERNEL_READ_FIELD_NAMES = frozenset(KERNEL_READ_FIELDS)",
                      replay)
        self.assertIn("KERNEL_WRITE_FIELD_NAMES = frozenset(KERNEL_WRITE_FIELDS)",
                      replay)
        parser = replay.split("def parse_kernel_status_counters(", 1)[1].split(
            "\ndef kernel_read_snapshot(", 1)[0]
        self.assertIn("KERNEL_STATUS_COUNTER_TOKEN.finditer(status_text)", parser)
        self.assertIn("field_name in required_names", parser)
        self.assertIn("field_name not in observed", parser)
        self.assertIn("for field_name in required_fields:", parser)
        for direction, next_name in (
                ("read", "kernel_read_delta"), ("write", "kernel_write_delta")):
            snapshot = replay.split(
                f"def kernel_{direction}_snapshot(", 1)[1].split(
                    f"\ndef {next_name}(", 1)[0]
            self.assertIn("return parse_kernel_status_counters(", snapshot)
            self.assertNotIn("re.search(", snapshot)
        self.assertIn(
            "def test_dm_status_counters_single_scan_matches_legacy_field_regexes",
            tests)

    def test_native_replay_skips_threaded_wave_allocation_and_reuses_read_iov(self):
        replay = (ROOT / "tests/runtime/benchmark/io-replay.py").read_text()
        fixtures = (ROOT / "tests/runtime/benchmark/io-replay-test.py").read_text()
        self.assertIn(
            "replay_waves = None\n            if not args.native_replay:",
            replay)
        self.assertIn("for wave in replay_waves:", replay)
        self.assertIn("read_iov = [scratch]", replay)
        self.assertEqual(
            replay.count("full_read(fd, page, scratch, chunks["),
            2)
        self.assertIn(
            "def test_replay_page_oracle_reuses_iovec_without_weaker_readback",
            fixtures)

    def test_native_replay_latencies_use_fixed_binary_result_records(self):
        replay = (ROOT / "tests/runtime/benchmark/io-replay.py").read_text()
        helper = (ROOT / "tests/runtime/benchmark/io-replay-native.c").read_text()
        tests = (ROOT / "tests/runtime/benchmark/io-replay-test.py").read_text()
        self.assertIn('record = struct.Struct("<c7sQ")', replay)
        self.assertIn('decode_native_latencies(result.read(), manifest["measure_ops"])',
                      replay)
        self.assertIn("sizeof(struct replay_latency) == 16", helper)
        self.assertIn("static int write_results(", helper)
        self.assertIn("pwrite(ctx->result_fd, next, chunk, offset)", helper)
        self.assertIn("result_stat.st_size != 0", helper)
        self.assertNotIn('fprintf(stream, "%c %" PRIu64', helper)
        self.assertIn(
            "def test_native_latency_result_binary_decoder_rejects_corruption",
            tests)
        self.assertIn("self.assertEqual(len(encoded_latency), 16)", tests)

    def test_modern_storage_envelopes_use_native_replay_helper(self):
        pair = (ROOT / "tests/tools/benchmark-owned-pair.sh").read_text()
        replay = (ROOT / "tests/runtime/benchmark/io-replay.py").read_text()
        helper = (ROOT / "tests/runtime/benchmark/io-replay-native.c").read_text()
        suites = (ROOT / "tests/suites/Makefile").read_text()
        runner = (ROOT / "tests/tools/run-tests.py").read_text()

        self.assertIn("NATIVE_REPLAY=1", pair)
        self.assertIn('REPLAY_ARGS+=(--native-replay)', pair)
        self.assertIn("build/tests/native/io-replay-native", pair)
        self.assertIn('"replay_engine": "native-c" if args.native_replay', replay)
        self.assertIn("pass_fds=(fd, fixture_fd, plan.fileno(), result.fileno())",
                      replay)
        self.assertIn("native replay is restricted to unpaced qualification",
                      replay)
        self.assertIn("PR_SET_PDEATHSIG", helper)
        self.assertIn("pthread_barrier_wait(&ctx->wave_barrier)", helper)
        self.assertIn("fsync(ctx.device_fd)", helper)
        self.assertIn("io-replay-native_SRC := $(BENCHMARK)/io-replay-native.c",
                      suites)
        self.assertIn('off.get("replay_engine") != "native-c"', runner)

    def test_work_conserving_hand_width_is_bounded_nullblk_only(self):
        ctor = body("swapz_ctr")
        status = body("swapz_status")
        fast = (ROOT / "tests/tools/fast-test.py").read_text()
        pair = (ROOT / "tests/tools/benchmark-owned-pair.sh").read_text()
        loaded = (ROOT / "tests/tools/test-loaded.sh").read_text()
        runner = (ROOT / "tests/tools/run-tests.py").read_text()
        policy = (ROOT / "src/kernel/window-policy.h").read_text()
        makefile = (ROOT / "Makefile").read_text()
        self.assertIn("module_param_named(work_conserving_hand_records,", DM)
        self.assertIn("swapz_work_conserving_hand_records != 16U", ctor)
        self.assertIn("swapz_work_conserving_hand_records != 64U", ctor)
        self.assertIn(
            "nondefault hand threshold requires async_prepare=1 retain_ms>0",
            ctor)
        self.assertIn("nondefault hand threshold is restricted to null_blk", ctor)
        self.assertIn("ctx->work_conserving_hand_records", body("swapz_worker_pass"))
        self.assertIn("ctx->work_conserving_hand_records,", status)
        self.assertIn('default=int(os.environ.get("HAND_RECORDS", "8"))', fast)
        self.assertIn('choices=(8, 16, 64)', fast)
        self.assertIn('--hand-records', pair)
        self.assertIn('work_conserving_hand_records=$HAND_RECORDS', pair)
        self.assertIn("HAND_RECORDS=8|16|64", makefile)
        for retired_surface in (DM, policy, pair, fast, loaded, runner, makefile):
            self.assertNotIn("lone_raw", retired_surface)
            self.assertNotIn("LONE_RAW", retired_surface)

    def test_a_write_has_memory_for_its_mapping_before_it_is_accepted(self):
        """Without memory only this WRITE is refused, never the whole target."""
        process = body("swapz_process")
        reserve = process.index("error = swapz_reserve_map(ctx,")
        accept = process.index("error = swapz_accept_write(ctx, bio);")
        self.assertLess(reserve, accept)
        self.assertNotIn("swapz_fail", process[reserve:accept])
        self.assertIn("swapz_complete(bio, error);\n\t\t\treturn;",
                      process[reserve:accept])
        # Inside ->map nothing may wait; the ordered worker takes over then.
        dispatch = body("swapz_submitter_dispatch")
        self.assertNotIn("swapz_reserve_map", dispatch)
        self.assertLess(dispatch.index("mapped = !swapz_map_prepare("),
                        dispatch.index("spin_lock_irqsave(&ctx->queue_lock"))
        self.assertIn("dispatch = mapped &&", dispatch)
        get = DM.split("*swapz_map_chunk_get(void *opaque)\n{", 1)[1].split(
            "\n}\n", 1)[0]
        self.assertIn("GFP_NOWAIT | __GFP_NOWARN", get)
        self.assertNotRegex(get, r"GFP_(?:KERNEL|NOIO|NOFS)|sleep|wait")
        self.assertLess(get.index("ctx->map_reserve[--ctx->map_reserve_count]"),
                        get.index("__GFP_MEMALLOC"))

    def test_map_and_teardown_are_owned(self):
        admitted = body("swapz_map")
        drained = body("swapz_drain")
        self.assertIn("dm_per_bio_data(", admitted)
        self.assertIn("WQ_MEM_RECLAIM", body("swapz_ctr"))
        self.assertIn("drain_workqueue(ctx->workqueue)", drained)
        self.assertLess(drained.index("mod_delayed_work(ctx->workqueue"),
                        drained.index("flush_delayed_work(&ctx->worker)"))
        self.assertLess(drained.index("flush_delayed_work(&ctx->worker)"),
                        drained.index("drain_workqueue(ctx->workqueue)"))
        self.assertIn("cancel_delayed_work_sync(&ctx->worker)", body("swapz_free"))
        self.assertIn("destroy_workqueue(ctx->workqueue)", body("swapz_free"))
        self.assertLess(admitted.index("spin_lock_irqsave(&ctx->queue_lock"),
                        admitted.index("if (!ctx->accepting)"))
        self.assertLess(admitted.index("if (!ctx->accepting)"),
                        admitted.index("list_add_tail(&entry->list"))
        final_queue = admitted.index("queue_delayed_work(ctx->workqueue")
        final_unlock = admitted.index(
            "spin_unlock_irqrestore(&ctx->queue_lock, flags);", final_queue)
        submitter_call = admitted.rindex(
            "swapz_submitter_prepare_entry(ctx, entry")
        submitted = admitted.index("return DM_MAPIO_SUBMITTED")
        self.assertLess(final_queue, final_unlock)
        self.assertLess(final_unlock, submitter_call)
        self.assertLess(submitter_call, submitted)
        self.assertIn("return READ_ONCE(ctx->failed) ? DM_MAPIO_KILL : DM_MAPIO_REQUEUE;", admitted)
        self.assertIn("mod_delayed_work(ctx->workqueue, &ctx->worker, 0)", admitted)
        self.assertIn("flush_delayed_work(&ctx->worker)", drained)
        self.assertLess(drained.index("WRITE_ONCE(ctx->accepting, false)"),
                        drained.index("drain_workqueue(ctx->workqueue)"))
        self.assertIn("spin_lock_irqsave(&ctx->queue_lock", drained)
        self.assertIn(".postsuspend = swapz_drain", DM)
        self.assertNotIn(".presuspend = swapz_drain", DM)
        self.assertNotIn("drain_completed_bios", DM)
        self.assertNotIn("drain_endio_work", DM)
        self.assertNotIn("drain_active", DM)
        # Nothing polls, except a WRITE that waits for memory for its mapping.
        self.assertEqual(DM.count("usleep_range("), 1)
        self.assertIn("usleep_range(", body("swapz_reserve_map"))



    def test_prepared_lz4_cost_reaches_the_single_owner_after_ready(self):
        import subprocess
        import tempfile

        compressor = body("swapz_compress_prepared_page")
        observer = body("swapz_observe_prepared_lz4_cost")
        for name in ("swapz_preparation_worker", "swapz_submitter_prepare_payload"):
            preparing = body(name)
            self.assertIn("prepared->length = swapz_compress_prepared_page(", preparing)
            self.assertLess(preparing.index("swapz_compress_prepared_page("),
                            preparing.index("swapz_preparation_publish_codec_result("))
        accept = body("swapz_accept_write")
        self.assertIn("swapz_observe_prepared_lz4_cost(ctx, prepared, prepared_state)",
                      accept)
        self.assertLess(accept.index("swapz_preparation_select_raw("),
                        accept.index("swapz_observe_prepared_lz4_cost("))
        # Execute the actual writer/consumer bodies. A poisoned unready page
        # catches reads of metadata that an optional producer may still mutate.
        states = re.search(r"enum swapz_preparation_state\s*\{.*?\};",
                           (ROOT / "src/kernel/preparation-slots.h").read_text(),
                           re.S).group(0)
        prefix = r'''
#define _GNU_SOURCE
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/resource.h>
#include <unistd.h>
#include "window-policy.h"
typedef uint64_t u64;
typedef unsigned char u8;
struct swapz_dm { u64 ordered_lz4_page_ewma_ns; };
struct swapz_delta64_stats { unsigned calls; };
struct swapz_prepared_page {
 u8 raw_bytes[4096], bytes[4096], encoding;
 bool zero;
 u64 lz4_wall_ns;
};
static struct swapz_dm ctx;
static struct swapz_prepared_page page;
static struct swapz_delta64_stats stats;
static u8 predictor[4096], candidate[4096], workmem[16];
static int selected_length;
static u64 charge;
static int swapz_compress_page(struct swapz_dm *c,const u8 *in,u8 *out,
 u8 *p,u8 *d,void *w,u64 *wall,u8 *encoding,
 struct swapz_delta64_stats *s,bool *zero) {
 assert(c==&ctx && in==page.raw_bytes && out==page.bytes);
 assert(p==predictor && d==candidate && w==workmem && s==&stats);
 *wall+=charge;*encoding=SWAPZ_ENCODING_LZ4;*zero=selected_length==16;
 memset(out,0x5a,32);s->calls++;return selected_length;
}
'''
        writer = "static int swapz_compress_prepared_page(\n" \
                 "struct swapz_dm *ctx, struct swapz_prepared_page *prepared,\n" \
                 "u8 *predictor_page, u8 *delta64_candidate_page, void *lz4_workmem,\n" \
                 "u64 *lz4_wall_ns, struct swapz_delta64_stats *delta64) {\n"
        reader = "static void swapz_observe_prepared_lz4_cost(\n" \
                 "struct swapz_dm *ctx, const struct swapz_prepared_page *prepared,\n" \
                 "int state) {\n"
        suffix = r'''
int main(void) {
 struct rlimit no_core={0,0};assert(setrlimit(RLIMIT_CORE,&no_core)==0);
 u64 wall=100000;
 selected_length=128;charge=1600;
 assert(swapz_compress_prepared_page(&ctx,&page,predictor,candidate,workmem,
        &wall,&stats)==128);
 assert(wall==101600 && page.lz4_wall_ns==1600 && !page.zero);
 swapz_observe_prepared_lz4_cost(&ctx,&page,SWAPZ_PREPARATION_READY_COMPRESSED);
 assert(ctx.ordered_lz4_page_ewma_ns==1600);
 selected_length=0;charge=800;
 assert(swapz_compress_prepared_page(&ctx,&page,predictor,candidate,workmem,
        &wall,&stats)==0);
 assert(page.lz4_wall_ns==800 && wall==102400);
 swapz_observe_prepared_lz4_cost(&ctx,&page,SWAPZ_PREPARATION_READY_RAW);
 assert(ctx.ordered_lz4_page_ewma_ns==1500);
 selected_length=16;charge=0;
 assert(swapz_compress_prepared_page(&ctx,&page,predictor,candidate,workmem,
        &wall,&stats)==16 && page.zero && page.lz4_wall_ns==0);
 swapz_observe_prepared_lz4_cost(&ctx,&page,SWAPZ_PREPARATION_READY_COMPRESSED);
 assert(ctx.ordered_lz4_page_ewma_ns==1500 && stats.calls==3);
 size_t granule=(size_t)sysconf(_SC_PAGESIZE);
 size_t bytes=(sizeof(struct swapz_prepared_page)+granule-1)/granule*granule;
 void *poison=mmap(NULL,bytes,PROT_NONE,MAP_ANONYMOUS|MAP_PRIVATE,-1,0);
 assert(poison!=MAP_FAILED);
 int invalid[]={SWAPZ_PREPARATION_EMPTY,SWAPZ_PREPARATION_PREPARING,
                SWAPZ_PREPARATION_RAW_SELECTED,SWAPZ_PREPARATION_ERROR};
 for(unsigned i=0;i<sizeof(invalid)/sizeof(invalid[0]);i++) {
  swapz_observe_prepared_lz4_cost(&ctx,poison,invalid[i]);
  assert(ctx.ordered_lz4_page_ewma_ns==1500);
 }
 assert(munmap(poison,bytes)==0);return 0;
}
'''
        guard = ("if (state != SWAPZ_PREPARATION_READY_COMPRESSED &&\n"
                 "\t    state != SWAPZ_PREPARATION_READY_RAW)\n\t\treturn;")
        self.assertIn(guard, observer)
        variants = [(compressor, observer, True),
                    (compressor.replace("*lz4_wall_ns - before",
                                        "*lz4_wall_ns - before + before"), observer, False),
                    (compressor, observer.replace(guard, "(void)state;"), False)]
        with tempfile.TemporaryDirectory(prefix="swapz-prepared-cost-") as temp:
            path = Path(temp)
            for compress_body, observe_body, passes in variants:
                (path / "probe.c").write_text(prefix + states + "\n" + writer +
                    compress_body + "}\n" + reader + observe_body + "}\n" + suffix)
                subprocess.run(["cc", "-std=c11", "-O2", "-Wall", "-Wextra",
                                "-Werror", "-I", str(ROOT / "src/kernel"),
                                str(path / "probe.c"), "-o", str(path / "probe")],
                               check=True, capture_output=True, text=True, timeout=HANG_GUARD_SECONDS)
                result = subprocess.run([str(path / "probe")], capture_output=True,
                                        text=True, timeout=HANG_GUARD_SECONDS)
                self.assertEqual(result.returncode == 0, passes,
                                 result.stdout + result.stderr)

    def test_snapshot_inputs_are_not_reported_as_direct_lz4(self):
        for name in ("swapz_preparation_worker", "swapz_submitter_prepare_payload"):
            preparing = body(name)
            self.assertIn("lane->mapped_snapshot_pages++", preparing)
            self.assertNotIn("direct_lz4_pages", preparing)
            self.assertIn("swapz_compress_prepared_page(", preparing)
        self.assertIn("ctx, prepared->raw_bytes, prepared->bytes",
                      body("swapz_compress_prepared_page"))
        status = body("swapz_status")
        self.assertIn("mapped_snapshot_input_pages=%llu", status)
        self.assertIn("prep->mapped_snapshot_pages + submitter->mapped_snapshot_pages", status)
        # This counter is the final argument in its DMEMIT chunk.
        self.assertRegex(status, r"ctx->ordered_direct_lz4_pages\s*\)")
        ordered = body("swapz_accept_write")
        force_raw = ordered.index("if (force_raw && bulk_raw_eligible)")
        direct = ordered.index("ctx->ordered_direct_lz4_pages++")
        self.assertGreater(direct, force_raw)
        self.assertLess(direct, ordered.index("length = swapz_compress_page(", force_raw))

    def test_submitter_preparation_is_bounded_and_owner_gated(self):
        mapper = body("swapz_map")
        claim = body("swapz_claim_submitter_preparation_locked")
        submitter = body("swapz_submitter_prepare_entry")
        payload = body("swapz_submitter_prepare_payload")
        ordered = body("swapz_worker_pass")
        ctor = body("swapz_ctr")
        drain = body("swapz_drain")
        freeing = body("swapz_free")
        status = body("swapz_status")
        replay = (ROOT / "tests/runtime/benchmark/io-replay.py").read_text()
        reporter = (ROOT / "tests/tools/run-tests.py").read_text()

        self.assertRegex(
            DM, r"static\s+bool\s+swapz_submitter_prepare\s*=\s*true\s*;")
        self.assertIn(
            "module_param_named(submitter_prepare, swapz_submitter_prepare, bool, 0444)",
            DM)
        self.assertIn("#define SWAPZ_SUBMITTER_PREPARATION_LANES_MAX 8U", DM)
        self.assertIn(
            "ctx->submitter_prepare = ctx->async_prepare && swapz_submitter_prepare",
            ctor)
        self.assertIn("num_possible_cpus()", ctor)
        self.assertIn("SWAPZ_SUBMITTER_PREPARATION_LANES_MAX", ctor)
        self.assertIn("kvcalloc(ctx->submitter_lane_count", ctor)
        self.assertIn("lane->lz4_workmem = kvmalloc(LZ4_MEM_COMPRESS", ctor)

        self.assertIn(
            "swapz_preparation_claim_slot(&ctx->submitter_lane_free_mask)",
            claim)
        self.assertIn(
            "swapz_preparation_claim_slot(&ctx->preparation_free_mask)", claim)
        self.assertIn("refcount_set(&prepared->refs, 1)", claim)
        self.assertIn(
            "atomic_set(&entry->preparation_submitter_active, 1)", claim)
        # ID169: an active lower WRITE leaves preparation to the bounded
        # producer before any lane, slot or ownership state is touched.
        guard = claim.index("atomic_read(&ctx->lower_write_active)")
        self.assertLess(guard, claim.index("return -1;"))
        self.assertLess(guard, claim.index(
            "swapz_preparation_claim_slot(&ctx->submitter_lane_free_mask)"))
        self.assertLess(guard, claim.index("ctx->submitter_preparation_claims++"))
        for allocation in ("kmalloc(", "kzalloc(", "vzalloc(", "kvmalloc(",
                           "kvcalloc(", "mempool_alloc("):
            self.assertNotIn(allocation, claim)
            self.assertNotIn(allocation, submitter)
            self.assertNotIn(allocation, payload)

        self.assertLess(
            mapper.index("list_add_tail(&entry->list, &ctx->incoming)"),
            mapper.index("swapz_claim_submitter_preparation_locked(ctx, entry)"))
        self.assertRegex(
            mapper,
            r"if \(in_task\(\) && !irqs_disabled_flags\(flags\) &&\s*"
            r"!\(bio->bi_opf & \(REQ_PREFLUSH \| REQ_FUA\)\)\)")
        self.assertIn("if (submitter_lane < 0)", mapper)
        self.assertIn("swapz_submitter_prepare_entry(ctx, entry", mapper)
        self.assertLess(
            mapper.index("list_add_tail(&entry->list, &ctx->incoming)"),
            mapper.rindex("swapz_submitter_prepare_entry(ctx, entry"))
        # A submitter-owned descriptor must not wake the CPU-bound owner at
        # admission: that pass would only defer on the still-active head. The
        # admission wake chain is skipped and the submitter wakes after release.
        self.assertIn("if (submitter_lane >= 0) {", mapper,
                      "submitter-owned admission must skip the owner wake")
        skip_wake = mapper.index("if (submitter_lane >= 0) {")
        self.assertLess(skip_wake, mapper.index(
            "mod_delayed_work(ctx->workqueue, &ctx->worker, 0)"))
        self.assertLess(skip_wake, mapper.index(
            "queue_delayed_work(ctx->workqueue, &ctx->worker, 0)"))
        self.assertLess(skip_wake, mapper.index(
            "spin_unlock_irqrestore(&ctx->queue_lock, flags);\n"
            "\tif (ordered_owned && !submitter_dispatch)"))

        active_gate = re.search(
            r"atomic_read_acquire\(\s*&entry->preparation_submitter_active\s*\)",
            ordered)
        self.assertIsNotNone(active_gate)
        self.assertLess(
            active_gate.start(), ordered.index("swapz_process(ctx, entry->bio)"))
        self.assertIn("list_splice_init(&local, &ctx->incoming)", ordered)
        self.assertIn("ctx->submitter_owner_deferrals++", ordered)

        self.assertIn("complete_all(&entry->preparation_snapshot_ready)",
                      payload)
        self.assertIn("prepared->length = swapz_compress_prepared_page(", payload)
        self.assertIn("swapz_preparation_publish_codec_result(", payload)
        self.assertNotIn("preparation_submitter_active", payload)
        self.assertNotIn("_delayed_work(", payload)
        self.assertNotIn("swapz_preparation_release_slot(", payload)
        release_call = (
            "atomic_set_release(&entry->preparation_submitter_active, 0)")
        self.assertIn(release_call, submitter)
        self.assertLess(
            submitter.index("swapz_submitter_prepare_payload(ctx, entry,"),
            submitter.index(release_call))
        release = submitter.index(release_call) + len(release_call)
        self.assertNotIn("entry->", submitter[release:])
        self.assertNotIn("prepared->", submitter[release:])
        after_release = submitter[release:]
        # The owner wake follows the release, mirrors swapz_map()'s retained
        # policy, and the drain-visible active count is the final ctx access.
        self.assertIn("if (ctx->retain_ms)", after_release)
        self.assertIn("mod_delayed_work(ctx->workqueue, &ctx->worker, 0)",
                      after_release)
        self.assertIn("queue_delayed_work(ctx->workqueue, &ctx->worker, 0)",
                      after_release)
        # The active count is left while the lane is still held, so its peak
        # can never exceed the lane count (io-replay rejects active_max >
        # lanes); returning the lane is the final ctx access.
        active_dec = "atomic_dec(&ctx->submitter_preparation_active)"
        lane_release = ("swapz_preparation_release_slot("
                        "&ctx->submitter_lane_free_mask, lane_slot)")
        self.assertNotIn(active_dec, submitter[:release])
        self.assertLess(after_release.rindex("_delayed_work(ctx->workqueue"),
                        after_release.index(active_dec))
        self.assertLess(after_release.index(active_dec),
                        after_release.index(lane_release))
        self.assertEqual(after_release[after_release.index(lane_release):]
                         .strip().rstrip("}").strip(), lane_release + ";")
        # Drain waits for every submitter tail before any queue is drained.
        lane_wait = drain.index(
            "atomic64_read_acquire(&ctx->submitter_lane_free_mask)")
        self.assertIn("schedule_timeout_uninterruptible(1)", drain)
        self.assertLess(lane_wait, drain.index(
            "mod_delayed_work(ctx->workqueue, &ctx->worker, 0)"))
        self.assertLess(lane_wait, drain.index("drain_workqueue("))
        for forbidden in ("swapz_complete(", "swapz_finish(", "swapz_stage(",
                          "swapz_flush_window(", "dm_io(", "bio_endio(",
                          "swapz_engine_write_window"):
            self.assertNotIn(forbidden, submitter)
            self.assertNotIn(forbidden, payload)

        self.assertIn("ctx->submitter_lane_free_mask", drain)
        self.assertIn("ctx->submitter_lane_full_mask", drain)
        self.assertIn("atomic_read(&ctx->submitter_preparation_active)", drain)
        self.assertIn("kvfree(ctx->submitter_lanes[prep_lane].lz4_workmem)",
                      freeing)
        for field in (
                "submitter_prepare", "submitter_prepare_lanes",
                "submitter_prepare_claims", "submitter_prepare_lane_misses",
                "submitter_prepare_page_misses", "submitter_prepare_active",
                "submitter_prepare_active_max", "submitter_owner_deferrals",
                "submitter_prepare_pages", "submitter_prepare_wall_ns",
                "submitter_prepare_cpu_ns", "submitter_lz4_wall_ns",
                "submitter_copy_wall_ns", "submitter_copy_bytes",
                "submitter_crc_wall_ns", "submitter_dispatches",
                "submitter_dispatch_declines"):
            self.assertRegex(status, rf"{field}=%[ul]+")
            self.assertIn(f'"{field}"', replay)
            self.assertIn(f'"{field}"', reporter)

    def test_idle_lane_submitter_dispatch_never_waits_inside_map(self):
        """ID175: a submitter may own the ordered domain only I/O-wait-free."""
        mapper = body("swapz_map")
        dispatch = body("swapz_submitter_dispatch")
        flush = body("swapz_flush_window")
        policy = (ROOT / "src/kernel/window-policy.h").read_text()
        authority = (ROOT / "src/kernel/authority.c").read_text()
        fits = authority[authority.index("int swapz_open_segment_fits("):
                         authority.index("int swapz_stage(")]

        # Mapper: never sleeps for ownership; a trylock precedes queue_lock and
        # every non-dispatch or closed-admission path releases it.
        self.assertIn("mutex_trylock(&ctx->ordered_owner)", mapper)
        self.assertNotIn("mutex_lock(&ctx->ordered_owner)", mapper)
        self.assertLess(mapper.index("mutex_trylock(&ctx->ordered_owner)"),
                        mapper.index("spin_lock_irqsave(&ctx->queue_lock, flags);"))
        hint = mapper[mapper.index("ID175 hint"):
                      mapper.index("mutex_trylock(&ctx->ordered_owner)")]
        for gate in ("in_task()", "!irqs_disabled()", "REQ_NOWAIT",
                     "REQ_PREFLUSH | REQ_FUA", "ctx->submitter_prepare",
                     "ctx->retain_ms",
                     "READ_ONCE(ctx->singleton_fast_close)",
                     "!atomic_read(&ctx->lower_write_active)"):
            self.assertIn(gate, hint)
        closed = mapper[mapper.index("if (!ctx->accepting) {"):]
        closed = closed[:closed.index("}")]
        self.assertIn("mutex_unlock(&ctx->ordered_owner);", closed)
        unlink = mapper[mapper.index("if (submitter_lane >= 0 && ordered_owned &&"):]
        unlink = unlink[:unlink.index("}")]
        for gate in ("list_is_singular(&ctx->incoming)",
                     "list_empty(&ctx->preparation_incoming)",
                     "!ctx->preparation_queued", "list_del_init(&entry->list);"):
            self.assertIn(gate, unlink)
        tail = mapper[mapper.rindex("spin_unlock_irqrestore(&ctx->queue_lock, flags);"):]
        self.assertLess(tail.index("if (ordered_owned && !submitter_dispatch)"),
                        tail.index("swapz_submitter_dispatch(ctx, entry"))
        self.assertIn("mutex_unlock(&ctx->ordered_owner);", tail)

        # Dispatch: the payload is prepared before eligibility is re-proved
        # under the owner mutex and queue_lock; every proof is explicit.
        self.assertLess(dispatch.index("swapz_submitter_prepare_payload(ctx, entry,"),
                        dispatch.index("spin_lock_irqsave(&ctx->queue_lock, flags);"))
        for proof in ("swapz_window_submitter_dispatch_ready(",
                      "swapz_open_segment_fits(&ctx->authority, SWAPZ_MAX_BLOCKS)",
                      "!prepared->zero", "SWAPZ_PREPARATION_READY_RAW",
                      "ctx->engine.bulk_enabled",
                      "!ctx->engine.verify_after_write",
                      "!atomic_read(&ctx->lower_write_active)",
                      "swapz_has_inflight(ctx)", "ctx->accepting",
                      "!READ_ONCE(ctx->failed)"):
            self.assertIn(proof, dispatch)
        self.assertIn("list_add(&entry->list, &ctx->incoming);", dispatch)
        self.assertNotIn("list_add_tail(&entry->list", dispatch)
        active = dispatch.index("ctx->submitter_dispatch_active = true;")
        self.assertLess(active, dispatch.index("swapz_flush_window(ctx);"))
        self.assertLess(dispatch.index("swapz_flush_window(ctx);"),
                        dispatch.index("ctx->submitter_dispatch_active = false;"))
        self.assertLess(dispatch.index("swapz_process(ctx, bio);"), active)
        self.assertLess(dispatch.rindex("mutex_unlock(&ctx->ordered_owner);"),
                        dispatch.index("atomic_dec(&ctx->submitter_preparation_active)"))
        lane_release = ("swapz_preparation_release_slot("
                        "&ctx->submitter_lane_free_mask, lane_slot);")
        self.assertEqual(dispatch[dispatch.index(lane_release):]
                         .strip().rstrip("}").strip(), lane_release)
        declined = dispatch[dispatch.index("ctx->submitter_dispatch_declines++"):]
        self.assertLess(declined.index("mutex_unlock(&ctx->ordered_owner);"),
                        declined.index(
                            "atomic_set_release(&entry->preparation_submitter_active, 0)"))
        for forbidden in ("wait_for_completion", "swapz_issue_flush",
                          "swapz_gc_compact_one", "swapz_finalize",
                          "mutex_lock(", "msleep", "schedule", "swapz_raw_write",
                          "swapz_trim_when_quiet", "blkdev_issue_discard"):
            self.assertNotIn(forbidden, dispatch)

        # Flush: dispatch detaches, records its marker and never falls back to
        # the synchronous loop or GC retry from ->map.
        detach = flush[flush.index("async_detach_ready ="):]
        detach = detach[:detach.index(";")]
        self.assertIn("ctx->submitter_dispatch_active", detach)
        self.assertIn("inflight->submitter_dispatched =\n"
                      "\t\t\t\t\tctx->submitter_dispatch_active;", flush)
        guard = flush.index(
            "if (ctx->submitter_dispatch_active && !async_submitted && !error)")
        self.assertLess(guard, flush.index("while (!async_submitted && committed < count)"))
        self.assertIn("error = -EUCLEAN;", flush[guard:guard + 200])

        # Policy and placement proofs stay pure and read-only.
        ready = policy[policy.index("swapz_window_submitter_dispatch_ready("):]
        ready = ready[:ready.index("}")]
        for term in ("retain_ms", "singleton_fast_close", "!single_tail_deferred",
                     "!pending_tail_sample", "!batch_count",
                     "!lower_write_inflight", "!queued_followers"):
            self.assertIn(term, ready)
        for term in ("a->in_flight", "a->batch_pending", "a->gc_allocation",
                     "a->open_segment", "SWAPZ_SEGMENT_BLOCKS"):
            self.assertIn(term, fits)
        for mutation in ("a->next_block =", "swapz_pick_dead_segment",
                         "dead_segment_recycle", "++", "+="):
            self.assertNotIn(mutation, fits)
        self.assertIn("mutex_init(&ctx->ordered_owner);", body("swapz_ctr"))


class CapacityMemoryAccountingContracts(unittest.TestCase):
    """Audit *current* capacity-sized constructor sites without allocation.

    Compiled-type/admission checks also run in mapping/authority.c. This
    independent source inventory detects an added, resized or leaked index
    rather than continuing to report an obsolete fixed 740 MiB estimate.
    """

    INDEXES = {
        # The map itself grows with use, in chunks from swapz_map_cache.
        "map_chunks": ("map_chunks", "struct swapz_map_chunk *", 8),
        "map_chunk_generations": ("map_chunks", "swapz_u32", 4),
        "live_records": ("physical", "swapz_u16", 2),
        "extent_classes": ("physical", "swapz_u8", 1),
        "extent_sequence_delta": ("physical", "swapz_u8", 1),
        "gc_scores": ("ctx->segment_count", "swapz_u32", 4),
        "gc_io_scores": ("ctx->segment_count", "swapz_u32", 4),
        "gc_min_live_blocks": ("ctx->segment_count", "swapz_u16", 2),
        "gc_segment_evictions": ("ctx->segment_count", "swapz_u32", 4),
        "segment_mapped_pages": ("ctx->segment_count", "swapz_u32", 4),
        "segment_program_counts": ("ctx->segment_count", "swapz_u32", 4),
        "segment_first_page": ("ctx->segment_count", "swapz_u32", 4),
        "segment_last_page": ("ctx->segment_count", "swapz_u32", 4),
        "segment_sequence_base": ("ctx->segment_count", "swapz_u32", 4),
        "segment_trimmed": ("ctx->segment_count", "swapz_u8", 1),
        "segment_roles": ("ctx->segment_count", "swapz_u8", 1),
        "segment_proven_dead": ("ctx->segment_count", "swapz_u8", 1),
    }

    INDEX_ORDER = (
        "gc_scores", "gc_io_scores", "gc_min_live_blocks",
        "gc_segment_evictions", "segment_mapped_pages",
        "segment_program_counts", "segment_first_page", "segment_last_page",
        "segment_trimmed", "segment_roles", "segment_proven_dead",
        "map_chunks", "map_chunk_generations", "live_records",
        "extent_classes",
        "extent_sequence_delta", "segment_sequence_base",
    )

    FIXED_ALLOCATIONS = (
        ("ctx", "kzalloc"),
        ("ctx->batch_bytes", "vzalloc"),
        ("ctx->gc_bytes_store", "vzalloc"),
        ("ctx->input_page", "vzalloc"),
        ("ctx->predictor_page", "kvmalloc"),
        ("ctx->delta64_candidate_page", "kvmalloc"),
        ("ctx->read_page", "vzalloc"),
        ("ctx->read_compressed", "vzalloc"),
        ("ctx->engine.write_scratch", "vzalloc"),
        ("ctx->engine.read_scratch", "vzalloc"),
        ("ctx->engine.read_metadata_cache", "vzalloc"),
        ("ctx->engine.read_extent_cache", "vzalloc"),
        ("ctx->read_slots", "kvcalloc"),
        ("ctx->read_pages_store", "vzalloc"),
        ("ctx->read_coalesce_scratch", "vzalloc"),
        ("ctx->readahead.pages", "kvcalloc"),
        ("ctx->engine.bulk_scratch", "vzalloc"),
        ("ctx->engine.bulk_txs", "kvcalloc"),
        ("ctx->lz4_workmem", "kvmalloc"),
        ("slot->engine.read_scratch", "vzalloc"),
        ("slot->read_compressed", "vzalloc"),
        ("slot->predictor_page", "kvmalloc"),
        ("ctx->preparation_pages", "vzalloc"),
        ("ctx->preparation_lanes", "kcalloc"),
        ("ctx->submitter_lanes", "kvcalloc"),
        ("lane->predictor_page", "kvmalloc"),
        ("lane->predictor_page", "kvmalloc"),
        ("lane->delta64_candidate_page", "kvmalloc"),
        ("lane->delta64_candidate_page", "kvmalloc"),
        ("lane->lz4_workmem", "kvmalloc"),
        ("lane->lz4_workmem", "kvmalloc"),
    )

    DIRECT_FREES = (
        ("ctx->preparation_lanes[prep_lane].predictor_page", "kvfree"),
        ("ctx->preparation_lanes[prep_lane].delta64_candidate_page", "kvfree"),
        ("ctx->preparation_lanes[prep_lane].lz4_workmem", "kvfree"),
        ("ctx->preparation_lanes", "kfree"),
        ("ctx->submitter_lanes[prep_lane].predictor_page", "kvfree"),
        ("ctx->submitter_lanes[prep_lane].delta64_candidate_page", "kvfree"),
        ("ctx->submitter_lanes[prep_lane].lz4_workmem", "kvfree"),
        ("ctx->submitter_lanes", "kvfree"),
        ("ctx->preparation_pages", "vfree"),
        ("ctx->map_chunks", "kvfree"),
        ("ctx->map_chunk_generations", "kvfree"),
        ("ctx->live_records", "kvfree"),
        ("ctx->extent_classes", "kvfree"),
        ("ctx->extent_sequence_delta", "kvfree"),
        ("ctx->segment_sequence_base", "kvfree"),
        # Sparse Linux swap layout is allocated by the header validator,
        # outside the 48 directly inventoried constructor allocations.
        ("ctx->segment_backing_pages", "kvfree"),
        ("ctx->batch_bytes", "vfree"),
        ("ctx->gc_bytes_store", "vfree"),
        ("ctx->gc_scores", "kvfree"),
        ("ctx->gc_io_scores", "kvfree"),
        ("ctx->gc_min_live_blocks", "kvfree"),
        ("ctx->gc_segment_evictions", "kvfree"),
        ("ctx->segment_mapped_pages", "kvfree"),
        ("ctx->segment_program_counts", "kvfree"),
        ("ctx->segment_first_page", "kvfree"),
        ("ctx->segment_last_page", "kvfree"),
        ("ctx->segment_trimmed", "kvfree"),
        ("ctx->segment_roles", "kvfree"),
        ("ctx->segment_proven_dead", "kvfree"),
        ("ctx->input_page", "vfree"),
        ("ctx->predictor_page", "kvfree"),
        ("ctx->delta64_candidate_page", "kvfree"),
        ("ctx->read_page", "vfree"),
        ("ctx->read_compressed", "vfree"),
        ("ctx->engine.write_scratch", "vfree"),
        ("ctx->engine.read_scratch", "vfree"),
        ("ctx->engine.read_metadata_cache", "vfree"),
        ("ctx->engine.read_extent_cache", "vfree"),
        ("ctx->read_pages_store", "vfree"),
        ("ctx->read_coalesce_scratch", "vfree"),
        ("ctx->readahead.pages", "kvfree"),
        ("ctx->read_slots[slot].engine.read_scratch", "vfree"),
        ("ctx->read_slots[slot].read_compressed", "vfree"),
        ("ctx->read_slots[slot].predictor_page", "kvfree"),
        ("ctx->read_slots", "kvfree"),
        ("ctx->engine.bulk_scratch", "vfree"),
        ("ctx->engine.bulk_txs", "kvfree"),
        ("ctx->lz4_workmem", "kvfree"),
        ("ctx", "kfree"),
    )

    @staticmethod
    def allocation_inventory(constructor):
        # Require exactly one overflow-safe capacity allocation per index.
        # Initialization ownership is audited separately below.
        pattern = re.compile(
            r"ctx->([a-z_]+)\s*=\s*(?:kvcalloc|kvmalloc_array)\(\s*"
            r"(map_chunks|physical|ctx->segment_count)\s*,\s*"
            r"sizeof\(\*ctx->\1\)\s*,\s*GFP_KERNEL\s*\)", re.S)
        return [(match.group(1), match.group(2), match.start())
                for match in pattern.finditer(constructor)]

    def audit_constructor(self, constructor):
        inventory = self.allocation_inventory(constructor)
        observed = {name: scale for name, scale, _ in inventory}
        self.assertEqual(len(inventory), len(self.INDEXES),
                         "capacity index site added, removed or malformed")
        self.assertEqual(set(observed), set(self.INDEXES))
        self.assertEqual(
            tuple(name for name, _, _ in inventory), self.INDEX_ORDER,
            "constructor capacity-index allocation order changed")
        for name, (scale, _, _) in self.INDEXES.items():
            self.assertEqual(observed[name], scale)

        # Every explicit capacity-scaled allocation follows deterministic
        # geometry rejection. Match the whole allocation expression so a
        # wrapper/cast or a different kernel allocation API cannot evade the
        # preflight-order contract.
        preflight = constructor.index("swapz_authority_validate_geometry(")
        self.assertLess(preflight, min(position for _, _, position in inventory))
        direct_allocator = re.compile(
            r"\b(?:kcalloc|kzalloc|kmalloc|kmalloc_array|kvmalloc|"
            r"kvmalloc_array|kvcalloc|kvzalloc|vmalloc|vzalloc)\s*"
            r"\((?P<args>[^;]*)\);", re.S)
        preflight_allocations = list(
            direct_allocator.finditer(constructor[:preflight]))
        self.assertEqual(
            len(preflight_allocations), 1,
            "new direct allocation appeared before geometry rejection")
        self.assertRegex(
            preflight_allocations[0].group(0),
            r"kzalloc\(sizeof\(\*ctx\),\s*GFP_KERNEL\)",
            "only the small target context may be directly allocated "
            "before geometry rejection")
        for allocation in preflight_allocations:
            self.assertNotRegex(
                allocation.group("args"),
                r"\b(?:logical|physical|segment_count|map_chunks)\b",
                "capacity-scaled allocation appeared before geometry rejection")
        self.assertIn("goto fail;", constructor[preflight:])
        self.assertLess(constructor.index("swapz_authority_validate_geometry("),
                        constructor.index("error = swapz_authority_init_chunked("))
        self.assertIn("swapz_free(ctx);", constructor)

    def test_exact_allocations_widths_frees_and_rejection_order(self):
        constructor = body("swapz_ctr")
        destruction = body("swapz_free")
        self.audit_constructor(constructor)
        target_struct = DM.split("struct swapz_dm {", 1)[1].split("\n};", 1)[0]
        for name, (_, element_type, _) in self.INDEXES.items():
            self.assertRegex(
                target_struct, re.escape(element_type) +
                r"\s*\*\s*" + re.escape(name) + r"\s*;")
            self.assertEqual(
                len(re.findall(r"\bkvfree\(ctx->" + name + r"\);",
                               destruction)), 1, "missing/duplicate index free")
        self.assertIn("_Static_assert(sizeof(struct swapz_map) == 20",
                      (ROOT / "src/kernel/authority.h").read_text())
        authority = source_body(
            "swapz_authority_validate_candidate", AUTH)
        self.assertIn("sizeof(struct swapz_map)", authority)
        self.assertIn("sizeof(swapz_u16)", authority)
        self.assertIn("(size_t)-1", authority)

    def test_all_constructor_allocations_and_frees_are_inventoried(self):
        constructor = body("swapz_ctr")
        destruction = body("swapz_free")
        allocation_pattern = re.compile(
            r"([A-Za-z0-9_>.\-\[\]]+)\s*=\s*"
            r"(kzalloc|kcalloc|kmalloc|kmalloc_array|kvmalloc|"
            r"kvmalloc_array|kvcalloc|kvzalloc|vmalloc|vzalloc)\s*\(")
        observed_allocations = Counter(
            allocation_pattern.findall(constructor))
        expected_allocations = Counter(self.FIXED_ALLOCATIONS)
        # Authority-owned initializers cover these 15 unzeroed arrays.
        # The two remaining sidecars still require allocator zeroing.
        expected_allocations.update(
            (f"ctx->{name}",
             "kvcalloc" if name in ("gc_segment_evictions", "segment_trimmed")
             else "kvmalloc_array") for name in self.INDEX_ORDER)
        self.assertEqual(
            observed_allocations, expected_allocations,
            "constructor direct allocation inventory changed; update the "
            "capacity/RAM accounting before accepting the change")
        self.assertEqual(sum(observed_allocations.values()), 48)
        direct_allocator_calls = re.findall(
            r"\b(?:kzalloc|kcalloc|kmalloc|kmalloc_array|kvmalloc|"
            r"kvmalloc_array|kvcalloc|kvzalloc|vmalloc|vzalloc)\s*\(",
            constructor)
        self.assertEqual(
            len(direct_allocator_calls), 48,
            "constructor contains an unaccounted direct allocator call")

        # Sparse backing translation is allocated by the header-layout
        # helper, outside the constructor's direct allocation inventory.
        layout = body("swapz_configure_linux_swap_layout")
        helper_allocations = Counter(allocation_pattern.findall(layout))
        self.assertEqual(helper_allocations, Counter({
            ("ctx->segment_backing_pages", "kvcalloc"): 1,
        }))

        free_pattern = re.compile(
            r"\b(kfree|kvfree|vfree)\s*\(\s*"
            r"([A-Za-z0-9_>.\-\[\]]+)\s*\)")
        observed_frees = Counter(
            (expression, allocator)
            for allocator, expression in free_pattern.findall(destruction))
        self.assertEqual(observed_frees, Counter(self.DIRECT_FREES))
        self.assertEqual(sum(observed_frees.values()),
                         sum(observed_allocations.values()) +
                         sum(helper_allocations.values()))
        self.assertEqual(sum(observed_frees.values()), 49)

        # Allocation families outside the inventoried direct heap/vmalloc set
        # must not appear silently; each would need explicit accounting first.
        self.assertNotRegex(
            constructor,
            r"\b(?:alloc_page|alloc_pages|__get_free_pages|"
            r"kmem_cache_alloc|mempool_alloc|krealloc|kvrealloc|"
            r"vmalloc_user)\s*\(")
        self.assertEqual(constructor.count("alloc_workqueue("), 2)
        self.assertEqual(destruction.count("destroy_workqueue("), 2)
        self.assertEqual(constructor.count("dm_io_client_create()"), 1)
        self.assertEqual(destruction.count("dm_io_client_destroy("), 1)
        self.assertEqual(constructor.count("dm_get_device("), 1)
        self.assertEqual(destruction.count("dm_put_device("), 1)

    def test_authority_indexes_skip_only_redundant_zero_initialization(self):
        constructor = body("swapz_ctr")
        authority_initialized = (
            "map_chunks", "map_chunk_generations", "live_records",
            "extent_classes",
            "extent_sequence_delta", "segment_sequence_base",
            "segment_roles", "segment_mapped_pages",
            "segment_program_counts", "segment_first_page",
            "segment_last_page", "gc_scores", "gc_io_scores",
            "gc_min_live_blocks",
        )
        for name in authority_initialized:
            self.assertRegex(
                constructor,
                rf"ctx->{name}\s*=\s*kvmalloc_array\(",
                f"{name} must avoid redundant allocator zeroing")
            self.assertNotRegex(
                constructor,
                rf"ctx->{name}\s*=\s*kvcalloc\(")

        # These sidecars are consumed directly and have no authority-owned
        # full initializer, so they retain zero-allocation semantics.
        for name in ("gc_segment_evictions", "segment_trimmed"):
            self.assertRegex(
                constructor,
                rf"ctx->{name}\s*=\s*kvcalloc\(")

        self.assertIn(
            "memset(maps, 0, (size_t)logical_pages * sizeof(*maps));",
            AUTH)
        self.assertRegex(
            AUTH,
            r"memset\(live_records,\s*0,\s*"
            r"\(size_t\)physical_blocks\s*\*\s*"
            r"sizeof\(\*live_records\)\);")
        self.assertRegex(
            AUTH,
            r"memset\(extent_classes,\s*0,\s*"
            r"\(size_t\)physical_blocks\s*\*\s*"
            r"sizeof\(\*extent_classes\)\);")
        self.assertIn("memset(sequence_delta, 0,", AUTH)
        self.assertIn("memset(segment_sequence_base, 0,", AUTH)
        self.assertIn("roles[i] = i < foreground ? 1 : 0;", AUTH)
        self.assertIn("memset(counts, 0, (size_t)count * sizeof(*counts));",
                      AUTH)
        self.assertIn("memset(first_page, 0xff,", AUTH)
        self.assertIn("memset(last_page, 0xff,", AUTH)
        self.assertIn("memset(chunks, 0, count * sizeof(*chunks));", AUTH)
        self.assertIn(
            "memset(generations, 0, count * sizeof(*generations));", AUTH)
        # Chunks come uninitialized from the cache.
        ensure = source_body("swapz_map_chunk_ensure", AUTH)
        for line in ("memset(chunk->maps, 0,", "memset(chunk->prev, 0xff,",
                     "memset(chunk->next, 0xff,", "chunk->mapped = 0;"):
            self.assertLess(ensure.index(line),
                            ensure.index("a->map_chunks[index] = chunk;"))
        self.assertIn("memset(live_bytes, 0,", AUTH)
        self.assertIn("memset(io_cost, 0,", AUTH)
        self.assertIn("memset(min_live_blocks, 0,", AUTH)

    def test_new_or_early_index_allocation_fails_source_audit(self):
        constructor = body("swapz_ctr")
        guard = constructor.index("swapz_authority_validate_geometry(")
        injected = (constructor[:guard] +
                    "ctx->map_chunks = kvcalloc(map_chunks, "
                    "sizeof(*ctx->map_chunks), GFP_KERNEL);\n" +
                    constructor[guard:])
        with self.assertRaises(AssertionError):
            self.audit_constructor(injected)
        injected = constructor.replace(
            "ctx->map_chunks = kvmalloc_array(map_chunks,",
            "ctx->map_chunks = kvmalloc_array(physical,")
        self.assertNotEqual(injected, constructor)
        with self.assertRaises(AssertionError):
            self.audit_constructor(injected)
        injected = (
            constructor[:guard] +
            "ctx->map_chunks = kvmalloc_array((size_t)map_chunks, "
            "sizeof(*ctx->map_chunks), GFP_KERNEL);\n" +
            constructor[guard:])
        with self.assertRaises(AssertionError):
            self.audit_constructor(injected)
        injected = (
            constructor[:guard] +
            "ctx->batch_bytes = vzalloc((size_t)logical * 4096U);\n" +
            constructor[guard:])
        with self.assertRaises(AssertionError):
            self.audit_constructor(injected)
        injected = (
            constructor[:guard] +
            "ctx->batch_bytes = kmalloc(4096U, GFP_KERNEL);\n" +
            constructor[guard:])
        with self.assertRaises(AssertionError):
            self.audit_constructor(injected)

    def audit_partial_constructor_ownership(self, constructor, destruction):
        """Bounded source fault-site audit, not a loaded kernel allocation test.

        Each of the 49 direct allocation attempts must have an -ENOMEM path;
        partially built slots and worker lanes must remain zero-initialized
        until their buffers exist. Only the final admitted constructor may
        enable BIO acceptance. Loaded null_blk injection remains mandatory.
        """
        self.audit_constructor(constructor)
        index_end = max(
            offset for _, _, offset in self.allocation_inventory(constructor))
        index_guard = constructor[
            index_end:constructor.index(
                "error = swapz_authority_init_chunked(")]
        for name in self.INDEXES:
            self.assertEqual(
                len(re.findall(r"!ctx->" + re.escape(name) + r"\b",
                               index_guard)), 1,
                f"{name} is not checked before authority initialization")
        self.assertRegex(index_guard, r"error\s*=\s*-ENOMEM;\s*goto fail;")

        core_start = constructor.index("ctx->batch_bytes = vzalloc(")
        core_end = constructor.index(
            "SWAPZ_CONSTRUCTOR_FAIL_AFTER_CORE_SCRATCH", core_start)
        core = constructor[core_start:core_end]
        read_start = constructor.index(
            "for (read_slot = 0; ctx->read_grouping_enabled", core_end)
        read_end = constructor.index(
            "SWAPZ_CONSTRUCTOR_FAIL_AFTER_READ_SLOTS", read_start)
        read_slots = constructor[read_start:read_end]
        preparation_start = constructor.index(
            "if (ctx->async_prepare) {", read_end)
        preparation_end = constructor.index(
            "SWAPZ_CONSTRUCTOR_FAIL_AFTER_PREPARATION_SCRATCH",
            preparation_start)
        preparation = constructor[preparation_start:preparation_end]

        # Audit all fixed heap sites, including the optional delta64 scratch
        # and the per-slot/per-lane partial failures, not just the 18 indexes.
        for expression, _ in self.FIXED_ALLOCATIONS:
            if expression == "ctx":
                self.assertRegex(
                    constructor[:constructor.index("ti->private = ctx;")],
                    r"if \(!ctx\)\s*return -ENOMEM;")
                continue
            if expression.startswith("slot->"):
                scope = read_slots
            elif expression.startswith("lane->"):
                scope = preparation
            elif expression in (
                    "ctx->preparation_pages", "ctx->preparation_lanes",
                    "ctx->submitter_lanes"):
                scope = preparation
            else:
                scope = core
            self.assertIn("!" + expression, scope,
                          f"missing partial-allocation guard: {expression}")
        self.assertRegex(read_slots, r"error\s*=\s*-ENOMEM;\s*goto fail;")
        self.assertRegex(preparation, r"error\s*=\s*-ENOMEM;\s*goto fail;")
        self.assertEqual(
            len(re.findall(r"!lane->predictor_page\b", preparation)), 2)
        self.assertEqual(
            len(re.findall(r"!lane->delta64_candidate_page\b", preparation)),
            2)
        self.assertEqual(
            len(re.findall(r"!lane->lz4_workmem\b", preparation)), 2)

        # The constructor may INIT work items, but must never queue a worker
        # before DM publishes a successfully constructed target.
        self.assertNotRegex(
            constructor,
            r"\b(?:queue_work|queue_delayed_work|mod_delayed_work|"
            r"kthread_run|schedule_work)\s*\(")
        self.assertLess(
            constructor.index("INIT_DELAYED_WORK(&ctx->worker"),
            constructor.index("dm_get_device("))
        self.assertLess(
            constructor.index("hrtimer_init(&ctx->retention_timer"),
            constructor.index("dm_get_device("))
        first_failure = constructor.index("goto fail;")
        for initialized_before_failure in (
                "INIT_DELAYED_WORK(&ctx->worker",
                "INIT_WORK(&ctx->completion_work",
                "hrtimer_setup(&ctx->retention_timer",
                "hrtimer_init(&ctx->retention_timer"):
            self.assertLess(
                constructor.index(initialized_before_failure), first_failure,
                f"{initialized_before_failure} must precede cleanup")
        for count_assignment in (
                "ctx->preparation_worker_count =",
                "ctx->submitter_lane_count ="):
            self.assertLess(
                constructor.index(count_assignment), first_failure,
                f"{count_assignment} must precede partial-lane cleanup")
        self.assertLess(
            constructor.index("INIT_WORK(&lane->work", preparation_start),
            constructor.index(
                "ctx->preparation_workqueue = alloc_workqueue(",
                preparation_start))
        self.assertRegex(
            preparation,
            r"ctx->preparation_lanes\s*=\s*kcalloc\(")
        self.assertRegex(
            preparation,
            r"ctx->submitter_lanes\s*=\s*\n?\s*kvcalloc\(")
        self.assertLess(
            constructor.index("ctx->preparation_lanes = kcalloc("),
            constructor.index("for (prep_lane = 0; prep_lane < "
                              "ctx->preparation_worker_count"))
        self.assertLess(
            constructor.index("if (!ctx->preparation_pages ||"),
            constructor.index("for (prep_lane = 0; prep_lane < "
                              "ctx->preparation_worker_count"))
        preparation_workqueue_allocation = constructor.index(
            "ctx->preparation_workqueue = alloc_workqueue(")
        preparation_workqueue_fault = constructor.index(
            "SWAPZ_CONSTRUCTOR_FAIL_AFTER_PREPARATION_WORKQUEUE",
            preparation_workqueue_allocation)
        self.assertLess(preparation_workqueue_allocation,
                        preparation_workqueue_fault)

        # All eight post-acquisition fault injections explicitly return
        # ENOMEM via the common idempotent cleanup, never by falling through.
        for stage in (
                "BACKING", "IO_CLIENT", "AUTHORITY", "CORE_SCRATCH",
                "READ_SLOTS", "WORKQUEUE", "PREPARATION_SCRATCH",
                "PREPARATION_WORKQUEUE"):
            marker = constructor.rindex("SWAPZ_CONSTRUCTOR_FAIL_AFTER_" + stage)
            self.assertRegex(
                constructor[marker:marker + 180],
                r"\)\)\s*\{\s*error = -ENOMEM;\s*goto fail;\s*\}")

        private_assignments = re.findall(
            r"ti->private\s*=\s*([^;]+);", constructor)
        self.assertEqual(private_assignments, ["ctx", "NULL"])
        acquired_context = constructor[
            constructor.index("ti->private = ctx;"):]
        self.assertEqual(
            re.findall(r"\breturn\s+([^;]+);", acquired_context),
            ["0", "error"],
            "post-acquisition returns must not bypass common cleanup")
        self.assertEqual(
            set(re.findall(
                r"\bgoto\s+([A-Za-z_][A-Za-z0-9_]*)\s*;",
                acquired_context)),
            {"fail"},
            "post-acquisition failures must converge on the common unwind")
        accepting_writes = list(re.finditer(
            r"(?:WRITE_ONCE\(\s*ctx->accepting\s*,\s*([^\)]+)\)|"
            r"ctx->accepting\s*=\s*([^;]+);)",
            constructor))
        self.assertEqual(
            len(accepting_writes), 1,
            "constructor must write acceptance exactly once")
        accepting_value = next(
            group.strip() for group in accepting_writes[0].groups()
            if group is not None)
        self.assertEqual(
            accepting_value, "true",
            "constructor acceptance may become true only at final publication")
        success = accepting_writes[0].start()
        self.assertLess(constructor.index("dm_set_target_max_io_len("),
                        success)
        self.assertLess(
            constructor.rindex(
                "SWAPZ_CONSTRUCTOR_FAIL_AFTER_PREPARATION_WORKQUEUE"),
            success)
        self.assertLess(success, constructor.rindex("return 0;"))
        self.assertRegex(
            constructor[constructor.rindex("fail:"):],
            r"fail:\s*swapz_free\(ctx\);\s*ti->private = NULL;\s*return error;")
        self.assertLess(constructor.index("ti->private = ctx;"),
                        constructor.index("dm_get_device("))

        # Resource dependencies determine teardown order: cancel/drain both
        # workqueues before freeing lane/read scratch; free the host IO client
        # and backing reference once; release ctx last. This is safe for
        # partially initialized, zero-filled arrays, including a failed lane.
        for worker in ("ctx->workqueue", "ctx->preparation_workqueue"):
            self.assertIn("if (" + worker + ")", destruction)
            self.assertEqual(
                destruction.count("destroy_workqueue(" + worker + ")"), 1)
        self.assertLess(
            destruction.index("destroy_workqueue(ctx->workqueue)"),
            destruction.index("kvfree(ctx->read_slots);"))
        self.assertLess(
            destruction.index("destroy_workqueue(ctx->preparation_workqueue)"),
            destruction.index("kfree(ctx->preparation_lanes);"))
        self.assertLess(
            destruction.index("destroy_workqueue(ctx->preparation_workqueue)"),
            destruction.index("kvfree(ctx->submitter_lanes);"))
        for resource, release in (
                ("ctx->backing", "dm_put_device(ctx->target, ctx->backing)"),
                ("ctx->io_client", "dm_io_client_destroy(ctx->io_client)"),
                ("ctx->read_slots", "kvfree(ctx->read_slots)"),
                ("ctx->preparation_lanes", "kfree(ctx->preparation_lanes)"),
                ("ctx->submitter_lanes", "kvfree(ctx->submitter_lanes)")):
            self.assertIn("if (" + resource + ")", destruction)
            self.assertEqual(destruction.count(release), 1)
        self.assertTrue(destruction.rstrip().endswith("kfree(ctx);"))
        self.assertIn("if (!ctx)\n\t\treturn;", destruction)

    def test_all_constructor_fault_sites_and_unwind_are_fail_closed(self):
        constructor = body("swapz_ctr")
        destruction = body("swapz_free")
        self.audit_partial_constructor_ownership(constructor, destruction)
        # Mutations prove that each failure path is an enforced contract,
        # rather than a source-presence assertion against unrelated code.
        with self.assertRaises(AssertionError):
            self.audit_partial_constructor_ownership(
                constructor.replace("!ctx->segment_roles", "ctx->segment_roles",
                                    1), destruction)
        with self.assertRaises(AssertionError):
            self.audit_partial_constructor_ownership(
                constructor.replace(
                    "ti->private = NULL;\n\treturn error;",
                    "return error;", 1), destruction)
        with self.assertRaises(AssertionError):
            self.audit_partial_constructor_ownership(
                constructor, destruction.replace(
                    "destroy_workqueue(ctx->preparation_workqueue);",
                    "/* missing worker teardown */", 1))
        for early_value in ("true", "1"):
            with self.subTest(early_accepting=early_value):
                with self.assertRaises(AssertionError):
                    self.audit_partial_constructor_ownership(
                        constructor.replace(
                            "error = dm_get_device(",
                            f"ctx->accepting = {early_value};\n\t"
                            "error = dm_get_device(", 1),
                        destruction)
        with self.assertRaises(AssertionError):
            self.audit_partial_constructor_ownership(
                constructor.replace(
                    "spin_lock_init(&ctx->queue_lock);",
                    "error = -EINVAL;\n\tgoto fail;\n\t"
                    "spin_lock_init(&ctx->queue_lock);", 1),
                destruction)
        with self.assertRaises(AssertionError):
            self.audit_partial_constructor_ownership(
                constructor.replace(
                    "error = dm_get_device(",
                    "return -ENOMEM;\n\terror = dm_get_device(", 1),
                destruction)

    def test_capacity_index_fault_fixture_matches_constructor_order(self):
        """Pin the executable 17-site ENOMEM model and reverse-order unwind."""
        fixture = (
            ROOT / "tests/runtime/native/mapping/authority.c").read_text()
        function = source_body(
            "test_small_index_failure_and_repeated_lifecycle", fixture)

        allocation_sizes = function.split(
            "const size_t allocation_sizes[] = {", 1)[1].split("};", 1)[0]
        observed_types = re.findall(
            r"sizeof\((struct swapz_map_chunk \*|swapz_u(?:8|16|32))\)",
            allocation_sizes)
        expected_types = [
            self.INDEXES[name][1] for name in self.INDEX_ORDER]
        self.assertEqual(observed_types, expected_types)
        self.assertIn("CHECK(allocation_count == 17U);", function)
        self.assertIn(
            "8U * (allocation_count + 1U)", function,
            "fixture must inject every index site plus successful attach "
            "for eight lifecycle repetitions")
        self.assertIn(
            "failure_site = iteration % (allocation_count + 1U)", function)
        self.assertRegex(
            function,
            r"if \(site == failure_site\) \{\s*"
            r"error = -ENOMEM;\s*continue;\s*\}")
        self.assertIn("swapz_authority_init_chunked(", function)
        self.assertRegex(
            function,
            r"for \(site = allocation_count; site > 0U; --site\)\s*"
            r"free\(allocated_indexes\[site - 1U\]\);",
            "fault fixture must unwind acquired indexes in reverse order")

    def test_checked_geometry_oracle_tracks_production_headers(self):
        """Cross-check source-defined geometry with bounded sizing, not RAM."""
        import json
        import runpy

        codec = (ROOT / "src/kernel/codec.h").read_text()
        authority = (ROOT / "src/kernel/authority.h").read_text()
        context = (ROOT / "docs/AGENT_CONTEXT.md").read_text()
        acceptance = json.loads(
            (ROOT / "docs/production-acceptance.json").read_text())

        def definition(header, name):
            values = re.findall(
                r"^#define\s+" + re.escape(name) + r"\s+([0-9]+)U?\s*$",
                header, flags=re.M)
            self.assertEqual(len(values), 1, name)
            return int(values[0])

        page_bytes = definition(codec, "SWAPZ_BLOCK_BYTES")
        segment_blocks = definition(authority, "SWAPZ_SEGMENT_BLOCKS")
        self.assertEqual(
            definition(authority, "SWAPZ_LINUX_SWAP_HEADER_BLOCKS"), 1)
        self.assertEqual((page_bytes, segment_blocks), (4096, 256))
        type_widths = {}
        for type_name, kernel_type, bits in (
                ("swapz_u8", "u8", 8), ("swapz_u16", "u16", 16),
                ("swapz_u32", "u32", 32), ("swapz_u64", "u64", 64)):
            self.assertIn(f"typedef {kernel_type} {type_name};", codec)
            self.assertIn(f"typedef uint{bits}_t {type_name};", codec)
            type_widths[type_name] = bits // 8
        map_width_match = re.search(
            r"_Static_assert\(sizeof\(struct swapz_map\) == ([0-9]+)",
            authority)
        self.assertIsNotNone(map_width_match)
        source_widths = {
            **type_widths,
            "struct swapz_map": int(map_width_match.group(1)),
            "struct swapz_map_chunk *": 8,
        }
        for name, (_, element_type, expected_width) in self.INDEXES.items():
            self.assertEqual(
                expected_width, source_widths[element_type],
                f"{name} byte width drifted from its source definition")
        self.assertIn("(swapz_u64)logical_pages +", authority)
        self.assertIn("logical_pages / 8U", authority)
        self.assertIn("logical_pages % 8U", authority)

        model = runpy.run_path(
            str(ROOT / "tests/runtime/benchmark/metadata_ram_evidence.py"))
        self.assertEqual(model["BLOCK_BYTES"], page_bytes)
        self.assertEqual(model["SEGMENT_BLOCKS"], segment_blocks)
        self.assertEqual(model["FOREGROUND_HEADROOM_BLOCKS"], segment_blocks)
        self.assertEqual(
            model["MAP_RECORD_BYTES"], source_widths["struct swapz_map"])
        self.assertEqual(
            model["PHYSICAL_LIVENESS_RECORD_BYTES"],
            source_widths["swapz_u16"])
        self.assertEqual(acceptance["status"], "FROZEN")
        measured_peak_ram_ceiling = acceptance["physical_qualification"][
            "acceptance"]["sustained"][
                "metadata_and_target_peak_ram_bytes_max"]
        self.assertEqual(measured_peak_ram_ceiling, 1342177280)
        current_card = re.search(
            r"^- size:\s*\x60([0-9]+)\x60 bytes\s*$", context, flags=re.M)
        self.assertIsNotNone(current_card)
        partition_bytes = int(current_card.group(1))
        self.assertEqual(partition_bytes, 124787884032)
        physical = ((partition_bytes // page_bytes - 1) //
                    segment_blocks) * segment_blocks
        segments = physical // segment_blocks
        maximum = model["maximum_logical_pages_for_partition"]
        logical = maximum(partition_bytes, size_t_max=(1 << 64) - 1)
        self.assertEqual((physical, segments, logical),
                         (30465536, 119006, 27080192))
        logical_mapper_bytes = model["_checked_product"](
            logical, page_bytes, model["MAX_UINT64"])
        self.assertEqual(logical_mapper_bytes, 110920466432)
        reserve = max(logical // 8 + (logical % 8 != 0),
                      2 * segment_blocks)
        self.assertEqual(reserve, 3385024)
        self.assertLessEqual(
            logical + segment_blocks,
            (physical - reserve) // segment_blocks * segment_blocks)
        next_logical = logical + 1
        next_reserve = max(next_logical // 8 +
                           (next_logical % 8 != 0), 2 * segment_blocks)
        self.assertGreater(
            next_logical + segment_blocks,
            (physical - next_reserve) // segment_blocks * segment_blocks)

        def checked_length(count, width, limit):
            if width <= 0 or count > limit // width:
                raise OverflowError("capacity-index byte length overflow")
            return count * width

        dimensions = {
            "map_chunks": (logical + 127) // 128, "physical": physical,
            "ctx->segment_count": segments,
        }
        lengths = [
            (name, checked_length(
                dimensions[scale], source_widths[element_type],
                (1 << 64) - 1))
            for name, (scale, element_type, _) in self.INDEXES.items()
        ]
        self.assertEqual(len(lengths), 17)
        payload_bytes = 0
        rounded_index_bytes = 0
        leaf_pte_pages = 0
        for _, length in lengths:
            payload_bytes = model["_checked_sum"](
                payload_bytes, length, model["MAX_UINT64"])
            self.assertIsNotNone(payload_bytes)
            round_input = model["_checked_sum"](
                length, page_bytes - 1, model["MAX_UINT64"])
            self.assertIsNotNone(round_input)
            rounded_length = model["_checked_product"](
                round_input // page_bytes, page_bytes, model["MAX_UINT64"])
            self.assertIsNotNone(rounded_length)
            rounded_index_bytes = model["_checked_sum"](
                rounded_index_bytes, rounded_length, model["MAX_UINT64"])
            self.assertIsNotNone(rounded_index_bytes)
            allocation_pages = rounded_length // page_bytes
            leaf_round_input = model["_checked_sum"](
                allocation_pages, 511, model["MAX_UINT64"])
            self.assertIsNotNone(leaf_round_input)
            leaf_pte_pages = model["_checked_sum"](
                leaf_pte_pages, leaf_round_input // 512,
                model["MAX_UINT64"])
            self.assertIsNotNone(leaf_pte_pages)
        self.assertEqual(payload_bytes, 128804134)
        self.assertEqual(rounded_index_bytes, 128851968)
        # Predicted index bytes are source accounting only. Do not compare
        # them with the measured-host peak-RAM acceptance ceiling.
        self.assertEqual(dict(lengths)["map_chunks"], 1692512)
        leaf_pte_bytes = model["_checked_product"](
            leaf_pte_pages, page_bytes, model["MAX_UINT64"])
        self.assertEqual(leaf_pte_pages, 74)
        self.assertEqual(leaf_pte_bytes, 303104)
        # A trailing partial page changes device identity, not usable segments.
        self.assertEqual(maximum(partition_bytes + 1), logical)
        self.assertEqual(maximum(partition_bytes + page_bytes - 1), logical)
        exactly_three_data_segments = (
            (3 * segment_blocks + 1) * page_bytes)
        self.assertEqual(
            ((exactly_three_data_segments // page_bytes - 1) //
             segment_blocks) * segment_blocks,
            3 * segment_blocks)
        self.assertIsNone(maximum(exactly_three_data_segments))
        self.assertIsNone(maximum(
            ((1 << 32) + segment_blocks + 1) * page_bytes))
        self.assertIsNone(maximum(
            (0xffffff00 + 1) * page_bytes, size_t_max=(1 << 32) - 1))
        self.assertIsNone(
            model["_checked_product"](1 << 63, 2, (1 << 64) - 1))
        self.assertIsNone(
            model["_checked_sum"]((1 << 64) - 1, 1, (1 << 64) - 1))
        with self.assertRaises(OverflowError):
            checked_length(1 << 32, 16, (1 << 32) - 1)


    def test_sparse_swap_segment_map_is_in_ram_footprint(self):
        dm_target = (ROOT / "src/kernel/dm-target.c").read_text()
        sparse_layout = body("swapz_configure_linux_swap_layout")
        destructor = body("swapz_free")
        constructor = body("swapz_ctr")

        # The optional sparse map is allocated outside the main constructor
        # block. Keep it separately inventoried rather than deleting its free
        # or weakening the exact 49-site constructor allocation audit.
        self.assertEqual(sparse_layout.count(
            "ctx->segment_backing_pages = kvcalloc("), 1)
        self.assertEqual(sparse_layout.count("bitmap_zalloc("), 1)
        self.assertEqual(sparse_layout.count("bitmap_free(bad_segments);"), 1)
        self.assertIn("if (!ctx->segment_backing_pages)", sparse_layout)
        self.assertEqual(destructor.count(
            "kvfree(ctx->segment_backing_pages);"), 1)
        self.assertIn("swapz_free(ctx);", constructor)

        self.assertIn(
            "ctx->segment_backing_pages = kvcalloc(",
            dm_target)
        self.assertIn(
            "clean_segments, sizeof(*ctx->segment_backing_pages), GFP_KERNEL",
            dm_target)
        self.assertIn(
            "if (ctx->segment_backing_pages)\n"
            "\t\tctx->authority_metadata_ram_bytes +=\n"
            "\t\t\t(u64)ctx->segment_count *\n"
            "\t\t\tsizeof(*ctx->segment_backing_pages);",
            dm_target)
        self.assertIn("kvfree(ctx->segment_backing_pages);", dm_target)

    def test_ram_trace_rejects_forged_clock_and_hidden_teardown_leaks(self):
        """Offline negative fixtures never qualify a real loaded host."""
        import copy
        import datetime
        import runpy

        evidence = runpy.run_path(
            str(ROOT / "tests/runtime/benchmark/metadata_ram_evidence.py"))
        source_sha = "a" * 40
        mapper_uuid = "SWAPZ-PRIMARY-" + "f" * 32
        start_utc = datetime.datetime(
            2026, 11, 3, tzinfo=datetime.timezone.utc)
        samples = []
        phases = (
            ("baseline", 11), ("initialization", 2), ("steady", 2),
            ("gc", 2), ("teardown", 22),
        )
        for phase, count in phases:
            for phase_index in range(count):
                index = len(samples) + 1
                timestamp = (
                    start_utc +
                    datetime.timedelta(milliseconds=100 * index))
                present = (
                    phase == "steady" or phase == "gc" or
                    (phase == "initialization" and phase_index > 0) or
                    (phase == "teardown" and phase_index == 0))
                samples.append({
                    "phase": phase,
                    "monotonic_ns": index * 100_000_000,
                    "timestamp_utc":
                        timestamp.isoformat(timespec="milliseconds").replace(
                            "+00:00", "Z"),
                    "mem_available_kib":
                        1_000_000 - (10_000 if present else 0),
                    "s_unreclaim_kib": 1000 + (500 if present else 0),
                    "vmalloc_used_kib": 2000 + (500 if present else 0),
                    "mapper_present": present,
                })
        trace = {
            "schema": "swapz-metadata-ram-samples-v1",
            "capture": "serialized-loaded-host",
            "scope": "whole-host-conservative-metadata-and-target-ram",
            "source_sha": source_sha, "mapper_uuid": mapper_uuid,
            "host_boot_id": "11111111-1111-4111-8111-111111111111",
            "sampling_interval_ns": 100_000_000, "meminfo_unit": "kB",
            "samples": samples,
        }
        validate = evidence["validate_metadata_ram_trace"]
        expected_peak = 10_000 * 1024
        summary = validate(
            trace, source_sha=source_sha, mapper_uuid=mapper_uuid)
        self.assertEqual(summary["peak_ram_bytes"], expected_peak)

        # Robust medians are part of the frozen method. Isolated baseline or
        # final-recovery noise must not become a hidden stricter gate.
        isolated_outlier = copy.deepcopy(trace)
        isolated_outlier["samples"][0]["mem_available_kib"] -= 10_000
        self.assertEqual(
            validate(
                isolated_outlier, source_sha=source_sha,
                mapper_uuid=mapper_uuid)["peak_ram_bytes"],
            expected_peak)
        for field, delta in (
                ("mem_available_kib", -1),
                ("s_unreclaim_kib", 1),
                ("vmalloc_used_kib", 1)):
            isolated_final = copy.deepcopy(trace)
            isolated_final["samples"][-1][field] += delta
            self.assertEqual(
                validate(
                    isolated_final, source_sha=source_sha,
                    mapper_uuid=mapper_uuid)["peak_ram_bytes"],
                expected_peak)

        def forged_middle_timestamp(damaged):
            sample = damaged["samples"][15]
            timestamp = datetime.datetime.fromisoformat(
                sample["timestamp_utc"].replace("Z", "+00:00"))
            sample["timestamp_utc"] = (
                timestamp + datetime.timedelta(milliseconds=80)
            ).isoformat(timespec="milliseconds").replace("+00:00", "Z")

        def duplicate_utc_at_tolerance_boundary(damaged):
            # Old validation accepted 0/200 ms UTC gaps paired with 50/150 ms
            # monotonic gaps because both cross-clock differences were exactly
            # the allowed 50 ms and the first/last spans were unchanged.
            previous = damaged["samples"][14]
            sample = damaged["samples"][15]
            sample["monotonic_ns"] = (
                previous["monotonic_ns"] + 50_000_000)
            sample["timestamp_utc"] = previous["timestamp_utc"]

        def persistent_memory_leak(damaged):
            for sample in damaged["samples"][-6:]:
                sample["mem_available_kib"] -= 1

        def baseline_outlier_cannot_hide_leak(damaged):
            damaged["samples"][0]["mem_available_kib"] -= 10_000
            persistent_memory_leak(damaged)

        def persistent_slab_leak(damaged):
            for sample in damaged["samples"][-6:]:
                sample["s_unreclaim_kib"] += 1

        def persistent_vmalloc_leak(damaged):
            for sample in damaged["samples"][-6:]:
                sample["vmalloc_used_kib"] += 1

        def missing_teardown(damaged):
            damaged["samples"].pop()

        for corrupt in (
                forged_middle_timestamp,
                duplicate_utc_at_tolerance_boundary,
                persistent_memory_leak,
                baseline_outlier_cannot_hide_leak,
                persistent_slab_leak,
                persistent_vmalloc_leak,
                missing_teardown):
            with self.subTest(corruption=corrupt.__name__):
                invalid = copy.deepcopy(trace)
                corrupt(invalid)
                with self.assertRaises(ValueError):
                    validate(invalid, source_sha=source_sha,
                             mapper_uuid=mapper_uuid)

    def test_selected_card_allocation_free_bytes_and_addressability(self):
        # Independently compute the current admission result and page-rounded
        # allocation footprint. These estimates exclude vmalloc metadata, PTEs,
        # slab/workqueue overhead and fixed scratch: NOT host RAM evidence.
        page = 4096
        partition_bytes = 124787884032
        total_blocks = partition_bytes // page
        physical = ((total_blocks - 1) // 256) * 256
        segments = physical // 256

        def reserve(logical_pages):
            return max((logical_pages + 7) // 8, 512)

        def admitted(logical_pages):
            available = ((physical - reserve(logical_pages)) // 256) * 256
            return logical_pages + 256 <= available

        self.assertEqual((physical, segments), (30465536, 119006))
        logical = 27080192
        self.assertTrue(admitted(logical))
        self.assertFalse(admitted(logical + 1))
        self.assertEqual(reserve(logical), 3385024)
        self.assertEqual(logical * page, 110920466432)
        self.assertEqual((logical - 1) * page, 110920462336)
        dimensions = {
            "map_chunks": (logical + 127) // 128,
            "physical": physical,
            "ctx->segment_count": segments,
        }
        allocations = [
            (dimensions[scale] * width, name)
            for name, (scale, _, width) in self.INDEXES.items()
        ]
        self.assertEqual(sum(length for length, _ in allocations), 128804134)
        allocation_pages = [
            (length + page - 1) // page for length, _ in allocations]
        self.assertEqual(sum(allocation_pages) * page, 128851968)
        # Conservative leaf-PTE scale if every current capacity index is
        # vmalloc-backed and independently mapped. Upper-level vmalloc tables,
        # allocator metadata and any kmalloc/slab rounding remain host-measured.
        leaf_pte_pages = sum(
            (pages + 511) // 512 for pages in allocation_pages)
        self.assertEqual(leaf_pte_pages, 74)
        self.assertEqual(leaf_pte_pages * page, 303104)
        self.assertEqual(max(allocations), (60931072, "live_records"))
        self.assertEqual(len(allocations), 17)
        # The map, only when every page of swap has reached swapz.
        self.assertEqual((logical + 127) // 128 * 3592, 759937888)
        self.assertIn("SWAPZ_MAP_CHUNK_SHIFT 7U", (
            ROOT / "src/kernel/authority.h").read_text())
        self.assertLess(logical * 20, (1 << 32))
        self.assertLess(physical * 2, (1 << 32))
        # At the top segment-aligned physical u32 geometry, 32-bit
        # addressability rejects liveness before attempting any allocation.
        self.assertGreater(0xffffff00 * 2, (1 << 32) - 1)
        self.assertGreater(3817748224 * 16, (1 << 32) - 1)
        self.assertIn("swapz_authority_validate_geometry(", constructor := body("swapz_ctr"))
        self.assertLess(constructor.index("swapz_authority_validate_geometry("),
                        constructor.index("ctx->map_chunks = kvmalloc_array("))


    def test_segment_scan_cursor_preserves_rotation_without_per_entry_division(self):
        # These scans are O(segments), so avoid one dynamic division per
        # candidate. This is only a source/permutation contract, not a
        # performance measurement or a substitute for loaded GC coverage.
        allocator = source_body("swapz_pick_dead_segment", AUTH)
        victim = body("swapz_gc_choose_victim")
        self.assertIn("segment = a->next_segment_probe % count", allocator)
        self.assertIn("segment + 1U == count ? 0U : segment + 1U", allocator)
        self.assertNotIn("(a->next_segment_probe + scan) % count", allocator)
        self.assertIn("segment = start_probe % ctx->segment_count", victim)
        self.assertIn("segment + 1U == ctx->segment_count ?", victim)
        self.assertNotIn("(start_probe + scan) % ctx->segment_count", victim)
        self.assertIn("if (!ctx->segment_count)", victim)

        for segment_count in (1, 2, 3, 7, 16, 119006):
            for probe in (0, 1, segment_count - 1, segment_count,
                          0xffffffff):
                start = probe % segment_count
                cursor = start
                visited = []
                for _ in range(segment_count):
                    visited.append(cursor)
                    cursor = 0 if cursor + 1 == segment_count else cursor + 1
                self.assertEqual(visited[0], start)
                self.assertEqual(visited[-1], (start + segment_count - 1) %
                                 segment_count)
                self.assertEqual(len(set(visited)), segment_count)
                self.assertEqual(cursor, start)

if __name__ == "__main__":
    unittest.main(verbosity=2)
