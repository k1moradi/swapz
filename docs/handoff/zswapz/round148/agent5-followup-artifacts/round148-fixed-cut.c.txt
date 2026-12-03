// SPDX-License-Identifier: GPL-2.0-only
/* Host-only lower bound for preserving the ordinary writer's first run cut.
 * Include the exact current allocator-admission fixture and its private
 * engine/authority sources; do not install a planner hook or change a gate.
 */
#define SWAPZ_ALLOCATOR_ADMISSION_ENTRY round147_existing_admission_main
#include "allocator-admission.c"
#undef SWAPZ_ALLOCATOR_ADMISSION_ENTRY

struct fixed_cut_totals {
	unsigned cases, crossing, with_holes, strict_gate, lower_bound_gaps;
	unsigned initial_rotations, initial_rotation_holes;
	unsigned bound_savings, partition_groups, partition_gaps, tiny_checks;
	unsigned holes, suffix_blocks;
	clock_t ticks;
};

/* Relaxed independent ordered suffix oracle. All legal 1/2/4 classes and
 * every positive fitting take are admitted; no greedy maximum-take pruning,
 * no extent-count or aggregate read constraint. Thus its minimum is a lower
 * bound even for a stricter candidate. RAW records must remain singletons.
 * The input is already validated, with zero pages removed by the caller.
 * No allocator eligibility or successful lower I/O is inferred here. */
static unsigned minimum_suffix_blocks(const struct swapz_compressed_page *pages,
				      unsigned count, unsigned cap)
{
	unsigned cost[SWAPZ_MAX_RECORDS + 1U];

	for (unsigned entry = 0; entry <= count; ++entry)
		cost[entry] = UINT32_MAX;
	cost[0] = 0;
	for (unsigned entry = 0; entry < count; ++entry) {
		if (cost[entry] == UINT32_MAX) continue;
		if (pages[entry].raw) {
			if (cost[entry] + 1U < cost[entry + 1U])
				cost[entry + 1U] = cost[entry] + 1U;
			continue;
		}
		for (unsigned blocks = 1; blocks <= SWAPZ_MAX_BLOCKS; blocks *= 2U) {
			unsigned end = blocks * SWAPZ_BLOCK_BYTES;
			unsigned candidate_cost = cost[entry] + blocks;

			for (unsigned index = entry; index < count; ++index) {
				unsigned length = pages[index].length, reads;
				if (pages[index].raw || !length || length > end) break;
				reads = 1U + (end - 1U) / SWAPZ_BLOCK_BYTES -
					(end - length) / SWAPZ_BLOCK_BYTES;
				if (cap && reads > cap) break;
				if (candidate_cost < cost[index + 1U])
					cost[index + 1U] = candidate_cost;
				end -= length;
			}
		}
	}
	return cost[count];
}

/* Verify the stronger extent-publication boundary as well: for a fixed
 * logical group, a minimal legal class cannot be made smaller. Equal total
 * M then fixes the class of every group if every group is already minimal.
 */
