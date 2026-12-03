/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef SWAPZ_ZSWAP_RECLAIM_CREDITS_H
#define SWAPZ_ZSWAP_RECLAIM_CREDITS_H

#include "zswap-reclaim-policy.h"

#define SWAPZ_RECLAIM_SLOTS 32U
#define SWAPZ_RECLAIM_PEERS 8U

/* All operations, including authority callbacks and external budget changes,
 * require the same serialized MM owner. No callback may wait, allocate, do
 * I/O, reclaim, run GC or reenter the ledger. No concurrent readers either.
 * Owner storage is zero-initialized once, never copied or reset. The native
 * owner supplies a nonreused owner ID and source/memcg incarnation IDs.
 */
struct swapz_credit_source {
	swapz_u64 identity, generation, memcg, pin_lease;
};

struct swapz_credit_token {
	swapz_u64 owner, generation;
	swapz_u32 slot;
};

enum swapz_credit_state {
	SWAPZ_CREDIT_FREE = 0,
	SWAPZ_CREDIT_RESERVED,
	SWAPZ_CREDIT_ISSUED,
	SWAPZ_CREDIT_QUARANTINED,
};

enum swapz_credit_settlement {
	SWAPZ_CREDIT_UNPROVEN = 0,
	SWAPZ_CREDIT_COMMITTED,
	SWAPZ_CREDIT_ABORTED,
};

struct swapz_credit_receipt {
	enum swapz_credit_settlement outcome;
	/* Allocator observation, not the estimated release or net gain. Zero
	 * with valid=0 means unknown; valid=1 may legitimately report zero.
	 */
	swapz_u64 actual_release_bytes;
	swapz_u8 actual_release_valid;
};

/* Optional allocator telemetry is deliberately independent of terminal proof. */
struct swapz_credit_observation {
	swapz_u64 actual_release_bytes;
	swapz_u8 actual_release_valid;
};

struct swapz_credit_slot {
	struct swapz_credit_source source;
	swapz_u64 generation, staging, workspace, pins, gc_debt, blocks;
	swapz_u64 estimated_gain, reservation_epoch;
	swapz_u32 payload_bytes;
	enum swapz_reclaim_eligibility eligibility;
	enum swapz_credit_state state;
};

struct swapz_credit_peer {
	swapz_u64 memcg;
};

/* inspect is a trusted, synchronous MM authority query, not a copy of the
 * submitter's advice. It returns 1 only for the current coherent facts and
 * exact already-held transferable pin lease, including one owned by a
 * RESERVED slot. It must attest the same original source incarnation, not
 * substitute another page or reconstruct an expired pin. External usage excludes ALL
 * unsettled ledger charges (including quarantined), but includes every
 * other consumer, committed storage and retained persistent costs.
 * prove is read-only: COMMITTED verifies definitive ordered publication;
 * ABORTED proves no publication or remaining lower debt. Neither consumes
 * the pin or transfers accounting. UNPROVEN (or an invalid result) retains
 * everything. Under the same serialization, settle returns 1 only after
 * atomically transferring persistent charges and consuming the exact pin
 * lease on COMMITTED, or returning it to MM without freeing on ABORTED.
 * Any other return guarantees NO transfer, release or accounting change.
 * Optional allocator telemetry cannot veto a completed transfer: malformed
 * observations become unknown, not a reason to replay settlement. Neither
 * proof nor receipt is supplied by the requestor. Native implementation
 * and locking are outside this helper.
 */
struct swapz_credit_authority {
	int (*inspect)(void *context, const struct swapz_credit_source *requested,
		       struct swapz_credit_source *live,
		       struct swapz_reclaim_snapshot *snapshot);
	enum swapz_credit_settlement (*prove)(void *context,
		struct swapz_credit_token token, const struct swapz_credit_slot *slot);
	int (*settle)(void *context, struct swapz_credit_token token,
		const struct swapz_credit_slot *slot, enum swapz_credit_settlement outcome,
		struct swapz_credit_observation *observation);
};

struct swapz_credit_owner {
	struct swapz_credit_slot slots[SWAPZ_RECLAIM_SLOTS];
	struct swapz_credit_peer peers[SWAPZ_RECLAIM_PEERS];
	struct swapz_credit_authority authority;
	void *context;
	swapz_u64 identity, last_generation;
	swapz_u8 closing;
};

