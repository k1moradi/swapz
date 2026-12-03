// SPDX-License-Identifier: GPL-2.0-only
/* Real source-composed R095 gate + original LZ4/LZO1X: retain actual leases
 * across owner_put failure BEFORE cleanup, then quiescent bounded retry.
 * Include the frozen R095 authority adapter: no fake owner_get or token. */
#define main round095_baseline_main
#define __wrap_pthread_mutex_lock round095_wrap_pthread_mutex_lock
#include "round095-decoder-shared-lifetime.c"
#undef __wrap_pthread_mutex_lock
#undef main

extern int __real_swapz_zswap_import_decoder_owner_put(
	struct swapz_zswap_import_decoder_lease *lease);

/* The production enum is deliberately private to its C unit. */
enum { TEST_SHARED_CLOSING = 2, TEST_SHARED_FAULTED = 4, TEST_SHARED_READ_FAULTED = 7 };

static pthread_mutex_t release_lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t release_change = PTHREAD_COND_INITIALIZER;
static unsigned int releases_arrived, allow_failed_release;
static unsigned int injected_first[2], injected_retry[2], release_attempts[2];
static unsigned int postcleanup, require_retry, test_during_close, direct_recovery;
static int postcleanup_result[2];
static unsigned int postcleanup_consumed[2];

/* The wrappers count real operations and stop before touching a destroyed
 * primitive. Fault injection is lifecycle-thread-only except the existing
 * per-codec reader barrier. No fake owner_get or synthetic decoder. */
enum teardown_fault {
	NO_TEARDOWN_FAULT, PUT_BEFORE, PUT_AFTER, DRAIN_BEFORE,
	COND_BEFORE, COND_AFTER, MUTEX_BEFORE, MUTEX_AFTER, SHARED_MUTEX_AFTER
};
static enum teardown_fault teardown_fault;
static unsigned int fault_provider = 1U;
static unsigned int destroyed_cond[2], destroyed_mutex[2], shared_destroyed;
static unsigned int drain_calls[2], destroy_calls[2], shared_destroy_calls;

extern int __real_pthread_cond_destroy(pthread_cond_t *);
extern int __real_pthread_mutex_destroy(pthread_mutex_t *);
extern int __real_swapz_zswap_import_decoder_owner_close_and_drain(
	struct swapz_zswap_import_decoder_owner *);

int __wrap_pthread_mutex_lock(pthread_mutex_t *lock)
{
	unsigned int index;

	if (lock == &owner.lock && shared_destroyed)
		CHECK("no_dead_shared_lock", 0);
	for (index = 0U; index < 2U; ++index)
		if (lock == &owner.providers[index].lock && destroyed_mutex[index])
			CHECK("no_dead_provider_lock", 0);
	return round095_wrap_pthread_mutex_lock(lock);
}

int __wrap_pthread_cond_destroy(pthread_cond_t *cond)
{
	unsigned int index;
	int result;

	for (index = 0U; index < 2U; ++index) {
		if (cond != &owner.providers[index].drained)
			continue;
		CHECK("no_cond_double_destroy", !destroyed_cond[index]);
		++destroy_calls[index];
		if (index == fault_provider && teardown_fault == COND_BEFORE)
			return EBUSY;
		result = __real_pthread_cond_destroy(cond);
		CHECK("real_cond_destroy", !result);
		destroyed_cond[index] = 1U;
		return index == fault_provider && teardown_fault == COND_AFTER ? EIO : result;
	}
	return __real_pthread_cond_destroy(cond);
}

int __wrap_pthread_mutex_destroy(pthread_mutex_t *lock)
{
	unsigned int index;
	int result;

	if (lock == &owner.lock) {
		CHECK("no_shared_double_destroy", !shared_destroyed);
		++shared_destroy_calls;
		result = __real_pthread_mutex_destroy(lock);
		CHECK("real_shared_destroy", !result);
		shared_destroyed = 1U;
		return teardown_fault == SHARED_MUTEX_AFTER ? EIO : result;
	}
	for (index = 0U; index < 2U; ++index) {
		if (lock != &owner.providers[index].lock)
			continue;
		CHECK("no_mutex_double_destroy", !destroyed_mutex[index]);
		++destroy_calls[index];
		if (index == fault_provider && teardown_fault == MUTEX_BEFORE)
			return EBUSY;
		result = __real_pthread_mutex_destroy(lock);
		CHECK("real_mutex_destroy", !result);
		destroyed_mutex[index] = 1U;
		return index == fault_provider && teardown_fault == MUTEX_AFTER ? EIO : result;
	}
	return __real_pthread_mutex_destroy(lock);
}

