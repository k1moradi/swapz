/* SPDX-License-Identifier: GPL-2.0-only */
/* The chunked logical map must behave exactly like the flat one, and it may only
 * take memory for pages that are mapped. */
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "authority.h"
#include "codec.h"

#define SEGMENTS 24U
#define PHYSICAL (SEGMENTS * SWAPZ_SEGMENT_BLOCKS)
/* The last chunk is a partial one. */
#define LOGICAL 4000U
#define CHUNKS 32U
#define NONE (~(swapz_u32)0)
#define CHECK(condition) do { \
	if (!(condition)) { \
		fprintf(stderr, "FAIL: map-chunks.c:%d step=%u expression=%s\n", \
			__LINE__, step, #condition); \
		return 1; \
	} \
} while (0)

struct world {
	struct swapz_authority a;
	struct swapz_map maps[LOGICAL];
	swapz_u32 prev[LOGICAL], next[LOGICAL];
	struct swapz_map_chunk *chunks[CHUNKS];
	swapz_u32 generations[CHUNKS];
	swapz_u16 live[PHYSICAL];
	swapz_u8 classes[PHYSICAL], deltas[PHYSICAL];
	swapz_u8 roles[SEGMENTS], proven[SEGMENTS];
	swapz_u32 bases[SEGMENTS], mapped[SEGMENTS], programs[SEGMENTS];
	swapz_u32 first[SEGMENTS], last[SEGMENTS];
	swapz_u32 gc_bytes[SEGMENTS], gc_io[SEGMENTS];
	swapz_u16 gc_blocks[SEGMENTS];
};

static struct world flat, chunked;
static swapz_u32 last_generation[LOGICAL];
static swapz_u8 extent[SWAPZ_MAX_EXTENT_BYTES], content[1024];
static swapz_u8 page_bytes[SWAPZ_BLOCK_BYTES];
static unsigned int step, allocated, released, refuse, cleaned;
static swapz_u32 random_state = 1;

static swapz_u32 next_random(void)
{
	random_state ^= random_state << 13;
	random_state ^= random_state >> 17;
	random_state ^= random_state << 5;
	return random_state;
}

/* The content is garbage: the authority has to initialize it. */
static struct swapz_map_chunk *get_chunk(void *opaque)
{
	struct swapz_map_chunk *chunk;

	(void)opaque;
	if (refuse) {
		refuse--;
		return NULL;
	}
	chunk = malloc(sizeof(*chunk));
	if (chunk) {
		memset(chunk, 0xa5, sizeof(*chunk));
		allocated++;
	}
	return chunk;
}

static void put_chunk(void *opaque, struct swapz_map_chunk *chunk)
{
	(void)opaque;
	memset(chunk, 0x5a, sizeof(*chunk));
	free(chunk);
	released++;
}

static int start(struct world *w, int in_chunks)
{
	memset(w, 0, sizeof(*w));
	CHECK((in_chunks ?
	       swapz_authority_init_chunked(&w->a, w->chunks, w->generations,
					    get_chunk, put_chunk, NULL, w->live,
					    w->classes, LOGICAL, PHYSICAL) :
	       swapz_authority_init(&w->a, w->maps, w->live, w->classes,
				    LOGICAL, PHYSICAL)) == 0);
	CHECK(swapz_enable_extent_sequence_index(&w->a, w->deltas, w->bases,
						 SEGMENTS) == 0);
	w->a.reuse_dead_segments = 1;
	CHECK(swapz_enable_segment_rotation(&w->a, w->roles, SEGMENTS) == 0);
	CHECK(swapz_enable_segment_mapping_counts(&w->a, w->mapped,
						  SEGMENTS) == 0);
	CHECK(swapz_enable_segment_program_counts(&w->a, w->programs,
						  SEGMENTS) == 0);
	/* The links belong to the layout; the other one is refused. */
	CHECK(swapz_enable_segment_page_lists(
		      &w->a, w->first, w->last, in_chunks ? w->prev : NULL,
		      in_chunks ? w->next : NULL, SEGMENTS, LOGICAL) == -EINVAL);
	CHECK(swapz_enable_segment_page_lists(
		      &w->a, w->first, w->last, in_chunks ? NULL : w->prev,
		      in_chunks ? NULL : w->next, SEGMENTS, LOGICAL) == 0);
	CHECK(swapz_enable_segment_dead_proofs(&w->a, w->proven, SEGMENTS) == 0);
	CHECK(swapz_enable_segment_gc_accounting(&w->a, w->gc_bytes, w->gc_io,
						 w->gc_blocks, SEGMENTS) == 0);
	return 0;
}

