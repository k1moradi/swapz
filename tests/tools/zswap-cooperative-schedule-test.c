/* SPDX-License-Identifier: GPL-2.0-only */
/* Host-only serialized MM authority model; no Linux reclaim or I/O. */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "../../src/kernel/zswap-reclaim-credits.h"

static unsigned int checks;
#define CHECK(condition) do { ++checks; if (!(condition)) { \
	fprintf(stderr, "COOPERATIVE_TRACE_FIRST_ERROR line=%d: %s\n", __LINE__, #condition); exit(1); \
} } while (0)

/* MM's source classification is a modeled input, not discovered by swapz. */
enum route { BLOCKED, RETAIN, ORDINARY, OPTIONAL };
struct candidate {
	struct swapz_credit_source source;
	struct swapz_reclaim_snapshot snapshot;
	unsigned int noswap, locked, pinned, unevictable, swap_available;
	unsigned int accepted, writeback_permitted, original_codec, decoder_live;
	unsigned char original[128];
	swapz_u64 actual_release;
};

static enum route route(const struct candidate *candidate)
{
	const struct swapz_reclaim_snapshot *snapshot = &candidate->snapshot;

	if (candidate->noswap || candidate->locked || candidate->pinned ||
	    candidate->unevictable || !candidate->swap_available ||
	    snapshot->mm_selected != 1U || snapshot->facts_valid != 1U ||
	    (snapshot->eligibility != SWAPZ_RECLAIM_ELIGIBLE_ANON &&
	     snapshot->eligibility != SWAPZ_RECLAIM_ELIGIBLE_SHMEM))
		return BLOCKED;
	if (!candidate->accepted)
		return candidate->writeback_permitted && snapshot->epoch &&
		       snapshot->candidate_epoch == snapshot->epoch &&
		       snapshot->recency_epoch == snapshot->epoch &&
		       snapshot->memcg_epoch == snapshot->epoch ? ORDINARY : BLOCKED;
	if (!candidate->writeback_permitted || !candidate->original_codec || !candidate->decoder_live)
		return RETAIN;
	return swapz_reclaim_decide(snapshot).reason == SWAPZ_RECLAIM_OPTIONAL_ADVICE ? OPTIONAL : RETAIN;
}

static struct candidate candidate(swapz_u64 identity, swapz_u64 memcg, swapz_u64 epoch)
{
	struct candidate result = {
		.source = { identity, 1, memcg, identity + 10000U },
		.snapshot = {
			.epoch = epoch, .candidate_epoch = epoch, .recency_epoch = epoch, .memcg_epoch = epoch,
			.eligibility = SWAPZ_RECLAIM_ELIGIBLE_SHMEM, .recency = SWAPZ_RECLAIM_COLD,
			.payload_bytes = 128, .logical_bytes = 4096, .extent_blocks = 1,
			.facts_valid = 1, .mm_selected = 1, .source_live = 1, .profile_valid = 1,
			.release_valid = 1, .costs_valid = 1, .budgets_valid = 1, .feedback_valid = 1,
			.feedback = { .pressure = 900, .pressure_enter = 800, .pressure_exit = 500,
				.refault_enter = 800, .refault_exit = 500,
				.congestion_enter = 800, .congestion_exit = 500 },
			.global_limit = 4, .ordinary_reserve = 1, .read_reserve = 1,
			.memcg_limit = 2, .memcg_fair_limit = 1,
			.staging = { 0, 256 }, .workspace = { 0, 512 },
			.pins = { 0, 256 }, .gc_debt = { 0, 8192 },
			.staging_request_bytes = 128, .workspace_request_bytes = 256,
			.pin_bytes = 128, .additional_gc_debt_bytes = 4096,
			.free_storage_blocks = 4, .storage_reserve_blocks = 2,
			.cost = { .released_bytes = 1024, .descriptor_bytes = 32, .mapping_bytes = 32,
				.queue_bytes = 16, .decoder_bytes = 16, .staging_bytes = 128,
				.workspace_bytes = 32, .extra_pin_bytes = 16, .gc_bytes = 16 },
		}, .swap_available = 1, .accepted = 1, .writeback_permitted = 1,
		.original_codec = 1, .decoder_live = 1, .actual_release = 1024,
	};
	for (size_t index = 0; index < sizeof(result.original); ++index)
		result.original[index] = (unsigned char)(identity + index);
	return result;
}