static inline int swapz_credit_start(struct swapz_credit_owner *owner,
				     swapz_u64 identity,
				     struct swapz_credit_authority authority, void *context)
{
	if (!owner || owner->identity || !identity ||
	    !authority.inspect || !authority.prove || !authority.settle)
		return 0;
	owner->identity = identity;
	owner->authority = authority;
	owner->context = context;
	return 1;
}

/* Demand is an MM-owned admission hint, never a revocation. Zero clears the
 * named peer slot. Stable, nonreused memcg IDs are required while debt lives.
 */
static inline int swapz_credit_demand(struct swapz_credit_owner *owner,
				      swapz_u32 index, swapz_u64 memcg)
{
	if (!owner || !owner->identity || owner->closing || index >= SWAPZ_RECLAIM_PEERS)
		return 0;
	owner->peers[index].memcg = memcg;
	return 1;
}

static inline int swapz_credit_same_source(struct swapz_credit_source a,
					   struct swapz_credit_source b)
{
	return a.identity == b.identity && a.generation == b.generation &&
	       a.memcg == b.memcg && a.pin_lease == b.pin_lease;
}

static inline int swapz_credit_same_group(const struct swapz_reclaim_snapshot *a,
		const struct swapz_reclaim_snapshot *b)
{
	return a->memcg_used == b->memcg_used && a->memcg_limit == b->memcg_limit &&
	       a->memcg_fair_limit == b->memcg_fair_limit &&
	       a->peer_memcg_waiting == b->peer_memcg_waiting;
}

static inline int swapz_credit_same_admission(
		const struct swapz_reclaim_snapshot *expected,
		const struct swapz_reclaim_snapshot *live)
{
	return swapz_reclaim_same_shared(expected, live) && swapz_credit_same_group(expected, live) &&
	       expected->eligibility == live->eligibility && expected->recency == live->recency &&
	       expected->feedback.refault == live->feedback.refault &&
	       expected->feedback.refault_enter == live->feedback.refault_enter &&
	       expected->feedback.refault_exit == live->feedback.refault_exit &&
	       expected->feedback.refault_blocked == live->feedback.refault_blocked &&
	       expected->payload_bytes == live->payload_bytes &&
	       expected->logical_bytes == live->logical_bytes &&
	       expected->extent_blocks == live->extent_blocks &&
	       expected->staging_request_bytes == live->staging_request_bytes &&
	       expected->workspace_request_bytes == live->workspace_request_bytes &&
	       expected->pin_bytes == live->pin_bytes &&
	       expected->additional_gc_debt_bytes == live->additional_gc_debt_bytes;
}

/* Shared global debt is charged once per occupied slot. The caller owns the
 * temporary snapshot; overflow may leave that scratch partially updated. */
static inline int swapz_credit_charge_slots(struct swapz_reclaim_snapshot *snapshot,
		const struct swapz_credit_slot *slot, swapz_u32 occupied)
{
	if (occupied > ~(swapz_u32)0 - snapshot->global_used ||
	    !swapz_reclaim_add(&snapshot->staging.used_bytes, slot->staging) ||
	    !swapz_reclaim_add(&snapshot->workspace.used_bytes, slot->workspace) ||
	    !swapz_reclaim_add(&snapshot->pins.used_bytes, slot->pins) ||
	    !swapz_reclaim_add(&snapshot->gc_debt.used_bytes, slot->gc_debt) ||
	    slot->blocks > snapshot->free_storage_blocks)
		return 0;
	snapshot->global_used += occupied;
	snapshot->free_storage_blocks -= slot->blocks;
	return 1;
}

static inline int swapz_credit_charge_slot(struct swapz_reclaim_snapshot *snapshot,
		const struct swapz_credit_slot *slot)
{
	return swapz_credit_charge_slots(snapshot, slot, 1);
}

/* Account one other slot globally and within its own MM group. The
 * prospective slot's request is applied by swapz_reclaim_decide instead. */
static inline int swapz_credit_charge_peer_slot(struct swapz_reclaim_snapshot *snapshot,
		const struct swapz_credit_slot *slot, swapz_u64 memcg)
{
	if (!swapz_credit_charge_slot(snapshot, slot))
		return 0;
	if (slot->source.memcg == memcg) {
		if (snapshot->memcg_used == ~(swapz_u32)0)
			return 0;
		++snapshot->memcg_used;
	}
	return 1;
}

