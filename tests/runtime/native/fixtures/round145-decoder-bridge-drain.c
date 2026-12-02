// SPDX-License-Identifier: GPL-2.0-only
/* Deterministic reader/record retirement against the existing dormant bridge.
 * The link wrappers pause at the real decoder boundary and inject a reported
 * put failure AFTER real cleanup, not a synthetic leaking owner. */
#define main round090_fixture_main
#include "round090-original-decoder-bridge.c"
#undef main

static pthread_mutex_t pause_lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t pause_condition = PTHREAD_COND_INITIALIZER;
static unsigned int reader_entered;
static int reader_continue, fail_release, fail_before_cleanup;
static _Thread_local pthread_mutex_t *fail_owner_lock;
static _Thread_local unsigned int fail_next_put;
static _Thread_local unsigned int lock_failures;
static pthread_cond_t *unexpected_drain;
static unsigned int drain_attempts;
static _Thread_local const struct swapz_zswap_import_decoder_lease *reader_lease;

int __real_pthread_mutex_lock(pthread_mutex_t *lock);
int __real_pthread_cond_wait(pthread_cond_t *condition, pthread_mutex_t *lock);
int __real_swapz_original_decode(
	const struct swapz_zswap_import_decoder_lease *lease,
	const struct swapz_original_decode_record *record, swapz_u32 ceiling,
	const swapz_u8 *input, swapz_u32 input_capacity,
	swapz_u8 *work, swapz_u32 work_capacity,
	swapz_u8 *destination, swapz_u32 destination_capacity);
int __real_swapz_zswap_import_decoder_owner_put(
	struct swapz_zswap_import_decoder_lease *lease);

/* Worker-side synchronization errors abort; the fixture assertion counter
 * remains owned by the main thread. */
static void sync_check(int error)
{
	if (error)
		abort();
}

/* Reach the real owner_put pre-cleanup error branch, not a simulated
 * decrement or copied lease. Only the selected thread/lock is affected. */
int __wrap_pthread_mutex_lock(pthread_mutex_t *lock)
{
	if (lock == fail_owner_lock) {
		fail_owner_lock = NULL;
		++lock_failures;
		return EINVAL;
	}
	return __real_pthread_mutex_lock(lock);
}

/* Bound the hostile missing-close-preflight mutant at the actual owner
 * condition wait, returning with the lock still held. Baseline never enters. */
int __wrap_pthread_cond_wait(pthread_cond_t *condition, pthread_mutex_t *lock)
{
	if (condition == unexpected_drain) {
		++drain_attempts;
		return EINVAL;
	}
	return __real_pthread_cond_wait(condition, lock);
}

int __wrap_swapz_original_decode(
	const struct swapz_zswap_import_decoder_lease *lease,
	const struct swapz_original_decode_record *record, swapz_u32 ceiling,
	const swapz_u8 *input, swapz_u32 input_capacity,
	swapz_u8 *work, swapz_u32 work_capacity,
	swapz_u8 *destination, swapz_u32 destination_capacity)
{
	reader_lease = lease;
	sync_check(pthread_mutex_lock(&pause_lock));
	++reader_entered;
	sync_check(pthread_cond_broadcast(&pause_condition));
	while (!reader_continue)
		sync_check(pthread_cond_wait(&pause_condition, &pause_lock));
	sync_check(pthread_mutex_unlock(&pause_lock));
	return __real_swapz_original_decode(lease, record, ceiling, input,
		input_capacity, work, work_capacity, destination, destination_capacity);
}

int __wrap_swapz_zswap_import_decoder_owner_put(
	struct swapz_zswap_import_decoder_lease *lease)
{
	const int reader = lease == reader_lease;
	const int inject = fail_next_put || (reader && fail_before_cleanup);
	int result;

	if (inject) {
		fail_next_put = 0U;
		if (!lease || !lease->owner)
			abort();
		fail_owner_lock = &lease->owner->lock;
	}
	result = __real_swapz_zswap_import_decoder_owner_put(lease);
	if (inject && (result != -EIO || !lease->owner || fail_owner_lock))
		abort();
	if (reader) {
		reader_lease = NULL;
		if (!result && fail_release)
			return -EIO;
	}
	return result;
}

