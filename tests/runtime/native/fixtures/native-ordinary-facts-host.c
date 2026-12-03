/* SPDX-License-Identifier: GPL-2.0-only */
/* Compile the actual recorder in one isolated host process per scenario.
 * White-box access is limited to forced contention and counter wrap boundaries.
 */
#include "../../../../src/kernel/native-ordinary-facts.c"
#include <stdio.h>
#ifdef SWAPZ_ROUND152_OWNER_TEST
#include <inttypes.h>
#endif

static void *allocation;
static size_t allocation_size;
static unsigned allocations, releases;
static bool fail_allocation;
static _Thread_local bool pause_before_lock;
static pthread_mutex_t pause_lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t pause_condition = PTHREAD_COND_INITIALIZER;
static bool waiting, resume;

static bool host_trylock(pthread_mutex_t *lock)
{
	int result;

	if (pause_before_lock) {
		mutex_lock(&pause_lock);
		waiting = true;
		assert(!pthread_cond_broadcast(&pause_condition));
		while (!resume)
			assert(!pthread_cond_wait(&pause_condition, &pause_lock));
		mutex_unlock(&pause_lock);
	}
	result = pthread_mutex_trylock(lock);
	assert(result == 0 || result == EBUSY);
	return result == 0;
}

static void *host_allocate(size_t count, size_t size)
{
	assert(!allocation);
	if (fail_allocation)
		return NULL;
	allocation = calloc(count, size);
	assert(allocation);
	allocation_size = count * size;
	++allocations;
	return allocation;
}

static void host_release(void *pointer)
{
	const u8 *bytes = pointer;

	assert(pointer == allocation);
	for (size_t index = 0; index < allocation_size; ++index)
		assert(bytes[index] == 0);
	free(pointer);
	allocation = NULL;
	++releases;
}

static bool joined(void *context)
{
	return context != NULL;
}

static void start(u32 capacity)
{
	assert(!swapz_ordinary_facts_active());
	assert(!swapz_ordinary_facts_mint());
	assert(!swapz_ordinary_facts_append(NULL, NULL, 0));
	swapz_ordinary_facts_invalidate();
	assert(!swapz_ordinary_facts_lost());
	assert(!swapz_ordinary_facts_start());
	assert(!swapz_ordinary_facts_init(0, 2, 3, capacity));
	assert(!swapz_ordinary_facts_init(1, 0, 3, capacity));
	assert(!swapz_ordinary_facts_init(1, 2, 3, 0));
	assert(!swapz_ordinary_facts_init(1, 2, 3, 275));
	fail_allocation = true;
	assert(!swapz_ordinary_facts_init(1, 2, 3, capacity));
	fail_allocation = false;
	assert(swapz_ordinary_facts_init(1, 2, 3, capacity));
	assert(!swapz_ordinary_facts_active());
	assert(!swapz_ordinary_facts_init(1, 2, 3, capacity));
	assert(swapz_ordinary_facts_start());
	assert(!swapz_ordinary_facts_start());
	assert(swapz_ordinary_facts_active());
	assert(!swapz_ordinary_facts_release());
	assert(!swapz_ordinary_facts_join(joined, &allocations));
	assert(!swapz_ordinary_facts_seal());
}

static void finish(bool clean)
{
	assert(swapz_ordinary_facts_stop());
	assert(!swapz_ordinary_facts_stop());
	assert(!swapz_ordinary_facts_active());
	assert(!swapz_ordinary_facts_release());
	assert(!swapz_ordinary_facts_seal());
	assert(swapz_ordinary_facts_join(joined, &allocations));
	assert(swapz_ordinary_facts_lost() == !clean);
	assert(swapz_ordinary_facts_seal() == clean);
}

static void release(void)
{
	assert(swapz_ordinary_facts_release());
	assert(!swapz_ordinary_facts_release());
	assert(!swapz_ordinary_facts_start());
	assert(!swapz_ordinary_facts_init(1, 2, 3, 1));
	assert(!allocation && allocations == releases && allocations == 1);
}

static struct swapz_ordinary_fact target_fact(u32 stage, u64 slot)
{
	struct swapz_ordinary_fact fact;

