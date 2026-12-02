// SPDX-License-Identifier: GPL-2.0-only
/* Current-only host driver for the unchanged R145 corpus. The exact allocator
 * fixture supplies certified placement and the bounded capacity oracle. Real
 * original bytes stay separately owned by the corpus until all alternatives
 * have completed; no compressed payload is ever used as a RAW source. */
#define SWAPZ_ALLOCATOR_ADMISSION_ENTRY round147_allocator_regression_main
#include "../mapping/allocator-admission.c"
#undef SWAPZ_ALLOCATOR_ADMISSION_ENTRY
#include <lz4.h>
#include "predictor.h"

static struct capacity_totals corpus_totals, real_directed_totals;
static swapz_u8 decoded_page[SWAPZ_BLOCK_BYTES], restored_page[SWAPZ_BLOCK_BYTES];
static swapz_u8 decode_scratch[SWAPZ_BLOCK_BYTES], stored_page[SWAPZ_BLOCK_BYTES];
static swapz_u8 real_originals[16][SWAPZ_BLOCK_BYTES];
static swapz_u8 real_compressed[16][SWAPZ_MAX_COMPRESSED];
static unsigned verified_original_reads, exact_raw_alternatives;

static int verify_originals(const struct swapz_compressed_page *pages, unsigned count,
			    unsigned cap, const swapz_u8 *const *original_bytes,
			    unsigned *cold, unsigned *scan)
{
	engine.max_read_blocks_per_record = cap;
	for (unsigned mode = 0; mode < 2; ++mode) {
		unsigned before = disk.read_blocks;
		swapz_engine_invalidate_read_cache(&engine);
		for (unsigned index = 0; index < count; ++index) {
			const struct swapz_compressed_page *page = pages + index;
			const struct swapz_map *map = &maps[page->logical_page];
			if (!mode) swapz_engine_invalidate_read_cache(&engine);
			CHECK(map->valid && map->generation == 1 && map->raw == page->raw);
			if (page->raw) {
				CHECK(lower_read(&disk, map->start_block, 1, restored_page) == 0);
				CHECK(swapz_verify_raw(&authority, page->logical_page, restored_page) == 0);
			} else {
				swapz_u16 length;
				CHECK(swapz_engine_read_page(&engine, page->logical_page, stored_page,
					 sizeof(stored_page), &length) == 0);
				CHECK(length == page->length && !memcmp(stored_page, page->payload, length));
				CHECK(swapz_map_encoding(map) == page->encoding);
				CHECK(LZ4_decompress_safe((const char *)stored_page, (char *)decoded_page,
					length, SWAPZ_BLOCK_BYTES) == SWAPZ_BLOCK_BYTES);
				if (page->encoding == SWAPZ_ENCODING_DELTA64)
					swapz_unpredict_delta64(decoded_page, restored_page);
				else if (page->encoding == SWAPZ_ENCODING_DELTA64_SHUF8)
					swapz_unpredict_delta64_shuf8(decoded_page, decode_scratch, restored_page);
				else {
					CHECK(page->encoding == SWAPZ_ENCODING_LZ4);
					memcpy(restored_page, decoded_page, SWAPZ_BLOCK_BYTES);
				}
			}
			CHECK(!memcmp(restored_page, original_bytes[index], SWAPZ_BLOCK_BYTES));
			++verified_original_reads;
		}
		if (!mode) *cold += disk.read_blocks - before;
		else *scan += disk.read_blocks - before;
	}
	return 0;
}

/* The external caller is the serialized source-composed host corpus only.
 * Raw and zero pages are not counted as compressed candidates. */