int __wrap_swapz_zswap_import_decoder_owner_close_and_drain(
	struct swapz_zswap_import_decoder_owner *provider)
{
	unsigned int index;

	for (index = 0U; index < 2U; ++index) {
		if (provider != &owner.providers[index])
			continue;
		CHECK("no_dead_provider_drain", !destroyed_cond[index] && !destroyed_mutex[index]);
		CHECK("drain_only_zero_refs", !provider->active_readers);
		++drain_calls[index];
		if (index == fault_provider && teardown_fault == DRAIN_BEFORE)
			return -EBUSY;
		break;
	}
	return __real_swapz_zswap_import_decoder_owner_close_and_drain(provider);
}

static unsigned int lifecycle_calls(void)
{
	return release_attempts[0] + release_attempts[1] + drain_calls[0] +
		drain_calls[1] + destroy_calls[0] + destroy_calls[1] + shared_destroy_calls;
}

int __wrap_swapz_zswap_import_decoder_owner_put(
	struct swapz_zswap_import_decoder_lease *lease)
{
	unsigned int codec;

	if (lease->owner != &owner.providers[0] &&
	    lease->owner != &owner.providers[1])
		return __real_swapz_zswap_import_decoder_owner_put(lease);
	codec = (unsigned int)(lease->owner - &owner.providers[0]);
	++release_attempts[codec];
	if (destroyed_cond[codec] || destroyed_mutex[codec])
		CHECK("no_dead_provider_put", 0);
	if (lease == &owner.retained[codec] && codec == fault_provider) {
		if (teardown_fault == PUT_BEFORE)
			return -EAGAIN;
		if (teardown_fault == PUT_AFTER) {
			CHECK("real_lifetime_put", !__real_swapz_zswap_import_decoder_owner_put(lease));
			return -EIO;
		}
	}
	/* Only the two actual per-read leases enter the barrier. Each provider
	 * holds its own independent lifecycle reference from gate_open. */
	if (!injected_first[codec] && atomic_load(&owner.active_reads)) {
		injected_first[codec] = 1U;
		if (pthread_mutex_lock(&release_lock))
			abort();
		++releases_arrived;
		pthread_cond_broadcast(&release_change);
		while (!allow_failed_release)
			if (pthread_cond_wait(&release_change, &release_lock))
				abort();
		if (pthread_mutex_unlock(&release_lock))
			abort();
		if (postcleanup) {
			/* Publish per-codec results; assert only after joining both
			 * readers (the inherited check counter is not atomic). */
			postcleanup_result[codec] = __real_swapz_zswap_import_decoder_owner_put(lease);
			postcleanup_consumed[codec] = !lease->owner;
		}
		return -EIO;
	}
	if (require_retry && codec == 0U && !injected_retry[codec] &&
	    injected_first[codec]) {
		injected_retry[codec] = 1U;
		return -EIO;
	}
	return __real_swapz_zswap_import_decoder_owner_put(lease);
}

static unsigned int held_read_leases(unsigned int codec)
{
	unsigned int index, held = 0U;

	for (index = 0U; index < SWAPZ_ORIGINAL_DECODER_SHARED_READ_SLOTS; ++index)
		if (owner.reads[index].lease.owner == &owner.providers[codec])
			++held;
	return held;
}

static void original_pages(void)
{
	unsigned int index, codec;

	for (codec = 0U; codec < 2U; ++codec) {
		for (index = 0U; index < SWAPZ_BLOCK_BYTES; ++index)
			pages[codec][index] = (swapz_u8)(index % 127U == 0U ?
				0x5aU + codec : 0U);
		descriptors[codec] = (struct swapz_original_decode_record){
			.decoded_length = SWAPZ_BLOCK_BYTES,
			.representation = SWAPZ_ZSWAP_IMPORT_REPRESENTATION,
			.codec = (swapz_u8)(codec + 1U), .version = 1U,
		};
		CHECK("compress", !round085_compress((swapz_u8)(codec + 1U),
			pages[codec], SWAPZ_BLOCK_BYTES, compressed[codec],
			sizeof(compressed[codec]), &descriptors[codec].compressed_length));
		descriptors[codec].compressed_crc32c = swapz_crc32c_bytes(
			compressed[codec], descriptors[codec].compressed_length);
		CHECK("sha", !swapz_zswap_import_sha256(pages[codec],
			descriptors[codec].original_sha256));
	}
}