static void gates(void)
{
	const struct candidate baseline = candidate(1, 1, 7);
	struct candidate changed;
	CHECK(route(&baseline) == OPTIONAL);
#define ROUTE(field, value, expected) do { changed = baseline; changed.field = (value); \
	CHECK(route(&changed) == (expected)); } while (0)
#define REASON(field, value, expected) do { changed = baseline; changed.snapshot.field = (value); \
	CHECK(swapz_reclaim_decide(&changed.snapshot).reason == (expected)); } while (0)
	ROUTE(snapshot.eligibility, SWAPZ_RECLAIM_ELIGIBLE_ANON, OPTIONAL);
	ROUTE(noswap, 1, BLOCKED); ROUTE(locked, 1, BLOCKED);
	ROUTE(pinned, 1, BLOCKED); ROUTE(unevictable, 1, BLOCKED);
	ROUTE(swap_available, 0, BLOCKED); ROUTE(snapshot.mm_selected, 0, BLOCKED);
	ROUTE(snapshot.recency, SWAPZ_RECLAIM_REFERENCED, RETAIN);
	ROUTE(snapshot.recency, SWAPZ_RECLAIM_RECENCY_UNKNOWN, RETAIN);
	ROUTE(snapshot.candidate_epoch, 6, RETAIN);
	ROUTE(original_codec, 0, RETAIN); ROUTE(decoder_live, 0, RETAIN);
	ROUTE(accepted, 0, ORDINARY); ROUTE(writeback_permitted, 0, RETAIN);
	changed = baseline; changed.accepted = 0; changed.writeback_permitted = 0;
	CHECK(route(&changed) == BLOCKED);
	changed = baseline; changed.accepted = 0; changed.snapshot.memcg_epoch = 6;
	CHECK(route(&changed) == BLOCKED);
	changed = baseline; changed.accepted = 0; changed.noswap = 1;
	CHECK(route(&changed) == BLOCKED);
	REASON(recency_epoch, 6, SWAPZ_RECLAIM_STALE);
	REASON(memcg_epoch, 6, SWAPZ_RECLAIM_STALE);
	REASON(feedback.pressure, 799, SWAPZ_RECLAIM_PRESSURE);
	REASON(feedback.refault, 800, SWAPZ_RECLAIM_REFAULT);
	REASON(feedback.congestion, 800, SWAPZ_RECLAIM_CONGESTION);
	REASON(foreground_read_pending, 1, SWAPZ_RECLAIM_READ_PRIORITY);
	REASON(global_used, 2, SWAPZ_RECLAIM_GLOBAL_CREDIT);
	REASON(workspace_request_bytes, 513, SWAPZ_RECLAIM_WORKSPACE);
	/* Abstract whole-extent workspace, never a measured Zstd cost. */
	changed = baseline; changed.snapshot.workspace_request_bytes = 262144;
	CHECK(swapz_reclaim_decide(&changed.snapshot).reason == SWAPZ_RECLAIM_WORKSPACE);
	changed.snapshot.workspace.limit_bytes = 262144;
	changed.snapshot.cost.workspace_bytes = 262128;
	CHECK(swapz_reclaim_decide(&changed.snapshot).reason == SWAPZ_RECLAIM_NO_GAIN);
	REASON(staging_request_bytes, 257, SWAPZ_RECLAIM_STAGING);
	REASON(pin_bytes, 257, SWAPZ_RECLAIM_PIN);
	REASON(additional_gc_debt_bytes, 8193, SWAPZ_RECLAIM_GC_DEBT);
	REASON(free_storage_blocks, 2, SWAPZ_RECLAIM_STORAGE);
	REASON(cost.released_bytes, 288, SWAPZ_RECLAIM_NO_GAIN);
	REASON(cost.released_bytes, 287, SWAPZ_RECLAIM_NO_GAIN);
	changed = baseline; changed.snapshot.feedback.congestion_blocked = 1;
	changed.snapshot.feedback.congestion = 501;
	CHECK(route(&changed) == RETAIN);
	changed.snapshot.feedback.congestion = 500;
	CHECK(route(&changed) == OPTIONAL);
	changed = baseline; changed.snapshot.feedback.pressure_active = 1;
	changed.snapshot.feedback.pressure = 501;
	CHECK(route(&changed) == OPTIONAL);
	changed.snapshot.feedback.pressure = 500;
	CHECK(route(&changed) == RETAIN);