	/* Deliberate nonzero caller padding; exported padding must remain zero. */
	memset(&fact, 0xa5, sizeof(fact));
	fact.area_epoch = 1; fact.target = 2; fact.swap_type = 3;
	fact.slot = slot; fact.stage = stage; fact.status = 0;
	fact.logical_bytes = 4096; fact.operation = swapz_ordinary_facts_mint();
	fact.map_generation = 7; fact.store = 0; fact.cookie = 0; fact.generation = 0;
	assert(fact.operation);
	return fact;
}

static struct swapz_ordinary_fact stored(u64 slot)
{
	struct swapz_ordinary_fact fact = target_fact(SWAPZ_ORD_FACT_STORED, slot);

	fact.store = fact.operation;
	fact.cookie = swapz_ordinary_facts_mint();
	fact.generation = 5; fact.operation = 0; fact.map_generation = 0;
	assert(fact.cookie && fact.store != fact.cookie);
	return fact;
}

static u8 page[4096];
static void valid(void)
{
	struct swapz_ordinary_fact a, b, write, read;
	struct swapz_ordinary_fact_record *out = calloc(6, sizeof(*out));

	assert(out);
	start(274);
	a = stored(1); b = stored(2);
	assert(swapz_ordinary_facts_append(&a, NULL, 0));
	assert(swapz_ordinary_facts_append(&b, NULL, 0));
	write = target_fact(SWAPZ_ORD_FACT_MAP_PUBLISHED, 1);
	assert(swapz_ordinary_facts_append(&write, NULL, 0));
	a.stage = SWAPZ_ORD_FACT_EVICT_SELECTED;
	assert(swapz_ordinary_facts_append(&a, NULL, 0));
	write.stage = SWAPZ_ORD_FACT_WRITE_COMPLETE;
	assert(swapz_ordinary_facts_append(&write, NULL, 0));
	read = target_fact(SWAPZ_ORD_FACT_READ_COMPLETE, 2);
	read.map_generation = 8; /* No asserted write/read or MM/target join. */
	for (size_t index = 0; index < sizeof(page); ++index)
		page[index] = (u8)(index * 17U);
	assert(swapz_ordinary_facts_append(&read, page, sizeof(page)));
	memset(page, 0, sizeof(page));
	assert(!swapz_ordinary_facts_export(out, 6));
	finish(true);
	assert(!swapz_ordinary_facts_export(NULL, 6));
	assert(!swapz_ordinary_facts_export(out, 5));
	assert(swapz_ordinary_facts_export(out, 6) == 6);
	for (u32 index = 0; index < 6; ++index) {
		assert(out[index].sequence == index + 1);
		assert(out[index].page_length == (index == 5 ? 4096U : 0U));
		for (size_t byte = 0; byte < sizeof(page); ++byte)
			assert(out[index].page[byte] == (index == 5 ? (u8)(byte * 17U) : 0));
		for (size_t byte = offsetof(struct swapz_ordinary_fact, logical_bytes) + sizeof(u32);
		     byte < sizeof(struct swapz_ordinary_fact); ++byte)
			assert(((const u8 *)&out[index].fact)[byte] == 0);
	}
	assert(out[2].fact.operation == out[4].fact.operation);
	assert(out[5].fact.map_generation == 8 && out[5].fact.store == 0);
	memzero_explicit(out, 6 * sizeof(*out));
	free(out);
	release();
}