static int inspect_fixed_cut(const struct swapz_compressed_page *pages,
			     const struct selection *baseline, struct fixed_cut_totals *totals,
			     int tiny)
{
	const struct placement *current = &baseline->compressed;
	unsigned prefix_blocks = 0, suffix_blocks = 0, cut = 0, groups = 0;
	unsigned minimum, bound;
	clock_t start = clock();
	++totals->cases;
	/* A first-run rotation has no committed prefix to move. At equal M,
	 * fitting the complete window in OPEN is impossible: even the first
	 * ordinary extent did not fit. Consuming any OPEN space before that
	 * rotation necessarily adds a request/publication boundary. */
	if (current->holes && current->start[0] != baseline->cursor) {
		CHECK(!baseline->gc && baseline->open < authority.segment_count &&
		      baseline->cursor / SWAPZ_SEGMENT_BLOCKS == baseline->open);
		CHECK(current->requests == 1 && current->start[0] % SWAPZ_SEGMENT_BLOCKS == 0 &&
		      current->start[0] / SWAPZ_SEGMENT_BLOCKS != baseline->open);
		CHECK(current->holes == SWAPZ_SEGMENT_BLOCKS - baseline->cursor % SWAPZ_SEGMENT_BLOCKS &&
		      current->extents > current->holes);
		++totals->initial_rotations;
		totals->initial_rotation_holes += current->holes;
		return 0;
	}
	if (baseline->gc || baseline->open >= authority.segment_count ||
	    baseline->cursor / SWAPZ_SEGMENT_BLOCKS != baseline->open ||
	    current->requests != 2 || current->start[0] != baseline->cursor) {
		CHECK(!current->holes); /* every positive-tail row is classified */
		return 0;
	}
	for (unsigned entry = 0; entry < baseline->count;) {
		unsigned end = entry + 1U, blocks = current->blocks[entry];
		unsigned segment = current->start[entry] / SWAPZ_SEGMENT_BLOCKS;
		while (end < baseline->count && current->start[end] == current->start[entry]) {
			CHECK(current->blocks[end] == blocks);
			++end;
		}
		minimum = minimum_suffix_blocks(pages + entry, end - entry, baseline->cap);
		/* A single group's independent relaxed optimum may split it;
		 * use the actual single-extent fit check for the class witness. */
		CHECK(minimum <= blocks);
		++totals->partition_groups;
		for (unsigned smaller = 1; smaller < blocks; smaller *= 2U) {
			swapz_u32 reads;
			if (!pages[entry].raw && swapz_fit_count(pages, end, entry, smaller,
								 baseline->cap, 1, &reads) == end - entry) {
				++totals->partition_gaps;
				break;
			}
		}
		if (segment == baseline->open) {
			CHECK(!suffix_blocks && current->start[entry] == baseline->cursor + prefix_blocks);
			prefix_blocks += blocks;
			cut = end;
		} else {
			CHECK(cut && cut < baseline->count);
			CHECK(current->start[entry] == current->start[cut] + suffix_blocks);
			CHECK(segment == current->start[cut] / SWAPZ_SEGMENT_BLOCKS);
			suffix_blocks += blocks;
		}
		++groups;
		entry = end;
	}
	CHECK(cut && cut < baseline->count && suffix_blocks && groups == current->groups);
	CHECK(current->start[cut] % SWAPZ_SEGMENT_BLOCKS == 0);
	CHECK(current->extents == prefix_blocks + suffix_blocks);
	CHECK(current->holes == SWAPZ_SEGMENT_BLOCKS - baseline->cursor % SWAPZ_SEGMENT_BLOCKS - prefix_blocks);
	++totals->crossing;
	if (tiny && baseline->count == baseline->candidates) {
		struct oracle_cost brute = {~0U, ~0U, ~0U, ~0U, ~0U};
		oracle_exhaustive(pages + cut, baseline->count - cut, baseline->cap, 0,
				  baseline->count - cut, 0, 0, 0, 0, 0, &brute);
		CHECK(brute.blocks == minimum_suffix_blocks(pages + cut, baseline->count - cut,
								baseline->cap));
		++totals->tiny_checks;
	}
	if (!current->holes) return 0;
	++totals->with_holes;
	totals->strict_gate += baseline->prefer_compressed;
	totals->holes += current->holes;
	totals->suffix_blocks += suffix_blocks;
	minimum = minimum_suffix_blocks(pages + cut, baseline->count - cut, baseline->cap);
	CHECK(minimum <= suffix_blocks);
	/* At equal total M, any increase in the first run's blocks must be
	 * paid by a decrease in the suffix's blocks. Same cut, same owner,
	 * one rotation: tail savings <= min(old holes, old suffix - LB). */
	bound = suffix_blocks - minimum;
	if (bound) {
		++totals->lower_bound_gaps;
		totals->bound_savings += bound < current->holes ? bound : current->holes;
	}
	totals->ticks += clock() - start;
	return 0;
}