#undef ROUTE
#undef REASON
}

/* Trusted callbacks simulate the boundary, not real lower completion or
 * allocator observation. No callback waits, allocates, or performs I/O. */
struct trace {
	struct candidate pages[3];
	unsigned int lower_done, published, ack, aborted, transfer_ok, release_valid;
	unsigned int inspections, proofs, transfers;
	unsigned int ordinary_pending, read_pending;
	swapz_u64 storage_used;
	unsigned char copied[128];
	unsigned int copied_codec;
};

static struct candidate *lookup(struct trace *trace, struct swapz_credit_source source)
{
	for (size_t index = 0; index < 3; ++index)
		if (swapz_credit_same_source(trace->pages[index].source, source))
			return &trace->pages[index];
	return NULL;
}

static int inspect(void *context, const struct swapz_credit_source *requested,
		   struct swapz_credit_source *live, struct swapz_reclaim_snapshot *snapshot)
{
	struct trace *trace = context;
	struct candidate *page = lookup(trace, *requested);
	++trace->inspections;
	if (!page || route(page) != OPTIONAL)
		return 0;
	*live = page->source;
	*snapshot = page->snapshot;
	snapshot->foreground_read_pending = (swapz_u8)trace->read_pending;
	snapshot->global_used = trace->ordinary_pending + trace->read_pending;
	snapshot->free_storage_blocks -= trace->storage_used;
	return 1;
}

static enum swapz_credit_settlement prove(void *context, struct swapz_credit_token token,
					 const struct swapz_credit_slot *slot)
{
	struct trace *trace = context;
	(void)token;
	++trace->proofs;
	CHECK(lookup(trace, slot->source) != NULL);
	if (trace->aborted && !trace->published)
		return SWAPZ_CREDIT_ABORTED;
	return trace->lower_done && trace->published && trace->ack ? SWAPZ_CREDIT_COMMITTED : SWAPZ_CREDIT_UNPROVEN;
}

static int settle(void *context, struct swapz_credit_token token,
		  const struct swapz_credit_slot *slot, enum swapz_credit_settlement outcome,
		  struct swapz_credit_observation *observation)
{
	struct trace *trace = context;
	struct candidate *page = lookup(trace, slot->source);
	(void)token;
	CHECK(page != NULL);
	if (!trace->transfer_ok)
		return 0;
	++trace->transfers;
	if (outcome == SWAPZ_CREDIT_COMMITTED) {
		CHECK(trace->lower_done && trace->published && trace->ack);
		CHECK(trace->copied_codec == page->original_codec && page->decoder_live);
		CHECK(memcmp(trace->copied, page->original, sizeof(trace->copied)) == 0);
		trace->storage_used += slot->blocks;
		observation->actual_release_bytes = page->actual_release;
		observation->actual_release_valid = (swapz_u8)trace->release_valid;
		page->snapshot.source_live = 0;
	} else {
		CHECK(outcome == SWAPZ_CREDIT_ABORTED && !trace->published);
		observation->actual_release_valid = 1;
	}
	return 1;
}

