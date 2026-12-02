// SPDX-License-Identifier: GPL-2.0-only
/* Ordered-owner RAM regression using the existing gated real-codec fixture.
 * Native source ownership and swapoff are external contracts, not implemented
 * by this test. An old typed destination is the executable authority oracle.
 */
#define main round096_fixture_main
#include "round096-shared-storage-gated-decoder.c"
#undef main

static swapz_u8 old_page[SWAPZ_BLOCK_BYTES], sealed_page[SWAPZ_BLOCK_BYTES];
static struct swapz_authority_import_spec incoming;
static struct swapz_original_extent_input input;
static struct swapz_map watched_map;
static swapz_u64 watched_pin;

/* Observe the existing lower fixture, before and after each lower callback.
 * Do not reenter the storage owner or manufacture a completion. */
static void check_predecessor(void)
{
	const struct swapz_shared_original_record *record;

	if (!watched_pin)
		return;
	record = swapz_shared_original_view(&authority, watched_pin);
	CHECK(authority.in_flight && record && record->is_current);
	CHECK(!memcmp(&watched_map, &maps[0], sizeof(watched_map)));
}

static int observed_write(void *context, swapz_u32 start, const swapz_u8 *image,
	swapz_u32 length, swapz_u32 *completed)
{
	int error;

	check_predecessor();
	error = write_lower(context, start, image, length, completed);
	check_predecessor();
	return error;
}

static int observed_flush(void *context)
{
	int error;

	check_predecessor();
	error = flush_lower(context);
	check_predecessor();
	return error;
}

static void prepare_incoming(swapz_u8 codec, swapz_u64 incarnation)
{
	swapz_u32 length = 0;

	CHECK(!round085_compress(codec, bytes, sizeof(bytes), sealed_page,
		sizeof(sealed_page), &length));
	CHECK(length && length <= SWAPZ_ORIGINAL_DECODE_M3568);
	incoming = (struct swapz_authority_import_spec) {
		.source_swap_slot = 0, .source_entry_identity = incarnation,
		.source_store_generation = incarnation, .gc_epoch = 1,
		.logical_page = 0, .codec = codec, .codec_version = 1,
		.requested_fua = 1, .compressed_length = (swapz_u16)length,
		.compressed_crc32c = swapz_crc32c_bytes(sealed_page, length),
	};
	CHECK(!swapz_zswap_import_sha256(bytes, incoming.original_sha256));
	input = (struct swapz_original_extent_input) {
		.bytes = sealed_page, .bytes_available = length, .length = length,
		.logical_page = 0, .generation = maps[0].generation + 1U,
		.decoded_length = SWAPZ_BLOCK_BYTES, .representation = 0x5a,
		.codec = codec, .version = 1, .crc32c = incoming.compressed_crc32c,
	};
}

static void read_exact(swapz_u64 pin, const swapz_u8 *page)
{
	memset(decoded, 0xa5, sizeof(decoded));
	CHECK(!decode_pin(pin));
	CHECK(!memcmp(decoded, page, sizeof(decoded)));
}

static swapz_u32 reserve(void)
{
	swapz_u32 credit = 0;
	int error = swapz_shared_storage_reserve(&storage.storage, &incoming, &input, &credit);

	if (error)
		fprintf(stderr, "reserve error=%d preflight=%d next_block=%u next_sequence=%u writes=%u\n", error,
			swapz_shared_original_reservation_preflight(&authority), authority.next_block, authority.next_sequence, writes);
	CHECK(!error);
	CHECK(credit && storage.storage.pending_decoder && authority.in_flight);
	CHECK(authority.shared_unissued_sequence == credit);
	return credit;
}

static void stale(swapz_u64 pin)
{
	unsigned int before = lower_reads;

	memset(decoded, 0xa5, sizeof(decoded));
	CHECK(decode_pin(pin) == -ESTALE && lower_reads == before);
	unchanged();
}

