/* SPDX-License-Identifier: GPL-2.0-only */
/* One full map scan proves every dead segment; no proof may outlive an open. */
#include <errno.h>
#include <stdio.h>
#include <string.h>

#include "authority.h"

/* Most tests use a small device; one uses the full GC reserve of 32. */
#define SMALL_SEGMENTS 16U
#define SMALL_LOGICAL 2048U
#define LARGE_SEGMENTS 600U
#define LARGE_LOGICAL 131072U
#define SEGMENTS segment_total
#define PHYSICAL (SEGMENTS * SWAPZ_SEGMENT_BLOCKS)
#define LOGICAL logical_total
#define NONE (~(swapz_u32)0)
#define CHECK(condition) do { \
	if (!(condition)) { \
		fprintf(stderr, "FAIL: dead-proofs.c:%d expression=%s\n", \
			__LINE__, #condition); \
		return 1; \
	} \
} while (0)

static swapz_u32 segment_total = SMALL_SEGMENTS;
static swapz_u32 logical_total = SMALL_LOGICAL;
static struct swapz_authority a;
static struct swapz_map maps[LARGE_LOGICAL];
static swapz_u16 live[LARGE_SEGMENTS * SWAPZ_SEGMENT_BLOCKS];
static swapz_u8 classes[LARGE_SEGMENTS * SWAPZ_SEGMENT_BLOCKS];
static swapz_u8 roles[LARGE_SEGMENTS], proven[LARGE_SEGMENTS];
static swapz_u32 mapped[LARGE_SEGMENTS], programs[LARGE_SEGMENTS];
static swapz_u32 first[LARGE_SEGMENTS], last[LARGE_SEGMENTS];
static swapz_u32 previous[LARGE_LOGICAL], next[LARGE_LOGICAL];
static swapz_u32 gc_bytes[LARGE_SEGMENTS], gc_io[LARGE_SEGMENTS];
static swapz_u16 gc_blocks[LARGE_SEGMENTS];
static swapz_u8 page[SWAPZ_BLOCK_BYTES];
static unsigned int recycled;

static int recycle(void *opaque, swapz_u32 segment)
{
	(void)opaque;
	(void)segment;
	recycled++;
	return 0;
}

static int setup(void)
{
	recycled = 0;
	CHECK(swapz_authority_init(&a, maps, live, classes, LOGICAL,
				   PHYSICAL) == 0);
	a.reuse_dead_segments = 1;
	CHECK(swapz_enable_segment_rotation(&a, roles, SEGMENTS) == 0);
	/* Proofs compare against exact counts and lists, so both come first. */
	CHECK(swapz_enable_segment_dead_proofs(&a, proven, SEGMENTS) == -EINVAL);
	CHECK(swapz_enable_segment_mapping_counts(&a, mapped, SEGMENTS) == 0);
	CHECK(swapz_enable_segment_program_counts(&a, programs, SEGMENTS) == 0);
	CHECK(swapz_enable_segment_dead_proofs(&a, proven, SEGMENTS) == -EINVAL);
	CHECK(swapz_enable_segment_page_lists(&a, first, last, previous, next,
					      SEGMENTS, LOGICAL) == 0);
	CHECK(swapz_refresh_dead_proofs(&a) == -EINVAL);
	CHECK(swapz_enable_segment_dead_proofs(&a, proven, SEGMENTS - 1U) ==
	      -EINVAL);
	memset(proven, 1, SEGMENTS);
	CHECK(swapz_enable_segment_dead_proofs(&a, proven, SEGMENTS) == 0);
	CHECK(swapz_enable_segment_dead_proofs(&a, proven, SEGMENTS) == -EINVAL);
	for (swapz_u32 segment = 0; segment < SEGMENTS; ++segment)
		CHECK(!proven[segment]);
	CHECK(swapz_enable_segment_gc_accounting(&a, gc_bytes, gc_io, gc_blocks,
						 SEGMENTS) == 0);
	a.dead_segment_recycle = recycle;
	return 0;
}

static int write_page(swapz_u32 logical)
{
	struct swapz_tx tx;
	int error = swapz_stage(&a, &logical, 1, 1, &tx);

	if (error)
		return error;
	return swapz_finish_raw(&a, &tx, page, 1, 0);
}

static int no_mapping(swapz_u32 segment)
{
	for (swapz_u32 logical = 0; logical < LOGICAL; ++logical)
		if (maps[logical].valid &&
		    maps[logical].start_block / SWAPZ_SEGMENT_BLOCKS == segment)
			return 0;
	return 1;
}

