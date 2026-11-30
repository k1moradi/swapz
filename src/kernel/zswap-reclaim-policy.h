/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef SWAPZ_ZSWAP_RECLAIM_POLICY_H
#define SWAPZ_ZSWAP_RECLAIM_POLICY_H

#include "codec.h"

/* Dormant advice for a future MM-owned caller. No caller, token, reservation,
 * allocation, I/O, GC or selection of a reclaim victim is provided here.
 * Caller must serialize a coherent snapshot and revalidate all facts and
 * reserve credits at the actual transaction boundary. Advice is not authority.
 */
enum swapz_reclaim_reason {
	SWAPZ_RECLAIM_UNKNOWN = 0,
	SWAPZ_RECLAIM_MM_INELIGIBLE,
	SWAPZ_RECLAIM_STALE,
	SWAPZ_RECLAIM_HOT,
	SWAPZ_RECLAIM_LENGTH,
	SWAPZ_RECLAIM_PRESSURE,
	SWAPZ_RECLAIM_REFAULT,
	SWAPZ_RECLAIM_CONGESTION,
	SWAPZ_RECLAIM_READ_PRIORITY,
	SWAPZ_RECLAIM_MEMCG_CREDIT,
	SWAPZ_RECLAIM_GLOBAL_CREDIT,
	SWAPZ_RECLAIM_STAGING,
	SWAPZ_RECLAIM_WORKSPACE,
	SWAPZ_RECLAIM_PIN,
	SWAPZ_RECLAIM_GC_DEBT,
	SWAPZ_RECLAIM_STORAGE,
	SWAPZ_RECLAIM_OVERFLOW,
	SWAPZ_RECLAIM_NO_GAIN,
	SWAPZ_RECLAIM_OPTIONAL_ADVICE,
};

enum swapz_reclaim_eligibility {
	SWAPZ_RECLAIM_ELIGIBILITY_UNKNOWN = 0,
	SWAPZ_RECLAIM_ELIGIBLE_ANON,
	SWAPZ_RECLAIM_ELIGIBLE_SHMEM,
	SWAPZ_RECLAIM_EXCLUDED,
};

enum swapz_reclaim_recency {
	SWAPZ_RECLAIM_RECENCY_UNKNOWN = 0,
	SWAPZ_RECLAIM_COLD,
	SWAPZ_RECLAIM_REFERENCED,
};

/* All rates are per mille, in [0,1000]. All thresholds and prior gate state
 * belong to the caller; no production defaults are defined. */
struct swapz_reclaim_feedback {
	swapz_u32 pressure, pressure_enter, pressure_exit;
	swapz_u32 refault, refault_enter, refault_exit;
	swapz_u32 congestion, congestion_enter, congestion_exit;
	swapz_u8 pressure_active, refault_blocked, congestion_blocked;
};

struct swapz_reclaim_budget {
	swapz_u64 used_bytes, limit_bytes;
};

/* Costs are disjoint incremental peak RAM bytes, even if some are transient.
 * Unamortized fixed costs must be charged here; zero is valid only if the
 * caller proves that no incremental cost exists. The original source is
 * retained until commit; existing pinned source RAM is NOT counted twice.
 * pin_bytes below consumes pin capacity, not released allocator credit.
 */
struct swapz_reclaim_cost {
	swapz_u64 released_bytes;
	swapz_u64 descriptor_bytes, mapping_bytes, queue_bytes, decoder_bytes;
	swapz_u64 staging_bytes, workspace_bytes, extra_pin_bytes, gc_bytes;
};