static void invalid(unsigned scenario)
{
	struct swapz_ordinary_fact fact, earlier;
	const void *bytes = NULL;
	size_t length = 0;

	start(274);
	fact = stored(7);
	switch (scenario) {
	case 0: ++fact.area_epoch; break;
	case 1: ++fact.target; break;
	case 2: ++fact.swap_type; break;
	case 3: fact.status = 1; break;
	case 4: fact.logical_bytes = 4095; break;
	case 5: fact.stage = 99; break;
	case 6: fact.store = 0; break;
	case 7: fact.cookie = fact.store; break;
	case 8: fact.generation = 0; break;
	case 9: fact.operation = 1; break;
	case 10: fact.map_generation = 1; break;
	case 11: bytes = page; break;
	case 12: length = 1; break;
	case 13: fact.cookie = recorder.token_high + 1; break;
	case 14: fact.stage = SWAPZ_ORD_FACT_EVICT_SELECTED; break;
	case 15: assert(swapz_ordinary_facts_append(&fact, NULL, 0)); break;
	case 16:
		assert(swapz_ordinary_facts_append(&fact, NULL, 0));
		fact.stage = SWAPZ_ORD_FACT_EVICT_SELECTED; ++fact.generation; break;
	case 17:
		assert(swapz_ordinary_facts_append(&fact, NULL, 0));
		fact.stage = SWAPZ_ORD_FACT_EVICT_SELECTED;
		assert(swapz_ordinary_facts_append(&fact, NULL, 0)); break;
	case 18:
		earlier = fact; assert(swapz_ordinary_facts_append(&earlier, NULL, 0));
		fact = stored(8); fact.store = earlier.cookie; break;
	case 19:
		earlier = fact; assert(swapz_ordinary_facts_append(&earlier, NULL, 0));
		fact = target_fact(SWAPZ_ORD_FACT_MAP_PUBLISHED, 7); fact.operation = earlier.store; break;
	case 20: fact = target_fact(SWAPZ_ORD_FACT_WRITE_COMPLETE, 7); break;
	case 21: fact = target_fact(SWAPZ_ORD_FACT_MAP_PUBLISHED, 7); fact.cookie = 1; break;
	case 22: fact = target_fact(SWAPZ_ORD_FACT_MAP_PUBLISHED, 7); fact.store = 1; break;
	case 23: fact = target_fact(SWAPZ_ORD_FACT_MAP_PUBLISHED, 7); fact.generation = 1; break;
	case 24: fact = target_fact(SWAPZ_ORD_FACT_MAP_PUBLISHED, 7); fact.map_generation = 0; break;
	case 25: fact = target_fact(SWAPZ_ORD_FACT_MAP_PUBLISHED, 7); fact.operation = 0; break;
	case 26: fact = target_fact(SWAPZ_ORD_FACT_READ_COMPLETE, 7); break;
	case 27: fact = target_fact(SWAPZ_ORD_FACT_READ_COMPLETE, 7); bytes = page; length = 4095; break;
	case 28: fact = target_fact(SWAPZ_ORD_FACT_READ_COMPLETE, 7); bytes = page; length = 4097; break;
	case 29: fact = target_fact(SWAPZ_ORD_FACT_MAP_PUBLISHED, 7);
		assert(swapz_ordinary_facts_append(&fact, NULL, 0));
		fact.stage = SWAPZ_ORD_FACT_WRITE_COMPLETE; ++fact.slot; break;
	case 30: fact = target_fact(SWAPZ_ORD_FACT_MAP_PUBLISHED, 7);
		assert(swapz_ordinary_facts_append(&fact, NULL, 0));
		fact.stage = SWAPZ_ORD_FACT_WRITE_COMPLETE; ++fact.map_generation; break;
	case 31: fact = target_fact(SWAPZ_ORD_FACT_MAP_PUBLISHED, 7);
		assert(swapz_ordinary_facts_append(&fact, NULL, 0));
		fact.stage = SWAPZ_ORD_FACT_WRITE_COMPLETE;
		assert(swapz_ordinary_facts_append(&fact, NULL, 0)); break;
	case 32: fact = target_fact(SWAPZ_ORD_FACT_MAP_PUBLISHED, 7);
		assert(swapz_ordinary_facts_append(&fact, NULL, 0));
		fact = target_fact(SWAPZ_ORD_FACT_MAP_PUBLISHED, 7); break;
	case 33: fact = target_fact(SWAPZ_ORD_FACT_READ_COMPLETE, 7);
		bytes = page; length = sizeof(page);
		assert(swapz_ordinary_facts_append(&fact, bytes, length)); break;
	case 34: fact = target_fact(SWAPZ_ORD_FACT_MAP_PUBLISHED, 7);
		assert(swapz_ordinary_facts_append(&fact, NULL, 0));
		earlier = fact; fact = stored(8); fact.cookie = earlier.operation; break;
	case 35: assert(!swapz_ordinary_facts_append(NULL, NULL, 0)); break;
	default: abort();
	}
	assert(!swapz_ordinary_facts_append(&fact, bytes, length));
	assert(swapz_ordinary_facts_lost());
	assert(!swapz_ordinary_facts_mint());
	finish(false);
	assert(!swapz_ordinary_facts_export(NULL, 274));
	release();
}

