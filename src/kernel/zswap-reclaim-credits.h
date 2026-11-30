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
	swapz_u64 estimated_gain;
	enum swapz_credit_state state;
};

struct swapz_credit_peer {
	swapz_u64 memcg;
};

/* inspect is a trusted, synchronous MM authority query, not a copy of the
 * submitter's advice. It returns 1 only for the current coherent facts and
 * exact already-held transferable pin lease. External usage excludes ALL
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

static inline int swapz_credit_same_budget(struct swapz_reclaim_budget a,
					   struct swapz_reclaim_budget b)
{
	return a.used_bytes == b.used_bytes && a.limit_bytes == b.limit_bytes;
}

/* Compare the selected advice's effective capacity to fresh authoritative
 * capacity AFTER the existing ledger scan adds every outstanding charge.
 * Compare fields, not struct padding. Feedback and net gain are independently
 * recomputed below; changed capacity or candidate geometry needs fresh advice.
 */
static inline int swapz_credit_same_admission(
		const struct swapz_reclaim_snapshot *expected,
		const struct swapz_reclaim_snapshot *live)
{
	return expected->global_used == live->global_used &&
	       expected->global_limit == live->global_limit &&
	       expected->ordinary_reserve == live->ordinary_reserve &&
	       expected->read_reserve == live->read_reserve &&
	       expected->foreground_read_pending == live->foreground_read_pending &&
	       expected->memcg_used == live->memcg_used &&
	       expected->memcg_limit == live->memcg_limit &&
	       expected->memcg_fair_limit == live->memcg_fair_limit &&
	       expected->peer_memcg_waiting == live->peer_memcg_waiting &&
	       swapz_credit_same_budget(expected->staging, live->staging) &&
	       swapz_credit_same_budget(expected->workspace, live->workspace) &&
	       swapz_credit_same_budget(expected->pins, live->pins) &&
	       swapz_credit_same_budget(expected->gc_debt, live->gc_debt) &&
	       expected->free_storage_blocks == live->free_storage_blocks &&
	       expected->storage_reserve_blocks == live->storage_reserve_blocks &&
	       expected->eligibility == live->eligibility &&
	       expected->payload_bytes == live->payload_bytes &&
	       expected->logical_bytes == live->logical_bytes &&
	       expected->extent_blocks == live->extent_blocks &&
	       expected->staging_request_bytes == live->staging_request_bytes &&
	       expected->workspace_request_bytes == live->workspace_request_bytes &&
	       expected->pin_bytes == live->pin_bytes &&
	       expected->additional_gc_debt_bytes == live->additional_gc_debt_bytes;
}

/* No resource mutation before the single slot publication. Reconstruct
 * totals from bounded contiguous slots; no parallel mutable counters.
 * Refusal leaves both the ledger and output token untouched. On success
 * ownership of the existing pin lease moves from MM submitter to the slot.
 * expected_epoch is the epoch of the candidate selection, not authority.
 * expected is optional and represents effective (ledger-inclusive) capacity.
 */
static inline int swapz_credit_reserve_checked(struct swapz_credit_owner *owner,
		struct swapz_credit_source source, swapz_u64 expected_epoch,
		const struct swapz_reclaim_snapshot *expected, swapz_u64 expected_gain,
		struct swapz_credit_token *token)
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
	if (owner->authority.inspect(owner->context, &source, &live, &snapshot) != 1 ||
	    !swapz_credit_same_source(source, live) || snapshot.epoch != expected_epoch ||
	    snapshot.peer_memcg_waiting > 1U || snapshot.memcg_used > snapshot.global_used)
		return 0;
	for (index = 0; index < SWAPZ_RECLAIM_PEERS; ++index)
		if (owner->peers[index].memcg && owner->peers[index].memcg != source.memcg)
			snapshot.peer_memcg_waiting = 1U;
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
		if (slot->source.identity == source.identity || slot->source.pin_lease == source.pin_lease ||
		    snapshot.global_used == ~(swapz_u32)0 ||
		    !swapz_reclaim_add(&snapshot.staging.used_bytes, slot->staging) ||
		    !swapz_reclaim_add(&snapshot.workspace.used_bytes, slot->workspace) ||
		    !swapz_reclaim_add(&snapshot.pins.used_bytes, slot->pins) ||
		    !swapz_reclaim_add(&snapshot.gc_debt.used_bytes, slot->gc_debt) ||
		    slot->blocks > snapshot.free_storage_blocks)
			return 0;
		++snapshot.global_used;
		snapshot.free_storage_blocks -= slot->blocks;
		if (slot->source.memcg == source.memcg) {
			if (snapshot.memcg_used == ~(swapz_u32)0)
				return 0;
			++snapshot.memcg_used;
		}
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
		.estimated_gain = advice.net_gain_bytes, .state = SWAPZ_CREDIT_RESERVED,
	};
	*token = (struct swapz_credit_token) { owner->identity, owner->last_generation, free_slot };
	return 1;
}

static inline int swapz_credit_reserve(struct swapz_credit_owner *owner,
		struct swapz_credit_source source, swapz_u64 expected_epoch,
		struct swapz_credit_token *token)
{
	return swapz_credit_reserve_checked(owner, source, expected_epoch, 0, 0, token);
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
 * the existing bounded reservation once. If fresh capacity or gain differs,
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
	struct swapz_credit_token token;

	if (!owner || !owner->identity || owner->closing || !sources || !reservation)
		return 0;
	advice = swapz_reclaim_choose_batch(snapshots, count, expected_epoch,
					   same_epoch_ranking_allowed);
	if (advice.status != SWAPZ_RECLAIM_BATCH_SELECTED)
		return 0;
	if (!swapz_credit_reserve_checked(owner, sources[advice.index], expected_epoch,
					  &snapshots[advice.index], advice.net_gain_bytes, &token))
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

static inline int swapz_credit_issue(struct swapz_credit_owner *owner,
				     struct swapz_credit_token token)
{
	struct swapz_credit_slot *slot = swapz_credit_lookup(owner, token);

	if (!slot || owner->closing || slot->state != SWAPZ_CREDIT_RESERVED)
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