struct swapz_reclaim_snapshot {
	swapz_u64 epoch, candidate_epoch, recency_epoch, memcg_epoch;
	enum swapz_reclaim_eligibility eligibility;
	enum swapz_reclaim_recency recency;
	swapz_u32 payload_bytes, logical_bytes, extent_blocks;
	/* Explicit positive facts; zero-initialized snapshots refuse. */
	swapz_u8 facts_valid, mm_selected, source_live, profile_valid;
	swapz_u8 release_valid, costs_valid, budgets_valid, feedback_valid;
	swapz_u8 foreground_read_pending, peer_memcg_waiting;
	struct swapz_reclaim_feedback feedback;
	/* Credits are one per optional pending record, including in-flight.
	 * Global limit is total capacity; reserved ordinary/read credits are
	 * never borrowed. Group limit and fair share are MM-supplied caps.
	 */
	swapz_u32 global_used, global_limit, ordinary_reserve, read_reserve;
	swapz_u32 memcg_used, memcg_limit, memcg_fair_limit;
	struct swapz_reclaim_budget staging, workspace, pins, gc_debt;
	/* Requests include already-provisioned capacity; costs above charge
	 * only newly retained RAM. GC debt is lower storage bytes, not RAM.
	 */
	swapz_u64 staging_request_bytes, workspace_request_bytes;
	swapz_u64 pin_bytes, additional_gc_debt_bytes;
	swapz_u64 free_storage_blocks, storage_reserve_blocks;
	struct swapz_reclaim_cost cost;
};

struct swapz_reclaim_advice {
	enum swapz_reclaim_reason reason;
	/* Rank only already MM-selected candidates within one coherent epoch.
	 * Higher net_gain_bytes first; ties preserve native MM ordering.
	 * Never treat this as actual freed RAM or a credit reservation.
	 */
	swapz_u64 net_gain_bytes;
};

static inline int swapz_reclaim_same_budget(struct swapz_reclaim_budget a,
					   struct swapz_reclaim_budget b)
{
	return a.used_bytes == b.used_bytes && a.limit_bytes == b.limit_bytes;
}

/* Compare shared facts fieldwise, not struct padding. Capture compares
 * external facts BEFORE debt, admission compares effective facts AFTER debt.
 * Refault, eligibility, requests, costs and group-specific facts are not
 * shared; a changed capacity or shared feedback needs fresh advice.
 */
static inline int swapz_reclaim_same_shared(
		const struct swapz_reclaim_snapshot *a,
		const struct swapz_reclaim_snapshot *b)
{
	return a->global_used == b->global_used && a->global_limit == b->global_limit &&
	       a->ordinary_reserve == b->ordinary_reserve && a->read_reserve == b->read_reserve &&
	       a->foreground_read_pending == b->foreground_read_pending &&
	       swapz_reclaim_same_budget(a->staging, b->staging) &&
	       swapz_reclaim_same_budget(a->workspace, b->workspace) &&
	       swapz_reclaim_same_budget(a->pins, b->pins) &&
	       swapz_reclaim_same_budget(a->gc_debt, b->gc_debt) &&
	       a->free_storage_blocks == b->free_storage_blocks &&
	       a->storage_reserve_blocks == b->storage_reserve_blocks &&
	       a->feedback.pressure == b->feedback.pressure &&
	       a->feedback.pressure_enter == b->feedback.pressure_enter &&
	       a->feedback.pressure_exit == b->feedback.pressure_exit &&
	       a->feedback.pressure_active == b->feedback.pressure_active &&
	       a->feedback.congestion == b->feedback.congestion &&
	       a->feedback.congestion_enter == b->feedback.congestion_enter &&
	       a->feedback.congestion_exit == b->feedback.congestion_exit &&
	       a->feedback.congestion_blocked == b->feedback.congestion_blocked;
}

static inline int swapz_reclaim_fits(struct swapz_reclaim_budget budget,
				     swapz_u64 requested_bytes)
{
	return budget.used_bytes <= budget.limit_bytes &&
	       requested_bytes <= budget.limit_bytes - budget.used_bytes;
}

static inline int swapz_reclaim_add(swapz_u64 *total, swapz_u64 bytes)
{
	if (bytes > ~(swapz_u64)0 - *total)
		return 0;
	*total += bytes;
	return 1;
}

/* Checked sum of disjoint retained costs, including candidates whose earlier
 * scalar refusal would mask overflow. The caller owns the scratch result. */