static void limit(unsigned which)
{
	struct swapz_ordinary_fact fact;
	u32 count = which == 0 ? 1U : which == 1 ? 16U : 32U;

	start(which == 0 ? 1U : 274U);
	for (u32 index = 0; index < count; ++index) {
		fact = target_fact(SWAPZ_ORD_FACT_READ_COMPLETE, which == 2 ? 0 : index);
		assert(swapz_ordinary_facts_append(&fact, page, sizeof(page)));
	}
	fact = target_fact(SWAPZ_ORD_FACT_READ_COMPLETE, which == 2 ? 0 : count);
	assert(!swapz_ordinary_facts_append(&fact, page, sizeof(page)));
	assert(recorder.count == count);
	finish(false);
	release();
}

static void *late_mint(void *unused)
{
	(void)unused;
	pause_before_lock = true;
	assert(!swapz_ordinary_facts_mint());
	return NULL;
}

static bool join_late(void *context)
{
	pthread_t *thread = context;

	mutex_lock(&pause_lock);
	resume = true;
	assert(!pthread_cond_broadcast(&pause_condition));
	mutex_unlock(&pause_lock);
	return pthread_join(*thread, NULL) == 0;
}

static void late(bool fail_first_join)
{
	pthread_t thread;

	start(1);
	assert(!pthread_create(&thread, NULL, late_mint, NULL));
	mutex_lock(&pause_lock);
	while (!waiting)
		assert(!pthread_cond_wait(&pause_condition, &pause_lock));
	mutex_unlock(&pause_lock);
	assert(swapz_ordinary_facts_stop());
	assert(!swapz_ordinary_facts_release());
	if (fail_first_join)
		assert(!swapz_ordinary_facts_join(NULL, NULL));
	assert(allocation && !releases);
	assert(!swapz_ordinary_facts_seal());
	assert(swapz_ordinary_facts_join(join_late, &thread));
	assert(swapz_ordinary_facts_lost());
	assert(!swapz_ordinary_facts_seal());
	release();
}

static void *contender(void *context)
{
	const struct swapz_ordinary_fact *fact = context;

	assert(!swapz_ordinary_facts_append(fact, page, sizeof(page)));
	return NULL;
}

static void contention(void)
{
	pthread_t thread;
	unsigned long flags;
	struct swapz_ordinary_fact fact;

	start(1);
	fact = target_fact(SWAPZ_ORD_FACT_READ_COMPLETE, 0);
	raw_spin_lock_irqsave(&facts_lock, flags);
	assert(!pthread_create(&thread, NULL, contender, &fact));
	/* Join while lock remains held: hot append must not wait for the lock. */
	assert(!pthread_join(thread, NULL));
	raw_spin_unlock_irqrestore(&facts_lock, flags);
	assert(!recorder.count);
	finish(false);
	release();
}

static void wrap(void)
{
	start(1);
	recorder.token_high = U64_MAX - 1;
	assert(swapz_ordinary_facts_mint() == U64_MAX);
	assert(!swapz_ordinary_facts_mint());
	assert(recorder.token_high == U64_MAX);
	finish(false);
	release();
}

static void explicit_loss(void)
{
	start(1);
	swapz_ordinary_facts_invalidate();
	finish(false);
	release();
}

static void late_entry(void)
{
	start(1);
	assert(swapz_ordinary_facts_active());
	assert(swapz_ordinary_facts_stop());
	assert(!swapz_ordinary_facts_mint());
	assert(swapz_ordinary_facts_join(joined, &allocations));
	assert(swapz_ordinary_facts_lost());
	assert(!swapz_ordinary_facts_seal());
	release();
}

static void maximum(void)
{
	struct swapz_ordinary_fact fact;
	struct swapz_ordinary_fact_record *out = calloc(80, sizeof(*out));

	assert(out);
	start(274);
	for (u64 slot = 0; slot < 16; ++slot) {
		fact = stored(slot);
		assert(swapz_ordinary_facts_append(&fact, NULL, 0));
		fact.stage = SWAPZ_ORD_FACT_EVICT_SELECTED;
		assert(swapz_ordinary_facts_append(&fact, NULL, 0));
		fact = target_fact(SWAPZ_ORD_FACT_MAP_PUBLISHED, slot);
		assert(swapz_ordinary_facts_append(&fact, NULL, 0));
		fact.stage = SWAPZ_ORD_FACT_WRITE_COMPLETE;
		assert(swapz_ordinary_facts_append(&fact, NULL, 0));
		fact = target_fact(SWAPZ_ORD_FACT_READ_COMPLETE, slot);
		assert(swapz_ordinary_facts_append(&fact, page, sizeof(page)));
	}
	assert(recorder.slot_count == 16 && recorder.operation_count == 32);
	assert(recorder.token_high == 64);
	finish(true);
	assert(swapz_ordinary_facts_export(out, 80) == 80);
	for (u32 index = 0; index < 80; ++index)
		assert(out[index].sequence == index + 1);
	memzero_explicit(out, 80 * sizeof(*out));
	free(out);
	release();
}