static int proofs_are_sound(void)
{
	for (swapz_u32 logical = 0; logical < LOGICAL; ++logical)
		if (maps[logical].valid &&
		    proven[maps[logical].start_block / SWAPZ_SEGMENT_BLOCKS])
			return 0;
	return !proven[a.open_segment];
}

static unsigned int claims(void)
{
	unsigned int total = 0;

	for (swapz_u32 segment = 0; segment < SEGMENTS; ++segment)
		total += programs[segment];
	return total;
}

static int test_one_scan_serves_many_claims(void)
{
	CHECK(setup() == 0);
	for (unsigned int round = 0; round < 40U; ++round)
		for (swapz_u32 logical = 0; logical < LOGICAL; ++logical) {
			CHECK(write_page(logical) == 0);
			if (!(logical % 64U))
				CHECK(proofs_are_sound());
		}
	/* 40 rounds of eight full segments each. */
	CHECK(claims() >= 320U);
	CHECK(recycled > 300U);
	CHECK(a.full_map_proofs * 4U <= claims());
	printf("DEAD_PROOFS claims=%u full_map_scans=%llu\n", claims(),
	       a.full_map_proofs);
	return 0;
}

static int test_open_segment_never_stays_proven(void)
{
	struct swapz_tx tx;
	swapz_u32 logical = 7, open;

	CHECK(setup() == 0);
	/* Opened, one block reserved and given up: no mapping refers to it. */
	CHECK(swapz_stage(&a, &logical, 1, 1, &tx) == 0);
	CHECK(swapz_refresh_dead_proofs(&a) == -EBUSY);
	swapz_abort(&a, &tx);
	open = a.open_segment;
	CHECK(no_mapping(open));
	CHECK(swapz_refresh_dead_proofs(&a) == 0);
	CHECK(!proven[open]);
	CHECK(proven[(open + 1U) % SEGMENTS]);
	CHECK(write_page(logical) == 0);
	CHECK(maps[logical].valid &&
	      maps[logical].start_block / SWAPZ_SEGMENT_BLOCKS == open);
	/* A contradictory proof stops the publication itself. */
	proven[open] = 1;
	CHECK(write_page(8) == -EUCLEAN);
	CHECK(!maps[8].valid);
	return 0;
}

static int test_hidden_reference_blocks_reuse(void)
{
	const swapz_u32 hidden = LOGICAL - 1U;
	unsigned int before;
	swapz_u32 victim;

	CHECK(setup() == 0);
	for (swapz_u32 logical = 0; logical < 512U; ++logical)
		CHECK(write_page(logical) == 0);
	victim = maps[0].start_block / SWAPZ_SEGMENT_BLOCKS;
	/* A mapping that no count and no list knows about. */
	maps[hidden] = maps[0];
	before = (unsigned int)a.full_map_proofs;
	CHECK(swapz_prevalidate_discard_range(&a, 0, 256U) == 0);
	for (swapz_u32 logical = 0; logical < 256U; ++logical)
		CHECK(swapz_discard_page(&a, logical) == 0);
	CHECK(!mapped[victim] && !no_mapping(victim));
	/* Freeing pages erases nothing and therefore scans nothing. */
	CHECK(a.full_map_proofs == before);
	CHECK(swapz_refresh_dead_proofs(&a) == -EUCLEAN);
	for (swapz_u32 segment = 0; segment < SEGMENTS; ++segment)
		CHECK(!proven[segment]);
	/* The next claim refuses before the recycle hook can erase bytes. */
	before = recycled;
	for (swapz_u32 logical = 512; logical < LOGICAL; ++logical) {
		int error = write_page(logical);

		if (error) {
			CHECK(error == -EUCLEAN);
			CHECK(recycled == before);
			CHECK(maps[hidden].valid);
			return 0;
		}
	}
	CHECK(!"hidden reference was never noticed");
	return 0;
}

static int test_discard_checks_the_segments_it_touches(void)
{
	swapz_u32 touched, untouched;

	CHECK(setup() == 0);
	for (swapz_u32 logical = 0; logical < 512U; ++logical)
		CHECK(write_page(logical) == 0);
	touched = maps[0].start_block / SWAPZ_SEGMENT_BLOCKS;
	untouched = maps[511].start_block / SWAPZ_SEGMENT_BLOCKS;
	CHECK(touched != untouched);
	/* A final mapping must also be the only entry of the segment's list. */
	for (swapz_u32 logical = 1; logical < 256U; ++logical)
		CHECK(swapz_discard_page(&a, logical) == 0);
	CHECK(mapped[touched] == 1U);
	first[touched] = 300U;
	CHECK(swapz_discard_page(&a, 0) == -EUCLEAN);
	CHECK(maps[0].valid && mapped[touched] == 1U);
	first[touched] = 0;
	CHECK(swapz_discard_page(&a, 0) == 0);
	CHECK(!mapped[touched] && mapped[untouched] == 256U);
	/* A count that is too low must not hide the rest of the list: only the
	 * walk over the list itself can notice the other 255 pages. */
	CHECK(write_page(600) == 0);
	CHECK(untouched != a.open_segment);
	mapped[untouched] = 1;
	first[untouched] = 300;
	previous[300] = NONE;
	CHECK(swapz_discard_page(&a, 300) == -EUCLEAN);
	CHECK(maps[300].valid && mapped[untouched] == 1U);
	return 0;
}