static inline int swapz_reclaim_retained_cost(const struct swapz_reclaim_cost *cost,
					      swapz_u64 *retained)
{
	swapz_u64 retained_bytes = 0;

	if (!swapz_reclaim_add(&retained_bytes, cost->descriptor_bytes) ||
	    !swapz_reclaim_add(&retained_bytes, cost->mapping_bytes) ||
	    !swapz_reclaim_add(&retained_bytes, cost->queue_bytes) ||
	    !swapz_reclaim_add(&retained_bytes, cost->decoder_bytes) ||
	    !swapz_reclaim_add(&retained_bytes, cost->staging_bytes) ||
	    !swapz_reclaim_add(&retained_bytes, cost->workspace_bytes) ||
	    !swapz_reclaim_add(&retained_bytes, cost->extra_pin_bytes) ||
	    !swapz_reclaim_add(&retained_bytes, cost->gc_bytes))
		return 0;
	*retained = retained_bytes;
	return 1;
}

static inline int swapz_reclaim_rate_valid(swapz_u32 value, swapz_u32 enter,
					   swapz_u32 exit)
{
	return value <= 1000U && enter <= 1000U && exit < enter;
}

/* All memory and credit facts must describe the same live snapshot. No
 * locking or waiting: repeated calls do not consume or refund credits.
 * Every refusal means ordinary MM fallback BEFORE typed commitment only.
 */