static void print_fixed_cut(const char *label, const struct fixed_cut_totals *t)
{
	printf("FIXED_CUT %s cases=%u crossing=%u with_holes=%u strict_gate=%u old_holes=%u "
	       "initial_rotations=%u initial_rotation_holes=%u "
	       "suffix_blocks=%u lower_bound_gaps=%u max_possible_saved=%u "
	       "partition_groups=%u partition_gaps=%u tiny_checks=%u hole_check_cpu_s=%.6f\n",
	       label, t->cases, t->crossing, t->with_holes, t->strict_gate, t->holes,
	       t->initial_rotations, t->initial_rotation_holes, t->suffix_blocks, t->lower_bound_gaps, t->bound_savings, t->partition_groups,
	       t->partition_gaps, t->tiny_checks, (double)t->ticks / CLOCKS_PER_SEC);
}

static int check_case(const swapz_u16 *lengths, unsigned count, unsigned cap,
		      struct fixed_cut_totals *totals, int tiny)
{
	struct swapz_compressed_page pages[SWAPZ_MAX_RECORDS];
	struct selection baseline;
	candidates(pages, lengths, count);
	CHECK(select_placement(pages, count, cap, &baseline) == 0);
	CHECK(inspect_fixed_cut(pages, &baseline, totals, tiny) == 0);
	return 0;
}

static int tiny_cases(struct fixed_cut_totals *totals)
{
	static const swapz_u16 palette[] = {1,1000,2500,3568};
	static const swapz_u32 prefixes[] = {0,251,252,253,254,255};
	for (unsigned p = 0; p < sizeof(prefixes)/sizeof(prefixes[0]); ++p) {
		CHECK(fixture(prefixes[p]) == 0);
		for (unsigned count = 1, combinations = 4; count <= 5; ++count, combinations *= 4)
			for (unsigned value = 0; value < combinations; ++value) {
				swapz_u16 lengths[5];
				unsigned digits = value;
				for (unsigned index = 0; index < count; ++index) {
					lengths[index] = palette[digits % 4];
					digits /= 4;
				}
				for (unsigned cap = 0; cap <= 3; ++cap)
					CHECK(check_case(lengths, count, cap, totals, 1) == 0);
			}
	}
	CHECK(totals->cases == 32736);
	return 0;
}

static int matched_cases(struct fixed_cut_totals *totals)
{
	static const swapz_u16 palette[] = {1,64,256,512,900,1024,1500,1800,2000,2500,3000,3276,3277,3400,3500,3568};
	static const swapz_u32 prefixes[] = {0,1,252,253,254,255,256};
	uint32_t seed = 0x143c0ffeU;
	CHECK(fixture(6U * SWAPZ_SEGMENT_BLOCKS - 1U) == 0);
	CHECK(check_case((const swapz_u16[]){2500,2500,2500}, 3, 0, totals, 0) == 0);
	for (unsigned batch = 0; batch < 128; ++batch) {
		swapz_u16 lengths[16];
		seed ^= seed << 13; seed ^= seed >> 17; seed ^= seed << 5;
		unsigned count = 1U + seed % 16U;
		for (unsigned i = 0; i < count; ++i) {
			seed ^= seed << 13; seed ^= seed >> 17; seed ^= seed << 5;
			lengths[i] = palette[seed % 16U];
		}
		for (unsigned p = 0; p < sizeof(prefixes)/sizeof(prefixes[0]); ++p) {
			CHECK(fixture(prefixes[p]) == 0);
			for (unsigned cap = 0; cap <= 3; ++cap)
				CHECK(check_case(lengths, count, cap, totals, 0) == 0);
		}
	}
	CHECK(totals->cases == 3585);
	return 0;
}