static void refuse(struct swapz_credit_owner *owner, struct swapz_credit_source source, swapz_u64 epoch)
{
	unsigned char before[sizeof(*owner)];
	struct swapz_credit_token token = { 99, 99, 99 };
	memcpy(before, owner, sizeof(before));
	CHECK(!swapz_credit_reserve(owner, source, epoch, &token));
	CHECK(!memcmp(before, owner, sizeof(before)));
	CHECK(token.owner == 99 && token.generation == 99 && token.slot == 99);
}

/* One serialized owner, two simultaneous optional leases, then a proven
 * abort after quarantine. Read/ordinary capacity remains available while
 * optional credits and both memcgs' leases are occupied. */
static void overlap(void)
{
	struct trace trace = { .transfer_ok = 1, .release_valid = 1 };
	struct swapz_credit_owner owner = { 0 };
	struct swapz_credit_token first, second;
	struct swapz_credit_source returned;
	for (unsigned int page = 0; page < 3; ++page)
		trace.pages[page] = candidate(page + 1U, page == 2 ? 2U : 1U, 1);
	CHECK(swapz_credit_start(&owner, 1, (struct swapz_credit_authority){inspect, prove, settle}, &trace));
	CHECK(swapz_credit_demand(&owner, 0, 2));
	CHECK(swapz_credit_reserve(&owner, trace.pages[0].source, 1, &first));
	refuse(&owner, trace.pages[1].source, 1);
	CHECK(swapz_credit_reserve(&owner, trace.pages[2].source, 1, &second));
	CHECK(first.slot != second.slot && first.generation != second.generation);
	/* The first transfer was issued before foreground demand arrived. */
	CHECK(swapz_credit_issue(&owner, first));
	trace.ordinary_pending = 1; trace.read_pending = 1;
	CHECK(2U + trace.ordinary_pending + trace.read_pending == trace.pages[0].snapshot.global_limit);
	refuse(&owner, trace.pages[1].source, 1);
	CHECK(!swapz_credit_issue(&owner, second));
	CHECK(swapz_credit_lookup(&owner, second)->state == SWAPZ_CREDIT_RESERVED);
	CHECK(swapz_credit_complete(&owner, first).outcome == SWAPZ_CREDIT_UNPROVEN);
	CHECK(swapz_credit_lookup(&owner, first)->state == SWAPZ_CREDIT_QUARANTINED);
	CHECK(swapz_credit_cancel(&owner, second, &returned));
	CHECK(swapz_credit_same_source(returned, trace.pages[2].source));
	CHECK(trace.transfers == 0);
	trace.read_pending = 0; trace.ordinary_pending = 0;
	CHECK(!swapz_credit_shutdown(&owner));
	trace.aborted = 1;
	struct swapz_credit_receipt receipt = swapz_credit_complete(&owner, first);
	CHECK(receipt.outcome == SWAPZ_CREDIT_ABORTED && receipt.actual_release_valid && !receipt.actual_release_bytes);
	CHECK(trace.transfers == 1 && trace.storage_used == 0 && trace.pages[0].snapshot.source_live);
	CHECK(swapz_credit_shutdown(&owner));
}

static uint32_t random_word(uint32_t *state)
{
	*state ^= *state << 13; *state ^= *state >> 17; *state ^= *state << 5;
	return *state;
}