int round147_capacity_corpus(const struct swapz_compressed_page *ordered,
			     unsigned count, unsigned compressed, unsigned cap,
			     unsigned cursor, const swapz_u8 (*source_pages)[SWAPZ_BLOCK_BYTES],
			     unsigned source_count, unsigned first_slot,
			     unsigned expected_blocks, unsigned expected_capacity,
			     unsigned expected_requests)
{
	struct swapz_compressed_page pages[SWAPZ_MAX_RECORDS], raw_pages[SWAPZ_MAX_RECORDS];
	const swapz_u8 *original_bytes[SWAPZ_MAX_RECORDS];
	struct capacity_totals *totals = expected_blocks == ~0U ? &real_directed_totals : &corpus_totals;
	struct selection baseline;
	struct capacity_choice choice, fresh_choice;
	swapz_u8 done;
	unsigned before_blocks, before_requests, raw_cold = 0, raw_scan = 0;
	unsigned long long before_holes;
	unsigned baseline_cold = 0, baseline_scan = 0, chosen_cold = 0, chosen_scan = 0;
	clock_t start, baseline_write;
	CHECK(count <= SWAPZ_MAX_RECORDS && source_count <= SWAPZ_MAX_RECORDS && compressed <= count);
	if (!compressed) return 0;
	if (!disk.storage) disk.storage = calloc(PHYSICAL_BLOCKS, SWAPZ_BLOCK_BYTES);
	CHECK(disk.storage);
	for (unsigned index = 0; index < count; ++index) {
		unsigned slot = ordered[index].logical_page;
		CHECK(slot >= first_slot && slot - first_slot < source_count);
		original_bytes[index] = source_pages[slot - first_slot];
		pages[index] = ordered[index];
		pages[index].logical_page = index;
		raw_pages[index] = (struct swapz_compressed_page){.logical_page = index,
			.payload = original_bytes[index], .length = SWAPZ_BLOCK_BYTES,
			.encoding = SWAPZ_ENCODING_LZ4, .raw = 1};
		if (pages[index].raw) CHECK(!memcmp(pages[index].payload, original_bytes[index], SWAPZ_BLOCK_BYTES));
	}
	CHECK(fixture(cursor) == 0);
	CHECK(select_placement(pages, count, cap, &baseline) == 0 && baseline.candidates == compressed);
	if (expected_blocks != ~0U) {
		CHECK(baseline.compressed.extents == expected_blocks);
		CHECK(capacity(&baseline.compressed) == expected_capacity);
		CHECK(baseline.compressed.requests == expected_requests);
	}
	CHECK(compare_capacity(pages, &baseline, &choice, totals, 0) == 0);
	before_blocks = disk.write_blocks; before_requests = disk.write_calls; before_holes = authority.alignment_hole_blocks_foreground;
	start = clock();
	CHECK(swapz_engine_write_window_batched_read_cap(&engine, pages, count, &done, cap) == 0 && done == count);
	baseline_write = clock() - start;
	totals->baseline_write_ticks += baseline_write;
	CHECK(disk.write_blocks - before_blocks == baseline.compressed.extents);
	CHECK(disk.write_calls - before_requests == baseline.compressed.requests);
	CHECK(authority.alignment_hole_blocks_foreground - before_holes == baseline.compressed.holes);
	for (unsigned i = 0; i < count; ++i)
		CHECK(maps[i].start_block == baseline.compressed.start[i] && maps[i].extent_blocks == baseline.compressed.blocks[i]);
	CHECK(verify_originals(pages, count, cap, original_bytes, &baseline_cold, &baseline_scan) == 0);
	CHECK(fixture(cursor) == 0);
	before_blocks = disk.write_blocks; before_requests = disk.write_calls; before_holes = authority.alignment_hole_blocks_foreground;
	CHECK(swapz_engine_write_window_batched_read_cap(&engine, raw_pages, count, &done, cap) == 0 && done == count);
	CHECK(disk.write_blocks - before_blocks == baseline.raw.extents && baseline.raw.extents == count);
	CHECK(disk.write_calls - before_requests == baseline.raw.requests);
	CHECK(authority.alignment_hole_blocks_foreground - before_holes == baseline.raw.holes);
	for (unsigned i = 0; i < count; ++i) CHECK(maps[i].start_block == baseline.raw.start[i]);
	CHECK(verify_originals(raw_pages, count, cap, original_bytes, &raw_cold, &raw_scan) == 0);
	CHECK(raw_cold == count && raw_scan == count);
	++exact_raw_alternatives;
	if (choice.split) {
		CHECK(fixture(cursor) == 0);
		CHECK(select_placement(pages, count, cap, &baseline) == 0);
		CHECK(choose_capacity_split(pages, &baseline, &fresh_choice) == 0 && fresh_choice.split == choice.split);
		CHECK(!memcmp(&choice.placement, &fresh_choice.placement, sizeof(choice.placement)));
		before_blocks = disk.write_blocks; before_requests = disk.write_calls; before_holes = authority.alignment_hole_blocks_foreground;
		start = clock();
		CHECK(execute_capacity_split(pages, &baseline, &choice, &done) == 0 && done == count);
		totals->chosen_write_ticks += clock() - start;
		CHECK(disk.write_blocks - before_blocks == choice.placement.extents);
		CHECK(disk.write_calls - before_requests == choice.placement.requests);
		CHECK(authority.alignment_hole_blocks_foreground - before_holes == choice.placement.holes);
		for (unsigned i = 0; i < count; ++i)
			CHECK(maps[i].start_block == choice.placement.start[i] && maps[i].extent_blocks == choice.placement.blocks[i]);
		CHECK(verify_originals(pages, count, cap, original_bytes, &chosen_cold, &chosen_scan) == 0);
		fprintf(stderr,"REAL_CAPACITY_WITNESS count=%u compressed=%u cap=%u cursor=%u split=%u M=%u C_before=%u C_after=%u cold_before=%u cold_after=%u scan_before=%u scan_after=%u\n",
			count, compressed, cap, cursor, choice.split, choice.placement.extents,
			capacity(&baseline.compressed), capacity(&choice.placement), baseline_cold, chosen_cold, baseline_scan, chosen_scan);
	} else {
		chosen_cold = baseline_cold; chosen_scan = baseline_scan;
		totals->chosen_write_ticks += baseline_write;
	}
	totals->baseline_cold += baseline_cold; totals->baseline_scan += baseline_scan;
	totals->chosen_cold += chosen_cold; totals->chosen_scan += chosen_scan;
	return 0;
}