static int start_both(void)
{
	swapz_authority_release_chunks(&chunked.a);
	memset(last_generation, 0, sizeof(last_generation));
	allocated = released = refuse = 0;
	return start(&flat, 0) || start(&chunked, 1);
}

static int same_map(swapz_u32 logical)
{
	struct swapz_map one = *swapz_map_at(&flat.a, logical);
	struct swapz_map two = *swapz_map_at(&chunked.a, logical);

	/* A dropped chunk continues its generations, but not page by page. */
	one.generation = two.generation = 0;
	return !memcmp(&one, &two, sizeof(one)) &&
	       swapz_page_prev(&flat.a, logical) ==
		       swapz_page_prev(&chunked.a, logical) &&
	       swapz_page_next(&flat.a, logical) ==
		       swapz_page_next(&chunked.a, logical);
}

#define SAME(field) (!memcmp(flat.field, chunked.field, sizeof(flat.field)))

static int check_worlds(int complete)
{
	swapz_u32 logical, index, present = 0, scanned = 0, valid = 0;

	CHECK(flat.a.next_block == chunked.a.next_block &&
	      flat.a.open_segment == chunked.a.open_segment &&
	      flat.a.next_sequence == chunked.a.next_sequence &&
	      flat.a.in_flight == chunked.a.in_flight);
	if (!complete)
		return 0;
	CHECK(SAME(live) && SAME(classes) && SAME(deltas) && SAME(roles) &&
	      SAME(proven) && SAME(bases) && SAME(mapped) && SAME(programs) &&
	      SAME(first) && SAME(last) && SAME(gc_bytes) && SAME(gc_io) &&
	      SAME(gc_blocks));
	for (logical = 0; logical < LOGICAL; ++logical) {
		CHECK(same_map(logical));
		valid += flat.maps[logical].valid;
	}
	for (index = 0; index < CHUNKS; ++index) {
		const struct swapz_map_chunk *chunk = chunked.chunks[index];
		swapz_u32 mapped = 0;

		if (!chunk)
			continue;
		present++;
		for (logical = 0; logical < SWAPZ_MAP_CHUNK_PAGES; ++logical) {
			mapped += chunk->maps[logical].valid;
			CHECK(chunk->maps[logical].generation <=
			      chunk->generation);
		}
		CHECK(mapped == chunk->mapped);
	}
	CHECK(present == chunked.a.map_chunks_present &&
	      allocated == released + present);
	/* A scan visits every valid page and no absent chunk. */
	for (logical = swapz_map_first_present(&chunked.a, 0U);
	     logical < LOGICAL;
	     logical = swapz_map_first_present(&chunked.a, logical + 1U)) {
		CHECK(chunked.chunks[logical / SWAPZ_MAP_CHUNK_PAGES]);
		scanned += swapz_map_at(&chunked.a, logical)->valid;
	}
	CHECK(scanned == valid);
	CHECK(swapz_refresh_dead_proofs(&flat.a) ==
	      swapz_refresh_dead_proofs(&chunked.a));
	CHECK(SAME(proven));
	return 0;
}