/* Move every page of the segment, then exchange the roles. */
static int clean_segment(swapz_u32 victim)
{
	swapz_u32 logical;
	int error = swapz_gc_begin_rotation(&a, victim);

	while (!error && (logical = first[victim]) != NONE)
		error = write_page(logical);
	return error ? error : swapz_gc_commit_rotation(&a, victim);
}

/* The closed foreground segment with the fewest pages. */
static swapz_u32 cheapest_victim(void)
{
	swapz_u32 best = NONE;

	for (swapz_u32 segment = 0; segment < SEGMENTS; ++segment)
		if (roles[segment] && segment != a.open_segment &&
		    mapped[segment] &&
		    (best == NONE || mapped[segment] < mapped[best]))
			best = segment;
	return best;
}

static swapz_u32 reserves(int only_proven)
{
	swapz_u32 total = 0;

	for (swapz_u32 segment = 0; segment < SEGMENTS; ++segment)
		total += !roles[segment] && (!only_proven || proven[segment]);
	return total;
}

/* Every page written once, then the first half of each segment discarded: each
 * closed segment is a victim, and each reserve is proven dead. */
static int setup_for_gc(swapz_u32 *victim)
{
	CHECK(setup() == 0);
	for (swapz_u32 logical = 0; logical < LOGICAL; ++logical)
		CHECK(write_page(logical) == 0);
	for (swapz_u32 logical = 0; logical < LOGICAL; ++logical)
		if (logical % 256U < 128U)
			CHECK(swapz_discard_page(&a, logical) == 0);
	*victim = maps[200].start_block / SWAPZ_SEGMENT_BLOCKS;
	CHECK(*victim != a.open_segment && mapped[*victim] == 128U);
	CHECK(swapz_refresh_dead_proofs(&a) == 0);
	CHECK(reserves(1) == reserves(0));
	return 0;
}

/* Random overwrites on a device without a free segment, as in a full swap. */
static int run_gc_passes(swapz_u32 passes, swapz_u32 *reserve,
			 unsigned long long *scans)
{
	swapz_u32 random = 1;

	CHECK(setup() == 0);
	*reserve = swapz_gc_reserve_segments(&a);
	CHECK(*reserve >= 2U && reserves(0) == *reserve);
	for (swapz_u32 logical = 0; logical < LOGICAL; ++logical)
		CHECK(write_page(logical) == 0);
	while (passes) {
		swapz_u32 victim;
		int error;

		random ^= random << 13;
		random ^= random >> 17;
		random ^= random << 5;
		error = write_page(random % LOGICAL);
		if (!error)
			continue;
		CHECK(error == -ENOSPC);
		if (*scans == ~0ULL)
			*scans = a.full_map_proofs;
		victim = cheapest_victim();
		CHECK(victim != NONE && clean_segment(victim) == 0);
		CHECK(!proven[victim] && !roles[victim]);
		CHECK(reserves(0) == *reserve && proofs_are_sound());
		passes--;
	}
	*scans = a.full_map_proofs - *scans;
	return 0;
}

static int test_one_scan_serves_many_gc_passes(void)
{
	unsigned long long scans = ~0ULL;
	swapz_u32 reserve = 0;

	CHECK(run_gc_passes(64U, &reserve, &scans) == 0);
	CHECK(reserve == 2U && scans <= 64U / reserve + 1U);
	SEGMENTS = LARGE_SEGMENTS;
	LOGICAL = LARGE_LOGICAL;
	scans = ~0ULL;
	CHECK(run_gc_passes(128U, &reserve, &scans) == 0);
	SEGMENTS = SMALL_SEGMENTS;
	LOGICAL = SMALL_LOGICAL;
	printf("DEAD_PROOFS gc_passes=128 reserve=%u full_map_scans=%llu\n",
	       reserve, scans);
	CHECK(reserve == 32U && scans <= 128U / reserve + 1U);
	return 0;
}