static void *paused_reader(void *argument)
{
	struct reader_thread *thread = argument;

	thread->result = decode(&thread->snapshot, SWAPZ_ORIGINAL_DECODE_M3568);
	return NULL;
}

static void retirement_case(swapz_u8 codec, int inject_release_error)
{
	struct reader_thread thread = {0};
	pthread_t worker;
	void *token;
	swapz_u32 length, completed = 0;
	unsigned int previous_reads = reads, previous_writes = writes;
	unsigned int previous_flushes = flushes;

	/* No entrants remain from the previous lifecycle. */
	memset(&bridge, 0, sizeof(bridge));
	reader_entered = 0U;
	reader_continue = 0;
	fail_release = inject_release_error;
	CHECK("bridge_init", !swapz_original_decoder_bridge_init(
		&bridge, &lower_ops, &wrapped_ops));
	CHECK("compress", !round085_compress(codec, page, sizeof(page),
		compressed, sizeof(compressed), &length));
	token = wrapped_ops.decoder_get(&bridge, codec, 1U);
	CHECK("get", token != NULL);
	thread.snapshot = make_snapshot(codec, length, token);
	memset(output, 0xa5, sizeof(output));
	CHECK("spawn", !pthread_create(&worker, NULL, paused_reader, &thread));
	sync_check(pthread_mutex_lock(&pause_lock));
	while (!reader_entered)
		sync_check(pthread_cond_wait(&pause_condition, &pause_lock));
	/* The real bridge has acquired an independent lease and left its lock.
	 * The worker cannot touch bridge state until we release this gate. */
	CHECK("independent_read", bridge.active_reads == 1U &&
		bridge.active_tokens == 1U && bridge.owners[codec - 1U].active_readers == 2U);
	wrapped_ops.decoder_put(&bridge, token);
	CHECK("record_retired", bridge.active_reads == 1U &&
		!bridge.active_tokens && bridge.owners[codec - 1U].active_readers == 1U);
	CHECK("close_busy_reader_only", swapz_original_decoder_bridge_close(&bridge) == -EBUSY);
	CHECK("close_no_state_change", !bridge.closing && !bridge.faulted);
	/* No new entry may use the retired record; immutable input remains owned
	 * by this fixture until the original reader joins. */
	CHECK("stale_record", decode(&thread.snapshot, 3568U) == -ESTALE);
	reader_continue = 1;
	sync_check(pthread_cond_signal(&pause_condition));
	sync_check(pthread_mutex_unlock(&pause_lock));
	CHECK("join", !pthread_join(worker, NULL));
	CHECK("read_result", thread.result == (inject_release_error ? -EIO : 0));
	CHECK("drained", !bridge.active_reads && !bridge.active_tokens &&
		!bridge.owners[codec - 1U].active_readers);
	CHECK("fault_latch", bridge.faulted == (swapz_u8)inject_release_error);
	if (inject_release_error) {
		for (unsigned int index = 0; index < sizeof(output); ++index)
			CHECK("no_failed_publication", output[index] == 0xa5);
		CHECK("fault_get", !wrapped_ops.decoder_get(&bridge, codec, 1U));
		CHECK("fault_read", decode(&thread.snapshot, 3568U) == -ESHUTDOWN);
		CHECK("fault_lower_read", wrapped_ops.read(&bridge, 7U, output,
			sizeof(output), &completed) == -ESHUTDOWN);
		CHECK("fault_lower_write", wrapped_ops.write(&bridge, 7U, page,
			sizeof(page), &completed) == -ESHUTDOWN);
		CHECK("fault_lower_flush", wrapped_ops.flush(&bridge) == -ESHUTDOWN);
		CHECK("no_lower_io", reads == previous_reads && writes == previous_writes &&
			flushes == previous_flushes && !completed);
	} else {
		CHECK("decoded_page", !memcmp(output, page, sizeof(page)));
		CHECK("retired_token", decode(&thread.snapshot, 3568U) == -ESTALE);
		void *replacement = wrapped_ops.decoder_get(&bridge, codec, 1U);
		CHECK("no_token_aba", replacement && replacement != token);
		wrapped_ops.decoder_put(&bridge, replacement);
	}
	CHECK("close_drained", !swapz_original_decoder_bridge_close(&bridge));
}

