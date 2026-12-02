// SPDX-License-Identifier: GPL-2.0-only
/* The existing dormant legacy storage fixture supplies real authority/extent
 * callbacks. These extra cases exercise source-profile rejection before a
 * decoder lease or typed record can become authoritative. */
#define main round088_original_fixture_main
#include "round088-original-storage.c"
#undef main

static void original_profile_case(swapz_u32 length, swapz_u8 codec,
				  swapz_u8 first_byte, int reject)
{
	struct swapz_authority_import_spec source;
	struct swapz_original_extent_input input_value;
	swapz_u64 ticket = 0x1234U;
	swapz_u32 original_next_block, original_next_sequence;
	unsigned int original_writes, original_flushes;
	int result;

	reset();
	memset(bytes, 0x35, sizeof(bytes));
	bytes[0] = first_byte;
	bytes[1] = 1U;
	source = spec(0, (swapz_u16)length);
	source.codec = (swapz_u8)codec;
	input_value = input(&source);
	input_value.codec = source.codec;
	original_next_block = authority.next_block;
	original_next_sequence = authority.next_sequence;
	original_writes = writes;
	original_flushes = flushes;
	result = swapz_original_storage_write(&storage, &source, &input_value, &ticket);
	if (reject) {
		CHECK(result == -EOPNOTSUPP);
		CHECK(ticket == 0x1234U && !leases && !authority.in_flight);
		CHECK(authority.next_block == original_next_block &&
		      authority.next_sequence == original_next_sequence);
		CHECK(writes == original_writes && flushes == original_flushes);
		CHECK(!maps[0].valid && !live[original_next_block]);
	} else {
		CHECK(!result && ticket != 0x1234U && leases == 1U);
		CHECK(writes == original_writes + 1U && flushes == original_flushes + 1U);
		CHECK(!swapz_original_storage_retire(&storage, ticket));
		CHECK(!leases);
	}
	CHECK(!swapz_original_storage_close(&storage));
}

int main(void)
{
	CHECK(!round088_original_fixture_main());
	original_profile_case(5U, 2U, 17U, 1);
	original_profile_case(321U, 2U, 17U, 1);
	/* A four-byte input has no version signature under pinned Linux rules.
	 * This admission test does not claim that such bytes decode as LZO. */
	original_profile_case(4U, 2U, 17U, 0);
	original_profile_case(321U, 2U, 16U, 0);
	/* A raw LZ4 block with first byte 17 must not be rejected as LZO. */
	original_profile_case(321U, 1U, 17U, 0);
	printf("PASS R146_ORIGINAL_PROFILE_LEGACY checks=%u AUTH0\n", checks);
	return 0;
}