static inline struct swapz_reclaim_advice
swapz_reclaim_decide(const struct swapz_reclaim_snapshot *snapshot)
{
	struct swapz_reclaim_advice advice = { .reason = SWAPZ_RECLAIM_UNKNOWN };
	const struct swapz_reclaim_feedback *feedback;
	const struct swapz_reclaim_cost *cost;
	swapz_u64 retained_bytes;
	swapz_u32 optional_limit;

	if (!snapshot || snapshot->facts_valid != 1U ||
	    snapshot->feedback_valid != 1U || snapshot->budgets_valid != 1U ||
	    snapshot->release_valid != 1U || snapshot->costs_valid != 1U)
		return advice;
	if (!snapshot->epoch || snapshot->candidate_epoch != snapshot->epoch ||
	    snapshot->recency_epoch != snapshot->epoch ||
	    snapshot->memcg_epoch != snapshot->epoch) {
		advice.reason = SWAPZ_RECLAIM_STALE;
		return advice;
	}
	if (snapshot->mm_selected != 1U || snapshot->source_live != 1U ||
	    snapshot->profile_valid != 1U ||
	    (snapshot->eligibility != SWAPZ_RECLAIM_ELIGIBLE_ANON &&
	     snapshot->eligibility != SWAPZ_RECLAIM_ELIGIBLE_SHMEM)) {
		advice.reason = SWAPZ_RECLAIM_MM_INELIGIBLE;
		return advice;
	}
	if (snapshot->recency != SWAPZ_RECLAIM_COLD) {
		advice.reason = SWAPZ_RECLAIM_HOT;
		return advice;
	}
	if (!snapshot->payload_bytes || snapshot->payload_bytes > SWAPZ_MAX_COMPRESSED ||
	    snapshot->logical_bytes != SWAPZ_BLOCK_BYTES ||
	    (snapshot->extent_blocks != 1U && snapshot->extent_blocks != 2U &&
	     snapshot->extent_blocks != SWAPZ_MAX_BLOCKS)) {
		advice.reason = SWAPZ_RECLAIM_LENGTH;
		return advice;
	}
	feedback = &snapshot->feedback;
	if (!swapz_reclaim_rate_valid(feedback->pressure, feedback->pressure_enter,
				      feedback->pressure_exit) ||
	    !swapz_reclaim_rate_valid(feedback->refault, feedback->refault_enter,
				      feedback->refault_exit) ||
	    !swapz_reclaim_rate_valid(feedback->congestion, feedback->congestion_enter,
				      feedback->congestion_exit) ||
	    feedback->pressure_active > 1U || feedback->refault_blocked > 1U ||
	    feedback->congestion_blocked > 1U || snapshot->foreground_read_pending > 1U ||
	    snapshot->peer_memcg_waiting > 1U)
		return advice;
	if (feedback->pressure_active ? feedback->pressure <= feedback->pressure_exit :
	    feedback->pressure < feedback->pressure_enter) {
		advice.reason = SWAPZ_RECLAIM_PRESSURE;
		return advice;
	}
	if (feedback->refault_blocked ? feedback->refault > feedback->refault_exit :
	    feedback->refault >= feedback->refault_enter) {
		advice.reason = SWAPZ_RECLAIM_REFAULT;
		return advice;
	}
	if (feedback->congestion_blocked ? feedback->congestion > feedback->congestion_exit :
	    feedback->congestion >= feedback->congestion_enter) {
		advice.reason = SWAPZ_RECLAIM_CONGESTION;
		return advice;
	}
	if (snapshot->foreground_read_pending) {
		advice.reason = SWAPZ_RECLAIM_READ_PRIORITY;
		return advice;
	}
	if (!snapshot->ordinary_reserve || !snapshot->read_reserve ||
	    snapshot->ordinary_reserve > snapshot->global_limit ||
	    snapshot->read_reserve > snapshot->global_limit - snapshot->ordinary_reserve) {
		advice.reason = SWAPZ_RECLAIM_GLOBAL_CREDIT;
		return advice;
	}
	optional_limit = snapshot->global_limit - snapshot->ordinary_reserve - snapshot->read_reserve;
	if (snapshot->global_used >= optional_limit) {
		advice.reason = SWAPZ_RECLAIM_GLOBAL_CREDIT;
		return advice;
	}
	if (snapshot->memcg_used > snapshot->global_used ||
	    snapshot->memcg_fair_limit > snapshot->memcg_limit ||
	    snapshot->memcg_used >= snapshot->memcg_limit ||
	    (snapshot->peer_memcg_waiting &&
	     snapshot->memcg_used >= snapshot->memcg_fair_limit)) {
		advice.reason = SWAPZ_RECLAIM_MEMCG_CREDIT;
		return advice;
	}
	cost = &snapshot->cost;
	if (snapshot->staging_request_bytes < snapshot->payload_bytes ||
	    cost->staging_bytes > snapshot->staging_request_bytes ||
	    !swapz_reclaim_fits(snapshot->staging, snapshot->staging_request_bytes)) {
		advice.reason = SWAPZ_RECLAIM_STAGING;
		return advice;
	}
	if (cost->decoder_bytes > snapshot->workspace_request_bytes ||
	    cost->workspace_bytes > snapshot->workspace_request_bytes - cost->decoder_bytes ||
	    !swapz_reclaim_fits(snapshot->workspace, snapshot->workspace_request_bytes)) {
		advice.reason = SWAPZ_RECLAIM_WORKSPACE;
		return advice;
	}
	if (snapshot->pin_bytes < snapshot->payload_bytes ||
	    cost->extra_pin_bytes > snapshot->pin_bytes ||
	    !swapz_reclaim_fits(snapshot->pins, snapshot->pin_bytes)) {
		advice.reason = SWAPZ_RECLAIM_PIN;
		return advice;
	}
	if (!swapz_reclaim_fits(snapshot->gc_debt, snapshot->additional_gc_debt_bytes)) {
		advice.reason = SWAPZ_RECLAIM_GC_DEBT;
		return advice;
	}
	if (snapshot->storage_reserve_blocks > snapshot->free_storage_blocks ||
	    snapshot->extent_blocks > snapshot->free_storage_blocks - snapshot->storage_reserve_blocks) {
		advice.reason = SWAPZ_RECLAIM_STORAGE;
		return advice;
	}
	if (!swapz_reclaim_retained_cost(cost, &retained_bytes)) {
		advice.reason = SWAPZ_RECLAIM_OVERFLOW;
		return advice;
	}
	if (cost->released_bytes <= retained_bytes) {
		advice.reason = SWAPZ_RECLAIM_NO_GAIN;
		return advice;
	}
	advice.reason = SWAPZ_RECLAIM_OPTIONAL_ADVICE;
	advice.net_gain_bytes = cost->released_bytes - retained_bytes;
	return advice;
}

/* A work bound, not a native policy default or an on-stack batch size. */
#define SWAPZ_RECLAIM_BATCH_MAX 32U
#define SWAPZ_RECLAIM_BATCH_NO_INDEX (~(swapz_u32)0)