static inline void swapz_credit_apply_peer_demand(const struct swapz_credit_owner *owner,
		struct swapz_reclaim_snapshot *snapshot, swapz_u64 memcg)
{
	for (swapz_u32 index = 0; index < SWAPZ_RECLAIM_PEERS; ++index)
		if (owner->peers[index].memcg && owner->peers[index].memcg != memcg)
			snapshot->peer_memcg_waiting = 1U;
}

/* Small transient indexes into caller storage, not a second credit ledger.
 * Sort only byte indexes; the authoritative source order never changes. */
enum swapz_credit_capture_key {
	SWAPZ_CREDIT_CAPTURE_IDENTITY, SWAPZ_CREDIT_CAPTURE_PIN, SWAPZ_CREDIT_CAPTURE_MEMCG,
};

struct swapz_credit_batch_index {
	const struct swapz_credit_source *sources;
	const swapz_u8 *identity_order, *pin_order;
	swapz_u32 count;
};

static inline swapz_u32 swapz_credit_capture_find(const struct swapz_credit_source *sources,
		const swapz_u8 *order, swapz_u32 count, enum swapz_credit_capture_key key,
		swapz_u64 value);

static inline int swapz_credit_batch_alias(const struct swapz_credit_batch_index *batch,
		const struct swapz_credit_slot *slot)
{
	return swapz_credit_capture_find(batch->sources, batch->identity_order, batch->count,
			SWAPZ_CREDIT_CAPTURE_IDENTITY, slot->source.identity) != SWAPZ_RECLAIM_BATCH_NO_INDEX ||
	       swapz_credit_capture_find(batch->sources, batch->pin_order, batch->count,
			SWAPZ_CREDIT_CAPTURE_PIN, slot->source.pin_lease) != SWAPZ_RECLAIM_BATCH_NO_INDEX;
}

static inline int swapz_credit_inspect_source(const struct swapz_credit_owner *owner,
		struct swapz_credit_source source, swapz_u64 expected_epoch,
		struct swapz_credit_source *live, struct swapz_reclaim_snapshot *snapshot)
{
	if (owner->authority.inspect(owner->context, &source, live, snapshot) != 1 ||
	    !swapz_credit_same_source(source, *live) || snapshot->epoch != expected_epoch ||
	    snapshot->peer_memcg_waiting > 1U || snapshot->memcg_used > snapshot->global_used)
		return 0;
	swapz_credit_apply_peer_demand(owner, snapshot, source.memcg);
	return 1;
}

/* No resource mutation before the single slot publication. Reconstruct
 * totals from bounded contiguous slots; no parallel mutable counters.
 * Refusal leaves both the ledger and output token untouched. On success
 * ownership of the existing pin lease moves from MM submitter to the slot.
 * expected_epoch is the epoch of the candidate selection, not authority.
 * expected is optional and represents effective (ledger-inclusive) capacity.
 * A batch supplies its already validated transient indexes. Under the same
 * serialized owner, collect its debt and check every lease before inspection;
 * scalar callers retain the original inspect-before-ledger order.
 */
static inline int swapz_credit_reserve_indexed(struct swapz_credit_owner *owner,
		struct swapz_credit_source source, swapz_u64 expected_epoch,
		const struct swapz_reclaim_snapshot *expected, swapz_u64 expected_gain,
		struct swapz_credit_token *token, const struct swapz_credit_batch_index *batch)
{
	struct swapz_reclaim_snapshot snapshot = { 0 };
	struct swapz_credit_source live = { 0 };
	struct swapz_reclaim_advice advice;
	swapz_u32 free_slot = SWAPZ_RECLAIM_SLOTS;
	swapz_u32 index;