static void run(uint32_t seed, int ranking)
{
	uint32_t state = seed;
	int64_t net = 0;
	uint64_t estimated = 0, released = 0, costs = 0;
	unsigned int committed = 0, unknown = 0, cancelled = 0, aborted = 0;
	unsigned int read_service = 0, ordinary_service = 0, debt_proxy = 0, negative_net = 0;
	uint64_t attempt_costs = 0;
	for (unsigned int step = 0; step < 96; ++step) {
		struct trace trace = { .transfer_ok = 1, .release_valid = 1 };
		struct swapz_credit_owner owner = { 0 };
		struct swapz_credit_source sources[3], returned;
		struct swapz_reclaim_snapshot snapshots[3];
		struct swapz_credit_batch_reservation reservation = { 0 };
		struct swapz_credit_token token;
		struct swapz_credit_receipt receipt;
		swapz_u64 epoch = (swapz_u64)step + 1U, retained;
		unsigned int index = 0;
		struct candidate direct = candidate(epoch * 4U + 3U, 2, epoch);
		direct.accepted = 0;
		CHECK(route(&direct) == ORDINARY);
		CHECK(swapz_credit_start(&owner, epoch, (struct swapz_credit_authority){inspect, prove, settle}, &trace));
		for (unsigned int page = 0; page < 3; ++page) {
			trace.pages[page] = candidate(epoch * 4U + page, page == 2 ? 2U : 1U, epoch);
			trace.pages[page].snapshot.eligibility = page == 0 ? SWAPZ_RECLAIM_ELIGIBLE_ANON : SWAPZ_RECLAIM_ELIGIBLE_SHMEM;
			trace.pages[page].snapshot.cost.released_bytes = 512U + random_word(&state) % 1024U;
			trace.pages[page].actual_release = random_word(&state) % 1536U;
			sources[page] = trace.pages[page].source;
		}
		CHECK(swapz_credit_demand(&owner, 0, 2));
		trace.read_pending = 1;
		CHECK(!swapz_credit_capture_batch(&owner, sources, 3, epoch, snapshots));
		CHECK(snapshots[0].epoch == 0 && snapshots[1].epoch == 0 && snapshots[2].epoch == 0);
		trace.read_pending = 0;
		CHECK(swapz_credit_capture_batch(&owner, sources, 3, epoch, snapshots) == 3);
		if (ranking) {
			CHECK(swapz_credit_reserve_batch(&owner, snapshots, sources, 3, epoch, 1, &reservation));
			index = reservation.index; token = reservation.token;
			for (unsigned int page = 0; page < 3; ++page) {
				CHECK(snapshots[index].cost.released_bytes >= snapshots[page].cost.released_bytes);
				if (page < index) CHECK(snapshots[index].cost.released_bytes > snapshots[page].cost.released_bytes);
			}
		} else {
			CHECK(swapz_reclaim_choose_batch(snapshots, 3, epoch, 0).status == SWAPZ_RECLAIM_BATCH_ORDER_RESTRICTED);
			CHECK(swapz_credit_reserve(&owner, sources[0], epoch, &token));
		}
		CHECK(swapz_reclaim_retained_cost(&snapshots[index].cost, &retained));
		attempt_costs += retained;
		CHECK(swapz_credit_lookup(&owner, token)->estimated_gain == snapshots[index].cost.released_bytes - retained);
		/* Simultaneous read and ordinary work consumes the two protected
		 * credits. No new optional work is admitted while read is pending. */
		trace.read_pending = 1; trace.ordinary_pending = 1;
		refuse(&owner, sources[(index + 1U) % 3U], epoch);
		CHECK(trace.transfers == 0);
		++read_service; trace.read_pending = 0;
		refuse(&owner, sources[(index + 1U) % 3U], epoch);
		++ordinary_service; trace.ordinary_pending = 0;
		/* The same memcg cannot borrow a second fair-share credit. */
		if (index < 2) refuse(&owner, sources[1U - index], epoch);
		if (step % 8U == 0U) {
			CHECK(swapz_credit_cancel(&owner, token, &returned));
			CHECK(swapz_credit_same_source(returned, sources[index]));
			CHECK(trace.transfers == 0); ++cancelled;
		} else {
			CHECK(swapz_credit_issue(&owner, token));
			CHECK(!swapz_credit_cancel(&owner, token, &returned));
			memcpy(trace.copied, trace.pages[index].original, sizeof(trace.copied));
			trace.copied_codec = trace.pages[index].original_codec;
			receipt = swapz_credit_complete(&owner, token);
			CHECK(receipt.outcome == SWAPZ_CREDIT_UNPROVEN && !receipt.actual_release_valid && trace.transfers == 0);
			CHECK(swapz_credit_lookup(&owner, token)->state == SWAPZ_CREDIT_QUARANTINED);
			refuse(&owner, sources[index], epoch);
			++debt_proxy; /* one unresolved ledger-slot observation, not time */
			if (step % 8U == 1U) { trace.aborted = 1; ++aborted; }
			else {
				trace.lower_done = 1;
				CHECK(swapz_credit_complete(&owner, token).outcome == SWAPZ_CREDIT_UNPROVEN);
				trace.published = 1;
				CHECK(swapz_credit_complete(&owner, token).outcome == SWAPZ_CREDIT_UNPROVEN);
				trace.ack = 1;
				trace.transfer_ok = 0;
				CHECK(swapz_credit_complete(&owner, token).outcome == SWAPZ_CREDIT_UNPROVEN && trace.transfers == 0);
				trace.transfer_ok = 1;
				trace.release_valid = step % 8U != 2U;
				if (step % 8U == 3U) trace.pages[index].actual_release = 0;
				++committed;
				estimated += snapshots[index].cost.released_bytes - retained;
			}
			receipt = swapz_credit_complete(&owner, token);
			CHECK(receipt.outcome == (trace.aborted ? SWAPZ_CREDIT_ABORTED : SWAPZ_CREDIT_COMMITTED));
			CHECK(trace.transfers == 1 && !swapz_credit_lookup(&owner, token));
			CHECK(swapz_credit_complete(&owner, token).outcome == SWAPZ_CREDIT_UNPROVEN && trace.transfers == 1);
			if (receipt.outcome == SWAPZ_CREDIT_COMMITTED) {
				if (!receipt.actual_release_valid) { CHECK(receipt.actual_release_bytes == 0); ++unknown; }
				else {
					CHECK(receipt.actual_release_bytes == trace.pages[index].actual_release);
					released += receipt.actual_release_bytes; costs += retained;
					net += (int64_t)receipt.actual_release_bytes - (int64_t)retained;
					if (receipt.actual_release_bytes < retained) ++negative_net;
				}
			} else {
				CHECK(receipt.actual_release_valid && receipt.actual_release_bytes == 0);
				CHECK(trace.pages[index].snapshot.source_live && trace.storage_used == 0);
			}
		}
		CHECK(swapz_credit_shutdown(&owner));
	}
	CHECK(committed == 72 && unknown == 12 && cancelled == 12 && aborted == 12);
	CHECK(read_service == 96 && ordinary_service == 96 && debt_proxy == 84 && negative_net >= 12);
	printf("TRACE seed=%u ranking=%d committed=%u unknown=%u cancelled=%u aborted=%u estimated=%llu released=%llu known_cost=%llu known_net=%lld all_attempt_cost=%llu conservative_net=%lld negative_net=%u reads=%u ordinary=%u debt_proxy=%u\n",
	       seed, ranking, committed, unknown, cancelled, aborted, (unsigned long long)estimated,
	       (unsigned long long)released, (unsigned long long)costs, (long long)net, (unsigned long long)attempt_costs,
	       (long long)((int64_t)released - (int64_t)attempt_costs), negative_net,
	       read_service, ordinary_service, debt_proxy);
}