enum swapz_reclaim_batch_status {
	SWAPZ_RECLAIM_BATCH_INVALID = 0,
	SWAPZ_RECLAIM_BATCH_ORDER_RESTRICTED,
	SWAPZ_RECLAIM_BATCH_STALE,
	SWAPZ_RECLAIM_BATCH_NO_GAIN,
	SWAPZ_RECLAIM_BATCH_SELECTED,
};

struct swapz_reclaim_batch_advice {
	swapz_u64 net_gain_bytes;
	swapz_u32 index, examined;
	enum swapz_reclaim_batch_status status;
};

/* Caller owns a contiguous immutable array of count snapshots, in native
 * order, and guarantees that all facts belong to the supplied epoch. The
 * explicit opt-in certifies that MM permits ranking within this exact batch
 * (not across protected ordering boundaries). No lock, copy, allocation,
 * sorting or credit mutation; never changes native order on refusal.
 * Shared credits, budgets, foreground read, storage, pressure and congestion
 * must agree even on skipped entries; candidate/memcg-specific refault and
 * costs remain per-candidate. Retained-cost overflow invalidates the batch.
 * Return at most one advisory index. Before reserving credits, the caller
 * must revalidate the selected candidate and all shared facts, then reserve
 * credits or abandon this advice. Obtain fresh coherent facts before another
 * selection; the same unreserved capacity must never be offered twice.
 * examined counts visited entries, including the first rejected entry.
 */
static inline struct swapz_reclaim_batch_advice
swapz_reclaim_choose_batch(const struct swapz_reclaim_snapshot *snapshots,
			   swapz_u64 count, swapz_u64 epoch,
			   swapz_u8 same_epoch_ranking_allowed)
{
	struct swapz_reclaim_batch_advice result = {
		.index = SWAPZ_RECLAIM_BATCH_NO_INDEX,
		.status = SWAPZ_RECLAIM_BATCH_INVALID,
	};
	swapz_u32 index;

	if (!snapshots || !count || count > SWAPZ_RECLAIM_BATCH_MAX ||
	    !epoch || same_epoch_ranking_allowed > 1U)
		return result;
	if (!same_epoch_ranking_allowed) {
		result.status = SWAPZ_RECLAIM_BATCH_ORDER_RESTRICTED;
		return result;
	}
	for (index = 0; index < count; ++index) {
		const struct swapz_reclaim_snapshot *snapshot = &snapshots[index];
		struct swapz_reclaim_advice advice;

		++result.examined;
		if (snapshot->epoch != epoch || snapshot->candidate_epoch != epoch ||
		    snapshot->recency_epoch != epoch || snapshot->memcg_epoch != epoch) {
			result.status = SWAPZ_RECLAIM_BATCH_STALE;
			goto refuse;
		}
		if (!swapz_reclaim_same_shared(snapshot, snapshots))
			goto refuse;
		advice = swapz_reclaim_decide(snapshot);
		if (advice.reason == SWAPZ_RECLAIM_UNKNOWN ||
		    advice.reason == SWAPZ_RECLAIM_OVERFLOW)
			goto refuse;
		/* The scalar gate sums costs only after earlier refusals. Do not
		 * repeat the sum for candidates that already reached gain evaluation. */
		if (advice.reason != SWAPZ_RECLAIM_OPTIONAL_ADVICE &&
		    advice.reason != SWAPZ_RECLAIM_NO_GAIN) {
			swapz_u64 retained_bytes;

			if (!swapz_reclaim_retained_cost(&snapshot->cost, &retained_bytes))
				goto refuse;
		}
		/* Strictly greater preserves the earliest native index on ties. */
		if (advice.reason == SWAPZ_RECLAIM_OPTIONAL_ADVICE &&
		    advice.net_gain_bytes > result.net_gain_bytes) {
			result.index = index;
			result.net_gain_bytes = advice.net_gain_bytes;
		}
	}
	result.status = result.index == SWAPZ_RECLAIM_BATCH_NO_INDEX ?
		SWAPZ_RECLAIM_BATCH_NO_GAIN : SWAPZ_RECLAIM_BATCH_SELECTED;
	return result;

refuse:
	/* Discard any earlier winner if a later entry invalidates the batch. */
	result.index = SWAPZ_RECLAIM_BATCH_NO_INDEX;
	result.net_gain_bytes = 0;
	return result;
}

#endif