	if (!owner || !owner->identity || owner->closing || !token ||
	    !source.identity || !source.generation || !source.memcg || !source.pin_lease ||
	    !expected_epoch || owner->last_generation == ~(swapz_u64)0)
		return 0;
	if (batch)
		snapshot.free_storage_blocks = ~(swapz_u64)0;
	else if (!swapz_credit_inspect_source(owner, source, expected_epoch, &live, &snapshot))
		return 0;
	for (index = 0; index < SWAPZ_RECLAIM_SLOTS; ++index) {
		const struct swapz_credit_slot *slot = &owner->slots[index];

		if (slot->state == SWAPZ_CREDIT_FREE) {
			if (free_slot == SWAPZ_RECLAIM_SLOTS)
				free_slot = index;
			continue;
		}
		/* Reject aliasing an outstanding source or its pin, even if a
		 * submitter claims a newer incarnation before settlement.
		 */
		if ((batch ? swapz_credit_batch_alias(batch, slot) :
		     slot->source.identity == source.identity || slot->source.pin_lease == source.pin_lease) ||
		    !swapz_credit_charge_peer_slot(&snapshot, slot, source.memcg))
			return 0;
	}
	if (batch) {
		/* The scan charged zero-based scratch, not the advisory snapshots.
		 * Save only aggregate debt, then inspect once and charge it once.
		 */
		const struct swapz_credit_slot debt = {
			.staging = snapshot.staging.used_bytes,
			.workspace = snapshot.workspace.used_bytes,
			.pins = snapshot.pins.used_bytes, .gc_debt = snapshot.gc_debt.used_bytes,
			.blocks = ~(swapz_u64)0 - snapshot.free_storage_blocks,
		};
		const swapz_u32 occupied = snapshot.global_used, group_debt = snapshot.memcg_used;

		snapshot = (struct swapz_reclaim_snapshot) { 0 };
		if (!swapz_credit_inspect_source(owner, source, expected_epoch, &live, &snapshot) ||
		    !swapz_credit_charge_slots(&snapshot, &debt, occupied) ||
		    group_debt > ~(swapz_u32)0 - snapshot.memcg_used)
			return 0;
		snapshot.memcg_used += group_debt;
	}
	advice = swapz_reclaim_decide(&snapshot);
	if (free_slot == SWAPZ_RECLAIM_SLOTS || advice.reason != SWAPZ_RECLAIM_OPTIONAL_ADVICE)
		return 0;
	if (expected && (!swapz_credit_same_admission(expected, &snapshot) ||
			 advice.net_gain_bytes != expected_gain))
		return 0;
	++owner->last_generation;
	owner->slots[free_slot] = (struct swapz_credit_slot) {
		.source = live, .generation = owner->last_generation,
		.staging = snapshot.staging_request_bytes,
		.workspace = snapshot.workspace_request_bytes, .pins = snapshot.pin_bytes,
		.gc_debt = snapshot.additional_gc_debt_bytes, .blocks = snapshot.extent_blocks,
		.estimated_gain = advice.net_gain_bytes, .reservation_epoch = expected_epoch,
		.payload_bytes = snapshot.payload_bytes, .eligibility = snapshot.eligibility,
		.state = SWAPZ_CREDIT_RESERVED,
	};
	*token = (struct swapz_credit_token) { owner->identity, owner->last_generation, free_slot };
	return 1;
}

static inline int swapz_credit_reserve_checked(struct swapz_credit_owner *owner,
		struct swapz_credit_source source, swapz_u64 expected_epoch,
		const struct swapz_reclaim_snapshot *expected, swapz_u64 expected_gain,
		struct swapz_credit_token *token)
{
	return swapz_credit_reserve_indexed(owner, source, expected_epoch, expected, expected_gain, token, 0);
}

static inline int swapz_credit_reserve(struct swapz_credit_owner *owner,
		struct swapz_credit_source source, swapz_u64 expected_epoch,
		struct swapz_credit_token *token)
{
	return swapz_credit_reserve_checked(owner, source, expected_epoch, 0, 0, token);
}

static inline swapz_u64 swapz_credit_capture_key(const struct swapz_credit_source *source,
		enum swapz_credit_capture_key key)
{
	if (key == SWAPZ_CREDIT_CAPTURE_IDENTITY)
		return source->identity;
	if (key == SWAPZ_CREDIT_CAPTURE_PIN)
		return source->pin_lease;
	return source->memcg;
}

static inline swapz_u32 swapz_credit_capture_find(const struct swapz_credit_source *sources,
		const swapz_u8 *order, swapz_u32 count, enum swapz_credit_capture_key key,
		swapz_u64 value)
{
	swapz_u32 first = 0, last = count;

	while (first < last) {
		swapz_u32 middle = first + (last - first) / 2U;

		if (swapz_credit_capture_key(&sources[order[middle]], key) < value)
			first = middle + 1U;
		else
			last = middle;
	}
	return first < count && swapz_credit_capture_key(&sources[order[first]], key) == value ?
		order[first] : SWAPZ_RECLAIM_BATCH_NO_INDEX;
}