static int publish(struct world *w, const struct swapz_tx *tx, int raw, int fail)
{
	struct swapz_builder builder;
	swapz_u8 index;

	if (raw)
		return swapz_finish_raw(&w->a, tx, page_bytes, !fail,
					fail ? -EIO : 0);
	if (swapz_begin(&builder, extent,
			(swapz_u32)tx->extent_blocks * SWAPZ_BLOCK_BYTES,
			tx->sequence))
		return -EDOM;
	for (index = 0; index < tx->count; ++index)
		if (swapz_append(&builder, tx->records[index].logical_page,
				 tx->records[index].generation, content,
				 256U + tx->records[index].logical_page % 512U))
			return -EDOM;
	if (swapz_seal(&builder))
		return -EDOM;
	return swapz_finish(&w->a, tx, extent,
			    (swapz_u32)tx->extent_blocks * SWAPZ_BLOCK_BYTES,
			    fail ? 0 : tx->extent_blocks, fail ? -EIO : 0);
}

static int clean(struct world *w, swapz_u32 victim)
{
	swapz_u32 logical;
	struct swapz_tx tx;
	int error = swapz_gc_begin_rotation(&w->a, victim);

	while (!error && (logical = w->first[victim]) != NONE) {
		error = swapz_stage(&w->a, &logical, 1, 1, &tx);
		if (!error)
			error = publish(w, &tx, 1, 0);
	}
	return error ? error : swapz_gc_commit_rotation(&w->a, victim);
}

/* Make room in both worlds, always with the same victim. */
static int clean_both(void)
{
	swapz_u32 segment, best = NONE;

	for (segment = 0; segment < SEGMENTS; ++segment)
		if (flat.roles[segment] && segment != flat.a.open_segment &&
		    flat.mapped[segment] && flat.mapped[segment] < 256U &&
		    (best == NONE || flat.mapped[segment] < flat.mapped[best]))
			best = segment;
	CHECK(best != NONE);
	CHECK(clean(&flat, best) == 0);
	CHECK(clean(&chunked, best) == 0);
	cleaned++;
	return 0;
}

static int write_both(const swapz_u32 *pages, swapz_u8 count, swapz_u8 blocks,
		      int raw, int fail)
{
	const struct swapz_map *map;
	struct swapz_tx one, two;
	swapz_u8 index;
	int error;

	while ((error = swapz_stage(&flat.a, pages, count, blocks, &one)) ==
	       -ENOSPC) {
		CHECK(swapz_stage(&chunked.a, pages, count, blocks, &two) ==
		      -ENOSPC);
		if (clean_both())
			return 1;
	}
	CHECK(!error);
	CHECK(swapz_stage(&chunked.a, pages, count, blocks, &two) == 0);
	CHECK(one.start_block == two.start_block && one.sequence == two.sequence);
	CHECK(publish(&flat, &one, raw, fail) == (fail ? -EIO : 0));
	CHECK(publish(&chunked, &two, raw, fail) == (fail ? -EIO : 0));
	for (index = 0; index < count && !fail; ++index) {
		map = swapz_map_at(&chunked.a, pages[index]);
		CHECK(map->valid && map->generation > last_generation[pages[index]]);
		last_generation[pages[index]] = map->generation;
	}
	return 0;
}

static int discard_both(swapz_u32 first, swapz_u32 count)
{
	swapz_u32 logical;

	CHECK(swapz_prevalidate_discard_range(&flat.a, first, count) == 0);
	CHECK(swapz_prevalidate_discard_range(&chunked.a, first, count) == 0);
	for (logical = first; logical < first + count; ++logical) {
		CHECK(swapz_discard_page(&flat.a, logical) == 0);
		CHECK(swapz_discard_page(&chunked.a, logical) == 0);
		CHECK(!swapz_map_at(&chunked.a, logical)->valid);
	}
	return 0;
}

