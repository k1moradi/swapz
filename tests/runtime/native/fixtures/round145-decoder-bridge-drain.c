// SPDX-License-Identifier: GPL-2.0-only
/* Deterministic reader/record retirement against the existing dormant bridge.
 * The link wrappers pause at the real decoder boundary and inject a reported
 * put failure AFTER real cleanup, not a synthetic leaking owner. */
#define main round090_fixture_main
#include "round090-original-decoder-bridge.c"
#undef main

static pthread_mutex_t pause_lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t pause_condition = PTHREAD_COND_INITIALIZER;
static int reader_entered, reader_continue, fail_release;
static _Thread_local const struct swapz_zswap_import_decoder_lease *reader_lease;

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

int __wrap_swapz_original_decode(
	const struct swapz_zswap_import_decoder_lease *lease,
	const struct swapz_original_decode_record *record, swapz_u32 ceiling,
	const swapz_u8 *input, swapz_u32 input_capacity,
	swapz_u8 *work, swapz_u32 work_capacity,
	swapz_u8 *destination, swapz_u32 destination_capacity)
{
	reader_lease = lease;
	sync_check(pthread_mutex_lock(&pause_lock));
	reader_entered = 1;
	sync_check(pthread_cond_signal(&pause_condition));
	while (!reader_continue)
		sync_check(pthread_cond_wait(&pause_condition, &pause_lock));
	sync_check(pthread_mutex_unlock(&pause_lock));
	return __real_swapz_original_decode(lease, record, ceiling, input,
		input_capacity, work, work_capacity, destination, destination_capacity);
}

int __wrap_swapz_zswap_import_decoder_owner_put(
	struct swapz_zswap_import_decoder_lease *lease)
{
	int result = __real_swapz_zswap_import_decoder_owner_put(lease);

	if (lease == reader_lease) {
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
	reader_entered = reader_continue = 0;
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
	}
	CHECK("condition_destroy", !pthread_cond_destroy(&pause_condition));
	CHECK("lock_destroy", !pthread_mutex_destroy(&pause_lock));
	printf("PASS round145 bridge_drain cases=4 checks=%u HOST_ONLY AUTH0\n", checks);
	return 0;
}