/* Close must not retire a live record just to recover a failed put. */
static void retained_release_case(swapz_u8 codec, int record_failure)
{
	struct swapz_original_decoder_snapshot snapshot;
	struct swapz_zswap_import_decoder_owner *owner;
	void *token, *live_token;
	swapz_u32 length;
	unsigned int previous_failures = lock_failures;

	memset(&bridge, 0, sizeof(bridge));
	reader_entered = 0U;
	reader_continue = 1;
	fail_release = fail_before_cleanup = 0;
	CHECK("retained_init", !swapz_original_decoder_bridge_init(&bridge, &lower_ops, &wrapped_ops));
	owner = &bridge.owners[codec - 1U];
	CHECK("retained_compress", !round085_compress(codec, page, sizeof(page), compressed, sizeof(compressed), &length));
	token = wrapped_ops.decoder_get(&bridge, codec, 1U);
	live_token = wrapped_ops.decoder_get(&bridge, codec, 1U);
	CHECK("retained_tokens", token && live_token && token != live_token);
	snapshot = make_snapshot(codec, length, token);
	if (record_failure) {
		fail_next_put = 1U;
		wrapped_ops.decoder_put(&bridge, token);
		CHECK("record_pending", bridge.tokens[0].active && bridge.tokens[0].release_pending);
		CHECK("record_counts", bridge.active_tokens == 2U && owner->active_readers == 2U);
	} else {
		fail_before_cleanup = 1;
		reject("retained_read_error", &snapshot, 3568U, -EIO);
		fail_before_cleanup = 0;
		CHECK("reader_pending", !bridge.active_reads && bridge.read_leases[0].owner == owner);
		CHECK("reader_counts", bridge.active_tokens == 2U && owner->active_readers == 3U);
		wrapped_ops.decoder_put(&bridge, token);
		CHECK("reader_record_retired", bridge.active_tokens == 1U && owner->active_readers == 2U);
	}
	CHECK("actual_failed_lock", lock_failures == previous_failures + 1U);
	CHECK("retained_fault", bridge.faulted && !bridge.closing);
	CHECK("live_token_busy", swapz_original_decoder_bridge_close(&bridge) == -EBUSY);
	CHECK("live_token_intact", owner->active_readers == 2U);
	CHECK("fault_stale_admission", decode(&snapshot, 3568U) == -ESHUTDOWN);
	wrapped_ops.decoder_put(&bridge, live_token);
	CHECK("one_retained", owner->active_readers == 1U);
	for (unsigned int attempt = 0U; attempt < 2U; ++attempt) {
		fail_next_put = 1U;
		CHECK("retry_failed", swapz_original_decoder_bridge_close(&bridge) == -EIO);
		CHECK("retry_retains", owner->active_readers == 1U && bridge.faulted && !bridge.closing && !owner->closing);
	}
	CHECK("real_release_failures", lock_failures == previous_failures + 3U);
	/* The failed reference stays in its original bridge-owned slot. Close
	 * can finally release it without a copied/forged lease or record replay. */
	CHECK("recovered_close", !swapz_original_decoder_bridge_close(&bridge));
	CHECK("recovered_counts", !owner->active_readers && !bridge.active_tokens && !bridge.active_reads);
}

static void unaccounted_reference_case(void)
{
	struct swapz_zswap_import_decoder_lease external = {0};

	memset(&bridge, 0, sizeof(bridge));
	CHECK("unaccounted_init", !swapz_original_decoder_bridge_init(&bridge, &lower_ops, &wrapped_ops));
	/* A real extra reference outside bridge ownership simulates an invariant
	 * violation, not a legitimate caller path; it must not be force-cleared. */
	CHECK("unaccounted_get", !swapz_zswap_import_decoder_owner_get(&bridge.owners[0], &external));
	unexpected_drain = &bridge.owners[0].drained;
	CHECK("unaccounted_refusal", swapz_original_decoder_bridge_close(&bridge) == -EUCLEAN);
	unexpected_drain = NULL;
	CHECK("no_drain_attempt", !drain_attempts);
	CHECK("unaccounted_retained", bridge.faulted && !bridge.closing && !bridge.owners[0].closing && bridge.owners[0].active_readers == 1U);
	CHECK("external_put", !__real_swapz_zswap_import_decoder_owner_put(&external));
	CHECK("unaccounted_close", !swapz_original_decoder_bridge_close(&bridge));
}