static int test_random_work_is_identical(void)
{
	unsigned int drops;

	CHECK(start_both() == 0);
	for (step = 1; step <= 60000U; ++step) {
		/* Half of the work goes to a region that moves slowly. */
		const swapz_u32 near = step / 400U * 97U % LOGICAL;
		const swapz_u32 base = next_random() % 2U ?
			(near + next_random() % 200U) % LOGICAL :
			next_random() % LOGICAL;
		swapz_u32 pages[8], choice = next_random() % 32U;
		swapz_u8 count, index;

		if (choice < 14U) {
			if (write_both(&base, 1, 1, 1, choice == 0U))
				return 1;
		} else if (choice < 26U) {
			count = 1U + next_random() % 8U;
			for (index = 0; index < count; ++index)
				pages[index] = (base + index * 3U) % LOGICAL;
			if (write_both(pages, count, count > 4U ? 2U : 1U, 0,
				       choice == 14U))
				return 1;
		} else if (choice < 31U) {
			if (discard_both(base, 1U))
				return 1;
		} else {
			/* Linux frees whole clusters; that empties chunks. */
			count = 0;
			if (discard_both(base / 512U * 512U,
					 base / 512U * 512U + 512U > LOGICAL ?
					 LOGICAL % 512U : 512U))
				return 1;
		}
		if (check_worlds(step % 64U == 0U))
			return 1;
	}
	drops = released;
	CHECK(drops > 100U);
	/* A full map with random overwrites cannot do without GC. */
	for (; step <= 90000U; ++step) {
		const swapz_u32 page = step <= 60000U + LOGICAL ?
			step - 60001U : next_random() % LOGICAL;

		if (write_both(&page, 1, 1, 1, 0) || check_worlds(step % 512U == 0U))
			return 1;
	}
	CHECK(cleaned > 50U && chunked.a.map_chunks_present == CHUNKS);
	CHECK(discard_both(0, LOGICAL) == 0 && check_worlds(1) == 0);
	CHECK(!chunked.a.map_chunks_present && allocated == released);
	printf("MAP_CHUNKS steps=%u created=%u dropped=%u gc_passes=%u\n",
	       step - 1U, allocated, released, cleaned);
	return 0;
}

static int test_memory_follows_use(void)
{
	swapz_u32 logical;

	step = 0;
	CHECK(start_both() == 0);
	CHECK(!allocated && !chunked.a.map_chunks_present);
	/* Reading, freeing and scanning unused swap costs nothing. */
	CHECK(!swapz_map_at(&chunked.a, LOGICAL - 1U)->valid);
	CHECK(discard_both(0, LOGICAL) == 0 && check_worlds(1) == 0);
	CHECK(!allocated);
	for (logical = 256; logical < 256U + 300U; ++logical)
		CHECK(write_both(&logical, 1, 1, 1, 0) == 0);
	CHECK(allocated == 3U && check_worlds(1) == 0);
	logical = LOGICAL - 1U;
	CHECK(write_both(&logical, 1, 1, 1, 0) == 0 && allocated == 4U);
	/* The last mapped page takes the chunk with it, not an earlier one. */
	CHECK(discard_both(256U, 127U) == 0 && !released);
	CHECK(discard_both(383U, 1U) == 0 && released == 1U);
	CHECK(!chunked.chunks[2] && chunked.chunks[3] && check_worlds(1) == 0);
	return 0;
}

static int test_generations_never_restart(void)
{
	const swapz_u32 page = 700, neighbour = 701;
	swapz_u32 seen, round;

	step = 0;
	CHECK(start_both() == 0);
	for (round = 0; round < 50U; ++round)
		CHECK(write_both(&page, 1, 1, 1, 0) == 0);
	seen = swapz_map_at(&chunked.a, page)->generation;
	CHECK(seen >= 50U && discard_both(page, 1U) == 0 && released == 1U);
	/* A page that was never written before must be ahead as well: only the
	 * highest generation of the chunk is remembered. */
	CHECK(write_both(&neighbour, 1, 1, 1, 0) == 0);
	CHECK(swapz_map_at(&chunked.a, neighbour)->generation > seen);
	CHECK(write_both(&page, 1, 1, 1, 0) == 0);
	CHECK(swapz_map_at(&chunked.a, page)->generation > seen);
	/* The end of the numbers still refuses, also from an absent chunk. */
	CHECK(discard_both(700U, 2U) == 0 && !chunked.a.map_chunks_present);
	chunked.generations[page / SWAPZ_MAP_CHUNK_PAGES] = NONE;
	{
		struct swapz_tx tx;

		CHECK(swapz_map_prepare(&chunked.a, page) == 0);
		CHECK(swapz_stage(&chunked.a, &page, 1, 1, &tx) == -EOVERFLOW);
		CHECK(!chunked.a.in_flight);
	}
	return 0;
}