static void *racing_mint(void *context)
{
	u64 *token = context;

	*token = swapz_ordinary_facts_mint();
	return NULL;
}

static void racing(void)
{
	pthread_t threads[16];
	u64 tokens[16] = {0};
	struct swapz_ordinary_fact fact;
	bool failed = false;

	start(274);
	fact = stored(0);
	assert(swapz_ordinary_facts_append(&fact, NULL, 0));
	for (u32 index = 0; index < 16; ++index)
		assert(!pthread_create(&threads[index], NULL, racing_mint, &tokens[index]));
	for (u32 index = 0; index < 16; ++index)
		assert(!pthread_join(threads[index], NULL));
	for (u32 index = 0; index < 16; ++index) {
		if (!tokens[index]) {
			failed = true;
			continue;
		}
		assert(tokens[index] > 2 && tokens[index] <= recorder.token_high);
		for (u32 other = 0; other < index; ++other)
			assert(tokens[index] != tokens[other]);
	}
	finish(!failed);
	release();
}

struct append_race {
	struct swapz_ordinary_fact fact;
	u8 bytes[4096];
	bool accepted;
};
static pthread_barrier_t append_barrier;
static struct append_race racers[2];

static void *racing_append(void *context)
{
	struct append_race *race = context;
	int result = pthread_barrier_wait(&append_barrier);

	assert(result == 0 || result == PTHREAD_BARRIER_SERIAL_THREAD);
	race->accepted = swapz_ordinary_facts_append(&race->fact, race->bytes,
						   sizeof(race->bytes));
	return NULL;
}

static void append_racing(void)
{
	pthread_t threads[2];
	u32 accepted = 0;

	start(274);
	assert(!pthread_barrier_init(&append_barrier, NULL, 2));
	for (u32 index = 0; index < 2; ++index) {
		racers[index].fact = target_fact(SWAPZ_ORD_FACT_READ_COMPLETE, index);
		memset(racers[index].bytes, (int)(index + 1), sizeof(racers[index].bytes));
	}
	for (u32 index = 0; index < 2; ++index)
		assert(!pthread_create(&threads[index], NULL, racing_append, &racers[index]));
	for (u32 index = 0; index < 2; ++index) {
		assert(!pthread_join(threads[index], NULL));
		accepted += racers[index].accepted ? 1U : 0U;
	}
	assert(!pthread_barrier_destroy(&append_barrier));
	assert(accepted >= 1 && accepted <= 2);
	assert(recorder.count == accepted);
	for (u32 index = 0; index < accepted; ++index) {
		const struct swapz_ordinary_fact_record *record = &recorder.records[index];
		u64 slot = record->fact.slot;

		assert(slot < 2 && racers[slot].accepted);
		assert(record->sequence == index + 1 && record->page_length == 4096);
		assert(record->fact.operation == racers[slot].fact.operation);
		assert(!memcmp(record->page, racers[slot].bytes, sizeof(record->page)));
	}
	finish(accepted == 2);
	release();
}

static void canceled(void)
{
	assert(swapz_ordinary_facts_init(1, 2, 3, 1));
	assert(!swapz_ordinary_facts_stop());
	assert(!swapz_ordinary_facts_join(joined, &allocations));
	assert(!swapz_ordinary_facts_seal());
	release();
	assert(!swapz_ordinary_facts_mint());
	assert(!swapz_ordinary_facts_lost());
}

static void late_export(void)
{
	struct swapz_ordinary_fact fact;
	struct swapz_ordinary_fact_record *out = malloc(sizeof(*out));

	assert(out);
	start(1);
	fact = stored(0);
	assert(swapz_ordinary_facts_append(&fact, NULL, 0));
	finish(true);
	/* Simulate violation of the external join contract. No clean export. */
	swapz_ordinary_facts_invalidate();
	memset(out, 0xa5, sizeof(*out));
	assert(!swapz_ordinary_facts_export(out, 1));
	for (size_t index = 0; index < sizeof(*out); ++index)
		assert(((const u8 *)out)[index] == 0xa5);
	free(out);
	release();
}

