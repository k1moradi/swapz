/* SPDX-License-Identifier: GPL-2.0-only */
#include "native-ordinary-facts.h"

#ifdef SWAPZ_ROUND120_ORDINARY_FACTS_TEST
#ifndef SWAPZ_ORDINARY_FACTS_HOST_TEST
#include <linux/atomic.h>
#include <linux/mutex.h>
#include <linux/slab.h>
#include <linux/spinlock.h>
#include <linux/string.h>
#include <linux/limits.h>
#endif

/* Permanent lock and gate outlive every entrant, even one delayed before the
 * lock. Cold owner mutex is never acquired by a producer. Single trylock:
 * contention loses capture rather than waiting under a native owner lock.
 */
static DEFINE_RAW_SPINLOCK(facts_lock);
static DEFINE_MUTEX(owner_lock);
#define FACTS_ACTIVE 1
#define FACTS_LOST 2
#define FACTS_CLOSED 4
static atomic_t gate = ATOMIC_INIT(0);

enum owner_state { OWNER_UNUSED, OWNER_READY, OWNER_ACTIVE, OWNER_STOPPED,
		   OWNER_JOINED, OWNER_SEALED, OWNER_RELEASED };
static enum owner_state owner_state;

struct slot_identity {
	u64 slot, store, cookie;
	u32 generation;
	bool selected;
};
struct operation_identity {
	u64 token, map_generation;
	u32 slot_index, stage;
};
static struct {
	struct swapz_ordinary_fact_record *records;
	u64 area_epoch, target, token_high;
	u32 swap_type, capacity, count, slot_count, operation_count;
	struct slot_identity slots[SWAPZ_ORD_FACT_MAX_PAGES];
	struct operation_identity operations[SWAPZ_ORD_FACT_MAX_OPERATIONS];
} recorder;

static void lose(void)
{
	atomic_or(FACTS_LOST, &gate);
}

bool swapz_ordinary_facts_active(void)
{
	return (atomic_read(&gate) & FACTS_ACTIVE) != 0;
}

/* A pre-stop entrant refused after stop still loses evidence. The external
 * join is required before checking the final loss state, even if no records
 * are in flight under facts_lock. No storage dereference before locking.
 */
static bool enter(unsigned long *flags)
{
	int state = atomic_read(&gate);

	if (!(state & FACTS_ACTIVE)) {
		if (state & FACTS_CLOSED)
			lose();
		return false;
	}
	if (!raw_spin_trylock_irqsave(&facts_lock, *flags)) {
		lose();
		return false;
	}
	if (atomic_read(&gate) != FACTS_ACTIVE) {
		lose();
		raw_spin_unlock_irqrestore(&facts_lock, *flags);
		return false;
	}
	return true;
}

void swapz_ordinary_facts_invalidate(void)
{
	if (atomic_read(&gate) & (FACTS_ACTIVE | FACTS_CLOSED))
		lose();
}

u64 swapz_ordinary_facts_mint(void)
{
	unsigned long flags;
	u64 token = 0;

	if (!enter(&flags))
		return 0;
	if (recorder.token_high == U64_MAX)
		lose();
	else
		token = ++recorder.token_high;
	raw_spin_unlock_irqrestore(&facts_lock, flags);
	return token;
}

static bool minted(u64 token)
{
	return token && token <= recorder.token_high;
}

/* Called under facts_lock. A token can recur only in its actual owner
 * lineage. MM and target facts are NOT joined just because slots match.
 */
static bool unused_token(u64 token)
{
	u32 index;

	for (index = 0; index < recorder.slot_count; ++index)
		if (recorder.slots[index].store == token ||
		    recorder.slots[index].cookie == token)
			return false;
	for (index = 0; index < recorder.operation_count; ++index)
		if (recorder.operations[index].token == token)
			return false;
	return true;
}

