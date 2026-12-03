// SPDX-License-Identifier: GPL-2.0-only
/* Single-thread fixture exclusively owns actual authority and scratch. */
#include <errno.h>
#include <stdio.h>
#include <string.h>
#include "authority.h"

#define PHYSICAL 1024U
#define LOGICAL 16U
#define CHECK(x) do { if (!(x)) { \
	fprintf(stderr, "%d: %s\n", __LINE__, #x); return 1; \
} } while (0)

static struct swapz_authority a;
static struct swapz_map maps[LOGICAL];
static swapz_u16 live[PHYSICAL];
static swapz_u8 classes[PHYSICAL], roles[4];
static swapz_u64 scratch[PHYSICAL];
static swapz_u8 bytes[SWAPZ_MAX_EXTENT_BYTES];
static struct swapz_live_census result;

static int census(void)
{
	return swapz_live_census(&a, a.next_sequence, scratch, PHYSICAL, &result);
}

static int packed(const swapz_u32 *pages, swapz_u8 count, swapz_u8 blocks)
{
	struct swapz_decoded records[3];
	struct swapz_ram_extent builder;
	struct swapz_tx tx;
	/* Actual data-only authority publication, not a byte-decoder test. */
	swapz_u8 payload[1000];
	swapz_u8 index;

	CHECK(!swapz_stage(&a, pages, count, blocks, &tx));
	CHECK(!swapz_ram_extent_begin(&builder, bytes, blocks * SWAPZ_BLOCK_BYTES,
				      tx.sequence, records, count));
	for (index = 0; index < count; ++index) {
		memset(payload, index + 1, sizeof(payload));
		CHECK(!swapz_ram_extent_append(&builder, pages[index],
			tx.records[index].generation, payload, sizeof(payload),
			SWAPZ_ENCODING_LZ4));
		CHECK(!swapz_bind_compressed_record(&a, &tx, index,
			records[index].payload_offset, records[index].payload_length,
			records[index].payload_crc32c, records[index].encoding));
	}
	CHECK(!swapz_ram_extent_seal(&builder));
	CHECK(!swapz_mark_compressed_data_only(&a, &tx));
	CHECK(!swapz_finish(&a, &tx, bytes, blocks * SWAPZ_BLOCK_BYTES, blocks, 0));
	return 0;
}

static int raw(swapz_u32 page)
{
	struct swapz_tx tx;
	CHECK(!swapz_stage(&a, &page, 1, 1, &tx));
	memset(bytes, 0xa5, SWAPZ_BLOCK_BYTES);
	CHECK(!swapz_finish_raw(&a, &tx, bytes, 1, 0));
	return 0;
}

int main(void)
{
	const swapz_u32 pages[] = {1, 2, 3};
	struct swapz_tx tx;
	struct swapz_live_census previous;
	swapz_u32 start, index, generation;

	CHECK(!swapz_authority_init(&a, maps, live, classes, LOGICAL, PHYSICAL));
	a.reuse_dead_segments = 1;
	CHECK(!swapz_enable_segment_rotation(&a, roles, 4));
	CHECK(!census() && result.live_blocks == 0 && result.zero_or_unmapped_pages == LOGICAL);
	CHECK(!packed(pages, 3, 1));
	CHECK(!census() && result.packed_pages == 3 && result.live_blocks == 1 && result.extents_1 == 1);
	printf("packed Nmap=3 M=1\n");
	start = maps[1].start_block;
	previous = result;
	live[start]--;
	CHECK(census() == -EUCLEAN && !memcmp(&previous, &result, sizeof(result)));
	live[start]++;
	maps[2].record_index = maps[1].record_index;
	CHECK(census() == -EUCLEAN);
	maps[2].record_index = 1;
	CHECK(!raw(1));
	CHECK(!census() && result.raw_pages == 1 && result.packed_pages == 2 && result.live_blocks == 2);
	CHECK(!swapz_discard_page(&a, 2) && !census() && result.live_blocks == 2);
	CHECK(!swapz_discard_page(&a, 3) && !census() && result.live_blocks == 1 && classes[start] == 1);
	printf("overwrite/discard dead extent ignored; raw Nmap=1 M=1\n");
	CHECK(!packed(pages + 1, 2, 2));
	start = maps[2].start_block;
	classes[start + 1] = 1;
	CHECK(census() == -EUCLEAN);
	classes[start + 1] = 0;
	generation = maps[2].generation;
	maps[2].generation = 0;
	CHECK(census() == -EUCLEAN);
	maps[2].generation = generation;
	CHECK(!census());
	maps[2].reserved = 1;
	CHECK(census() == -EOPNOTSUPP);
	maps[2].reserved = 0;
	live[PHYSICAL - 1] = 1;
	CHECK(census() == -EUCLEAN);
	live[PHYSICAL - 1] = 0;
	CHECK(!census());
	CHECK(swapz_live_census(&a, a.next_sequence - 1, scratch, PHYSICAL, &result) == -ESTALE);
	CHECK(swapz_live_census(&a, a.next_sequence, scratch, PHYSICAL - 1, &result) == -EINVAL);
	CHECK(!swapz_stage(&a, pages, 1, 1, &tx));
	CHECK(census() == -EBUSY);
	CHECK(!swapz_batch_pause(&a, &tx));
	CHECK(census() == -EBUSY);
	CHECK(!swapz_batch_resume(&a, &tx));
	CHECK(!swapz_abort(&a, &tx));
	CHECK(!census() && result.live_blocks == 3);
	CHECK(a.abandoned_blocks == 1);
	CHECK(!packed(pages, 3, 4));
	CHECK(!census() && result.extents_4 == 1 && result.live_blocks == 4);
	CHECK(!swapz_discard_page(&a, 2) && !swapz_discard_page(&a, 3));
	CHECK(!packed(pages, 1, 1));
	CHECK(!census() && result.packed_pages == 1 && result.live_blocks == 1);
	printf("corrupt refs/duplicate/interior/generation/typed/orphan/stale/scratch/pending refused; abandon excluded; 4-block and singleton checked\n");
	CHECK(!swapz_authority_init(&a, maps, live, classes, LOGICAL, PHYSICAL));
	a.reuse_dead_segments = 1;
	CHECK(!swapz_enable_segment_rotation(&a, roles, 4));
	for (index = 0; index < SWAPZ_SEGMENT_BLOCKS; ++index)
		CHECK(!raw(1));
	CHECK(!raw(2));
	CHECK(!census() && result.live_blocks == 2);
	CHECK(!swapz_gc_begin_rotation(&a, 0));
	CHECK(census() == -EBUSY);
	CHECK(!raw(1));
	CHECK(!swapz_gc_commit_rotation(&a, 0));
	CHECK(!census() && result.raw_pages == 2 && result.live_blocks == 2);
	printf("actual GC rotation Nmap=2 M=2; C unknown\n");
	return 0;
}