static int test_no_memory_changes_nothing(void)
{
	static struct world before;
	const swapz_u32 pages[] = { 10U, 1000U, 2000U };
	struct swapz_tx tx;

	step = 0;
	CHECK(start_both() == 0);
	CHECK(write_both(&pages[0], 1, 1, 1, 0) == 0);
	before = chunked;
	refuse = 1;
	CHECK(swapz_map_prepare(&chunked.a, pages[1]) == -ENOMEM);
	CHECK(!memcmp(&before, &chunked, sizeof(before)));
	refuse = 1;
	CHECK(swapz_stage(&chunked.a, &pages[1], 1, 1, &tx) == -ENOMEM);
	CHECK(!memcmp(&before, &chunked, sizeof(before)));
	/* One of several chunks missing: no space is reserved either. */
	CHECK(swapz_map_prepare(&chunked.a, pages[1]) == 0);
	refuse = 1;
	CHECK(swapz_stage(&chunked.a, pages, 3, 1, &tx) == -ENOMEM);
	CHECK(!chunked.a.in_flight &&
	      chunked.a.next_block == before.a.next_block &&
	      chunked.a.next_sequence == before.a.next_sequence);
	CHECK(write_both(pages, 3, 1, 0, 0) == 0 && check_worlds(1) == 0);
	/* Neither overwriting nor freeing needs memory. */
	refuse = 1000;
	CHECK(write_both(pages, 3, 1, 0, 0) == 0);
	CHECK(discard_both(0, LOGICAL) == 0 && refuse == 1000U);
	CHECK(swapz_map_prepare(&chunked.a, LOGICAL) == -EINVAL);
	CHECK(swapz_map_prepare(NULL, 0) == -EINVAL);
	return 0;
}

/* Skipping absent chunks must not skip a mapping that nobody counts. */
static int test_scan_finds_a_hidden_reference(void)
{
	const swapz_u32 pages[] = { 5U, 3900U };
	struct swapz_map *hidden;

	step = 0;
	CHECK(start_both() == 0);
	CHECK(write_both(pages, 2, 1, 0, 0) == 0);
	CHECK(swapz_refresh_dead_proofs(&chunked.a) == 0);
	hidden = &chunked.chunks[30]->maps[3901U % SWAPZ_MAP_CHUNK_PAGES];
	*hidden = *swapz_map_at(&chunked.a, 3900U);
	hidden->start_block = 5U * SWAPZ_SEGMENT_BLOCKS;
	CHECK(swapz_refresh_dead_proofs(&chunked.a) == -EUCLEAN);
	hidden->valid = 0;
	CHECK(swapz_refresh_dead_proofs(&chunked.a) == 0);
	return 0;
}

int main(void)
{
	memset(content, 0x3c, sizeof(content));
	memset(page_bytes, 0x5a, sizeof(page_bytes));
	if (test_memory_follows_use() || test_generations_never_restart() ||
	    test_no_memory_changes_nothing() ||
	    test_scan_finds_a_hidden_reference() || test_random_work_is_identical())
		return 1;
	swapz_authority_release_chunks(&chunked.a);
	if (allocated != released)
		return 1;
	puts("PASS: the chunked map equals the flat one and follows use");
	return 0;
}