/* Model MM reclassification of a reserved original, not a Linux shrinker.
 * No source is freed or copied when the issue gate refuses. Both original
 * codecs and both eligible source classes use the same authority boundary. */
static void delayed_schedule(void)
{
	unsigned int rejected = 0, cancelled = 0, read_service = 0, ordinary_service = 0;

	for (unsigned int codec = 1; codec <= 2; ++codec) {
		for (unsigned int shmem = 0; shmem <= 1; ++shmem) {
			struct trace trace = { .transfer_ok = 1, .release_valid = 1 };
			struct swapz_credit_owner owner = { 0 };
			struct swapz_credit_token token;
			struct swapz_credit_source returned = { 0 };
			unsigned char before[sizeof(owner)];
			struct candidate baseline;

			trace.pages[0] = candidate(1, 1, 7);
			trace.pages[1] = candidate(2, 2, 7);
			trace.pages[0].original_codec = codec;
			trace.pages[0].snapshot.eligibility = shmem ?
				SWAPZ_RECLAIM_ELIGIBLE_SHMEM : SWAPZ_RECLAIM_ELIGIBLE_ANON;
			baseline = trace.pages[0];
			CHECK(swapz_credit_start(&owner, 11, (struct swapz_credit_authority){inspect, prove, settle}, &trace));
			CHECK(swapz_credit_reserve(&owner, baseline.source, 7, &token));
			memcpy(before, &owner, sizeof(before));
#define DELAYED_ROUTE(field, value, expected) do { \
	trace.pages[0].field = (value); CHECK(route(&trace.pages[0]) == (expected)); \
	const unsigned int prior = trace.inspections; \
	CHECK(!swapz_credit_issue(&owner, token)); CHECK(trace.inspections == prior + 1U); \
	CHECK(!memcmp(before, &owner, sizeof(before))); \
	CHECK(!trace.proofs && !trace.transfers && !trace.storage_used); \
	CHECK(!memcmp(trace.pages[0].original, baseline.original, sizeof(baseline.original))); \
	++rejected; trace.pages[0] = baseline; } while (0)
			DELAYED_ROUTE(noswap, 1, BLOCKED);
			DELAYED_ROUTE(locked, 1, BLOCKED);
			DELAYED_ROUTE(pinned, 1, BLOCKED);
			DELAYED_ROUTE(unevictable, 1, BLOCKED);
			DELAYED_ROUTE(swap_available, 0, BLOCKED);
			DELAYED_ROUTE(snapshot.recency, SWAPZ_RECLAIM_REFERENCED, RETAIN);
			DELAYED_ROUTE(snapshot.feedback.refault, 800, RETAIN);
			/* A pool rejection takes the independent ordinary route. */
			DELAYED_ROUTE(accepted, 0, ORDINARY);
			DELAYED_ROUTE(writeback_permitted, 0, RETAIN);
			DELAYED_ROUTE(original_codec, 0, RETAIN);
			DELAYED_ROUTE(decoder_live, 0, RETAIN);
#undef DELAYED_ROUTE
			trace.pages[1].accepted = 0;
			CHECK(route(&trace.pages[1]) == ORDINARY);
			trace.ordinary_pending = 1;
			trace.read_pending = 1;
			CHECK(!swapz_credit_issue(&owner, token));
			CHECK(!memcmp(before, &owner, sizeof(before)));
			++rejected;
			/* Protected service does not wait for the optional reservation. */
			++read_service; trace.read_pending = 0;
			++ordinary_service; trace.ordinary_pending = 0;
			trace.pages[0].snapshot.feedback.pressure = 0;
			CHECK(!swapz_credit_issue(&owner, token));
			CHECK(!memcmp(before, &owner, sizeof(before)));
			++rejected;
			CHECK(swapz_credit_cancel(&owner, token, &returned));
			CHECK(swapz_credit_same_source(returned, baseline.source));
			CHECK(!swapz_credit_cancel(&owner, token, &returned));
			++cancelled;
			CHECK(!trace.proofs && !trace.transfers && !trace.storage_used);
			CHECK(trace.pages[0].original_codec == codec && trace.pages[0].snapshot.source_live);
			CHECK(!memcmp(trace.pages[0].original, baseline.original, sizeof(baseline.original)));
			CHECK(swapz_credit_shutdown(&owner));
		}
	}
	CHECK(rejected == 52 && cancelled == 4 && read_service == 4 && ordinary_service == 4);
	printf("PASS delayed_schedule_refusals=%u cancelled=%u reads=%u ordinary=%u codecs=2 source_classes=2\n",
	       rejected, cancelled, read_service, ordinary_service);
}

int main(void)
{
	gates();
	overlap();
	for (int ranking = 0; ranking <= 1; ++ranking) {
		run(137, ranking);
		run(0x137a4U, ranking);
	}
	printf("PASS cooperative_trace_checks=%u\n", checks);
	const unsigned int prior = checks;
	delayed_schedule();
	printf("PASS delayed_schedule_checks=%u total_checks=%u\n", checks - prior, checks);
	return 0;
}