static bool fact_shape(const struct swapz_ordinary_fact *fact,
		       const void *page, size_t length)
{
	if (!fact || fact->area_epoch != recorder.area_epoch ||
	    fact->target != recorder.target || fact->swap_type != recorder.swap_type ||
	    fact->status || fact->logical_bytes != SWAPZ_ORD_FACT_PAGE_BYTES)
		return false;
	if (fact->stage == SWAPZ_ORD_FACT_READ_COMPLETE) {
		if (!page || length != SWAPZ_ORD_FACT_PAGE_BYTES)
			return false;
	} else if (page || length) {
		return false;
	}
	switch (fact->stage) {
	case SWAPZ_ORD_FACT_STORED:
	case SWAPZ_ORD_FACT_EVICT_SELECTED:
		return minted(fact->store) && minted(fact->cookie) &&
		       fact->store != fact->cookie && fact->generation &&
		       !fact->operation && !fact->map_generation;
	case SWAPZ_ORD_FACT_MAP_PUBLISHED:
	case SWAPZ_ORD_FACT_WRITE_COMPLETE:
	case SWAPZ_ORD_FACT_READ_COMPLETE:
		return minted(fact->operation) && fact->map_generation &&
		       !fact->store && !fact->cookie && !fact->generation;
	default:
		return false;
	}
}

/* Refuse replacements and duplicate facts rather than invent a new lineage.
 * A read is independently attributable: do not require a matching write or
 * infer its generation from the write. Repeated reads need fresh operations.
 * All checks precede changes to the bounded ledger.
 */
static bool track_fact(const struct swapz_ordinary_fact *fact)
{
	u32 slot_index, index;
	struct slot_identity *slot;
	struct operation_identity *operation;

	for (slot_index = 0; slot_index < recorder.slot_count; ++slot_index)
		if (recorder.slots[slot_index].slot == fact->slot)
			break;
	if (slot_index == SWAPZ_ORD_FACT_MAX_PAGES)
		return false;
	slot = &recorder.slots[slot_index];

	switch (fact->stage) {
	case SWAPZ_ORD_FACT_STORED:
		if (slot->store || !unused_token(fact->store) ||
		    !unused_token(fact->cookie))
			return false;
		slot->store = fact->store;
		slot->cookie = fact->cookie;
		slot->generation = fact->generation;
		break;
	case SWAPZ_ORD_FACT_EVICT_SELECTED:
		if (slot->store != fact->store || slot->cookie != fact->cookie ||
		    slot->generation != fact->generation || slot->selected)
			return false;
		slot->selected = true;
		break;
	case SWAPZ_ORD_FACT_WRITE_COMPLETE:
		for (index = 0; index < recorder.operation_count; ++index) {
			operation = &recorder.operations[index];
			if (operation->token == fact->operation)
				break;
		}
		if (index == recorder.operation_count ||
		    operation->slot_index != slot_index ||
		    operation->stage != SWAPZ_ORD_FACT_MAP_PUBLISHED ||
		    operation->map_generation != fact->map_generation)
			return false;
		operation->stage = fact->stage;
		break;
	case SWAPZ_ORD_FACT_MAP_PUBLISHED:
	case SWAPZ_ORD_FACT_READ_COMPLETE:
		if (recorder.operation_count == SWAPZ_ORD_FACT_MAX_OPERATIONS ||
		    !unused_token(fact->operation))
			return false;
		if (fact->stage == SWAPZ_ORD_FACT_MAP_PUBLISHED)
			for (index = 0; index < recorder.operation_count; ++index)
				if (recorder.operations[index].slot_index == slot_index &&
				    recorder.operations[index].stage != SWAPZ_ORD_FACT_READ_COMPLETE)
					return false;
		operation = &recorder.operations[recorder.operation_count++];
		operation->token = fact->operation;
		operation->map_generation = fact->map_generation;
		operation->slot_index = slot_index;
		operation->stage = fact->stage;
		break;
	default:
		return false;
	}
	if (slot_index == recorder.slot_count) {
		slot->slot = fact->slot;
		++recorder.slot_count;
	}
	return true;
}