static int direct_read_page(struct reader_job *job)
{
	swapz_u8 scratch[SWAPZ_BLOCK_BYTES], verified[SWAPZ_BLOCK_BYTES];

	return swapz_original_decoder_shared_read(&owner, job->pin, &job->value,
		3568U, scratch, sizeof(scratch), verified, sizeof(verified),
		job->output, sizeof(job->output));
}

static void *direct_reader(void *argument)
{
	struct reader_job *job = argument;

	job->result = direct_read_page(job);
	return NULL;
}

static int recovery_begin(void)
{
	return direct_recovery ? swapz_original_decoder_shared_begin_close(&owner, 11U) :
		swapz_original_decoder_shared_gate_begin_close(&admission, 11U);
}

static int recovery_finish(void)
{
	return direct_recovery ? swapz_original_decoder_shared_finish_close(&owner, 11U) :
		swapz_original_decoder_shared_gate_finish_close(&admission, 11U);
}

static void terminal_refuses(swapz_u64 epoch, int gate_bound)
{
	struct reader_job stale = make_job(epoch, 0U, NO_PAUSE);
	unsigned int calls = lifecycle_calls();
	unsigned int reservations = reserve_calls;
	swapz_u64 unchanged_epoch = 123U;

	CHECK("terminal_direct_begin", swapz_original_decoder_shared_begin_close(&owner, epoch) == -ESHUTDOWN);
	CHECK("terminal_direct_finish", swapz_original_decoder_shared_finish_close(&owner, epoch) == -ESHUTDOWN);
	CHECK("terminal_direct_stale", swapz_original_decoder_shared_begin_close(&owner, epoch + 1U) != 0);
	CHECK("terminal_direct_read", direct_read_page(&stale) == -ESHUTDOWN);
	unchanged(&stale);
	CHECK("terminal_direct_init", swapz_original_decoder_shared_init(&owner, &authority,
		2U, &unchanged_epoch) != 0 && unchanged_epoch == 123U && reserve_calls == reservations);
	if (gate_bound) {
		CHECK("terminal_gate_begin", swapz_original_decoder_shared_gate_begin_close(&admission, epoch) == -ESTALE);
		CHECK("terminal_gate_finish", swapz_original_decoder_shared_gate_finish_close(&admission, epoch) == -ESTALE);
		CHECK("terminal_gate_read", read_page(&stale) == -ESTALE);
		unchanged(&stale);
		CHECK("terminal_gate_no_rebind", open_session(epoch + 1U, epoch + 1U) != 0);
	}
	CHECK("terminal_no_callback", lifecycle_calls() == calls);
}