#ifdef SWAPZ_ROUND152_OWNER_TEST
struct owner_work {
	u32 lease;
	bool late, canceled;
};

static void *owner_callback(void *context)
{
	struct owner_work *work = context;

	if (work->late) {
		mutex_lock(&pause_lock);
		waiting = true;
		assert(!pthread_cond_broadcast(&pause_condition));
		while (!resume)
			assert(!pthread_cond_wait(&pause_condition, &pause_lock));
		mutex_unlock(&pause_lock);
		if (!work->canceled)
			assert(!swapz_ordinary_facts_mint());
	} else {
		struct swapz_ordinary_fact fact = stored(7);

		assert(swapz_ordinary_facts_append(&fact, NULL, 0));
	}
	assert(swapz_ordinary_test_owner_leave(work->lease));
	return NULL;
}

static void owner_lifecycle(const char *scenario)
{
	struct swapz_ordinary_fact_record *output = calloc(1, sizeof(*output));
	struct owner_work work = {0};
	pthread_t thread;
	bool clean = !strcmp(scenario, "owner-positive") || !strcmp(scenario, "owner-canceled-deferred");

	assert(output);
	assert(!swapz_ordinary_test_owner_start(0, 2, 3, 1));
	assert(swapz_ordinary_test_owner_start(1, 2, 3, 1));
	assert(!swapz_ordinary_test_owner_start(1, 2, 3, 1));
	work.lease = swapz_ordinary_test_owner_enter();
	assert(work.lease);
	assert(!pthread_create(&thread, NULL, owner_callback, &work));
	assert(!pthread_join(thread, NULL));
	if (!strcmp(scenario, "owner-record-overflow")) {
		u32 lease = swapz_ordinary_test_owner_enter();
		struct swapz_ordinary_fact fact;

		assert(lease);
		fact = stored(8);
		assert(!swapz_ordinary_facts_append(&fact, NULL, 0));
		assert(swapz_ordinary_test_owner_leave(lease));
	}
	work.canceled = !strcmp(scenario, "owner-canceled-deferred");
	work.late = work.canceled || !strcmp(scenario, "owner-deferred") ||
		    !strcmp(scenario, "owner-failed-join");
	if (work.late) {
		work.lease = swapz_ordinary_test_owner_enter();
		assert(work.lease);
		assert(!pthread_create(&thread, NULL, owner_callback, &work));
		mutex_lock(&pause_lock);
		while (!waiting)
			assert(!pthread_cond_wait(&pause_condition, &pause_lock));
		mutex_unlock(&pause_lock);
	}
	if (!strcmp(scenario, "owner-duplicate"))
		assert(!swapz_ordinary_test_owner_leave(work.lease));
	if (!strcmp(scenario, "owner-overflow")) {
		for (u32 index = 1; index < SWAPZ_ORD_OWNER_MAX_ENTRANTS; ++index) {
			u32 lease = swapz_ordinary_test_owner_enter();

			assert(lease && swapz_ordinary_test_owner_leave(lease));
		}
		assert(!swapz_ordinary_test_owner_enter());
	}
	assert(swapz_ordinary_test_owner_stop());
	assert(!swapz_ordinary_facts_seal());
	if (!strcmp(scenario, "owner-late-entrant"))
		assert(!swapz_ordinary_test_owner_enter());
	if (work.late) {
		if (!strcmp(scenario, "owner-failed-join")) {
			assert(!swapz_ordinary_test_owner_join());
			assert(!swapz_ordinary_facts_release());
		}
		mutex_lock(&pause_lock);
		resume = true;
		assert(!pthread_cond_broadcast(&pause_condition));
		mutex_unlock(&pause_lock);
		assert(!pthread_join(thread, NULL));
	}
	assert(swapz_ordinary_test_owner_join());
	assert(swapz_ordinary_facts_lost() == !clean);
	assert(swapz_ordinary_facts_seal() == clean);
	assert(swapz_ordinary_facts_export(output, 1) == (clean ? 1U : 0U));
	if (clean)
		assert(output->fact.stage == SWAPZ_ORD_FACT_STORED && output->fact.slot == 7);
	memzero_explicit(output, sizeof(*output));
	free(output);
	release();
	assert(!swapz_ordinary_test_owner_start(1, 2, 3, 1));
}
/* Actual recorder projection of four fixture-owned logical pages. Inputs are
 * independently precommitted synthetic page bytes, not native readback. The
 * Python live mapping owner independently supplies the mapping associations.
 */