bool swapz_ordinary_facts_append(const struct swapz_ordinary_fact *fact,
				const void *page, size_t length)
{
	struct swapz_ordinary_fact_record *record;
	unsigned long flags;
	u32 index;
	bool accepted = false;

	if (!enter(&flags))
		return false;
	index = recorder.count;
	if (index == recorder.capacity || !fact_shape(fact, page, length) ||
	    !track_fact(fact)) {
		lose();
		goto out;
	}
	/* Reservation under the permanent lock is the sequence point. Assign
	 * members, not caller structure padding; the cold allocation is zeroed.
	 * Publish only after the synchronous bounded page copy is complete.
	 */
	record = &recorder.records[index];
	record->sequence = index + 1;
	record->fact.area_epoch = fact->area_epoch;
	record->fact.target = fact->target;
	record->fact.slot = fact->slot;
	record->fact.store = fact->store;
	record->fact.cookie = fact->cookie;
	record->fact.operation = fact->operation;
	record->fact.map_generation = fact->map_generation;
	record->fact.swap_type = fact->swap_type;
	record->fact.generation = fact->generation;
	record->fact.stage = fact->stage;
	record->fact.status = fact->status;
	record->fact.logical_bytes = fact->logical_bytes;
	record->page_length = (u32)length;
	if (length)
		memcpy(record->page, page, length);
	smp_store_release(&recorder.count, index + 1);
	accepted = true;
out:
	raw_spin_unlock_irqrestore(&facts_lock, flags);
	return accepted;
}

bool swapz_ordinary_facts_init(u64 area_epoch, u64 target, u32 swap_type,
			       u32 capacity)
{
	bool accepted = false;

	mutex_lock(&owner_lock);
	if (owner_state != OWNER_UNUSED || !area_epoch || !target ||
	    !capacity || capacity > SWAPZ_ORD_FACT_MAX_RECORDS)
		goto out;
	recorder.records = kvcalloc(capacity, sizeof(*recorder.records), GFP_KERNEL);
	if (!recorder.records)
		goto out;
	recorder.area_epoch = area_epoch;
	recorder.target = target;
	recorder.swap_type = swap_type;
	recorder.capacity = capacity;
	owner_state = OWNER_READY;
	accepted = true;
out:
	mutex_unlock(&owner_lock);
	return accepted;
}

bool swapz_ordinary_facts_start(void)
{
	unsigned long flags;
	bool accepted = false;

	mutex_lock(&owner_lock);
	if (owner_state == OWNER_READY) {
		raw_spin_lock_irqsave(&facts_lock, flags);
		owner_state = OWNER_ACTIVE;
		atomic_set(&gate, FACTS_ACTIVE);
		raw_spin_unlock_irqrestore(&facts_lock, flags);
		accepted = true;
	}
	mutex_unlock(&owner_lock);
	return accepted;
}

bool swapz_ordinary_facts_stop(void)
{
	unsigned long flags;
	bool accepted = false;

	mutex_lock(&owner_lock);
	if (owner_state == OWNER_ACTIVE) {
		raw_spin_lock_irqsave(&facts_lock, flags);
		/* Keep a permanent closed marker to catch delayed producers that
		 * passed their hint but have not yet entered mint/append. */
		atomic_or(FACTS_CLOSED, &gate);
		atomic_andnot(FACTS_ACTIVE, &gate);
		owner_state = OWNER_STOPPED;
		raw_spin_unlock_irqrestore(&facts_lock, flags);
		accepted = true;
	}
	mutex_unlock(&owner_lock);
	return accepted;
}

bool swapz_ordinary_facts_join(bool (*revoke_and_join)(void *), void *context)
{
	bool accepted = false;

	mutex_lock(&owner_lock);
	if (owner_state == OWNER_STOPPED) {
		if (revoke_and_join && revoke_and_join(context)) {
			owner_state = OWNER_JOINED;
			accepted = true;
		} else {
			lose();
		}
	}
	mutex_unlock(&owner_lock);
	return accepted;
}

bool swapz_ordinary_facts_lost(void)
{
	return (atomic_read(&gate) & FACTS_LOST) != 0;
}

bool swapz_ordinary_facts_seal(void)
{
	bool accepted = false;

	mutex_lock(&owner_lock);
	if (owner_state == OWNER_JOINED && !swapz_ordinary_facts_lost() &&
	    smp_load_acquire(&recorder.count)) {
		owner_state = OWNER_SEALED;
		accepted = true;
	}
	mutex_unlock(&owner_lock);
	return accepted;
}

u32 swapz_ordinary_facts_export(struct swapz_ordinary_fact_record *output,
			       u32 capacity)
{
	u32 count = 0;

	mutex_lock(&owner_lock);
	if (owner_state == OWNER_SEALED && !swapz_ordinary_facts_lost() && output &&
	    capacity >= smp_load_acquire(&recorder.count)) {
		count = smp_load_acquire(&recorder.count);
		memcpy(output, recorder.records, count * sizeof(*output));
	}
	mutex_unlock(&owner_lock);
	return count;
}