static int terminal_case(const char *mode)
{
	int init_failure = !strcmp(mode, "init_clean") || !strcmp(mode, "init_partial");
	int result, expected = -EIO;
	unsigned int calls;
	struct swapz_zswap_import_decoder_lease foreign = {0};
	swapz_u64 epoch = 0U;
	int direct = !strcmp(mode, "direct_clean") || !strcmp(mode, "direct_partial");
	int clean = !strcmp(mode, "clean") || !strcmp(mode, "direct_clean");
	int forged = !strcmp(mode, "forged");
	int unaccounted = !strcmp(mode, "unaccounted");
	int bad_type = !strcmp(mode, "bad_type");
	int gate_begin_fault = !strcmp(mode, "gate_begin_fault");
	int gate_finish_fault = !strcmp(mode, "gate_finish_fault");

	if (!strcmp(mode, "put_before") || !strcmp(mode, "direct_partial")) {
		teardown_fault = PUT_BEFORE;
		expected = -EAGAIN;
	} else if (!strcmp(mode, "put_after"))
		teardown_fault = PUT_AFTER;
	else if (!strcmp(mode, "drain_before")) {
		teardown_fault = DRAIN_BEFORE;
		expected = -EBUSY;
	} else if (!strcmp(mode, "cond_before"))
		teardown_fault = COND_BEFORE;
	else if (!strcmp(mode, "cond_after") || !strcmp(mode, "init_partial"))
		teardown_fault = COND_AFTER;
	else if (!strcmp(mode, "mutex_before"))
		teardown_fault = MUTEX_BEFORE;
	else if (!strcmp(mode, "mutex_after"))
		teardown_fault = MUTEX_AFTER;
	else if (!strcmp(mode, "shared_after"))
		teardown_fault = SHARED_MUTEX_AFTER;
	else if (forged || unaccounted || bad_type)
		expected = -EUCLEAN;
	else if (gate_begin_fault || gate_finish_fault)
		expected = -ESTALE;
	else if (clean)
		expected = 0;
	else
		CHECK("known_terminal_mode", init_failure);

	CHECK("terminal_gate_init", !swapz_original_decoder_shared_gate_init(&admission));
	original_pages();
	if (init_failure) {
		fail_second_get = 1;
		CHECK("terminal_init_failed", open_session(11U, 11U) == -EIO);
		CHECK("init_unwind_first_destroyed", destroyed_mutex[0] && destroyed_cond[0]);
		CHECK("init_unwind_second_cond", destroyed_cond[1]);
		CHECK("init_unwind_partial", !!destroyed_mutex[1] == (teardown_fault == NO_TEARDOWN_FAULT));
		terminal_refuses(11U, 1);
		goto done;
	}
	if (direct) {
		issued_epoch = 11U;
		CHECK("direct_init", !swapz_original_decoder_shared_init(&owner, &authority, 2U, &epoch) && epoch == 11U);
	} else
		CHECK("terminal_open", !open_session(11U, 11U));
	pin_live = 1U;
	for (unsigned int index = 0U; index < 2U; ++index) {
		struct reader_job job = make_job(11U, index, NO_PAUSE);
		/* These clean reads must not enter the failed-reader barrier. */
		injected_first[index] = 1U;
		CHECK("terminal_clean_read", !(direct ? direct_read_page(&job) : read_page(&job)) &&
			!memcmp(job.output, pages[index], sizeof(job.output)));
	}
	pin_live = 0U;
	if (forged || unaccounted) {
		CHECK("real_foreign_ref", !__real_swapz_zswap_import_decoder_owner_get(&owner.providers[1], &foreign));
		if (forged) {
			owner.faulted = 1U;
			owner.reads[0].lease = foreign;
		}
	}
	if (bad_type)
		owner.retained[1].codec = 1U;
	if (gate_begin_fault || gate_finish_fault) {
		calls = lifecycle_calls();
		if (gate_finish_fault)
			CHECK("gate_before_epoch_fault", !swapz_original_decoder_shared_gate_begin_close(&admission, 11U));
		owner.epoch = 12U;
		result = gate_begin_fault ? swapz_original_decoder_shared_gate_begin_close(&admission, 11U) :
			swapz_original_decoder_shared_gate_finish_close(&admission, 11U);
		CHECK("gate_epoch_fault", result == expected);
		CHECK("gate_fault_owner_closed", swapz_original_decoder_shared_begin_close(&owner, 12U) == -ESHUTDOWN);
		CHECK("gate_fault_no_callback", lifecycle_calls() == calls);
		terminal_refuses(11U, 1);
		goto done;
	}
	if (direct) {
		CHECK("terminal_direct_wrong_epoch", swapz_original_decoder_shared_begin_close(&owner, 12U) == -ESTALE);
		CHECK("terminal_direct_close", !swapz_original_decoder_shared_begin_close(&owner, 11U));
	} else {
		CHECK("terminal_gate_wrong_epoch", swapz_original_decoder_shared_gate_begin_close(&admission, 12U) == -ESTALE);
		CHECK("terminal_gate_close", !swapz_original_decoder_shared_gate_begin_close(&admission, 11U));
	}
	calls = lifecycle_calls();
	result = direct ? swapz_original_decoder_shared_finish_close(&owner, 11U) :
		swapz_original_decoder_shared_gate_finish_close(&admission, 11U);
	CHECK("terminal_first_result", result == expected);
	if (forged || unaccounted || bad_type)
		CHECK("preflight_no_callback", lifecycle_calls() == calls);
	else {
		CHECK("first_provider_destroyed", destroyed_cond[0] && destroyed_mutex[0]);
		if (clean || teardown_fault == SHARED_MUTEX_AFTER)
			CHECK("both_providers_destroyed", destroyed_cond[1] && destroyed_mutex[1] && shared_destroyed);
		else if (teardown_fault == COND_AFTER || teardown_fault == MUTEX_BEFORE)
			CHECK("second_partial_destroy", destroyed_cond[1] && !destroyed_mutex[1]);
		else if (teardown_fault == MUTEX_AFTER)
			CHECK("second_mutex_destroyed", destroyed_cond[1] && destroyed_mutex[1]);
		else
			CHECK("second_not_destroyed", !destroyed_cond[1] && !destroyed_mutex[1]);
	}
	terminal_refuses(11U, !direct);
	done:
	printf("PASS R148_TERMINAL mode=%s checks=%u callbacks=%u destroyed=%u/%u:%u/%u shared=%u AUTH0\n",
		mode, checks, lifecycle_calls(), destroyed_cond[0], destroyed_mutex[0],
		destroyed_cond[1], destroyed_mutex[1], shared_destroyed);
	return 0;
}

