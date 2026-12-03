// SPDX-License-Identifier: GPL-2.0-only
/* Extend the unchanged R096 actual storage fixture, with the current provider
 * only. The ordered owner, RAM lower medium and external epoch stay modeled.
 * Each fault runs in a separate process: quarantined storage is never reused.
 */
#define main round096_clean_main
#define __wrap_swapz_zswap_import_decoder_owner_put round096_observed_put
#include "round096-shared-storage-gated-decoder.c"
#undef __wrap_swapz_zswap_import_decoder_owner_put
#undef main

static int release_fault;
static struct swapz_zswap_import_decoder_lease *failed_lease;

int __wrap_swapz_zswap_import_decoder_owner_put(struct swapz_zswap_import_decoder_lease *lease)
{
	if (reading && release_fault) {
		CHECK(!failed_lease && lease->owner && lease->owner->active_readers == 2U);
		failed_lease = lease;
		if (release_fault == 1)
			return -EAGAIN; /* Exact genuine owner_get remains held. */
		CHECK(!round096_observed_put(lease));
		return -EIO; /* Reported failure after genuine consumption. */
	}
	return round096_observed_put(lease);
}

static void exercise_release_fault(swapz_u8 codec)
{
	swapz_u64 pin;
	unsigned int index, held = 0;
	const struct swapz_shared_original_record *record;
	unsigned int references = release_fault == 1 ? 3U : 2U;

	CHECK(!swapz_original_decoder_shared_gate_init(&gate));
	for (index = 0; index < sizeof(bytes); ++index)
		bytes[index] = (swapz_u8)((index / 32U) % 11U);
	reset();
	raw(0);
	raw(0);
	CHECK(!store(0, 3, codec, NULL, 0));
	CHECK(!swapz_shared_original_pin(&authority, 0, &pin));
	record = swapz_shared_original_view(&authority, pin);
	CHECK(record && record->decoder == &storage);
	expected_read_pin = pin;
	memset(decoded, 0xa5, sizeof(decoded));
	reading = 1;
	CHECK(swapz_shared_storage_decoder_read(&storage, storage.epoch, pin,
		compressed, scratch, verified, decoded, sizeof(decoded)) == -EIO);
	reading = 0;
	unchanged();
	CHECK(!memcmp(compressed, original_stream, original_length) && original_length);
	CHECK(failed_lease && lower_reads == 1U && transient_gets == 1U &&
		transient_puts == (unsigned int)(release_fault == 2));
	CHECK(codec_references() == references && storage.provider.faulted);
	CHECK(!storage.scoped_pin && !storage.scoped_bytes && !atomic_load(&gate.entrants) &&
		!atomic_load(&storage.provider.active_reads));
	for (index = 0; index < SWAPZ_ORIGINAL_DECODER_SHARED_READ_SLOTS; ++index) {
		const struct swapz_original_decoder_shared_read_slot *slot = &storage.provider.reads[index];
		CHECK(!slot->busy && !!slot->lease.owner == !!slot->lease_acquired);
		if (slot->lease.owner) {
			CHECK(&slot->lease == failed_lease && slot->lease.owner == &storage.provider.providers[codec - 1U]);
			++held;
		}
	}
	CHECK(held == (unsigned int)(release_fault == 1));
	/* A faulted wrapper must not silently retry or detach an owned record.
	 * The external owner has not joined/revoked all entrants or retired pins.
	 * This is intentional terminal retention, not proof of recovered storage.
	 */
	CHECK(swapz_shared_storage_decoder_read(&storage, storage.epoch, pin,
		compressed, scratch, verified, decoded, sizeof(decoded)) == -ESHUTDOWN);
	CHECK(swapz_shared_storage_decoder_close(&storage) == -ESHUTDOWN);
	CHECK(lower_reads == 1U && codec_references() == references && !lifecycle_puts);
	CHECK(authority.original == &storage.storage.owner && gate.owner == &storage.provider &&
		gate.last_session == storage.epoch && swapz_shared_original_view(&authority, pin) == record);
	unchanged();
	printf("PASS ROUND149_GATE_FAULT codec=%u fault=%d checks=%u held=%u references=%u lower_reads=%u\n",
		(unsigned int)codec, release_fault, checks, held, references, lower_reads);
}

int main(int argc, char **argv)
{
	if (argc == 1)
		return round096_clean_main();
	CHECK(argc == 3 && (strcmp(argv[1], "1") == 0 || strcmp(argv[1], "2") == 0) &&
		(strcmp(argv[2], "1") == 0 || strcmp(argv[2], "2") == 0));
	release_fault = argv[2][0] - '0';
	exercise_release_fault((swapz_u8)(argv[1][0] - '0'));
	return 0;
}