bool swapz_ordinary_facts_release(void)
{
	bool accepted = false;

	mutex_lock(&owner_lock);
	if (owner_state == OWNER_READY || owner_state == OWNER_JOINED ||
	    owner_state == OWNER_SEALED) {
		memzero_explicit(recorder.records,
				 recorder.capacity * sizeof(*recorder.records));
		kvfree(recorder.records);
		memzero_explicit(&recorder, sizeof(recorder));
		owner_state = OWNER_RELEASED;
		accepted = true;
	}
	mutex_unlock(&owner_lock);
	return accepted;
}
#ifdef SWAPZ_ROUND152_OWNER_TEST
/* Separate permanent lifetime fence; never acquire it under facts_lock.
 * This test owner is one-shot. It does not publish to native MM or DM.
 * Bounded leases are never recycled, including after a failed join.
 */
static DEFINE_RAW_SPINLOCK(entrant_lock);
static bool entrant_open, entrant_started;
static u32 entrant_high, entrant_count;
static bool entrant_live[SWAPZ_ORD_OWNER_MAX_ENTRANTS];

bool swapz_ordinary_test_owner_start(u64 area_epoch, u64 target, u32 swap_type,
                                    u32 capacity)
{
	unsigned long flags;

	if (entrant_started || !swapz_ordinary_facts_init(area_epoch, target,
							 swap_type, capacity))
		return false;
	entrant_started = true;
	if (!swapz_ordinary_facts_start()) {
		(void)swapz_ordinary_facts_release();
		return false;
	}
	raw_spin_lock_irqsave(&entrant_lock, flags);
	entrant_open = true;
	raw_spin_unlock_irqrestore(&entrant_lock, flags);
	return true;
}

u32 swapz_ordinary_test_owner_enter(void)
{
	unsigned long flags;
	u32 lease = 0;

	if (!raw_spin_trylock_irqsave(&entrant_lock, flags)) {
		swapz_ordinary_facts_invalidate();
		return 0;
	}
	if (!entrant_open || entrant_high == SWAPZ_ORD_OWNER_MAX_ENTRANTS) {
		swapz_ordinary_facts_invalidate();
	} else {
		lease = ++entrant_high;
		entrant_live[lease - 1] = true;
		++entrant_count;
	}
	raw_spin_unlock_irqrestore(&entrant_lock, flags);
	return lease;
}

bool swapz_ordinary_test_owner_leave(u32 lease)
{
	unsigned long flags;
	bool accepted = false;

	/* Test-only short fence, after the last callback access. No lock is held
	 * across a recorder callback or scheduling operation. */
	raw_spin_lock_irqsave(&entrant_lock, flags);
	if (lease && lease <= entrant_high && entrant_live[lease - 1]) {
		entrant_live[lease - 1] = false;
		--entrant_count;
		accepted = true;
	} else {
		swapz_ordinary_facts_invalidate();
	}
	raw_spin_unlock_irqrestore(&entrant_lock, flags);
	return accepted;
}

bool swapz_ordinary_test_owner_stop(void)
{
	unsigned long flags;

	/* Revoke scheduling before stopping the recorder. Already leased work
	 * can be delayed before its first mint/append and must still return. */
	raw_spin_lock_irqsave(&entrant_lock, flags);
	entrant_open = false;
	raw_spin_unlock_irqrestore(&entrant_lock, flags);
	return swapz_ordinary_facts_stop();
}

static bool test_owner_drained(void *context)
{
	unsigned long flags;
	bool drained;

	(void)context;
	raw_spin_lock_irqsave(&entrant_lock, flags);
	drained = !entrant_open && !entrant_count;
	raw_spin_unlock_irqrestore(&entrant_lock, flags);
	return drained;
}

bool swapz_ordinary_test_owner_join(void)
{
	return swapz_ordinary_facts_join(test_owner_drained, NULL);
}
#endif /* SWAPZ_ROUND152_OWNER_TEST */
#endif /* SWAPZ_ROUND120_ORDINARY_FACTS_TEST */