static int full_cases(struct fixed_cut_totals *totals)
{
	static const swapz_u32 prefixes[] = {193,225,249,250,251,252,253,254,255};
	uint32_t seed = 0xa148c07U;
	for (unsigned p = 0; p < sizeof(prefixes)/sizeof(prefixes[0]); ++p) {
		CHECK(fixture(prefixes[p]) == 0);
		for (unsigned pattern = 0; pattern < 64; ++pattern) {
			swapz_u16 lengths[SWAPZ_MAX_RECORDS];
			struct swapz_compressed_page pages[SWAPZ_MAX_RECORDS];
			struct selection baseline;
			/* Padding owns logical page 63, so leave it untouched. */
			const unsigned count = LOGICAL_PAGES - 1U;
			for (unsigned i = 0; i < count; ++i) {
				seed ^= seed << 13; seed ^= seed >> 17; seed ^= seed << 5;
				lengths[i] = 1U + seed % SWAPZ_MAX_COMPRESSED;
			}
			for (unsigned mode = 1; mode <= 2; ++mode) {
				engine.bulk_enabled = mode;
				for (unsigned cap = 0; cap <= 3; ++cap) {
					candidates(pages, lengths, count);
					if (pattern & 1U)
						for (unsigned i = count - 5U; i < count; ++i) {
							pages[i].raw = 1;
							pages[i].length = SWAPZ_BLOCK_BYTES;
							pages[i].payload = padding_raw_page;
						}
					CHECK(select_placement(pages, count, cap, &baseline) == 0);
					CHECK(inspect_fixed_cut(pages, &baseline, totals, 0) == 0);
				}
			}
		}
	}
	CHECK(totals->cases == 4608);
	return 0;
}

/* Actual ordinary writer second-request fault: preserve its original cut.
 * R148's separately certified same-window witness has a different cut.
 * Prove the ordinary fault receipt, not just its predicted geometry. */
static int directed_cases(struct fixed_cut_totals *totals)
{
	static const struct {
		swapz_u16 lengths[16];
		swapz_u8 count, cap, ordinary_cut, alternate_cut;
		swapz_u32 cursor;
	} cases[] = {
		{{3238,2429,2393,1374,370,3472,724,454,2188,279,2421,2164,619,1902,1447,1689},16,2,3,11,251},
		{{1404,1189,3025,2335,1296,2871,2399,3203,2900,1267,3361},11,0,4,5,253},
		{{1740,3017,2033,759,3237,3115,3472,1243,2233,1951,405,2456,1811,2641,999,2503},16,2,12,14,248},
		{{2980,2688,1621,2075,712,3288,1208,2263,378,2151,424,332,3476,797,1666,635},16,2,3,10,251},
		{{505,2499,3515,1307,847,3521,1430,2038,1045,2290,633,1264,105,3519},14,3,4,5,253},
	};
	for (unsigned index = 0; index < sizeof(cases)/sizeof(cases[0]); ++index) {
		struct swapz_compressed_page pages[SWAPZ_MAX_RECORDS];
		struct selection baseline;
		struct placement alternative = {0};
		swapz_u8 done, retried;
		unsigned writes;
		CHECK(fixture(cases[index].cursor) == 0);
		candidates(pages, cases[index].lengths, cases[index].count);
		CHECK(select_placement(pages, cases[index].count, cases[index].cap, &baseline) == 0);
		CHECK(inspect_fixed_cut(pages, &baseline, totals, 0) == 0);
		CHECK(quote_placement_split(&authority, pages, baseline.count, baseline.candidates,
					    baseline.cap, cases[index].alternate_cut, &alternative) == 0);
		CHECK(alternative.extents == baseline.compressed.extents &&
		      alternative.holes < baseline.compressed.holes &&
		      alternative.requests == baseline.compressed.requests);
		writes = disk.write_calls;
		disk.fail_write_on_call = writes + 2U;
		CHECK(swapz_engine_write_window_batched_read_cap(&engine, pages, baseline.count,
							       &done, baseline.cap) == -EIO);
		CHECK(done == cases[index].ordinary_cut && disk.write_calls == writes + 2U);
		CHECK(!authority.in_flight && !authority.batch_pending);
		for (unsigned i = 0; i < baseline.count; ++i) {
			CHECK(maps[i].valid == (i < done));
			if (i < done) CHECK(maps[i].generation == 1 && maps[i].start_block == baseline.compressed.start[i]);
		}
		disk.fail_write_on_call = 0;
		CHECK(swapz_engine_write_window_batched_read_cap(&engine, pages + done, baseline.count - done,
							       &retried, baseline.cap) == 0);
		CHECK(retried == baseline.count - done);
		for (unsigned i = 0; i < baseline.count; ++i) CHECK(maps[i].valid && maps[i].generation == 1);
		printf("FIXED_CUT_FAULT case=%u ordinary_committed=%u alternate_quoted_cut=%u M=%u C=%u/%u suffix_retry=%u\n",
		       index, done, cases[index].alternate_cut, alternative.extents,
		       capacity(&baseline.compressed), capacity(&alternative), retried);
	}
	return 0;
}