static void transfer_cases(swapz_u8 codec)
{
	struct swapz_map predecessor;
	swapz_u64 old_pin, new_pin, reused_pin = 0;
	swapz_u32 credit, rejected = 0xfeedU, logical = 1U, previous_segment;
	unsigned int before_writes, before_flushes, failure, index;
	const struct swapz_shared_original_record *old_record, *new_record;
	static const int expected[] = { -EIO, -EIO, -EIO };

	checks = 0;
	reset();
	for (index = 0; index < sizeof(bytes); ++index)
		bytes[index] = (swapz_u8)((index / 32U) % 11U);
	memcpy(old_page, bytes, sizeof(old_page));
	raw(0);
	CHECK(!store(0, 2, codec, NULL, 0));
	CHECK(!swapz_shared_original_pin(&authority, 0, &old_pin));
	old_record = swapz_shared_original_view(&authority, old_pin);
	CHECK(old_record && old_record->is_current);
	memcpy(&predecessor, &maps[0], sizeof(predecessor));
	memcpy(&watched_map, &maps[0], sizeof(watched_map));
	watched_pin = old_pin;
	for (index = 0; index < sizeof(bytes); ++index)
		bytes[index] = (swapz_u8)(0x80U + (index / 64U) % 13U);
	prepare_incoming(codec, 18U);

	/* Unsupported tag/version must fail before taking a credit or lower I/O. */
	before_writes = writes;
	incoming.codec = input.codec = 3U;
	CHECK(swapz_shared_storage_reserve(&storage.storage, &incoming, &input, &rejected) == -EINVAL);
	incoming.codec = input.codec = codec;
	incoming.codec_version = input.version = 2U;
	CHECK(swapz_shared_storage_reserve(&storage.storage, &incoming, &input, &rejected) == -EINVAL);
	incoming.codec_version = input.version = 1U;
	CHECK(rejected == 0xfeedU && writes == before_writes && !authority.in_flight);

	/* A caller observing an invalidated source incarnation must cancel before
	 * allowing reuse/try_to_unuse. Only the storage-side drain is executable. */
	credit = reserve();
	CHECK(swapz_shared_storage_cancel_reserved(&storage.storage, credit + 1U) == -ESTALE);
	CHECK(swapz_shared_storage_commit_reserved(&storage.storage, credit + 1U) == -ESTALE);
	CHECK(swapz_stage(&authority, &logical, 1U, 1U, &ordinary) == -EBUSY);
	CHECK(swapz_prevalidate_discard_range(&authority, 0, 1U) == -EBUSY);
	read_exact(old_pin, old_page);
	CHECK(!swapz_shared_storage_cancel_reserved(&storage.storage, credit));
	CHECK(!authority.in_flight && !storage.storage.pending_decoder && writes == before_writes);
	CHECK(swapz_shared_storage_commit_reserved(&storage.storage, credit) == -ESTALE);
	CHECK(swapz_shared_storage_cancel_reserved(&storage.storage, credit) == -ESTALE);
	CHECK(!memcmp(&predecessor, &maps[0], sizeof(predecessor)));
	/* Ordinary new-page service remains available once cancellation drains. */
	raw(1);
	prepare_incoming(codec, 19U);
	/* A burned sequence can exhaust the current segment's sequence-index
	 * headroom even after ordinary progress. Preserve the real refusal and
	 * let ordinary allocations rotate; never force the allocator cursor. */
	CHECK(swapz_shared_storage_reserve(&storage.storage, &incoming, &input, &rejected) == -EAGAIN);
	CHECK(rejected == 0xfeedU && !authority.in_flight);
	previous_segment = authority.open_segment;
	for (index = 0; index < SWAPZ_SEGMENT_BLOCKS && authority.open_segment == previous_segment; ++index)
		raw(1);
	CHECK(authority.open_segment != previous_segment);
	CHECK(!swapz_shared_original_reservation_preflight(&authority));
	read_exact(old_pin, old_page);

	for (failure = 0; failure < sizeof(expected) / sizeof(expected[0]); ++failure) {
		credit = reserve();
		read_exact(old_pin, old_page);
		before_writes = writes;
		before_flushes = flushes;
		fail_write = failure == 0U ? -EIO : 0;
		short_write = failure == 1U;
		fail_flush = failure == 2U ? -EIO : 0;
		CHECK(swapz_shared_storage_commit_reserved(&storage.storage, credit) == expected[failure]);
		fail_write = short_write = fail_flush = 0;
		CHECK(writes == before_writes + 1U && flushes == before_flushes + (failure == 2U));
		CHECK(!authority.in_flight && !storage.storage.pending_decoder);
		CHECK(!memcmp(&predecessor, &maps[0], sizeof(predecessor)));
		CHECK(old_record->is_current && swapz_shared_original_view(&authority, old_pin) == old_record);
		CHECK(swapz_shared_storage_commit_reserved(&storage.storage, credit) == -ESTALE);
		CHECK(writes == before_writes + 1U);
		read_exact(old_pin, old_page);
	}

	/* Reserve copies the stream; neither the original byte buffer nor a
	 * source compressor context is needed for the independent decoder. */
	credit = reserve();
	memset(sealed_page, 0x99, sizeof(sealed_page));
	before_writes = writes;
	before_flushes = flushes;
	CHECK(!swapz_shared_storage_commit_reserved(&storage.storage, credit));
	watched_pin = 0;
	CHECK(swapz_shared_storage_commit_reserved(&storage.storage, credit) == -ESTALE);
	CHECK(writes == before_writes + 1U && flushes == before_flushes + 1U);
	CHECK(!old_record->is_current && maps[0].generation == predecessor.generation + 1U);
	CHECK(!swapz_shared_original_pin(&authority, 0, &new_pin));
	new_record = swapz_shared_original_view(&authority, new_pin);
	CHECK(new_record && new_record->is_current && new_record->spec.source_entry_identity == 19U &&
		new_record->spec.source_store_generation == 19U && new_record->sequence == credit);
	read_exact(new_pin, bytes);
	read_exact(old_pin, old_page);
	/* Ordered interleavings, not concurrent entry into a serialized API. */
	raw(0);
	CHECK(!new_record->is_current);
	discard(0);
	CHECK(swapz_shared_original_pin(&authority, 0, &reused_pin) == -ENOENT && !reused_pin);
	read_exact(new_pin, bytes);
	read_exact(old_pin, old_page);
	CHECK(swapz_shared_storage_decoder_close(&storage) == -EBUSY);
	CHECK(!swapz_shared_original_put(&authority, old_pin));
	stale(old_pin);
	CHECK(!swapz_shared_original_put(&authority, new_pin));
	stale(new_pin);
	prepare_incoming(codec, 20U);
	CHECK(!swapz_shared_storage_write(&storage.storage, &incoming, &input));
	CHECK(!swapz_shared_original_pin(&authority, 0, &reused_pin));
	CHECK(reused_pin != old_pin && reused_pin != new_pin);
	stale(old_pin);
	stale(new_pin);
	read_exact(reused_pin, bytes);
	CHECK(!swapz_shared_original_put(&authority, reused_pin));
	discard(0);
	/* This is a source-profile refusal BEFORE decoder acquisition or
	 * authoritative reservation. Keep a separate real decoder call below
	 * to prove its independent fail-closed behavior, not a stored bad pin. */
	if (codec == 2U) {
		struct swapz_zswap_import_decoder_lease lease = {0};
		struct swapz_original_decode_record original_record;
		swapz_u32 rejected_credit = 0xfeedU;
		swapz_u32 previous_block = authority.next_block;
		swapz_u32 previous_sequence = authority.next_sequence;
		unsigned int previous_gets = lifecycle_gets;
		unsigned int previous_puts = lifecycle_puts;
		unsigned int previous_writes = writes;
		unsigned int previous_flushes = flushes;

		prepare_incoming(codec, 21U);
		CHECK(input.length + 2U <= SWAPZ_ORIGINAL_DECODE_M3568);
		memmove(sealed_page + 2U, sealed_page, input.length);
		sealed_page[0] = 17U;
		sealed_page[1] = 1U;
		input.length += 2U;
		input.bytes_available = input.length;
		incoming.compressed_length = (swapz_u16)input.length;
		incoming.compressed_crc32c = input.crc32c = swapz_crc32c_bytes(sealed_page, input.length);
		CHECK(swapz_shared_storage_reserve(&storage.storage, &incoming, &input,
			&rejected_credit) == -EOPNOTSUPP);
		CHECK(rejected_credit == 0xfeedU && !authority.in_flight &&
			!storage.storage.pending_decoder);
		CHECK(swapz_shared_storage_write(&storage.storage, &incoming, &input) == -EOPNOTSUPP);
		CHECK(authority.next_block == previous_block &&
			authority.next_sequence == previous_sequence);
		CHECK(writes == previous_writes && flushes == previous_flushes &&
			lifecycle_gets == previous_gets && lifecycle_puts == previous_puts);
		CHECK(!maps[0].valid && codec_references() == 2U);
		/* The real independent owner_get/put retains the original codec
		 * across this direct decode; do not forge or borrow a pool lease. */
		original_record = (struct swapz_original_decode_record) {
			.compressed_length = input.length,
			.decoded_length = SWAPZ_BLOCK_BYTES,
			.compressed_crc32c = input.crc32c,
			.representation = input.representation,
			.codec = codec,
			.version = input.version,
		};
		memcpy(original_record.original_sha256, incoming.original_sha256,
			sizeof(original_record.original_sha256));
		CHECK(!__real_swapz_zswap_import_decoder_owner_get(
			&storage.provider.providers[codec - 1U], &lease));
		memset(decoded, 0xa5, sizeof(decoded));
		CHECK(swapz_original_decode(&lease, &original_record,
			SWAPZ_ORIGINAL_DECODE_M3568, sealed_page, input.length,
			scratch, sizeof(scratch), decoded, sizeof(decoded)) == -EOPNOTSUPP);
		unchanged();
		CHECK(!__real_swapz_zswap_import_decoder_owner_put(&lease));
		CHECK(!lease.owner && swapz_shared_original_pin(&authority, 0, &reused_pin) == -ENOENT);
		CHECK(!storage.storage.pending_decoder);
	}
	discard(1);
	CHECK(!swapz_shared_storage_decoder_close(&storage));
	CHECK(lifecycle_gets == 2 && lifecycle_puts == 2 && !codec_references());
	CHECK(transient_gets == transient_puts);
	host_session_close();
	printf("PASS typed_transfer codec=%u checks=%u writes=%u flushes=%u reads=%u leases=%u/%u transient=%u/%u AUTH0\n",
		(unsigned int)codec, checks, writes, flushes, lower_reads,
		lifecycle_gets, lifecycle_puts, transient_gets, transient_puts);
}

int main(void)
{
	CHECK(SWAPZ_SHARED_STORAGE_DECODER_ACTIVE == 0U && SWAPZ_ORIGINAL_STORAGE_ACTIVE == 0U);
	CHECK(!swapz_original_decoder_shared_gate_init(&gate));
	ops.write = observed_write;
	ops.flush = observed_flush;
	transfer_cases(1U);
	transfer_cases(2U);
	CHECK(!pthread_mutex_destroy(&gate.lock));
	return 0;
}
