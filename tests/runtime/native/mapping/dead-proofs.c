/* SPDX-License-Identifier: GPL-2.0-only */
/* One full map scan proves every dead segment; no proof may outlive an open. */
#include <errno.h>
#include <stdio.h>
#include <string.h>

#include "authority.h"

#define SEGMENTS 16U
#define PHYSICAL (SEGMENTS * SWAPZ_SEGMENT_BLOCKS)
#define LOGICAL 2048U
#define NONE (~(swapz_u32)0)
#define CHECK(condition) do { \
	if (!(condition)) { \
		fprintf(stderr, "FAIL: dead-proofs.c:%d expression=%s\n", \
			__LINE__, #condition); \
		return 1; \
	} \
} while (0)

static struct swapz_authority a;
static struct swapz_map maps[LOGICAL];
static swapz_u16 live[PHYSICAL];
static swapz_u8 classes[PHYSICAL];
static swapz_u8 roles[SEGMENTS], proven[SEGMENTS];
static swapz_u32 mapped[SEGMENTS], programs[SEGMENTS];
static swapz_u32 first[SEGMENTS], last[SEGMENTS];
static swapz_u32 previous[LOGICAL], next[LOGICAL];
static swapz_u32 gc_bytes[SEGMENTS], gc_io[SEGMENTS];
static swapz_u16 gc_blocks[SEGMENTS];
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
	memset(proven, 1, sizeof(proven));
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
	for (swapz_u32 segment = 0; segment < SEGMENTS; ++segment)
		if (proven[segment] &&
		    (segment == a.open_segment || !no_mapping(segment)))
			return 0;
	return 1;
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

static int test_gc_commit_proves_its_victim(void)
{
	const swapz_u32 relocated = 600U;
	struct swapz_tx tx;
	swapz_u32 victim, destination, saved_next, saved_open;
	unsigned long long scans;

	CHECK(setup() == 0);
	for (swapz_u32 logical = 0; logical < 512U; ++logical)
		CHECK(write_page(logical) == 0);
	victim = maps[0].start_block / SWAPZ_SEGMENT_BLOCKS;
	for (swapz_u32 logical = 0; logical < 256U; ++logical)
		CHECK(swapz_discard_page(&a, logical) == 0);
	saved_next = a.next_block;
	saved_open = a.open_segment;
	(void)saved_next;
	CHECK(swapz_gc_begin_rotation(&a, victim) == 0);
	destination = a.gc_destination;
	CHECK(!proven[destination]);
	CHECK(swapz_stage(&a, &relocated, 1, 1, &tx) == 0);
	CHECK(swapz_finish_raw(&a, &tx, page, 1, 0) == 0);
	scans = a.full_map_proofs;
	CHECK(swapz_gc_commit_rotation(&a, victim) == 0);
	CHECK(a.full_map_proofs == scans + 1U);
	CHECK(proven[victim] && !proven[destination]);
	CHECK(!proven[saved_open]);
	CHECK(proofs_are_sound());
	return 0;
}

int main(void)
{
	memset(page, 0x5a, sizeof(page));
	if (test_one_scan_serves_many_claims() ||
	    test_open_segment_never_stays_proven() ||
	    test_hidden_reference_blocks_reuse() ||
	    test_discard_checks_the_segments_it_touches() ||
	    test_gc_commit_proves_its_victim())
		return 1;
	puts("PASS: deadness proofs are shared, sound and withdrawn on open");
	return 0;
}
