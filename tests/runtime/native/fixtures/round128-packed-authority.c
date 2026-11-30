// SPDX-License-Identifier: GPL-2.0-only
/* R128 opt-in actual authority + storage + codec + extent host integration.
 * RAM lower receipts are test fixtures, never a native or physical ACK. */
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "zswap-original-storage.h"

enum { PAGES = 64, BLOCKS = 2048, MEDIA_BLOCKS = 32 };
static struct swapz_authority authority;
static struct swapz_shared_storage storage;
static struct swapz_map maps[PAGES], before[PAGES];
static struct swapz_map bounded_maps[SWAPZ_SHARED_PACKED_MAX_LOGICAL_PAGES + 1U];
static swapz_u16 live[BLOCKS];
static swapz_u8 classes[BLOCKS], media[MEDIA_BLOCKS][SWAPZ_BLOCK_BYTES];
static swapz_u8 payload[8][SWAPZ_BLOCK_BYTES], output[SWAPZ_BLOCK_BYTES];
static struct swapz_authority_import_spec specs[8];
static struct swapz_original_extent_input inputs[8];
static struct swapz_shared_original_packed_item items[8];
static struct swapz_original_extent_record records[8];
static struct swapz_original_extent extent;
static struct swapz_tx tx;
static unsigned int checks, writes, flushes, leases, lease_ids[16];
static int lower_error, flush_error, short_write, no_decoder_after, check_publish;
static int lost_write, excess_write, lost_read, short_read, dedicated, reenter;
static void check_reentry(void);

#define CHECK(expr) do { ++checks; if (!(expr)) { \
	fprintf(stderr, "SEMANTIC_FAIL line=%d %s\n", __LINE__, #expr); exit(77); \
	} } while (0)

static int lower_write(void *context, swapz_u32 start, const swapz_u8 *image,
	swapz_u32 length, swapz_u32 *completed)
{
	CHECK(context == &storage && start < MEDIA_BLOCKS && length == SWAPZ_BLOCK_BYTES);
	CHECK(authority.in_flight && (!!authority.shared_packed_sequence != !!dedicated));
	check_reentry();
	CHECK(!authority.shared_unissued_sequence && !live[start]);
	CHECK(!memcmp(before, maps, sizeof(maps)));
	++writes;
	memcpy(media[start], image, length);
	if (!lost_write)
		*completed = short_write ? length - 1U : length + (excess_write ? 1U : 0U);
	return lower_error;
}
static int lower_flush(void *context)
{
	CHECK(context == &storage && authority.in_flight);
	CHECK(!memcmp(before, maps, sizeof(maps)));
	++flushes;
	check_reentry();
	return flush_error;
}
static int lower_read(void *context, swapz_u32 start, swapz_u8 *image,
	swapz_u32 length, swapz_u32 *completed)
{
	CHECK(context == &storage && start < MEDIA_BLOCKS && length == SWAPZ_BLOCK_BYTES);
	memcpy(image, media[start], length);
	if (!lost_read)
		*completed = short_read ? length - 1U : length;
	return 0;
}
static void *decoder_get(void *context, swapz_u8 codec, swapz_u8 version)
{
	unsigned int slot;

	CHECK(context == &storage && (codec == 1U || codec == 2U) && version == 1U);
	check_reentry();
	if (no_decoder_after == 0)
		return NULL;
	if (no_decoder_after > 0)
		--no_decoder_after;
	for (slot = 0; slot < 16U; ++slot)
		if (!lease_ids[slot]) {
			lease_ids[slot] = codec;
			++leases;
			return &lease_ids[slot];
		}
	return NULL;
}
static void decoder_put(void *context, void *lease)
{
	unsigned int *slot = lease;

	CHECK(context == &storage && leases && *slot);
	check_reentry();
	if (check_publish)
		CHECK(!authority.in_flight && maps[0].generation == 2U &&
		      maps[1].generation == 2U && maps[0].start_block == maps[1].start_block &&
		      live[maps[0].start_block] == 2U);
	*slot = 0;
	--leases;
}
static const struct swapz_original_storage_ops ops = {
	.context = &storage, .write = lower_write, .flush = lower_flush,
	.read = lower_read, .decoder_get = decoder_get, .decoder_put = decoder_put,
};