int main(int argc, char **argv)
{
	struct reader_job jobs[2], stale;
	pthread_t threads[2];
	unsigned int codec, index;
	int result;
	swapz_u64 epoch = 0U;
	const char *mode;

	CHECK("mode", argc == 2);
	mode = argv[1];
	if (!strncmp(mode, "direct_", 7U) &&
	    (!strcmp(mode + 7, "before") || !strcmp(mode + 7, "during") || !strcmp(mode + 7, "postcleanup"))) {
		direct_recovery = 1U;
		mode += 7;
	}
	test_during_close = !strcmp(mode, "during");
	postcleanup = !strcmp(mode, "postcleanup");
	if (!test_during_close && !postcleanup && strcmp(mode, "before"))
		return terminal_case(argv[1]);
	CHECK("known_mode", test_during_close || postcleanup || !strcmp(mode, "before"));
	require_retry = !postcleanup;
	CHECK("initial_gate", !swapz_original_decoder_shared_gate_init(&admission));
	original_pages();
	if (direct_recovery) {
		issued_epoch = 11U;
		CHECK("open_new_session", !swapz_original_decoder_shared_init(&owner, &authority, 2U, &epoch) && epoch == 11U);
	} else
		CHECK("open_new_session", !open_session(11U, 11U));
	CHECK("baseline_lifetime", owner.providers[0].active_readers == 1U &&
		owner.providers[1].active_readers == 1U);
	pin_live = 1U;
	for (codec = 0U; codec < 2U; ++codec) {
		jobs[codec] = make_job(11U, codec, NO_PAUSE);
		CHECK("reader_start", !pthread_create(&threads[codec], NULL, direct_recovery ? direct_reader : reader, &jobs[codec]));
	}
	CHECK("release_barrier_lock", !pthread_mutex_lock(&release_lock));
	while (releases_arrived != 2U)
		CHECK("release_barrier_wait", !pthread_cond_wait(&release_change, &release_lock));
	CHECK("release_barrier_unlock", !pthread_mutex_unlock(&release_lock));
	CHECK("two_real_leases_in_flight", owner.providers[0].active_readers == 2U &&
		owner.providers[1].active_readers == 2U && atomic_load(&owner.active_reads) == 2U &&
		atomic_load(&admission.entrants) == (direct_recovery ? 0U : 2U));
	CHECK("no_output_before_release", !memcmp(jobs[0].output, jobs[1].output,
		SWAPZ_BLOCK_BYTES));
	if (test_during_close) {
		CHECK("begin_during_inflight", !recovery_begin());
		CHECK("gate_busy", recovery_finish() == -EBUSY);
	}
	CHECK("resume_lock", !pthread_mutex_lock(&release_lock));
	allow_failed_release = 1U;
	CHECK("resume_signal", !pthread_cond_broadcast(&release_change));
	CHECK("resume_unlock", !pthread_mutex_unlock(&release_lock));
	for (codec = 0U; codec < 2U; ++codec) {
		CHECK("reader_join", !pthread_join(threads[codec], NULL));
		CHECK("genuine_put_failed", jobs[codec].result == -EIO && injected_first[codec] == 1U);
		if (postcleanup) {
			CHECK("real_postcleanup", !postcleanup_result[codec]);
			CHECK("real_put_consumed", postcleanup_consumed[codec]);
		}
		unchanged(&jobs[codec]);
	}
	CHECK("entrant_drained", !atomic_load(&owner.active_reads) &&
		!atomic_load(&admission.entrants));
	CHECK("fault_latched", owner.faulted &&
		owner.state == (test_during_close ? TEST_SHARED_CLOSING : TEST_SHARED_READ_FAULTED));
	for (codec = 0U; codec < 2U; ++codec) {
		CHECK("real_read_reference", owner.providers[codec].active_readers ==
			(postcleanup ? 1U : 2U));
		CHECK("exact_pending_slot", held_read_leases(codec) == (postcleanup ? 0U : 1U));
		CHECK("lifetime_untouched", owner.retained[codec].owner == &owner.providers[codec]);
	}
	stale = make_job(11U, 0U, NO_PAUSE);
	result = direct_recovery ? direct_read_page(&stale) : read_page(&stale);
	CHECK("new_entry_refused", result == (test_during_close && !direct_recovery ? -ESTALE : -ESHUTDOWN));
	unchanged(&stale);
	CHECK("no_extra_gets", release_attempts[0] == 1U && release_attempts[1] == 1U);
	if (!test_during_close)
		CHECK("begin_after_fault", !recovery_begin());
	pin_live = 0U;
	if (require_retry) {
		CHECK("first_quiescent_attempt", recovery_finish() == -EAGAIN);
		CHECK("retry_no_teardown", owner.providers[0].active_readers == 1U + held_read_leases(0U) &&
			owner.providers[1].active_readers == 1U + held_read_leases(1U) &&
			owner.retained[0].owner == &owner.providers[0] &&
			owner.retained[1].owner == &owner.providers[1]);
		CHECK("retry_slot_still_real", held_read_leases(0U) == 1U &&
			held_read_leases(1U) <= 1U);
		CHECK("retry_once", injected_retry[0] == 1U);
	}
	CHECK("final_quiescent_fault", recovery_finish() == -EUCLEAN);
	for (codec = 0U; codec < 2U; ++codec) {
		CHECK("no_orphan_ref", !owner.providers[codec].active_readers &&
			!owner.retained[codec].owner && !held_read_leases(codec));
		CHECK("provider_closed", owner.providers[codec].closing == 1U);
	}
	for (index = 0U; index < SWAPZ_ORIGINAL_DECODER_SHARED_READ_SLOTS; ++index)
		CHECK("all_slots_quiesced", !owner.reads[index].busy &&
			!owner.reads[index].lease.owner);
	CHECK("faulted_epoch_permanent", owner.state == TEST_SHARED_FAULTED &&
		(direct_recovery || admission.state == TEST_SHARED_FAULTED));
	CHECK("stale_session_rejected", direct_recovery ? direct_read_page(&stale) == -ESHUTDOWN : read_page(&stale) == -ESTALE);
	unchanged(&stale);
	CHECK("no_reopen_faulted_gate", open_session(12U, 12U) != 0);
	CHECK("no_repeat_teardown", recovery_finish() == (direct_recovery ? -ESHUTDOWN : -ESTALE));
	CHECK("direct_owner_refused", swapz_original_decoder_shared_read(&owner, 1U,
		&stale.value, 3568U, (swapz_u8[SWAPZ_BLOCK_BYTES]){0}, SWAPZ_BLOCK_BYTES,
		(swapz_u8[SWAPZ_BLOCK_BYTES]){0}, SWAPZ_BLOCK_BYTES,
		(swapz_u8[SWAPZ_BLOCK_BYTES]){0}, SWAPZ_BLOCK_BYTES) == -ESHUTDOWN);
	terminal_refuses(11U, !direct_recovery);
	CHECK("release_control_destroy", !pthread_cond_destroy(&release_change) &&
		!pthread_mutex_destroy(&release_lock));
	CHECK("fixture_control_destroy", !pthread_cond_destroy(&changed) &&
		!pthread_mutex_destroy(&control));
	printf("PASS R147_SHARED_RELEASE mode=%s checks=%u slots=%zu owner=%zu codecs=2 initial=%u/%u retry=%u/%u pending=0 refs=0 AUTH0\n",
		argv[1], checks, sizeof(owner.reads), sizeof(owner), injected_first[0],
		injected_first[1], injected_retry[0], injected_retry[1]);
	return 0;
}
