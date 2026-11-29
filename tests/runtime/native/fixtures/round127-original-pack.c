// SPDX-License-Identifier: GPL-2.0-only
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "zswap-original-extent.h"

_Static_assert(SWAPZ_ORIGINAL_EXTENT_ACTIVE == 0, "disabled");
_Static_assert(SWAPZ_MAX_COMPRESSED == 3568U, "ordinary limit");
static unsigned int checks;
#define CHECK(expr) do { ++checks; if (!(expr)) { \
	fprintf(stderr, "SEMANTIC_FAIL line=%d %s\n", __LINE__, #expr); \
	exit(77); } } while (0)

static struct swapz_original_extent extent;
static struct swapz_original_extent_record records[SWAPZ_ORIGINAL_PACK_CAPACITY];
static swapz_u8 image[SWAPZ_BLOCK_BYTES], bytes[SWAPZ_BLOCK_BYTES];
static struct swapz_original_extent_input inputs[SWAPZ_ORIGINAL_PACK_CAPACITY];

static void begin(swapz_u32 capacity)
{
	memset(image, 0xa5, sizeof(image));
	memset(records, 0x96, sizeof(records));
	CHECK(!swapz_original_extent_begin(&extent, image, sizeof(image), records,
		capacity * (swapz_u32)sizeof(*records), capacity,
		SWAPZ_ORIGINAL_EXTENT_CONSERVATIVE, SWAPZ_ORIGINAL_EXTENT_PACKED));
}

static void set_input(swapz_u32 index, swapz_u32 offset, swapz_u32 length)
{
	inputs[index] = (struct swapz_original_extent_input) {
		.bytes = bytes + offset, .bytes_available = length,
		.logical_page = index, .generation = index + 7U,
		.length = length, .decoded_length = SWAPZ_BLOCK_BYTES,
		.crc32c = swapz_crc32c_bytes(bytes + offset, length),
		.representation = SWAPZ_ORIGINAL_EXTENT_REPRESENTATION,
		.codec = index & 1U ? SWAPZ_ORIGINAL_EXTENT_LZO1X : SWAPZ_ORIGINAL_EXTENT_LZ4,
		.version = SWAPZ_ORIGINAL_EXTENT_VERSION,
	};
}

static void reject(swapz_u32 count, int expected)
{
	unsigned char old_extent[sizeof(extent)], old_records[sizeof(records)], old_image[sizeof(image)];

	memcpy(old_extent, &extent, sizeof(extent));
	memcpy(old_records, records, sizeof(records));
	memcpy(old_image, image, sizeof(image));
	CHECK(swapz_original_extent_pack_4k(&extent, inputs, count) == expected);
	CHECK(!memcmp(old_extent, &extent, sizeof(extent)));
	CHECK(!memcmp(old_records, records, sizeof(records)));
	CHECK(!memcmp(old_image, image, sizeof(image)));
}

static void verify(swapz_u32 count, swapz_u32 unused)
{
	swapz_u32 remaining = SWAPZ_BLOCK_BYTES;

	CHECK(extent.sealed && extent.count == count);
	CHECK(extent.unused_bytes == unused && extent.occupied_bytes == sizeof(image) - unused);
	for (swapz_u32 index = 0; index < count; ++index) {
		const struct swapz_original_extent_record *record = &records[index];
		const struct swapz_original_extent_input *input = &inputs[index];

		remaining -= input->length;
		CHECK(record->offset == remaining && record->length == input->length);
		CHECK(record->first_block == 0U && record->read_blocks == 1U);
		CHECK(record->logical_page == input->logical_page && record->generation == input->generation);
		CHECK(record->codec == input->codec && record->version == input->version);
		CHECK(record->crc32c == input->crc32c);
		CHECK(!memcmp(image + record->offset, input->bytes, input->length));
	}
	CHECK(remaining == unused);
	for (swapz_u32 index = 0; index < unused; ++index)
		CHECK(image[index] == 0);
}

int main(void)
{
	for (swapz_u32 index = 0; index < sizeof(bytes); ++index)
		bytes[index] = (swapz_u8)(index * 37U + index / 13U);
	CHECK(swapz_crc32c_bytes("123456789", 9U) == 0xe3069283U);
	begin(2U);
	set_input(0U, 0U, 3568U);
	set_input(1U, 3568U, 528U);
	reject(0U, -EINVAL);
	reject(1U, -EINVAL);
	reject(3U, -ENOSPC);
	inputs[1].logical_page = 0U;
	reject(2U, -EEXIST);
	set_input(1U, 3568U, 528U);
	inputs[1].generation = 0U;
	reject(2U, -EINVAL);
	set_input(1U, 3568U, 528U);
	inputs[1].crc32c ^= 1U;
	reject(2U, -EBADMSG);
	set_input(1U, 0U, 529U);
	reject(2U, -ENOSPC);
	set_input(1U, 3568U, 528U);
	inputs[1].bytes = image;
	reject(2U, -EINVAL);
	set_input(1U, 3568U, 528U);
	inputs[1].bytes_available--;
	reject(2U, -EMSGSIZE);
	set_input(1U, 3568U, 528U);
	CHECK(!swapz_original_extent_pack_4k(&extent, inputs, 2U));
	verify(2U, 0U);
	reject(2U, -EINVAL);
	bytes[0] ^= 1U;
	CHECK(image[records[0].offset] != bytes[0]);
	begin(SWAPZ_ORIGINAL_PACK_CAPACITY);
	for (swapz_u32 index = 0; index < SWAPZ_ORIGINAL_PACK_CAPACITY; ++index)
		set_input(index, index * 500U, 500U);
	reject(SWAPZ_ORIGINAL_PACK_CAPACITY + 1U, -ENOSPC);
	CHECK(!swapz_original_extent_pack_4k(&extent, inputs, SWAPZ_ORIGINAL_PACK_CAPACITY));
	verify(SWAPZ_ORIGINAL_PACK_CAPACITY, 96U);
	begin(2U);
	set_input(0U, 0U, 3569U);
	set_input(1U, 0U, 1U);
	reject(2U, -EMSGSIZE);
	printf("PASS checks=%u descriptor_bytes=%zu builder_bytes=%zu image_bytes=%zu\n",
		checks, sizeof(records), sizeof(extent), sizeof(image));
	return 0;
}