static void reset(void)
{
	CHECK(!leases);
	CHECK(!swapz_authority_init(&authority, maps, live, classes, PAGES, BLOCKS));
	CHECK(!swapz_shared_storage_init(&storage, &authority, &ops));
	memset(media, 0, sizeof(media));
	writes = flushes = 0;
	lower_error = flush_error = short_write = check_publish = 0;
	no_decoder_after = -1;
	lost_write = excess_write = lost_read = short_read = dedicated = reenter = 0;
}
static void prepare(swapz_u8 count, swapz_u32 generation)
{
	swapz_u8 index;

	for (index = 0; index < count; ++index) {
		swapz_u16 length = (swapz_u16)(count == 2U ?
			(index == 0U ? 3568U : 528U) : 500U);
		swapz_u8 codec = (swapz_u8)(index % 2U + 1U);

		memset(payload[index], (int)(index + generation), length);
		specs[index] = (struct swapz_authority_import_spec) {
			.source_swap_slot = index, .source_entry_identity = index + 1U,
			.source_store_generation = generation, .gc_epoch = 1U,
			.logical_page = index, .compressed_length = length,
			.codec = codec, .codec_version = 1U, .requested_fua = 1U,
			.original_sha256 = {0x51},
			.compressed_crc32c = swapz_crc32c_bytes(payload[index], length),
		};
		inputs[index] = (struct swapz_original_extent_input) {
			.bytes = payload[index], .bytes_available = length, .logical_page = index,
			.generation = generation, .length = length, .decoded_length = SWAPZ_BLOCK_BYTES,
			.crc32c = specs[index].compressed_crc32c, .representation = 0x5aU,
			.codec = codec, .version = 1U,
		};
	}
	memcpy(before, maps, sizeof(maps));
}
static int write_packed(swapz_u8 count)
{
	return swapz_shared_storage_write_packed(&storage, specs, inputs, count);
}
static void check_reentry(void)
{
	if (!reenter)
		return;
	CHECK(storage.packed_busy);
	CHECK(swapz_shared_storage_close(&storage) == -EINVAL);
	CHECK(swapz_shared_storage_write_packed(&storage, specs, inputs, 2U) == -EINVAL);
	CHECK(swapz_shared_storage_write(&storage, specs, inputs) == -EINVAL);
	CHECK(swapz_shared_storage_read(&storage, 1U, output, sizeof(output)) == -EINVAL);
}
static void discard_all(swapz_u8 count)
{
	for (swapz_u8 index = 0; index < count; ++index) {
		CHECK(!swapz_prevalidate_discard_range(&authority, index, 1U));
		CHECK(!swapz_discard_page(&authority, index));
	}
	CHECK(!swapz_shared_storage_close(&storage));
	CHECK(!leases);
}
static void packed_boundaries(void)
{
	for (swapz_u8 count = 2U; count <= 8U; ++count) {
		reset();
		prepare(count, 1U);
		CHECK(!write_packed(count));
		CHECK(writes == 1U && flushes == 1U && leases == count);
		CHECK(authority.committed_blocks == 1U && live[0] == count && classes[0] == 1U);
		CHECK(swapz_prevalidate_discard_range(&authority, 0U, count) == -EOPNOTSUPP);
		for (swapz_u8 index = 0; index < count; ++index) {
			swapz_u64 pin;
			struct swapz_shared_storage_snapshot snapshot;
			CHECK(maps[index].valid && !maps[index].raw && maps[index].shared_extent &&
			      (maps[index].state & SWAPZ_MAP_ORIGINAL) &&
			      maps[index].start_block == 0U && maps[index].generation == 1U &&
			      maps[index].record_index == index);
			CHECK(!swapz_shared_original_pin(&authority, index, &pin));
			CHECK(!swapz_shared_storage_read_pinned(&storage, pin, output, sizeof(output), &snapshot));
			CHECK(snapshot.spec.codec == specs[index].codec &&
			      !memcmp(output, payload[index], specs[index].compressed_length));
			CHECK(!swapz_shared_original_put(&authority, pin));
		}
		if (count == 8U) {
			prepare(2U, 2U);
			CHECK(write_packed(2U) == -ENOSPC && writes == 1U);
		}
		discard_all(count);
		CHECK(!live[0]);
	}
}
static void refusal_and_quarantine(void)
{
	reset();
	prepare(2U, 1U);
	specs[1].source_swap_slot = specs[0].source_swap_slot;
	CHECK(write_packed(2U) == -EEXIST);
	prepare(2U, 1U);
	specs[1].source_entry_identity = specs[0].source_entry_identity;
	CHECK(write_packed(2U) == -EEXIST);
	prepare(2U, 1U);
	inputs[1].generation = 2U;
	CHECK(write_packed(2U) == -ESTALE);
	prepare(2U, 1U);
	payload[1][0] ^= 1U;
	CHECK(write_packed(2U) == -EBADMSG);
	prepare(2U, 1U);
	no_decoder_after = 1;
	CHECK(write_packed(2U) == -EAGAIN && !leases);
	no_decoder_after = -1;
	authority.reuse_dead_segments = 1U;
	CHECK(write_packed(2U) == -EOPNOTSUPP);
	authority.reuse_dead_segments = 0U;
	CHECK(!writes && !authority.next_block && !memcmp(before, maps, sizeof(maps)));
	authority.next_block = authority.physical_blocks - authority.reserve_blocks;
	CHECK(write_packed(2U) == -ENOSPC && !writes && !leases);
	authority.next_block = 0U;
	prepare(2U, 1U);
	specs[1].logical_page = specs[0].logical_page;
	inputs[1].logical_page = inputs[0].logical_page;
	CHECK(write_packed(2U) < 0 && !writes && !leases);
	prepare(2U, 1U);
	short_write = 1;
	CHECK(write_packed(2U) == -EIO);
	CHECK(writes == 1U && !flushes && !leases && authority.next_block == 1U &&
	      authority.abandoned_blocks == 1U && !memcmp(before, maps, sizeof(maps)));
	short_write = 0;
	lower_error = -EIO;
	CHECK(write_packed(2U) == -EIO && authority.next_block == 2U && !leases);
	lower_error = 0;
	flush_error = -EIO;
	CHECK(write_packed(2U) == -EIO && authority.next_block == 3U && !leases);
	CHECK(authority.abandoned_blocks == 3U && !memcmp(before, maps, sizeof(maps)));
	flush_error = 0;
	CHECK(!write_packed(2U));
	CHECK(maps[0].start_block == 3U && maps[1].start_block == 3U);
	discard_all(2U);
}
static void replace_with_old_pin(void)
{
	swapz_u64 pin;
	reset();
	prepare(2U, 1U);
	CHECK(!write_packed(2U));
	CHECK(!swapz_shared_original_pin(&authority, 0U, &pin));
	prepare(2U, 2U);
	specs[1].source_store_generation = 1U;
	CHECK(write_packed(2U) == -ESTALE && writes == 1U && leases == 2U);
	prepare(2U, 2U);
	short_write = 1;
	CHECK(write_packed(2U) == -EIO && leases == 2U && live[0] == 2U);
	CHECK(!memcmp(before, maps, sizeof(maps)));
	short_write = 0;
	specs[0].source_entry_identity = 101U;
	specs[1].source_entry_identity = 102U;
	check_publish = 1;
	CHECK(!write_packed(2U));
	check_publish = 0;
	CHECK(leases == 3U && !live[0] && live[2] == 2U);
	CHECK(swapz_shared_original_segment_pinned(&authority, 0U));
	CHECK(!swapz_shared_storage_read(&storage, pin, output, sizeof(output)));
	for (swapz_u32 offset = 0; offset < 3568U; ++offset)
		CHECK(output[offset] == 1U);
	/* The old source identity exists only in a retired pinned reader.
	 * A different logical page cannot claim it while that debt lives. */
	prepare(2U, 1U);
	for (swapz_u8 index = 0; index < 2U; ++index) {
		specs[index].source_swap_slot = index + 2U;
		specs[index].logical_page = index + 2U;
		inputs[index].logical_page = index + 2U;
	}
	CHECK(write_packed(2U) == -EEXIST);
	CHECK(!memcmp(before, maps, sizeof(maps)) && leases == 3U);
	CHECK(!swapz_shared_original_put(&authority, pin));
	CHECK(!swapz_shared_original_segment_pinned(&authority, 0U));
	CHECK(leases == 2U);
	discard_all(2U);
}
static void stage_image(void)
{
	CHECK(!swapz_original_extent_begin(&extent, storage.image, SWAPZ_BLOCK_BYTES,
		records, sizeof(records), 8U, SWAPZ_ORIGINAL_EXTENT_CONSERVATIVE,
		SWAPZ_ORIGINAL_EXTENT_PACKED));
	CHECK(!swapz_original_extent_pack_4k(&extent, inputs, 3U));
	for (swapz_u8 index = 0; index < 3U; ++index)
		items[index] = (struct swapz_shared_original_packed_item) {
			.spec = specs[index], .offset = records[index].offset,
			.generation = inputs[index].generation,
		};
}
static void acquire_items(void)
{
	for (swapz_u8 index = 0; index < 3U; ++index) {
		items[index].decoder = decoder_get(&storage, specs[index].codec, 1U);
		CHECK(items[index].decoder);
	}
}
static void explicit_reservation(void)
{
	struct swapz_tx forged;

	reset();
	prepare(3U, 1U);
	stage_image();
	storage.image[0] = 1U;
	CHECK(swapz_shared_original_packed_preflight(&authority, items, 3U,
		storage.image, SWAPZ_BLOCK_BYTES) == -EBADMSG);
	storage.image[0] = 0U;
	++items[2].offset;
	CHECK(swapz_shared_original_packed_preflight(&authority, items, 3U,
		storage.image, SWAPZ_BLOCK_BYTES) == -EINVAL);
	--items[2].offset;
	acquire_items();
	CHECK(!swapz_shared_original_stage_packed(&authority, items, 3U,
		storage.image, SWAPZ_BLOCK_BYTES, &tx));
	forged = tx;
	++forged.records[2].generation;
	CHECK(swapz_shared_original_cancel_packed(&authority, &forged) == -ESTALE);
	forged = tx;
	++forged.records[0].payload_crc32c;
	CHECK(swapz_shared_original_issue_packed(&authority, &forged) == -ESTALE);
	forged = tx;
	++forged.sequence;
	CHECK(swapz_shared_original_cancel_packed(&authority, &forged) == -ESTALE);
	CHECK(swapz_abort(&authority, &tx) == -EBUSY);
	CHECK(swapz_shared_original_finish_packed(&authority, &tx, storage.image,
		SWAPZ_BLOCK_BYTES, 1U, 0, 1) == -EBUSY);
	CHECK(!swapz_shared_original_cancel_packed(&authority, &tx));
	CHECK(swapz_shared_original_cancel_packed(&authority, &tx) == -ESTALE);
	CHECK(!leases && !authority.next_block && authority.next_sequence == 2U &&
	      !authority.abandoned_blocks && !memcmp(before, maps, sizeof(maps)));
	CHECK(swapz_shared_original_packed_preflight(&authority, items, 3U,
		storage.image, SWAPZ_BLOCK_BYTES) == -EAGAIN);
	/* Ordinary real allocator progress lifts the cancellation throttle. */
	{
		swapz_u32 logical = 63U;
		CHECK(!swapz_stage(&authority, &logical, 1U, 1U, &tx));
		CHECK(!swapz_finish_raw(&authority, &tx, payload[0], 1U, 0));
		CHECK(!swapz_verify_raw(&authority, logical, payload[0]));
		CHECK(!swapz_discard_page(&authority, logical));
	}
	prepare(3U, 1U);
	stage_image();
	acquire_items();
	CHECK(!swapz_shared_original_stage_packed(&authority, items, 3U,
		storage.image, SWAPZ_BLOCK_BYTES, &tx));
	CHECK(!swapz_shared_original_issue_packed(&authority, &tx));
	CHECK(swapz_shared_original_issue_packed(&authority, &tx) == -ESTALE);
	CHECK(swapz_shared_original_cancel_packed(&authority, &tx) == -ESTALE);
	CHECK(swapz_finish(&authority, &tx, storage.image, SWAPZ_BLOCK_BYTES, 1U, 0) == -EBUSY);
	storage.image[records[2].offset] ^= 1U;
	CHECK(swapz_shared_original_finish_packed(&authority, &tx, storage.image,
		SWAPZ_BLOCK_BYTES, 1U, 0, 1) == -EBADMSG);
	CHECK(!leases && authority.abandoned_blocks == 1U && !memcmp(before, maps, sizeof(maps)));
	CHECK(!swapz_shared_storage_close(&storage));
}
static void receipt_and_single_regression(void)
{
	swapz_u64 pin;
	swapz_u32 credit;
	struct swapz_shared_storage_snapshot snapshot, unchanged;

	reset();
	prepare(2U, 1U);
	reenter = 1;
	lost_write = 1;
	CHECK(write_packed(2U) == -EIO && !leases && !storage.packed_busy);
	lost_write = 0;
	excess_write = 1;
	CHECK(write_packed(2U) == -EIO && !leases && !storage.packed_busy);
	excess_write = 0;
	lower_error = 1;
	CHECK(write_packed(2U) == -EIO && !leases);
	lower_error = 0;
	flush_error = 1;
	CHECK(write_packed(2U) == -EIO && !leases);
	flush_error = 0;
	CHECK(authority.abandoned_blocks == 4U && authority.next_block == 4U &&
	      !memcmp(before, maps, sizeof(maps)));
	CHECK(!write_packed(2U) && !storage.packed_busy);
	reenter = 0;
	CHECK(!swapz_shared_original_pin(&authority, 0U, &pin));
	CHECK(swapz_shared_storage_close(&storage) == -EBUSY);
	memset(output, 0x5a, sizeof(output));
	memset(&snapshot, 0x5a, sizeof(snapshot));
	memcpy(&unchanged, &snapshot, sizeof(snapshot));
	lost_read = 1;
	CHECK(swapz_shared_storage_read_pinned(&storage, pin, output, sizeof(output), &snapshot) == -EIO);
	lost_read = 0;
	short_read = 1;
	CHECK(swapz_shared_storage_read_pinned(&storage, pin, output, sizeof(output), &snapshot) == -EIO);
	short_read = 0;
	media[4][maps[0].payload_offset] ^= 1U;
	CHECK(swapz_shared_storage_read_pinned(&storage, pin, output, sizeof(output), &snapshot) == -EBADMSG);
	media[4][maps[0].payload_offset] ^= 1U;
	CHECK(!memcmp(&snapshot, &unchanged, sizeof(snapshot)));
	for (swapz_u32 offset = 0; offset < sizeof(output); ++offset)
		CHECK(output[offset] == 0x5aU);
	CHECK(!swapz_shared_original_put(&authority, pin));
	CHECK(!swapz_discard_page(&authority, 0U));
	CHECK(!swapz_discard_page(&authority, 1U));
	CHECK(!live[4] && !leases);
	/* A dedicated credit still consumes exactly one physical block. */
	prepare(2U, 3U);
	dedicated = 1;
	CHECK(!swapz_shared_storage_reserve(&storage, specs, inputs, &credit));
	CHECK(swapz_shared_storage_commit_reserved(&storage, credit + 1U) == -ESTALE);
	CHECK(!swapz_shared_storage_commit_reserved(&storage, credit));
	CHECK(swapz_shared_storage_commit_reserved(&storage, credit) == -ESTALE);
	CHECK(!maps[0].shared_extent && maps[0].start_block == 5U && live[5] == 1U);
	CHECK(!swapz_shared_original_pin(&authority, 0U, &pin));
	CHECK(!swapz_shared_storage_read(&storage, pin, output, sizeof(output)));
	CHECK(!memcmp(output, payload[0], specs[0].compressed_length));
	CHECK(!swapz_discard_page(&authority, 0U));
	CHECK(leases == 1U && swapz_shared_storage_close(&storage) == -EBUSY);
	CHECK(!swapz_shared_storage_read(&storage, pin, output, sizeof(output)));
	CHECK(!swapz_shared_original_put(&authority, pin));
	CHECK(!leases && !live[5] && !swapz_shared_storage_close(&storage));
}
static void distinct_predecessors(void)
{
	reset();
	prepare(2U, 1U);
	dedicated = 1;
	CHECK(!swapz_shared_storage_write(&storage, specs, inputs));
	memcpy(before, maps, sizeof(maps));
	CHECK(!swapz_shared_storage_write(&storage, specs + 1, inputs + 1));
	CHECK(live[0] == 1U && live[1] == 1U && leases == 2U);
	prepare(2U, 2U);
	dedicated = 0;
	/* An ordinary overlapping reference must defeat the combined proof. */
	maps[63] = (struct swapz_map) { .valid = 1U, .raw = 1U,
		.extent_blocks = 1U, .start_block = 1U };
	CHECK(write_packed(2U) == -EUCLEAN && writes == 2U && leases == 2U);
	memset(&maps[63], 0, sizeof(maps[63]));
	CHECK(!memcmp(before, maps, sizeof(maps)));
	CHECK(!write_packed(2U));
	CHECK(!live[0] && !live[1] && live[2] == 2U && leases == 2U);
	discard_all(2U);
}
static void bounded_geometry(void)
{
	const swapz_u32 maximum = SWAPZ_SHARED_PACKED_MAX_LOGICAL_PAGES;
	swapz_u32 logical = maximum;
	unsigned int baseline_checks = checks;
	swapz_u64 pin;

	/* Oversize is a valid ordinary geometry, not an allocation failure. */
	reset();
	CHECK(!swapz_shared_storage_close(&storage));
	CHECK(!swapz_authority_init(&authority, bounded_maps, live, classes,
		maximum + 1U, BLOCKS));
	CHECK(!swapz_shared_storage_init(&storage, &authority, &ops));
	prepare(2U, 1U);
	CHECK(write_packed(2U) == -E2BIG);
	CHECK(!writes && !flushes && !leases && !authority.in_flight &&
	      !authority.next_block && authority.next_sequence == 1U);
	CHECK(!swapz_stage(&authority, &logical, 1U, 1U, &tx));
	CHECK(!swapz_finish_raw(&authority, &tx, payload[0], 1U, 0));
	CHECK(!swapz_verify_raw(&authority, logical, payload[0]));
	CHECK(!swapz_discard_page(&authority, logical));
	CHECK(!swapz_shared_storage_close(&storage));

	/* Exact bound: the final map is inspected, not skipped as a sentinel. */
	CHECK(!swapz_authority_init(&authority, bounded_maps, live, classes, maximum, BLOCKS));
	CHECK(!swapz_shared_storage_init(&storage, &authority, &ops));
	prepare(3U, 1U);
	stage_image();
	bounded_maps[maximum - 1U] = (struct swapz_map) {
		.valid = 1U, .raw = 1U, .extent_blocks = 1U, .start_block = 0U,
	};
	CHECK(swapz_shared_original_packed_preflight(&authority, items, 3U,
		storage.image, SWAPZ_BLOCK_BYTES) == -EUCLEAN);
	CHECK(!leases && !authority.next_block);
	memset(&bounded_maps[maximum - 1U], 0, sizeof(bounded_maps[0]));
	acquire_items();
	CHECK(!swapz_shared_original_stage_packed(&authority, items, 3U,
		storage.image, SWAPZ_BLOCK_BYTES, &tx));
	/* Deliberate geometry fault, backed by an allocated extra entry. No
	 * issue, cancellation or release may trust the oversized view. */
	++authority.logical_pages;
	CHECK(swapz_shared_original_issue_packed(&authority, &tx) == -E2BIG);
	CHECK(swapz_shared_original_cancel_packed(&authority, &tx) == -ESTALE);
	CHECK(authority.in_flight && authority.shared_unissued_sequence == tx.sequence && leases == 3U);
	--authority.logical_pages;
	CHECK(!swapz_shared_original_issue_packed(&authority, &tx));
	++authority.logical_pages;
	CHECK(swapz_shared_original_finish_packed(&authority, &tx, storage.image,
		SWAPZ_BLOCK_BYTES, 1U, 0, 1) == -E2BIG);
	CHECK(!authority.in_flight && !leases && authority.abandoned_blocks == 1U && !live[0]);
	--authority.logical_pages;
	acquire_items();
	CHECK(!swapz_shared_original_stage_packed(&authority, items, 3U,
		storage.image, SWAPZ_BLOCK_BYTES, &tx));
	CHECK(!swapz_shared_original_issue_packed(&authority, &tx));
	CHECK(!swapz_shared_original_finish_packed(&authority, &tx, storage.image,
		SWAPZ_BLOCK_BYTES, 1U, 0, 1));
	CHECK(live[1] == 3U && leases == 3U);
	CHECK(!swapz_shared_original_pin(&authority, 0U, &pin));
	bounded_maps[maximum - 1U] = (struct swapz_map) {
		.valid = 1U, .raw = 1U, .extent_blocks = 1U, .start_block = 1U,
	};
	CHECK(swapz_prevalidate_discard_range(&authority, 0U, 1U) == -EUCLEAN);
	CHECK(swapz_discard_page(&authority, 0U) == -EUCLEAN);
	CHECK(live[1] == 3U && leases == 3U && bounded_maps[0].valid);
	memset(&bounded_maps[maximum - 1U], 0, sizeof(bounded_maps[0]));
	++authority.logical_pages;
	CHECK(swapz_prevalidate_discard_range(&authority, 0U, 1U) == -E2BIG);
	CHECK(swapz_discard_page(&authority, 0U) == -E2BIG);
	CHECK(live[1] == 3U && leases == 3U);
	--authority.logical_pages;
	CHECK(!swapz_discard_page(&authority, 0U));
	CHECK(leases == 3U && live[1] == 2U);
	CHECK(swapz_shared_storage_close(&storage) == -EBUSY);
	CHECK(!swapz_shared_original_put(&authority, pin));
	CHECK(leases == 2U);
	CHECK(!swapz_discard_page(&authority, 1U));
	/* An ordinary final replacement cannot escape the packed proof budget. */
	logical = 2U;
	++authority.logical_pages;
	CHECK(!swapz_stage(&authority, &logical, 1U, 1U, &tx));
	CHECK(swapz_finish_raw(&authority, &tx, payload[2], 1U, 0) == -E2BIG);
	CHECK(!authority.in_flight && bounded_maps[2].valid && live[1] == 1U && leases == 1U);
	--authority.logical_pages;
	CHECK(!swapz_discard_page(&authority, 2U));
	CHECK(!leases && !live[1] && !swapz_shared_storage_close(&storage));
	printf("PASS packed_bounds checks=%u maximum=%u\n", checks - baseline_checks, maximum);
}
/* Only host-owned memory and fixture callbacks: no device or native MM path. */
static void bind_compound_original_successors(swapz_u8 count, swapz_u8 *image)
{
	swapz_u32 pages[2] = {0U, 1U};
	swapz_u8 index;

	CHECK(count == 2U);
	CHECK(!swapz_stage(&authority, pages, count, 1U, &tx));
	memset(image, 0, SWAPZ_BLOCK_BYTES);
	for (index = 0U; index < count; ++index) {
		swapz_u16 length = 128U;
		swapz_u16 offset = (swapz_u16)(SWAPZ_BLOCK_BYTES - (index + 1U) * length);

		memset(image + offset, (int)(0xa0U + index), length);
		CHECK(!swapz_bind_compressed_record(&authority, &tx, index, offset, length,
			swapz_crc32c_bytes(image + offset, length), SWAPZ_ENCODING_LZ4));
	}
	CHECK(!swapz_mark_compressed_data_only(&authority, &tx));
}