static void owner_mixed_projection(void)
{
	struct swapz_ordinary_fact_record *output = calloc(16, sizeof(*output));
	u32 lease;

	assert(output);
	assert(swapz_ordinary_test_owner_start(1, 2, 3, 16));
	lease = swapz_ordinary_test_owner_enter();
	assert(lease);
	for (u64 slot = 7; slot <= 10; ++slot) {
		struct swapz_ordinary_fact fact;

		if (slot & 1U) {
			fact = stored(slot);
			assert(swapz_ordinary_facts_append(&fact, NULL, 0));
			fact.stage = SWAPZ_ORD_FACT_EVICT_SELECTED;
			assert(swapz_ordinary_facts_append(&fact, NULL, 0));
		}
		fact = target_fact(SWAPZ_ORD_FACT_MAP_PUBLISHED, slot);
		assert(swapz_ordinary_facts_append(&fact, NULL, 0));
		fact.stage = SWAPZ_ORD_FACT_WRITE_COMPLETE;
		assert(swapz_ordinary_facts_append(&fact, NULL, 0));
		fact = target_fact(SWAPZ_ORD_FACT_READ_COMPLETE, slot);
		assert(fread(page, 1, sizeof(page), stdin) == sizeof(page));
		assert(swapz_ordinary_facts_append(&fact, page, sizeof(page)));
	}
	assert(fgetc(stdin) == EOF && !ferror(stdin));
	assert(swapz_ordinary_test_owner_leave(lease));
	assert(swapz_ordinary_test_owner_stop());
	assert(swapz_ordinary_test_owner_join());
	assert(swapz_ordinary_facts_seal());
	assert(swapz_ordinary_facts_export(output, 16) == 16);
	for (u32 index = 0; index < 16; ++index) {
		const struct swapz_ordinary_fact_record *record = &output[index];
		const struct swapz_ordinary_fact *fact = &record->fact;

		printf("%" PRIu32 " %" PRIu64 " %" PRIu64 " %" PRIu32 " %" PRIu64
		       " %" PRIu64 " %" PRIu64 " %" PRIu32 " %" PRIu64 " %" PRIu64
		       " %" PRIu32 " %" PRIu32 " %" PRIu32 " %" PRIu32 " ",
		       record->sequence, fact->area_epoch, fact->target, fact->swap_type,
		       fact->slot, fact->store, fact->cookie, fact->generation,
		       fact->operation, fact->map_generation, fact->stage, fact->status,
		       fact->logical_bytes, record->page_length);
		for (u32 offset = 0; offset < record->page_length; ++offset)
			printf("%02x", (unsigned int)record->page[offset]);
		puts("");
	}
	memzero_explicit(output, 16 * sizeof(*output));
	free(output);
	release();
}
#endif

int main(int argc, char **argv)
{
	assert(argc >= 2);
	if (!strcmp(argv[1], "valid")) valid();
	else if (!strcmp(argv[1], "invalid")) { assert(argc == 3); invalid((unsigned)atoi(argv[2])); }
	else if (!strcmp(argv[1], "limit")) { assert(argc == 3); limit((unsigned)atoi(argv[2])); }
	else if (!strcmp(argv[1], "late")) late(true);
	else if (!strcmp(argv[1], "late-joined")) late(false);
	else if (!strcmp(argv[1], "contention")) contention();
	else if (!strcmp(argv[1], "wrap")) wrap();
	else if (!strcmp(argv[1], "loss")) explicit_loss();
	else if (!strcmp(argv[1], "late-entry")) late_entry();
	else if (!strcmp(argv[1], "maximum")) maximum();
	else if (!strcmp(argv[1], "racing")) racing();
	else if (!strcmp(argv[1], "append-racing")) append_racing();
	else if (!strcmp(argv[1], "canceled")) canceled();
	else if (!strcmp(argv[1], "late-export")) late_export();
	#ifdef SWAPZ_ROUND152_OWNER_TEST
	else if (!strcmp(argv[1], "owner-mixed-projection")) owner_mixed_projection();
	else if (!strncmp(argv[1], "owner-", 6)) owner_lifecycle(argv[1]);
#endif
	else abort();
	puts("PASS: actual recorder host scenario only");
	return 0;
}