/* Bounded insertion sort; at most 496 shifts per sorted array at the current cap.
 * Identity and pin indexes must be unique; memcg groups intentionally repeat. */
static inline int swapz_credit_capture_order(const struct swapz_credit_source *sources,
		swapz_u8 *order, swapz_u32 count, enum swapz_credit_capture_key key)
{
	for (swapz_u32 index = 0; index < count; ++index) {
		swapz_u32 position = index;
		swapz_u64 value = swapz_credit_capture_key(&sources[index], key);

		while (position && swapz_credit_capture_key(&sources[order[position - 1U]], key) > value) {
			order[position] = order[position - 1U];
			--position;
		}
		if (key != SWAPZ_CREDIT_CAPTURE_MEMCG && position &&
		    swapz_credit_capture_key(&sources[order[position - 1U]], key) == value)
			return 0;
		order[position] = (swapz_u8)index;
	}
	return 1;
}

/* Validate every source before any MM callback or ledger mutation. Caller
 * owns stable source/snapshot arrays under the serialized MM owner; concurrent
 * writes or aliasing owner storage are forbidden. Capture has not populated
 * its snapshots yet, so only direct reservation supplies them here. The three
 * transient byte-index orders cover all entries, including excluded losers.
 * Same-group comparisons intentionally do not conflate distinct per-candidate
 * refault, eligibility, cost or feedback facts.
 */
static inline int swapz_credit_validate_batch_sources(
		const struct swapz_credit_source *sources,
		const struct swapz_reclaim_snapshot *snapshots, swapz_u32 count,
		swapz_u8 *identity_order, swapz_u8 *pin_order, swapz_u8 *memcg_order)
{
	for (swapz_u32 index = 0; index < count; ++index)
		if (!sources[index].identity || !sources[index].generation ||
		    !sources[index].memcg || !sources[index].pin_lease)
			return 0;
	if (!swapz_credit_capture_order(sources, identity_order, count, SWAPZ_CREDIT_CAPTURE_IDENTITY) ||
	    !swapz_credit_capture_order(sources, pin_order, count, SWAPZ_CREDIT_CAPTURE_PIN) ||
	    !swapz_credit_capture_order(sources, memcg_order, count, SWAPZ_CREDIT_CAPTURE_MEMCG))
		return 0;
	if (!snapshots)
		return 1;
	for (swapz_u32 index = 0; index < count; ++index) {
		swapz_u32 group = swapz_credit_capture_find(sources, memcg_order, count,
			SWAPZ_CREDIT_CAPTURE_MEMCG, sources[index].memcg);

		if (group == SWAPZ_RECLAIM_BATCH_NO_INDEX ||
		    !swapz_credit_same_group(&snapshots[index], &snapshots[group]))
			return 0;
	}
	return 1;
}

/* Trusted opt-in capture under the same serialized owner as reserve. Sources
 * are immutable, already MM-selected, with exact held leases; snapshots are
 * caller-owned scratch of count entries in the same order. No array may alias
 * owner/context or another array. Return count only on complete capture; zero
 * is NOT a usable batch. On a bounded request failure invalidate every epoch
 * (other scratch bytes unspecified); invalid bounds/pointers touch nothing.
 * No source/pin transfer, callbacks except inspect, allocation, or persistent
 * counters. Capture is advisory: a later reserve still re-inspects its winner.
 */