enum { CANCEL_PAGES = 64U, CANCEL_BLOCKS = 2048U };
static struct swapz_authority cancel_authority;
static struct swapz_map cancel_maps[CANCEL_PAGES];
static swapz_u16 cancel_live[CANCEL_BLOCKS];
static swapz_u8 cancel_classes[CANCEL_BLOCKS];
static struct swapz_original_storage cancel_storage;
static unsigned int cancel_writes;

static int cancel_write(void *context, swapz_u32 start, const swapz_u8 *image,
	swapz_u32 length, swapz_u32 *completed)
{
	CHECK("cancel_lower_owner", context == &cancel_authority &&
		start < CANCEL_BLOCKS && cancel_authority.in_flight &&
		!cancel_live[start] && image && length == SWAPZ_BLOCK_BYTES);
	++cancel_writes;
	*completed = 0U;
	return -EIO;
}

static int cancel_flush(void *context)
{
	(void)context;
	abort();
}

static int cancel_read(void *context, swapz_u32 start, swapz_u8 *image,
	swapz_u32 length, swapz_u32 *completed)
{
	(void)context; (void)start; (void)image; (void)length; (void)completed;
	abort();
}

/* Actual dedicated storage abort releases its opaque callback token and
 * forgets it. A failed release must remain owned by the bridge, not by
 * the canceled transaction or a fixture-captured copy. */
static void storage_cancel_case(swapz_u8 codec)
{
	struct swapz_original_storage_ops lower = {
		.context = &cancel_authority, .write = cancel_write,
		.flush = cancel_flush, .read = cancel_read,
	};
	struct swapz_authority_import_spec spec = {
		.source_swap_slot = 33U, .source_entry_identity = 77U,
		.source_store_generation = 1U, .gc_epoch = 1U, .logical_page = 0U,
		.codec = codec, .codec_version = 1U, .requested_fua = 1U,
	};
	struct swapz_original_extent_input input;
	swapz_u32 length;
	swapz_u64 ticket = 99U;
	unsigned int previous_writes = cancel_writes, previous_failures = lock_failures;

	memset(&bridge, 0, sizeof(bridge));
	CHECK("cancel_init", !swapz_original_decoder_bridge_init(&bridge, &lower, &wrapped_ops));
	CHECK("cancel_authority_init", !swapz_authority_init(&cancel_authority,
		cancel_maps, cancel_live, cancel_classes, CANCEL_PAGES, CANCEL_BLOCKS));
	CHECK("cancel_storage_init", !swapz_original_storage_init(&cancel_storage, &cancel_authority, &wrapped_ops));
	CHECK("cancel_compress", !round085_compress(codec, page, sizeof(page), compressed, sizeof(compressed), &length));
	CHECK("cancel_length", length && length <= SWAPZ_ORIGINAL_DECODE_M3568);
	spec.compressed_length = (swapz_u16)length;
	spec.compressed_crc32c = swapz_crc32c_bytes(compressed, length);
	CHECK("cancel_digest", !swapz_zswap_import_sha256(page, spec.original_sha256));
	input = (struct swapz_original_extent_input) {
		.bytes = compressed, .bytes_available = length, .length = length,
		.logical_page = 0U, .generation = 1U, .decoded_length = SWAPZ_BLOCK_BYTES,
		.representation = SWAPZ_ORIGINAL_EXTENT_REPRESENTATION,
		.codec = codec, .version = 1U, .crc32c = spec.compressed_crc32c,
	};
	fail_next_put = 1U;
	CHECK("cancel_write_error", swapz_original_storage_write(&cancel_storage, &spec, &input, &ticket) == -EIO);
	CHECK("cancel_no_commit", ticket == 99U && !cancel_maps[0].valid && !cancel_authority.in_flight &&
		cancel_writes == previous_writes + 1U && !cancel_live[0]);
	CHECK("cancel_release_retained", lock_failures == previous_failures + 1U &&
		bridge.faulted && bridge.active_tokens == 1U && bridge.tokens[0].release_pending &&
		bridge.owners[codec - 1U].active_readers == 1U);
	for (unsigned int index = 0U; index < SWAPZ_IMPORT_DISK_CAPACITY; ++index)
		CHECK("cancel_forgot_token", !cancel_storage.decoder[index]);
	CHECK("cancel_storage_close", !swapz_original_storage_close(&cancel_storage));
	CHECK("cancel_bridge_close", !swapz_original_decoder_bridge_close(&bridge));
	CHECK("cancel_drained", !bridge.active_tokens && !bridge.owners[codec - 1U].active_readers);
}