/* Valid original pages approximate the earlier directed synthetic length
 * witnesses; never label arbitrary synthetic payload bytes as LZ4. */
static int real_directed(void)
{
	static const unsigned lengths[16] = {3238,2429,2393,1374,370,3472,724,454,2188,279,2421,2164,619,1902,1447,1689};
	struct swapz_compressed_page pages[16];
	uint32_t state = 0x147a5001U;
	for (unsigned trial = 0; trial < 16; ++trial) {
		for (unsigned index = 0; index < 16; ++index) {
			unsigned entropy = lengths[index] - 25U;
			int length;
			if (trial) entropy = 128U + (lengths[index] + 37U * trial + 97U * index) % 3200U;
			memset(real_originals[index], 0, SWAPZ_BLOCK_BYTES);
			for (unsigned byte = 0; byte < entropy; ++byte) {
				state ^= state << 13; state ^= state >> 17; state ^= state << 5;
				real_originals[index][byte] = (swapz_u8)state;
			}
			length = LZ4_compress_default((const char *)real_originals[index],
				(char *)real_compressed[index], SWAPZ_BLOCK_BYTES, SWAPZ_MAX_COMPRESSED);
			CHECK(length > 0);
			pages[index] = (struct swapz_compressed_page){.logical_page = index,
				.payload = real_compressed[index], .length = (swapz_u16)length,
				.encoding = SWAPZ_ENCODING_LZ4};
		}
		CHECK(round147_capacity_corpus(pages, 16, 16, 2, 251,
			real_originals, 16, 0, ~0U, 0, 0) == 0);
	}
	CHECK(real_directed_totals.alternatives > 0);
	return 0;
}

int round147_capacity_finish(void)
{
	CHECK(corpus_totals.cases && real_directed() == 0);
	/* Preserve historical CSV stdout by putting new summaries on stderr. */
	fprintf(stderr,"R147_CORPUS_SUMMARY_START\n");
	/* These summaries are printed by the same helper in the standalone test;
	 * use separate stderr records here to keep CSV schema unchanged. */
	for (unsigned index = 0; index < 2; ++index) {
		const struct capacity_totals *t = index ? &real_directed_totals : &corpus_totals;
		fprintf(stderr,"REAL_CAPACITY %s cases=%u oracle_better=%u same_m_better=%u oracle_less_m=%u alternatives=%u rescues=%u optimal=%u baseline_M=%u baseline_tail=%u oracle_M=%u oracle_tail=%u chosen_M=%u chosen_tail=%u baseline_requests=%u chosen_requests=%u baseline_cold=%u chosen_cold=%u baseline_scan=%u chosen_scan=%u baseline_quote_cpu_s=%.6f oracle_cpu_s=%.6f selection_cpu_s=%.6f baseline_write_cpu_s=%.6f chosen_write_cpu_s=%.6f\n",
			index ? "directed" : "R145_default", t->cases, t->oracle_better, t->same_m_better, t->oracle_less_m,
			t->alternatives, t->rescues, t->optimal, t->baseline_blocks, t->baseline_holes, t->oracle_blocks,
			t->oracle_holes, t->chosen_blocks, t->chosen_holes, t->baseline_requests, t->chosen_requests,
			t->baseline_cold, t->chosen_cold, t->baseline_scan, t->chosen_scan,
			(double)t->baseline_quote_ticks / CLOCKS_PER_SEC, (double)t->oracle_ticks / CLOCKS_PER_SEC,
			(double)t->selection_ticks / CLOCKS_PER_SEC, (double)t->baseline_write_ticks / CLOCKS_PER_SEC,
			(double)t->chosen_write_ticks / CLOCKS_PER_SEC);
	}
	fprintf(stderr,"REAL_CAPACITY_PASS verified_original_reads=%u exact_raw_alternatives=%u extra_scratch_bytes=%zu directed_retained_bytes=%zu\n",
		verified_original_reads, exact_raw_alternatives, sizeof(decoded_page)+sizeof(restored_page)+sizeof(decode_scratch)+sizeof(stored_page),
		sizeof(real_originals)+sizeof(real_compressed));
	free(disk.storage); disk.storage = NULL;
	return 0;
}