static inline swapz_u32 swapz_credit_capture_batch(struct swapz_credit_owner *owner,
		const struct swapz_credit_source *sources, swapz_u64 count,
		swapz_u64 expected_epoch, struct swapz_reclaim_snapshot *snapshots)
{
	swapz_u8 identity_order[SWAPZ_RECLAIM_BATCH_MAX], pin_order[SWAPZ_RECLAIM_BATCH_MAX];
	swapz_u8 memcg_order[SWAPZ_RECLAIM_BATCH_MAX];
	swapz_u32 memcg_debt[SWAPZ_RECLAIM_BATCH_MAX] = { 0 };
	swapz_u32 entries, occupied = 0;

	if (!sources || !snapshots || !count || count > SWAPZ_RECLAIM_BATCH_MAX)
		return 0;
	entries = (swapz_u32)count;
	if (!owner || !owner->identity || owner->closing || !expected_epoch ||
	    owner->last_generation == ~(swapz_u64)0)
		goto refuse;
	if (!swapz_credit_validate_batch_sources(sources, 0, entries,
			identity_order, pin_order, memcg_order))
		goto refuse;
	for (swapz_u32 index = 0; index < entries; ++index) {
		struct swapz_credit_source live = { 0 };
		struct swapz_reclaim_snapshot *snapshot = &snapshots[index];
		swapz_u64 retained_bytes;
		swapz_u32 group = swapz_credit_capture_find(sources, memcg_order, entries,
			SWAPZ_CREDIT_CAPTURE_MEMCG, sources[index].memcg);

		*snapshot = (struct swapz_reclaim_snapshot) { 0 };
		if (group == SWAPZ_RECLAIM_BATCH_NO_INDEX ||
		    owner->authority.inspect(owner->context, &sources[index], &live, snapshot) != 1 ||
		    !swapz_credit_same_source(sources[index], live) || snapshot->epoch != expected_epoch ||
		    snapshot->candidate_epoch != expected_epoch || snapshot->recency_epoch != expected_epoch ||
		    snapshot->memcg_epoch != expected_epoch || snapshot->peer_memcg_waiting > 1U ||
		    snapshot->memcg_used > snapshot->global_used ||
		    !swapz_reclaim_same_shared(snapshot, snapshots) ||
		    !swapz_credit_same_group(snapshot, &snapshots[group]) ||
		    !swapz_reclaim_retained_cost(&snapshot->cost, &retained_bytes))
			goto refuse;
	}
	const struct swapz_credit_batch_index batch = { sources, identity_order, pin_order, entries };

	/* One ledger walk, global debt once, group debt once per occupied slot.
	 * Binary lookup avoids a candidate-by-ledger nested scan. */
	for (swapz_u32 index = 0; index < SWAPZ_RECLAIM_SLOTS; ++index) {
		const struct swapz_credit_slot *slot = &owner->slots[index];
		swapz_u32 group;

		if (slot->state == SWAPZ_CREDIT_FREE)
			continue;
		++occupied;
		if (swapz_credit_batch_alias(&batch, slot) || !swapz_credit_charge_slot(snapshots, slot))
			goto refuse;
		group = swapz_credit_capture_find(sources, memcg_order, entries,
			SWAPZ_CREDIT_CAPTURE_MEMCG, slot->source.memcg);
		if (group != SWAPZ_RECLAIM_BATCH_NO_INDEX)
			++memcg_debt[group];
	}
	if (occupied == SWAPZ_RECLAIM_SLOTS)
		goto refuse;
	for (swapz_u32 index = 0; index < entries; ++index) {
		struct swapz_reclaim_snapshot *snapshot = &snapshots[index];
		swapz_u32 group = swapz_credit_capture_find(sources, memcg_order, entries,
			SWAPZ_CREDIT_CAPTURE_MEMCG, sources[index].memcg);
		struct swapz_reclaim_advice advice;

		snapshot->global_used = snapshots->global_used;
		snapshot->staging.used_bytes = snapshots->staging.used_bytes;
		snapshot->workspace.used_bytes = snapshots->workspace.used_bytes;
		snapshot->pins.used_bytes = snapshots->pins.used_bytes;
		snapshot->gc_debt.used_bytes = snapshots->gc_debt.used_bytes;
		snapshot->free_storage_blocks = snapshots->free_storage_blocks;
		if (group == SWAPZ_RECLAIM_BATCH_NO_INDEX ||
		    memcg_debt[group] > ~(swapz_u32)0 - snapshot->memcg_used)
			goto refuse;
		snapshot->memcg_used += memcg_debt[group];
		swapz_credit_apply_peer_demand(owner, snapshot, sources[index].memcg);
		advice = swapz_reclaim_decide(snapshot);
		/* Coherent capacity and gain refusals remain available to the policy;
		 * do not capture stale, protected, feedback-blocked or invalid facts. */
		switch (advice.reason) {
		case SWAPZ_RECLAIM_OPTIONAL_ADVICE:
		case SWAPZ_RECLAIM_NO_GAIN:
		case SWAPZ_RECLAIM_MEMCG_CREDIT:
		case SWAPZ_RECLAIM_GLOBAL_CREDIT:
		case SWAPZ_RECLAIM_STAGING:
		case SWAPZ_RECLAIM_WORKSPACE:
		case SWAPZ_RECLAIM_PIN:
		case SWAPZ_RECLAIM_GC_DEBT:
		case SWAPZ_RECLAIM_STORAGE:
			break;
		default:
			goto refuse;
		}
	}
	return entries;

refuse:
	for (swapz_u32 index = 0; index < entries; ++index)
		snapshots[index].epoch = 0;
	return 0;
}

