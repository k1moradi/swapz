// SPDX-License-Identifier: GPL-2.0-only
/* Exercise the exact shared allocator and packed destination, not a model.
 * Unsupported profile rejection must precede get, stage and lower I/O. */
#define main round089_original_fixture_main
#include "round089-shared-original-storage.c"
#undef main

static swapz_u8 packed_bytes[2][321];
static struct swapz_authority_import_spec packed_specs[2];
static struct swapz_original_extent_input packed_inputs[2];

static void prepare_packed(void)
{
	unsigned int record_index, byte_index;

	for (record_index = 0; record_index < 2U; ++record_index) {
		const swapz_u32 logical_page = (swapz_u32)record_index + 1U;
		struct swapz_authority_import_spec *source = &packed_specs[record_index];
		struct swapz_original_extent_input *original = &packed_inputs[record_index];
		for (byte_index = 0; byte_index < sizeof(packed_bytes[0]); ++byte_index)
			packed_bytes[record_index][byte_index] = (swapz_u8)(byte_index + record_index * 3U);
		packed_bytes[record_index][0] = (swapz_u8)(record_index ? 17U : 16U);
		packed_bytes[record_index][1] = 1U;
		*source = (struct swapz_authority_import_spec) {
			.source_swap_slot = logical_page,
			.source_entry_identity = 17U + (swapz_u64)record_index,
			.source_store_generation = 3U,
			.gc_epoch = 1U,
			.logical_page = logical_page,
			.compressed_length = (swapz_u16)sizeof(packed_bytes[0]),
			.codec = 2U,
			.codec_version = 1U,
			.requested_fua = 1U,
			.original_sha256 = {0x51U},
		};
		source->compressed_crc32c = swapz_crc32c_bytes(packed_bytes[record_index],
								   (swapz_u32)sizeof(packed_bytes[0]));
		*original = (struct swapz_original_extent_input) {
			.bytes = packed_bytes[record_index],
			.bytes_available = (swapz_u32)sizeof(packed_bytes[0]),
			.logical_page = logical_page,
			.generation = 1U,
			.length = (swapz_u32)sizeof(packed_bytes[0]),
			.decoded_length = SWAPZ_BLOCK_BYTES,
			.crc32c = source->compressed_crc32c,
			.representation = 0x5aU,
			.codec = 2U,
			.version = 1U,
		};
	}
}

int main(void)
{
	swapz_u32 next_block, next_sequence, credit = 0x1234U;
	unsigned int old_writes, old_flushes;

	CHECK(!round089_original_fixture_main());
	reset();
	/* A real ordinary allocation establishes the open segment and its
	 * conservative optional-credit admission headroom. */
	raw(0U);
	memset(bytes, 0x41, sizeof(bytes));
	bytes[0] = 17U;
	bytes[1] = 1U;
	next_block = authority.next_block;
	next_sequence = authority.next_sequence;
	CHECK(prepare_source(1U, 321U, 1U, &credit) == -EOPNOTSUPP);
	CHECK(credit == 0x1234U && !authority.in_flight && !leases);
	CHECK(authority.next_block == next_block && authority.next_sequence == next_sequence);
	CHECK(!writes && !flushes && !maps[1].valid);
	CHECK(prepare_source(1U, 321U, 1U, NULL) == -EOPNOTSUPP);
	CHECK(!writes && !flushes && !leases && !authority.in_flight);
	/* No refusal may block an ordinary page on this owner. */
	raw(1U);
	CHECK(maps[1].valid && maps[1].raw && maps[1].generation == 1U);
	CHECK(!swapz_shared_storage_close(&storage));

	/* Packed import deliberately forbids rotating segment sidecars, unlike
	 * the separate shared-credit test above. Initialize its actual supported
	 * append-only authority instead of disabling those checks. */
	CHECK(!leases);
	CHECK(!swapz_authority_init(&authority, maps, live, classes, PAGES, BLOCKS));
	CHECK(!swapz_shared_storage_init(&storage, &authority, &ops));
	writes = flushes = 0;
	raw(0U);
	prepare_packed();
	next_block = authority.next_block;
	next_sequence = authority.next_sequence;
	old_writes = writes;
	old_flushes = flushes;
	CHECK(swapz_shared_storage_write_packed(&storage, packed_specs, packed_inputs, 2U) == -EOPNOTSUPP);
	CHECK(!authority.in_flight && !storage.packed_busy && !leases);
	CHECK(authority.next_block == next_block && authority.next_sequence == next_sequence);
	CHECK(writes == old_writes && flushes == old_flushes);
	CHECK(!maps[1].valid && !maps[2].valid);
	/* The same inputs with the version marker removed may still advance
	 * using the existing packed contract. No claim of codec validity. */
	packed_bytes[1][0] = 16U;
	packed_specs[1].compressed_crc32c = swapz_crc32c_bytes(packed_bytes[1],
								   (swapz_u32)sizeof(packed_bytes[1]));
	packed_inputs[1].crc32c = packed_specs[1].compressed_crc32c;
	CHECK(!swapz_shared_storage_write_packed(&storage, packed_specs, packed_inputs, 2U));
	CHECK(maps[1].valid && maps[2].valid && !maps[1].raw && !maps[2].raw);
	CHECK(writes == old_writes + 1U && flushes == old_flushes + 1U);
	discard(1U);
	discard(2U);
	CHECK(!leases && !swapz_shared_storage_close(&storage));
	printf("PASS R146_ORIGINAL_PROFILE_SHARED checks=%u AUTH0\n", checks);
	return 0;
}