static void reader_capacity_case(void)
{
	struct reader_thread readers[SWAPZ_ORIGINAL_DECODER_BRIDGE_READERS];
	pthread_t threads[SWAPZ_ORIGINAL_DECODER_BRIDGE_READERS];
	pthread_attr_t attributes;
	struct swapz_original_decoder_snapshot snapshot;
	swapz_u32 length;
	void *token;
	unsigned int index;

	memset(&bridge, 0, sizeof(bridge));
	reader_entered = 0U;
	reader_continue = 0;
	fail_release = fail_before_cleanup = 0;
	CHECK("capacity_init", !swapz_original_decoder_bridge_init(&bridge, &lower_ops, &wrapped_ops));
	CHECK("capacity_compress", !round085_compress(1U, page, sizeof(page), compressed, sizeof(compressed), &length));
	token = wrapped_ops.decoder_get(&bridge, 1U, 1U);
	CHECK("capacity_token", token);
	snapshot = make_snapshot(1U, length, token);
	CHECK("capacity_attr", !pthread_attr_init(&attributes));
	CHECK("capacity_stack", !pthread_attr_setstacksize(&attributes, 512U * 1024U));
	for (index = 0U; index < SWAPZ_ORIGINAL_DECODER_BRIDGE_READERS; ++index) {
		readers[index].snapshot = snapshot;
		CHECK("capacity_spawn", !pthread_create(&threads[index], &attributes, parallel_reader, &readers[index]));
	}
	CHECK("capacity_attr_destroy", !pthread_attr_destroy(&attributes));
	sync_check(pthread_mutex_lock(&pause_lock));
	while (reader_entered != SWAPZ_ORIGINAL_DECODER_BRIDGE_READERS)
		sync_check(pthread_cond_wait(&pause_condition, &pause_lock));
	CHECK("capacity_live", bridge.active_reads == SWAPZ_ORIGINAL_DECODER_BRIDGE_READERS);
	reject("capacity_refusal", &snapshot, 3568U, -EAGAIN);
	CHECK("capacity_close_busy", swapz_original_decoder_bridge_close(&bridge) == -EBUSY);
	reader_continue = 1;
	sync_check(pthread_cond_broadcast(&pause_condition));
	sync_check(pthread_mutex_unlock(&pause_lock));
	for (index = 0U; index < SWAPZ_ORIGINAL_DECODER_BRIDGE_READERS; ++index) {
		CHECK("capacity_join", !pthread_join(threads[index], NULL));
		CHECK("capacity_read", !readers[index].result);
	}
	CHECK("capacity_drain", !bridge.active_reads && bridge.owners[0].active_readers == 1U);
	CHECK("capacity_reuse", !decode(&snapshot, 3568U) && !memcmp(output, page, sizeof(page)));
	wrapped_ops.decoder_put(&bridge, token);
	CHECK("capacity_close", !swapz_original_decoder_bridge_close(&bridge));
}

int main(void)
{
	CHECK("inactive", SWAPZ_ORIGINAL_DECODER_BRIDGE_ACTIVE == 0U);
	lower_ops = (struct swapz_original_storage_ops) {
		.context = &lower_image, .write = lower_write,
		.flush = lower_flush, .read = lower_read,
	};
	for (unsigned int index = 0; index < sizeof(page); ++index)
		page[index] = (swapz_u8)((index / 32U) % 17U);
	for (swapz_u8 codec = 1U; codec <= 2U; ++codec) {
		retirement_case(codec, 0);
		retirement_case(codec, 1);
		retained_release_case(codec, 0);
		retained_release_case(codec, 1);
		storage_cancel_case(codec);
	}
	unaccounted_reference_case();
	reader_capacity_case();
	CHECK("condition_destroy", !pthread_cond_destroy(&pause_condition));
	CHECK("lock_destroy", !pthread_mutex_destroy(&pause_lock));
	printf("PASS round145 bridge_drain cases=12 checks=%u bridge_bytes=%zu HOST_ONLY AUTH0\n", checks, sizeof(bridge));
	return 0;
}