struct swapz_credit_batch_reservation {
	struct swapz_credit_token token;
	swapz_u32 index;
};

/* Opt-in MM-only selection and admission under the existing serialization.
 * The caller supplies two immutable contiguous arrays of count entries in
 * the same native order: snapshots and their exact source incarnations/held
 * transferable leases. The MM owner must establish that index-to-source
 * binding when capturing the snapshots; the snapshots alone have no source
 * identity. They include all ledger debt and effective peer demand, whereas
 * inspect returns external usage only. Neither the arrays nor output may
 * alias mutable owner storage or one another. No saved advisory index can
 * be substituted: select once here, inspect only that exact source, and run
 * the existing bounded reservation once. Reject aliases of the selected
 * identity or pin in the supplied array, including excluded entries.
 * Batch advice already requires all nonwinners to agree on shared facts
 * and have nonoverflowing costs, even if an earlier scalar gate skipped them.
 * If fresh capacity or gain differs,
 * abandon the batch rather than retrying another index. Return the selected
 * index and token only on success; the caller still owes a fresh snapshot
 * before another selection. All other leases remain owned by MM. This is
 * admission, not release, publication or a native reclaim caller.
 */
static inline int swapz_credit_reserve_batch(struct swapz_credit_owner *owner,
		const struct swapz_reclaim_snapshot *snapshots,
		const struct swapz_credit_source *sources, swapz_u64 count,
		swapz_u64 expected_epoch, swapz_u8 same_epoch_ranking_allowed,
		struct swapz_credit_batch_reservation *reservation)
{
	struct swapz_reclaim_batch_advice advice;
	struct swapz_credit_source selected;
	struct swapz_credit_token token;
	swapz_u8 identity_order[SWAPZ_RECLAIM_BATCH_MAX], pin_order[SWAPZ_RECLAIM_BATCH_MAX];
	swapz_u8 memcg_order[SWAPZ_RECLAIM_BATCH_MAX];

	if (!owner || !owner->identity || owner->closing || !sources || !snapshots ||
	    !reservation || !count || count > SWAPZ_RECLAIM_BATCH_MAX)
		return 0;
	/* Refuse malformed nonwinners before selection or the one live inspect.
	 * The shared helper also rejects every winner/nonwinner alias.
	 */
	if (!swapz_credit_validate_batch_sources(sources, snapshots, (swapz_u32)count,
			identity_order, pin_order, memcg_order))
		return 0;
	advice = swapz_reclaim_choose_batch(snapshots, count, expected_epoch,
					   same_epoch_ranking_allowed);
	if (advice.status != SWAPZ_RECLAIM_BATCH_SELECTED)
		return 0;
	selected = sources[advice.index];
	const struct swapz_credit_batch_index batch = { sources, identity_order, pin_order, (swapz_u32)count };

	if (!swapz_credit_reserve_indexed(owner, selected, expected_epoch,
					  &snapshots[advice.index], advice.net_gain_bytes, &token, &batch))
		return 0;
	*reservation = (struct swapz_credit_batch_reservation) { token, advice.index };
	return 1;
}

static inline struct swapz_credit_slot *swapz_credit_lookup(
		struct swapz_credit_owner *owner, struct swapz_credit_token token)
{
	if (!owner || !owner->identity || token.owner != owner->identity ||
	    !token.generation || token.slot >= SWAPZ_RECLAIM_SLOTS ||
	    owner->slots[token.slot].state == SWAPZ_CREDIT_FREE ||
	    owner->slots[token.slot].generation != token.generation)
		return 0;
	return &owner->slots[token.slot];
}

/* Pre-issue cancel returns the exact lease to MM, never frees the source. */
static inline int swapz_credit_cancel(struct swapz_credit_owner *owner,
		struct swapz_credit_token token, struct swapz_credit_source *returned)
{
	struct swapz_credit_slot *slot = swapz_credit_lookup(owner, token);

	if (!slot || !returned || slot->state != SWAPZ_CREDIT_RESERVED)
		return 0;
	*returned = slot->source;
	*slot = (struct swapz_credit_slot) { 0 };
	return 1;
}