static void packed_transition_cases(void)
{
	unsigned int baseline_checks = checks;
	struct swapz_map original_maps[3];
	swapz_u8 compound_image[SWAPZ_BLOCK_BYTES];
	swapz_u32 logical;
	swapz_u64 pin;

	/* Reproduce a nonfinal RAW replacement: one hidden ordinary mapping
	 * cannot decrease 3 live packed records to 2 on an issued block. */
	reset();
	prepare(3U, 1U);
	CHECK(!write_packed(3U));
	memcpy(original_maps, maps, sizeof(original_maps));
	CHECK(live[0] == 3U && leases == 3U);
	CHECK(!swapz_shared_original_pin(&authority, 0U, &pin));
	logical = 0U;
	CHECK(!swapz_stage(&authority, &logical, 1U, 1U, &tx));
	maps[63] = (struct swapz_map) {
		.valid = 1U, .raw = 1U, .extent_blocks = 1U, .start_block = 0U,
	};
	CHECK(swapz_finish_raw(&authority, &tx, payload[0], 1U, 0) == -EUCLEAN);
	CHECK(swapz_finish_raw(&authority, &tx, payload[0], 1U, 0) == -ESTALE);
	CHECK(!authority.shared_packed_sequence && !authority.shared_unissued_sequence);
	CHECK(!memcmp(original_maps, maps, sizeof(original_maps)));
	CHECK(live[0] == 3U && leases == 3U && authority.abandoned_blocks == 1U);
	CHECK(!authority.in_flight && authority.next_block == 2U);
	CHECK(swapz_shared_storage_close(&storage) == -EBUSY);
	CHECK(!swapz_shared_storage_read(&storage, pin, output, sizeof(output)));
	CHECK(!memcmp(output, payload[0], specs[0].compressed_length));
	memset(&maps[63], 0, sizeof(maps[63]));
	CHECK(!swapz_stage(&authority, &logical, 1U, 1U, &tx));
	CHECK(!swapz_finish_raw(&authority, &tx, payload[0], 1U, 0));
	CHECK(maps[0].raw && maps[0].start_block == 2U && live[0] == 2U);
	CHECK(leases == 3U); /* Retired reader owns the old decoder. */
	CHECK(swapz_shared_original_segment_pinned(&authority, 0U));
	CHECK(!swapz_verify_raw(&authority, logical, payload[0]));
	CHECK(!swapz_shared_storage_read(&storage, pin, output, sizeof(output)));
	CHECK(!swapz_shared_original_put(&authority, pin));
	CHECK(!swapz_shared_original_segment_pinned(&authority, 0U));
	CHECK(leases == 2U);
	discard_all(3U);

	/* Batch successor, one of three old packed members stays behind.
	 * The authoritative old source must be proved before ANY map commit. */
	reset();
	prepare(3U, 1U);
	CHECK(!write_packed(3U));
	memcpy(original_maps, maps, sizeof(original_maps));
	bind_compound_original_successors(2U, compound_image);
	maps[63] = (struct swapz_map) {
		.valid = 1U, .raw = 1U, .extent_blocks = 1U, .start_block = 0U,
	};
	CHECK(swapz_finish(&authority, &tx, compound_image, SWAPZ_BLOCK_BYTES, 1U, 0) == -EUCLEAN);
	CHECK(swapz_finish(&authority, &tx, compound_image, SWAPZ_BLOCK_BYTES, 1U, 0) == -ESTALE);
	CHECK(!memcmp(original_maps, maps, sizeof(original_maps)));
	CHECK(live[0] == 3U && leases == 3U && authority.abandoned_blocks == 1U);
	CHECK(!authority.in_flight && authority.next_block == 2U);
	memset(&maps[63], 0, sizeof(maps[63]));
	bind_compound_original_successors(2U, compound_image);
	CHECK(!swapz_finish(&authority, &tx, compound_image, SWAPZ_BLOCK_BYTES, 1U, 0));
	CHECK(swapz_finish(&authority, &tx, compound_image, SWAPZ_BLOCK_BYTES, 1U, 0) == -ESTALE);
	CHECK(live[0] == 1U && live[2] == 2U && leases == 1U);
	CHECK(maps[0].start_block == maps[1].start_block && maps[0].start_block == 2U);
	CHECK(maps[2].start_block == 0U && (maps[2].state & SWAPZ_MAP_ORIGINAL));
	/* This standalone authority has no configured generic segment-count
	 * metadata; generic compound prevalidation refuses segment_index. Direct
	 * single-page retirement is supported, and the original packed member
	 * still runs its authenticated independent preflight. */
	CHECK(!swapz_discard_page(&authority, 0U));
	CHECK(!swapz_discard_page(&authority, 1U));
	CHECK(!swapz_prevalidate_discard_range(&authority, 2U, 1U));
	CHECK(!swapz_discard_page(&authority, 2U));
	CHECK(!leases && !live[0] && !live[2] && !swapz_shared_storage_close(&storage));

	/* Packed-to-packed replacement fails before lower callbacks when the
	 * predecessor has a hidden ordinary alias, then succeeds once removed. */
	reset();
	prepare(3U, 1U);
	CHECK(!write_packed(3U));
	memcpy(original_maps, maps, sizeof(original_maps));
	prepare(2U, 2U);
	maps[63] = (struct swapz_map) {
		.valid = 1U, .raw = 1U, .extent_blocks = 1U, .start_block = 0U,
	};
	CHECK(write_packed(2U) == -EUCLEAN);
	CHECK(writes == 1U && flushes == 1U && !authority.in_flight);
	CHECK(!authority.shared_packed_sequence);
	CHECK(!memcmp(original_maps, maps, sizeof(original_maps)) && live[0] == 3U);
	CHECK(leases == 3U && authority.next_block == 1U && !authority.abandoned_blocks);
	memset(&maps[63], 0, sizeof(maps[63]));
	CHECK(!write_packed(2U));
	CHECK(writes == 2U && flushes == 2U && live[0] == 1U && live[1] == 2U);
	CHECK(authority.committed_blocks == 2U);
	CHECK(leases == 3U);
	discard_all(3U);

	printf("PASS packed_transitions checks=%u\n", checks - baseline_checks);
}

int main(void)
{
	packed_boundaries();
	refusal_and_quarantine();
	replace_with_old_pin();
	explicit_reservation();
	receipt_and_single_regression();
	distinct_predecessors();
	printf("PASS packed_authority checks=%u\n", checks);
	bounded_geometry();
	packed_transition_cases();
	return 0;
}