static int initial_rotation_fault(void)
{
	const swapz_u16 lengths[] = {2500,2500,2500};
	struct swapz_compressed_page pages[3];
	struct selection baseline;
	swapz_u8 done, retried;
	unsigned writes;
	CHECK(fixture(255) == 0);
	candidates(pages, lengths, 3);
	CHECK(select_placement(pages, 3, 0, &baseline) == 0);
	CHECK(baseline.compressed.requests == 1 && baseline.compressed.extents == 2 &&
	      baseline.compressed.holes == 1 && baseline.compressed.start[0] != 255);
	writes = disk.write_calls;
	disk.fail_write_on_call = writes + 1U;
	CHECK(swapz_engine_write_window_batched_read_cap(&engine, pages, 3, &done, 0) == -EIO);
	CHECK(!done && disk.write_calls == writes + 1U && !authority.in_flight && !authority.batch_pending);
	for (unsigned i = 0; i < 3; ++i) CHECK(!maps[i].valid);
	disk.fail_write_on_call = 0;
	CHECK(swapz_engine_write_window_batched_read_cap(&engine, pages, 3, &retried, 0) == 0 && retried == 3);
	for (unsigned i = 0; i < 3; ++i) CHECK(maps[i].valid && maps[i].generation == 1);
	puts("FIXED_CUT_FIRST_ROTATION_FAULT ordinary_committed=0 retry=3");
	return 0;
}

int main(void)
{
	struct fixed_cut_totals tiny = {0}, matched = {0}, full = {0}, directed = {0};
	int result;
	disk.storage = calloc(PHYSICAL_BLOCKS, SWAPZ_BLOCK_BYTES);
	if (!disk.storage) return 1;
	result = tiny_cases(&tiny) || matched_cases(&matched) || full_cases(&full) || directed_cases(&directed) || initial_rotation_fault();
	free(disk.storage);
	if (result) return 1;
	print_fixed_cut("tiny", &tiny);
	print_fixed_cut("matched", &matched);
	print_fixed_cut("full63", &full);
	print_fixed_cut("directed", &directed);
	/* Freeze the observed lower-bound and class-minimality invariants. A
	 * future gap requires explicit review, never a silent PASS. */
	CHECK(!tiny.lower_bound_gaps && !matched.lower_bound_gaps &&
	      !full.lower_bound_gaps && !directed.lower_bound_gaps);
	CHECK(!tiny.partition_gaps && !matched.partition_gaps &&
	      !full.partition_gaps && !directed.partition_gaps);
	printf("FIXED_CUT_SCRATCH lower_bound_cost_bytes=%zu\n", sizeof(unsigned) * (SWAPZ_MAX_RECORDS + 1U));
	puts("ROUND148_FIXED_CUT_PASS");
	return 0;
}