/* Reserve and issue may be separated by other serialized owner operations.
 * Reinspect under that same owner before the irreversible issue boundary.
 * External usage excludes all ledger debt; add every OTHER occupied slot
 * (including quarantine), then the scalar policy accounts this slot's exact
 * already-reserved request once. No renewal, resizing, reranking or refund.
 * Any refusal leaves RESERVED and its original pin/charges intact so MM can
 * cancel exactly once. Already ISSUED work is never revoked here.
 */
static inline int swapz_credit_issue(struct swapz_credit_owner *owner,
				     struct swapz_credit_token token)
{
	struct swapz_credit_slot *slot = swapz_credit_lookup(owner, token);
	struct swapz_reclaim_snapshot snapshot = { 0 };
	struct swapz_credit_source live = { 0 };
	struct swapz_reclaim_advice advice;

	if (!slot || owner->closing || slot->state != SWAPZ_CREDIT_RESERVED)
		return 0;
	if (!swapz_credit_inspect_source(owner, slot->source, slot->reservation_epoch,
					 &live, &snapshot) ||
	    snapshot.payload_bytes != slot->payload_bytes ||
	    snapshot.eligibility != slot->eligibility ||
	    snapshot.staging_request_bytes != slot->staging ||
	    snapshot.workspace_request_bytes != slot->workspace ||
	    snapshot.pin_bytes != slot->pins ||
	    snapshot.additional_gc_debt_bytes != slot->gc_debt ||
	    snapshot.extent_blocks != slot->blocks)
		return 0;
	for (swapz_u32 index = 0; index < SWAPZ_RECLAIM_SLOTS; ++index) {
		const struct swapz_credit_slot *other = &owner->slots[index];

		if (index != token.slot && other->state != SWAPZ_CREDIT_FREE &&
		    !swapz_credit_charge_peer_slot(&snapshot, other, slot->source.memcg))
			return 0;
	}
	advice = swapz_reclaim_decide(&snapshot);
	/* A changed gain is new advice, not a renewal of this reservation. */
	if (advice.reason != SWAPZ_RECLAIM_OPTIONAL_ADVICE ||
	    advice.net_gain_bytes != slot->estimated_gain)
		return 0;
	slot->state = SWAPZ_CREDIT_ISSUED;
	return 1;
}

/* Exactly one terminal settlement. Unknown or failed completion keeps the
 * original pin and ALL debt, even on shutdown. Retry only via the same
 * authority after legitimate settlement; this never retries I/O itself.
 */
static inline struct swapz_credit_receipt swapz_credit_complete(
		struct swapz_credit_owner *owner, struct swapz_credit_token token)
{
	struct swapz_credit_slot *slot = swapz_credit_lookup(owner, token);
	struct swapz_credit_receipt receipt = { 0 };
	struct swapz_credit_observation observation = { 0 };
	enum swapz_credit_settlement outcome;

	if (!slot || (slot->state != SWAPZ_CREDIT_ISSUED && slot->state != SWAPZ_CREDIT_QUARANTINED))
		return receipt;
	outcome = owner->authority.prove(owner->context, token, slot);
	if ((outcome != SWAPZ_CREDIT_COMMITTED && outcome != SWAPZ_CREDIT_ABORTED) ||
	    owner->authority.settle(owner->context, token, slot, outcome, &observation) != 1) {
		slot->state = SWAPZ_CREDIT_QUARANTINED;
		return receipt;
	}
	/* Transfer has succeeded. Never quarantine or replay it merely because
	 * optional telemetry is malformed, contradictory or unavailable.
	 */
	receipt.outcome = outcome;
	if (observation.actual_release_valid == 1U &&
	    (outcome == SWAPZ_CREDIT_COMMITTED || !observation.actual_release_bytes)) {
		receipt.actual_release_valid = 1U;
		receipt.actual_release_bytes = observation.actual_release_bytes;
	}
	*slot = (struct swapz_credit_slot) { 0 };
	return receipt;
}

/* Closing is irreversible; outstanding reservations can be cancelled and
 * issued/quarantined work settled. Return 1 only when all debt is drained.
 */
static inline int swapz_credit_shutdown(struct swapz_credit_owner *owner)
{
	swapz_u32 index;

	if (!owner || !owner->identity)
		return 0;
	owner->closing = 1U;
	for (index = 0; index < SWAPZ_RECLAIM_SLOTS; ++index)
		if (owner->slots[index].state != SWAPZ_CREDIT_FREE)
			return 0;
	return 1;
}

#endif