static int test_gc_exchange_leaves_its_victim_unproven(void)
{
	swapz_u32 victim, destination, passes = 0;
	unsigned long long scans;

	CHECK(setup_for_gc(&victim) == 0);
	scans = a.full_map_proofs;
	CHECK(clean_segment(victim) == 0);
	destination = a.open_segment;
	/* Setting the victim aside scans nothing and claims nothing. */
	CHECK(a.full_map_proofs == scans);
	CHECK(!roles[victim] && roles[destination]);
	CHECK(!proven[victim] && !proven[destination]);
	CHECK(proofs_are_sound());
	/* Later passes use up the proven reserves before anything is scanned. */
	for (; reserves(1); ++passes)
		CHECK(clean_segment(cheapest_victim()) == 0);
	CHECK(passes && a.full_map_proofs == scans);
	CHECK(clean_segment(cheapest_victim()) == 0);
	CHECK(a.full_map_proofs == scans + 1U);
	CHECK(proofs_are_sound());
	return 0;
}

/*
 * Corruption that no sidecar shows. The exchange may not notice it, but the scan
 * before the next reuse must, before a hook or a write can touch the old victim.
 */
static int test_gc_never_reuses_a_hidden_reference(void)
{
	const swapz_u32 hidden = 0, bystander = LOGICAL - 1U;

	for (int kind = 0; kind < 5; ++kind) {
		swapz_u32 victim, start, passes = 0;
		struct swapz_map saved;
		unsigned int before;
		int error = 0;

		CHECK(setup_for_gc(&victim) == 0);
		saved = maps[200];
		CHECK(saved.start_block / SWAPZ_SEGMENT_BLOCKS == victim);
		if (!kind) /* A mapping into the victim that nobody counts. */
			maps[hidden] = saved;
		CHECK(clean_segment(victim) == 0);
		start = maps[bystander].start_block;
		if (kind == 1) /* A live extent far away from this pass. */
			classes[start] = 0;
		else if (kind == 2)
			live[start] = 0;
		else if (kind == 3) {
			maps[hidden] = saved;
			maps[hidden].start_block = PHYSICAL;
		} else if (kind == 4) { /* Only the page count is wrong. */
			maps[hidden] = saved;
			live[saved.start_block] = 1U;
			classes[saved.start_block] = 1U;
		}
		before = recycled;
		while (!error && passes < SEGMENTS) {
			error = clean_segment(cheapest_victim());
			CHECK(programs[victim] == 1U);
			passes += !error;
		}
		CHECK(error == -EUCLEAN && passes < reserves(0));
		CHECK(recycled <= before + passes && !roles[victim]);
		CHECK(!a.gc_allocation && !reserves(1));
		CHECK(swapz_refresh_dead_proofs(&a) == -EUCLEAN);
	}
	return 0;
}

/* What the exchange hands to the foreground is checked by the exchange. */
static int test_gc_exchange_authenticates_its_destination(void)
{
	for (int kind = 0; kind < 4; ++kind) {
		swapz_u32 victim, logical, moved, start, saved;

		CHECK(setup_for_gc(&victim) == 0);
		CHECK(swapz_gc_begin_rotation(&a, victim) == 0);
		while ((logical = first[victim]) != NONE)
			CHECK(write_page(logical) == 0);
		moved = 200U;
		start = maps[moved].start_block;
		CHECK(start / SWAPZ_SEGMENT_BLOCKS == a.gc_destination);
		saved = next[moved];
		if (kind == 0)
			classes[start] = 2U;
		else if (kind == 1)
			live[start] = 0;
		else if (kind == 2)
			next[moved] = NONE;
		else
			mapped[a.gc_destination]--;
		CHECK(swapz_gc_commit_rotation(&a, victim) == -EUCLEAN);
		CHECK(a.gc_allocation && roles[victim] &&
		      !roles[a.gc_destination]);
		if (kind == 0)
			classes[start] = 1U;
		else if (kind == 1)
			live[start] = 1U;
		else if (kind == 2)
			next[moved] = saved;
		else
			mapped[a.gc_destination]++;
		CHECK(swapz_gc_commit_rotation(&a, victim) == 0);
		CHECK(!roles[victim]);
	}
	return 0;
}

int main(void)
{
	memset(page, 0x5a, sizeof(page));
	if (test_one_scan_serves_many_claims() ||
	    test_open_segment_never_stays_proven() ||
	    test_hidden_reference_blocks_reuse() ||
	    test_discard_checks_the_segments_it_touches() ||
	    test_one_scan_serves_many_gc_passes() ||
	    test_gc_exchange_leaves_its_victim_unproven() ||
	    test_gc_never_reuses_a_hidden_reference() ||
	    test_gc_exchange_authenticates_its_destination())
		return 1;
	puts("PASS: deadness proofs are shared, sound and withdrawn on open");
	return 0;
}
