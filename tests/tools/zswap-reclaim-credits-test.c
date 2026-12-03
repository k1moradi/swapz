/* SPDX-License-Identifier: GPL-2.0-only */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "../../src/kernel/zswap-reclaim-credits.h"

static unsigned int checks;
#define CHECK(condition) do { ++checks; if (!(condition)) { \
	fprintf(stderr, "FAIL line %d: %s\n", __LINE__, #condition); exit(1); } \
} while (0)

struct capture_entry {
	struct swapz_credit_source requested, live;
	struct swapz_reclaim_snapshot snapshot;
	int inspect_ok;
};

struct fixture {
	struct swapz_reclaim_snapshot live;
	struct swapz_credit_source source;
	struct swapz_credit_receipt receipt;
	struct swapz_credit_token expected;
	unsigned int proofs, settlements, transfers, pins_consumed, pins_returned;
	int inspect_ok, settle_ok;
	unsigned int inspections;
	struct swapz_credit_source inspected;
	const struct capture_entry *capture_entries;
	swapz_u32 capture_count;
};

static int inspect(void *context, const struct swapz_credit_source *requested,
		   struct swapz_credit_source *live, struct swapz_reclaim_snapshot *snapshot)
{
	struct fixture *fixture = context;

	++fixture->inspections;
	fixture->inspected = *requested;
	if (fixture->capture_entries) {
		for (swapz_u32 index = 0; index < fixture->capture_count; ++index) {
			const struct capture_entry *entry = &fixture->capture_entries[index];

			if (entry->requested.identity == requested->identity) {
				*live = entry->live;
				*snapshot = entry->snapshot;
				return entry->inspect_ok;
			}
		}
		return 0;
	}
	*live = fixture->source;
	*snapshot = fixture->live;
	return fixture->inspect_ok;
}

static enum swapz_credit_settlement prove(void *context, struct swapz_credit_token token,
					  const struct swapz_credit_slot *slot)
{
	struct fixture *fixture = context;

	++fixture->proofs;
	if (token.owner != fixture->expected.owner || token.slot != fixture->expected.slot ||
	    token.generation != fixture->expected.generation ||
	    !swapz_credit_same_source(slot->source, fixture->source))
		return SWAPZ_CREDIT_UNPROVEN;
	return fixture->receipt.outcome;
}

static int settle(void *context, struct swapz_credit_token token,
		  const struct swapz_credit_slot *slot, enum swapz_credit_settlement outcome,
		  struct swapz_credit_observation *observation)
{
	struct fixture *fixture = context;

	++fixture->settlements;
	CHECK(token.owner == fixture->expected.owner && token.slot == fixture->expected.slot &&
	      token.generation == fixture->expected.generation);
	CHECK(swapz_credit_same_source(slot->source, fixture->source));
	CHECK(outcome == fixture->receipt.outcome);
	if (fixture->settle_ok != 1)
		return fixture->settle_ok;
	/* Model the authority's transfer of committed blocks, not actual I/O. */
	if (outcome == SWAPZ_CREDIT_COMMITTED) {
		CHECK(fixture->live.free_storage_blocks >= slot->blocks);
		fixture->live.free_storage_blocks -= slot->blocks;
		++fixture->pins_consumed;
	} else {
		CHECK(outcome == SWAPZ_CREDIT_ABORTED);
		++fixture->pins_returned;
	}
	++fixture->transfers;
	*observation = (struct swapz_credit_observation) {
		.actual_release_bytes = fixture->receipt.actual_release_bytes,
		.actual_release_valid = fixture->receipt.actual_release_valid,
	};
	return 1;
}

static struct fixture fresh(void)
{
	return (struct fixture) {
		.inspect_ok = 1, .settle_ok = 1,
		.live = {
			.epoch = 7, .candidate_epoch = 7, .recency_epoch = 7, .memcg_epoch = 7,
			.eligibility = SWAPZ_RECLAIM_ELIGIBLE_ANON, .recency = SWAPZ_RECLAIM_COLD,
			.payload_bytes = 100, .logical_bytes = SWAPZ_BLOCK_BYTES, .extent_blocks = 1,
			.facts_valid = 1, .mm_selected = 1, .source_live = 1, .profile_valid = 1,
			.release_valid = 1, .costs_valid = 1, .budgets_valid = 1, .feedback_valid = 1,
			.feedback = { .pressure = 900, .pressure_enter = 800, .pressure_exit = 500,
				.refault_enter = 800, .refault_exit = 500,
				.congestion_enter = 800, .congestion_exit = 500 },
			.global_limit = 34, .ordinary_reserve = 1, .read_reserve = 1,
			.memcg_limit = 32, .memcg_fair_limit = 1,
			.staging = { 0, 3200 }, .workspace = { 0, 3200 },
			.pins = { 0, 3200 }, .gc_debt = { 0, 3200 },
			.staging_request_bytes = 100, .workspace_request_bytes = 100,
			.pin_bytes = 100, .additional_gc_debt_bytes = 100,
			.free_storage_blocks = 33, .storage_reserve_blocks = 1,
			.cost = { .released_bytes = 200, .descriptor_bytes = 20 },
		},
	};
}

static void start(struct swapz_credit_owner *owner, struct fixture *fixture)
{
	CHECK(swapz_credit_start(owner, 11, (struct swapz_credit_authority) { inspect, prove, settle }, fixture));
}

static struct swapz_credit_source source(swapz_u64 identity, swapz_u64 memcg)
{
	return (struct swapz_credit_source) { identity, 1, memcg, identity };
}

static struct swapz_credit_token reserve(struct swapz_credit_owner *owner,
					 struct fixture *fixture, swapz_u64 identity, swapz_u64 memcg)
{
	struct swapz_credit_token token = { 0 };

	fixture->source = source(identity, memcg);
	CHECK(swapz_credit_reserve(owner, fixture->source, 7, &token));
	CHECK(token.owner == 11 && token.generation && token.slot < SWAPZ_RECLAIM_SLOTS);
	return token;
}

static void refuse(struct swapz_credit_owner *owner, struct fixture *fixture,
		   struct swapz_credit_source requested, swapz_u64 epoch)
{
	unsigned char before[sizeof(*owner)];
	struct swapz_credit_token token = { 99, 99, 99 };

	memcpy(before, owner, sizeof(before));
	CHECK(!swapz_credit_reserve(owner, requested, epoch, &token));
	CHECK(!memcmp(before, owner, sizeof(before)));
	CHECK(token.owner == 99 && token.generation == 99 && token.slot == 99);
	(void)fixture;
}

static void cancel(struct swapz_credit_owner *owner, struct swapz_credit_token token,
		   struct swapz_credit_source expected)
{
	struct swapz_credit_source returned = { 0 };

	CHECK(swapz_credit_cancel(owner, token, &returned));
	CHECK(swapz_credit_same_source(returned, expected));
	CHECK(!swapz_credit_cancel(owner, token, &returned));
	CHECK(!swapz_credit_issue(owner, token));
}

static void stale_and_budgets(void)
{
	struct swapz_credit_owner owner = { 0 };
	struct fixture fixture = fresh();
	struct swapz_credit_token first, next;
	struct swapz_reclaim_snapshot baseline;

	start(&owner, &fixture);
	fixture.source = source(1, 1);
	refuse(&owner, &fixture, fixture.source, 6);
	refuse(&owner, &fixture, source(2, 1), 7);
	fixture.inspect_ok = 0;
	refuse(&owner, &fixture, fixture.source, 7);
	fixture.inspect_ok = 1;
	baseline = fixture.live;
#define REFUSE_FIELD(field, value) do { fixture.live.field = (value); \
	refuse(&owner, &fixture, fixture.source, 7); fixture.live = baseline; } while (0)
	REFUSE_FIELD(candidate_epoch, 6);
	REFUSE_FIELD(recency_epoch, 6);
	REFUSE_FIELD(memcg_epoch, 6);
	REFUSE_FIELD(source_live, 0);
	REFUSE_FIELD(mm_selected, 0);
	REFUSE_FIELD(eligibility, SWAPZ_RECLAIM_EXCLUDED);
	REFUSE_FIELD(recency, SWAPZ_RECLAIM_RECENCY_UNKNOWN);
	REFUSE_FIELD(recency, SWAPZ_RECLAIM_REFERENCED);
	REFUSE_FIELD(foreground_read_pending, 1);
	REFUSE_FIELD(peer_memcg_waiting, 2);
	REFUSE_FIELD(cost.released_bytes, 20);
	REFUSE_FIELD(cost.descriptor_bytes, UINT64_MAX);
	fixture.live.cost.mapping_bytes = UINT64_MAX;
	refuse(&owner, &fixture, fixture.source, 7);
	fixture.live = baseline;
	fixture.live.eligibility = SWAPZ_RECLAIM_ELIGIBLE_SHMEM;
	fixture.live.global_limit = 4;
	fixture.live.staging.limit_bytes = 200;
	fixture.live.workspace.limit_bytes = 200;
	fixture.live.pins.limit_bytes = 200;
	fixture.live.gc_debt.limit_bytes = 200;
	fixture.live.free_storage_blocks = 3;
	first = reserve(&owner, &fixture, 1, 1);
	refuse(&owner, &fixture, fixture.source, 7);
	fixture.source.generation = 2;
	refuse(&owner, &fixture, fixture.source, 7);
	fixture.source = source(2, 2);
	fixture.source.pin_lease = 1;
	refuse(&owner, &fixture, fixture.source, 7);
	fixture.source = source(2, 2);
	baseline = fixture.live;
	REFUSE_FIELD(staging.limit_bytes, 199);
	REFUSE_FIELD(workspace.limit_bytes, 199);
	REFUSE_FIELD(pins.limit_bytes, 199);
	REFUSE_FIELD(gc_debt.limit_bytes, 199);
	REFUSE_FIELD(free_storage_blocks, 2);
	REFUSE_FIELD(staging.used_bytes, UINT64_MAX);
	REFUSE_FIELD(global_used, UINT32_MAX);
	REFUSE_FIELD(memcg_used, 1);
	REFUSE_FIELD(ordinary_reserve, 2);
	REFUSE_FIELD(read_reserve, 2);
#undef REFUSE_FIELD
	next = reserve(&owner, &fixture, 2, 2);
	fixture.source = source(3, 2);
	refuse(&owner, &fixture, fixture.source, 7);
	cancel(&owner, first, source(1, 1));
	first = reserve(&owner, &fixture, 3, 2);
	CHECK(first.slot != next.slot && first.generation > next.generation);
	cancel(&owner, next, source(2, 2));
	cancel(&owner, first, source(3, 2));
	CHECK(swapz_credit_shutdown(&owner));
}

static void settlement_and_fairness(void)
{
	struct swapz_credit_owner owner = { 0 };
	struct fixture fixture = fresh();
	struct swapz_credit_token first, second, peer, forged;
	struct swapz_credit_source returned = { 0 };
	struct swapz_credit_receipt receipt;

	start(&owner, &fixture);
	fixture.live.global_limit = 5;
	first = reserve(&owner, &fixture, 1, 1);
	second = reserve(&owner, &fixture, 2, 1);
	/* The authority must identify the exact previously reserved source. */
	fixture.source = source(1, 1);
	CHECK(swapz_credit_issue(&owner, first));
	CHECK(!swapz_credit_issue(&owner, first));
	CHECK(!swapz_credit_cancel(&owner, first, &returned));
	CHECK(swapz_credit_demand(&owner, 0, 2));
	fixture.source = source(3, 1);
	refuse(&owner, &fixture, fixture.source, 7);
	peer = reserve(&owner, &fixture, 3, 2);
	CHECK(swapz_credit_demand(&owner, 0, 0));
	CHECK(!swapz_credit_demand(&owner, SWAPZ_RECLAIM_PEERS, 2));
	fixture.source = source(1, 1);
	fixture.expected = first;
	forged = first;
	++forged.owner;
	CHECK(swapz_credit_complete(&owner, forged).outcome == SWAPZ_CREDIT_UNPROVEN);
	CHECK(!fixture.settlements);
	CHECK(swapz_credit_complete(&owner, second).outcome == SWAPZ_CREDIT_UNPROVEN);
	CHECK(!fixture.settlements);
	/* A contradictory, unproved abort must not transfer the source. */
	fixture.receipt = (struct swapz_credit_receipt) { SWAPZ_CREDIT_UNPROVEN, 1, 1 };
	CHECK(swapz_credit_complete(&owner, first).outcome == SWAPZ_CREDIT_UNPROVEN);
	CHECK(fixture.proofs == 1 && !fixture.settlements && !fixture.transfers);
	fixture.receipt.outcome = SWAPZ_CREDIT_ABORTED;
	fixture.settle_ok = 0;
	CHECK(swapz_credit_complete(&owner, first).outcome == SWAPZ_CREDIT_UNPROVEN);
	CHECK(fixture.proofs == 2 && fixture.settlements == 1 && !fixture.transfers);
	CHECK(owner.slots[first.slot].state == SWAPZ_CREDIT_QUARANTINED);
	CHECK(owner.slots[first.slot].estimated_gain == 180);
	CHECK(owner.slots[first.slot].pins == 100 && owner.slots[first.slot].blocks == 1);
	CHECK(!swapz_credit_cancel(&owner, first, &returned));
	fixture.source = source(4, 2);
	refuse(&owner, &fixture, fixture.source, 7);
	CHECK(!swapz_credit_shutdown(&owner));
	CHECK(!swapz_credit_issue(&owner, peer));
	cancel(&owner, peer, source(3, 2));
	cancel(&owner, second, source(2, 1));
	CHECK(!swapz_credit_shutdown(&owner));
	fixture.source = source(1, 1);
	fixture.receipt = (struct swapz_credit_receipt) { SWAPZ_CREDIT_COMMITTED, 17, 1 };
	fixture.settle_ok = 1;
	receipt = swapz_credit_complete(&owner, first);
	CHECK(receipt.outcome == SWAPZ_CREDIT_COMMITTED && receipt.actual_release_bytes == 17);
	CHECK(fixture.live.free_storage_blocks == 32);
	CHECK(swapz_credit_complete(&owner, first).outcome == SWAPZ_CREDIT_UNPROVEN);
	CHECK(fixture.proofs == 3 && fixture.settlements == 2 && fixture.transfers == 1);
	CHECK(swapz_credit_shutdown(&owner));
	refuse(&owner, &fixture, fixture.source, 7);
	CHECK(!swapz_credit_start(&owner, 12, (struct swapz_credit_authority) { inspect, prove, settle }, &fixture));
}

static void slots_and_generation(void)
{
	struct swapz_credit_owner owner = { 0 };
	struct fixture fixture = fresh();
	struct swapz_credit_token tokens[SWAPZ_RECLAIM_SLOTS], replacement;
	swapz_u32 index;

	start(&owner, &fixture);
	for (index = 0; index < SWAPZ_RECLAIM_SLOTS; ++index)
		tokens[index] = reserve(&owner, &fixture, index + 1U, 1);
	fixture.source = source(99, 1);
	refuse(&owner, &fixture, fixture.source, 7);
	cancel(&owner, tokens[0], source(1, 1));
	replacement = reserve(&owner, &fixture, 99, 1);
	CHECK(replacement.slot == tokens[0].slot && replacement.generation != tokens[0].generation);
	CHECK(!swapz_credit_issue(&owner, tokens[0]));
	cancel(&owner, replacement, source(99, 1));
	for (index = 1; index < SWAPZ_RECLAIM_SLOTS; ++index)
		cancel(&owner, tokens[index], source(index + 1U, 1));
	owner.last_generation = UINT64_MAX - 1U;
	replacement = reserve(&owner, &fixture, 99, 1);
	CHECK(replacement.generation == UINT64_MAX);
	CHECK(swapz_credit_issue(&owner, replacement));
	fixture.expected = replacement;
	fixture.receipt = (struct swapz_credit_receipt) { SWAPZ_CREDIT_ABORTED, 0, 1 };
	CHECK(swapz_credit_complete(&owner, replacement).outcome == SWAPZ_CREDIT_ABORTED);
	refuse(&owner, &fixture, fixture.source, 7);
	CHECK(swapz_credit_shutdown(&owner));
}

/* The proof and the transfer are separate. Malformed telemetry after a
 * successful transfer cannot resurrect an already consumed/returned pin.
 * Invalid proof and failed transfers must retain every charge instead.
 */
static void settlement_replay(void)
{
	const enum swapz_credit_settlement outcomes[] = {
		SWAPZ_CREDIT_COMMITTED, SWAPZ_CREDIT_ABORTED,
	};

	for (swapz_u32 outcome_index = 0; outcome_index < 2U; ++outcome_index) {
		for (swapz_u8 valid = 0; valid < 3U; ++valid) {
			for (swapz_u64 bytes = 0; bytes < 2U; ++bytes) {
				struct swapz_credit_owner owner = { 0 };
				struct fixture fixture = fresh();
				struct swapz_credit_token token, replacement;
				struct swapz_credit_receipt receipt;
				const enum swapz_credit_settlement outcome = outcomes[outcome_index];
				const int committed = outcome == SWAPZ_CREDIT_COMMITTED;
				const int observation_valid = valid == 1U && (committed || !bytes);

				start(&owner, &fixture);
				fixture.live.free_storage_blocks = 2;
				token = reserve(&owner, &fixture, 1, 1);
				CHECK(swapz_credit_issue(&owner, token));
				fixture.expected = token;
				fixture.receipt = (struct swapz_credit_receipt) {
					(enum swapz_credit_settlement)99, bytes, valid,
				};
				CHECK(swapz_credit_complete(&owner, token).outcome == SWAPZ_CREDIT_UNPROVEN);
				CHECK(fixture.proofs == 1 && !fixture.settlements && !fixture.transfers);
				CHECK(owner.slots[token.slot].state == SWAPZ_CREDIT_QUARANTINED);
				fixture.receipt.outcome = outcome;
				fixture.settle_ok = 2;
				CHECK(swapz_credit_complete(&owner, token).outcome == SWAPZ_CREDIT_UNPROVEN);
				CHECK(fixture.proofs == 2 && fixture.settlements == 1 && !fixture.transfers);
				CHECK(owner.slots[token.slot].state == SWAPZ_CREDIT_QUARANTINED);
				CHECK(owner.slots[token.slot].pins == 100 && owner.slots[token.slot].blocks == 1);
				CHECK(fixture.live.free_storage_blocks == 2);
				fixture.source = source(2, 1);
				refuse(&owner, &fixture, fixture.source, 7);
				fixture.source = source(1, 1);
				fixture.settle_ok = 1;
				receipt = swapz_credit_complete(&owner, token);
				CHECK(receipt.outcome == outcome);
				CHECK(receipt.actual_release_valid == observation_valid);
				CHECK(receipt.actual_release_bytes == (observation_valid ? bytes : 0U));
				CHECK(owner.slots[token.slot].state == SWAPZ_CREDIT_FREE);
				CHECK(fixture.transfers == 1 && fixture.proofs == 3 && fixture.settlements == 2);
				CHECK(fixture.pins_consumed == (committed ? 1U : 0U));
				CHECK(fixture.pins_returned == (committed ? 0U : 1U));
				CHECK(fixture.live.free_storage_blocks == (committed ? 1U : 2U));
				CHECK(swapz_credit_complete(&owner, token).outcome == SWAPZ_CREDIT_UNPROVEN);
				CHECK(fixture.transfers == 1 && fixture.proofs == 3 && fixture.settlements == 2);
				fixture.source = source(2, 1);
				if (committed) {
					/* The retired slot's storage now belongs to external accounting. */
					refuse(&owner, &fixture, fixture.source, 7);
				} else {
					replacement = reserve(&owner, &fixture, 2, 1);
					CHECK(replacement.slot == token.slot && replacement.generation != token.generation);
					CHECK(swapz_credit_complete(&owner, token).outcome == SWAPZ_CREDIT_UNPROVEN);
					cancel(&owner, replacement, source(2, 1));
				}
				CHECK(fixture.transfers == 1 && fixture.proofs == 3 && fixture.settlements == 2);
				CHECK(swapz_credit_shutdown(&owner));
			}
		}
	}
}

static void refuse_batch(struct swapz_credit_owner *owner, struct fixture *fixture,
		const struct swapz_reclaim_snapshot *snapshots,
		const struct swapz_credit_source *sources, swapz_u64 count,
		swapz_u64 epoch, swapz_u8 allowed, unsigned int inspections)
{
	unsigned char before[sizeof(*owner)];
	struct swapz_credit_batch_reservation reservation = { { 99, 99, 99 }, 99 };
	unsigned char reservation_before[sizeof(reservation)];
	unsigned int prior_inspections = fixture->inspections;
	unsigned int prior_proofs = fixture->proofs;
	unsigned int prior_settlements = fixture->settlements;
	unsigned int prior_transfers = fixture->transfers;
	unsigned int prior_consumed = fixture->pins_consumed;
	unsigned int prior_returned = fixture->pins_returned;

	memcpy(before, owner, sizeof(before));
	memcpy(reservation_before, &reservation, sizeof(reservation_before));
	CHECK(!swapz_credit_reserve_batch(owner, snapshots, sources, count, epoch, allowed, &reservation));
	CHECK(!memcmp(before, owner, sizeof(before)));
	CHECK(!memcmp(reservation_before, &reservation, sizeof(reservation_before)) &&
	      reservation.token.owner == 99 && reservation.token.generation == 99 &&
	      reservation.token.slot == 99 && reservation.index == 99);
	CHECK(fixture->inspections - prior_inspections == inspections);
	CHECK(fixture->proofs == prior_proofs && fixture->settlements == prior_settlements &&
	      fixture->transfers == prior_transfers && fixture->pins_consumed == prior_consumed &&
	      fixture->pins_returned == prior_returned);
}

static struct swapz_credit_batch_reservation reserve_batch(
		struct swapz_credit_owner *owner, struct fixture *fixture,
		const struct swapz_reclaim_snapshot *snapshots,
		const struct swapz_credit_source *sources, swapz_u64 count,
		swapz_u32 selected_index, swapz_u64 gain)
{
	struct swapz_credit_batch_reservation reservation = { 0 };
	unsigned int inspections = fixture->inspections;
	swapz_u64 generation = owner->last_generation;
	unsigned int occupied_before = 0, occupied_after = 0;
	unsigned char snapshot_before[SWAPZ_RECLAIM_BATCH_MAX * sizeof(*snapshots)];
	unsigned char source_before[SWAPZ_RECLAIM_BATCH_MAX * sizeof(*sources)];
	size_t snapshot_bytes = (size_t)count * sizeof(*snapshots);
	size_t source_bytes = (size_t)count * sizeof(*sources);

	CHECK(count <= SWAPZ_RECLAIM_BATCH_MAX);
	memcpy(snapshot_before, snapshots, snapshot_bytes);
	memcpy(source_before, sources, source_bytes);
	for (swapz_u32 index = 0; index < SWAPZ_RECLAIM_SLOTS; ++index)
		occupied_before += owner->slots[index].state != SWAPZ_CREDIT_FREE;
	CHECK(swapz_credit_reserve_batch(owner, snapshots, sources, count, 7, 1, &reservation));
	CHECK(reservation.index == selected_index);
	CHECK(reservation.token.owner == 11 && reservation.token.generation == generation + 1U &&
	      reservation.token.slot < SWAPZ_RECLAIM_SLOTS);
	CHECK(owner->last_generation == generation + 1U);
	CHECK(fixture->inspections == inspections + 1U);
	CHECK(swapz_credit_same_source(fixture->inspected, sources[selected_index]));
	CHECK(swapz_credit_same_source(owner->slots[reservation.token.slot].source, sources[selected_index]));
	CHECK(owner->slots[reservation.token.slot].state == SWAPZ_CREDIT_RESERVED);
	CHECK(owner->slots[reservation.token.slot].estimated_gain == gain);
	for (swapz_u32 index = 0; index < SWAPZ_RECLAIM_SLOTS; ++index)
		occupied_after += owner->slots[index].state != SWAPZ_CREDIT_FREE;
	CHECK(occupied_after == occupied_before + 1U);
	CHECK(!memcmp(snapshot_before, snapshots, snapshot_bytes));
	CHECK(!memcmp(source_before, sources, source_bytes));
	return reservation;
}

static void batch_revalidation(void)
{
	struct swapz_credit_owner owner = { 0 };
	struct fixture fixture = fresh();
	struct swapz_reclaim_snapshot snapshots[2] = { fixture.live, fixture.live };
	struct swapz_credit_source sources[2] = { source(1, 1), source(2, 2) };
	struct swapz_credit_batch_reservation reservation;
	struct swapz_reclaim_snapshot baseline;

	start(&owner, &fixture);
	snapshots[1].eligibility = SWAPZ_RECLAIM_ELIGIBLE_SHMEM;
	snapshots[1].cost.released_bytes = 300;
	fixture.live = snapshots[1];
	fixture.source = sources[1];
	refuse_batch(&owner, &fixture, NULL, sources, 2, 7, 1, 0);
	refuse_batch(&owner, &fixture, snapshots, NULL, 2, 7, 1, 0);
	refuse_batch(&owner, &fixture, snapshots, sources, 0, 7, 1, 0);
	refuse_batch(&owner, &fixture, snapshots, sources, UINT64_MAX, 7, 1, 0);
	refuse_batch(&owner, &fixture, snapshots, sources, SWAPZ_RECLAIM_BATCH_MAX + 1U, 7, 1, 0);
	refuse_batch(&owner, &fixture, snapshots, sources, 2, 0, 1, 0);
	refuse_batch(&owner, &fixture, snapshots, sources, 2, 7, 0, 0);
	refuse_batch(&owner, &fixture, snapshots, sources, 2, 7, 2, 0);
	CHECK(!swapz_credit_reserve_batch(&owner, snapshots, sources, 2, 7, 1, NULL));
	CHECK(!fixture.inspections);
	snapshots[1].candidate_epoch = 6;
	refuse_batch(&owner, &fixture, snapshots, sources, 2, 7, 1, 0);
	snapshots[1].candidate_epoch = 7;
	snapshots[1].global_limit++;
	refuse_batch(&owner, &fixture, snapshots, sources, 2, 7, 1, 0);
	snapshots[1].global_limit--;
	fixture.inspect_ok = 0;
	refuse_batch(&owner, &fixture, snapshots, sources, 2, 7, 1, 1);
	fixture.inspect_ok = 2;
	refuse_batch(&owner, &fixture, snapshots, sources, 2, 7, 1, 1);
	fixture.inspect_ok = 1;
#define SOURCE_CHANGE(field) do { ++fixture.source.field; \
	refuse_batch(&owner, &fixture, snapshots, sources, 2, 7, 1, 1); \
	CHECK(swapz_credit_same_source(fixture.inspected, sources[1])); \
	fixture.source = sources[1]; } while (0)
	SOURCE_CHANGE(identity);
	SOURCE_CHANGE(generation);
	SOURCE_CHANGE(memcg);
	SOURCE_CHANGE(pin_lease);
#undef SOURCE_CHANGE
	baseline = fixture.live;
#define LIVE_CHANGE(field, value) do { fixture.live.field = (value); \
	refuse_batch(&owner, &fixture, snapshots, sources, 2, 7, 1, 1); \
	fixture.live = baseline; } while (0)
	LIVE_CHANGE(epoch, 8);
	LIVE_CHANGE(candidate_epoch, 8);
	LIVE_CHANGE(recency_epoch, 8);
	LIVE_CHANGE(memcg_epoch, 8);
	LIVE_CHANGE(facts_valid, 0);
	LIVE_CHANGE(mm_selected, 0);
	LIVE_CHANGE(source_live, 0);
	LIVE_CHANGE(eligibility, SWAPZ_RECLAIM_EXCLUDED);
	LIVE_CHANGE(recency, SWAPZ_RECLAIM_REFERENCED);
	LIVE_CHANGE(feedback.pressure, 799);
	LIVE_CHANGE(feedback.refault, 800);
	LIVE_CHANGE(feedback.congestion, 800);
	LIVE_CHANGE(foreground_read_pending, 1);
	/* Even capacity changes that still permit positive fresh advice require
	 * a new selection; the old batch is not a transferable credit token. */
	LIVE_CHANGE(global_used, 1);
	LIVE_CHANGE(global_limit, 35);
	LIVE_CHANGE(ordinary_reserve, 2);
	LIVE_CHANGE(read_reserve, 2);
	LIVE_CHANGE(memcg_limit, 31);
	LIVE_CHANGE(memcg_fair_limit, 2);
	LIVE_CHANGE(peer_memcg_waiting, 1);
	LIVE_CHANGE(staging.used_bytes, 1);
	LIVE_CHANGE(staging.limit_bytes, 3199);
	LIVE_CHANGE(workspace.used_bytes, 1);
	LIVE_CHANGE(workspace.limit_bytes, 3199);
	LIVE_CHANGE(pins.used_bytes, 1);
	LIVE_CHANGE(pins.limit_bytes, 3199);
	LIVE_CHANGE(gc_debt.used_bytes, 1);
	LIVE_CHANGE(gc_debt.limit_bytes, 3199);
	LIVE_CHANGE(free_storage_blocks, 32);
	LIVE_CHANGE(storage_reserve_blocks, 2);
	LIVE_CHANGE(payload_bytes, 99);
	LIVE_CHANGE(extent_blocks, 2);
	LIVE_CHANGE(staging_request_bytes, 101);
	LIVE_CHANGE(workspace_request_bytes, 101);
	LIVE_CHANGE(pin_bytes, 101);
	LIVE_CHANGE(additional_gc_debt_bytes, 101);
	LIVE_CHANGE(cost.released_bytes, 20);
	LIVE_CHANGE(cost.released_bytes, 19);
	LIVE_CHANGE(cost.released_bytes, 301);
	LIVE_CHANGE(cost.descriptor_bytes, UINT64_MAX);
	fixture.live.cost.mapping_bytes = 1;
	fixture.live.cost.descriptor_bytes = UINT64_MAX;
	refuse_batch(&owner, &fixture, snapshots, sources, 2, 7, 1, 1);
	fixture.live = baseline;
#undef LIVE_CHANGE
	CHECK(swapz_credit_demand(&owner, 0, 1));
	refuse_batch(&owner, &fixture, snapshots, sources, 2, 7, 1, 1);
	CHECK(swapz_credit_demand(&owner, 0, 0));
	reservation = reserve_batch(&owner, &fixture, snapshots, sources, 2, 1, 280);
	refuse_batch(&owner, &fixture, snapshots, sources, 2, 7, 1, 0);
	cancel(&owner, reservation.token, sources[1]);
	/* Native order wins a tie; hot or excluded shmem cannot win. */
	snapshots[1].cost.released_bytes = 200;
	fixture.source = sources[0]; fixture.live = snapshots[0];
	reservation = reserve_batch(&owner, &fixture, snapshots, sources, 2, 0, 180);
	cancel(&owner, reservation.token, sources[0]);
	snapshots[1].cost.released_bytes = 300;
	snapshots[1].recency = SWAPZ_RECLAIM_REFERENCED;
	reservation = reserve_batch(&owner, &fixture, snapshots, sources, 2, 0, 180);
	cancel(&owner, reservation.token, sources[0]);
	snapshots[1].recency = SWAPZ_RECLAIM_COLD;
	snapshots[1].eligibility = SWAPZ_RECLAIM_EXCLUDED;
	reservation = reserve_batch(&owner, &fixture, snapshots, sources, 2, 0, 180);
	cancel(&owner, reservation.token, sources[0]);
	owner.last_generation = UINT64_MAX;
	refuse_batch(&owner, &fixture, snapshots, sources, 2, 7, 1, 0);
	CHECK(swapz_credit_shutdown(&owner));
	refuse_batch(&owner, &fixture, snapshots, sources, 2, 7, 1, 0);
}

static void batch_debt_and_settlement(void)
{
	struct swapz_credit_owner owner = { 0 };
	struct fixture fixture = fresh();
	/* Large contiguous arrays belong to the caller, not the kernel stack. */
	static struct swapz_reclaim_snapshot snapshots[SWAPZ_RECLAIM_BATCH_MAX];
	static struct swapz_credit_source sources[SWAPZ_RECLAIM_BATCH_MAX];
	struct swapz_credit_token tokens[SWAPZ_RECLAIM_SLOTS - 1U];
	struct swapz_credit_batch_reservation reservation;
	struct swapz_credit_receipt receipt;
	struct swapz_reclaim_snapshot effective;

	start(&owner, &fixture);
	for (swapz_u32 index = 0; index < SWAPZ_RECLAIM_SLOTS - 1U; ++index)
		tokens[index] = reserve(&owner, &fixture, index + 1U, 1);
	/* The snapshot seen at ranking already includes all 31 charges. The
	 * authoritative inspect returns external usage; reserve adds debt once. */
	effective = fixture.live;
	effective.global_used = SWAPZ_RECLAIM_SLOTS - 1U;
	effective.staging.used_bytes = 3100;
	effective.workspace.used_bytes = 3100;
	effective.pins.used_bytes = 3100;
	effective.gc_debt.used_bytes = 3100;
	effective.free_storage_blocks = 2;
	for (swapz_u32 index = 0; index < SWAPZ_RECLAIM_BATCH_MAX; ++index) {
		snapshots[index] = effective;
		sources[index] = source(index + 100U, 2);
	}
	snapshots[SWAPZ_RECLAIM_BATCH_MAX - 1U].cost.released_bytes++;
	fixture.source = sources[SWAPZ_RECLAIM_BATCH_MAX - 1U];
	fixture.live.cost.released_bytes++;
	/* Highest gain is at the end of the full batch. No retry on alias or
	 * late overflow, even though the remaining entries have positive gain.
	 * Held aliases now refuse before inspecting; live overflow still inspects. */
	fixture.source.identity = 1;
	sources[SWAPZ_RECLAIM_BATCH_MAX - 1U].identity = 1;
	refuse_batch(&owner, &fixture, snapshots, sources, SWAPZ_RECLAIM_BATCH_MAX, 7, 1, 0);
	fixture.source = source(131, 2);
	sources[SWAPZ_RECLAIM_BATCH_MAX - 1U] = fixture.source;
	fixture.source.pin_lease = 1;
	sources[SWAPZ_RECLAIM_BATCH_MAX - 1U].pin_lease = 1;
	refuse_batch(&owner, &fixture, snapshots, sources, SWAPZ_RECLAIM_BATCH_MAX, 7, 1, 0);
	fixture.source = source(131, 2);
	sources[SWAPZ_RECLAIM_BATCH_MAX - 1U] = fixture.source;
	fixture.live.staging.used_bytes = UINT64_MAX;
	refuse_batch(&owner, &fixture, snapshots, sources, SWAPZ_RECLAIM_BATCH_MAX, 7, 1, 1);
	fixture.live.staging.used_bytes = 0;
	reservation = reserve_batch(&owner, &fixture, snapshots, sources, SWAPZ_RECLAIM_BATCH_MAX,
		SWAPZ_RECLAIM_BATCH_MAX - 1U, 181);
	CHECK(reservation.token.slot == SWAPZ_RECLAIM_SLOTS - 1U);
	CHECK(!fixture.transfers && !fixture.pins_consumed && !fixture.proofs);
	CHECK(swapz_credit_issue(&owner, reservation.token));
	fixture.expected = reservation.token;
	CHECK(swapz_credit_complete(&owner, reservation.token).outcome == SWAPZ_CREDIT_UNPROVEN);
	CHECK(owner.slots[reservation.token.slot].state == SWAPZ_CREDIT_QUARANTINED);
	CHECK(owner.slots[reservation.token.slot].staging == 100 &&
	      owner.slots[reservation.token.slot].workspace == 100 &&
	      owner.slots[reservation.token.slot].pins == 100 &&
	      owner.slots[reservation.token.slot].gc_debt == 100 &&
	      owner.slots[reservation.token.slot].blocks == 1);
	fixture.source = source(150, 2);
	sources[SWAPZ_RECLAIM_BATCH_MAX - 1U] = fixture.source;
	refuse_batch(&owner, &fixture, snapshots, sources, SWAPZ_RECLAIM_BATCH_MAX, 7, 1, 1);
	CHECK(!swapz_credit_shutdown(&owner));
	refuse_batch(&owner, &fixture, snapshots, sources, SWAPZ_RECLAIM_BATCH_MAX, 7, 1, 0);
	for (swapz_u32 index = 0; index < SWAPZ_RECLAIM_SLOTS - 1U; ++index)
		cancel(&owner, tokens[index], source(index + 1U, 1));
	CHECK(!swapz_credit_shutdown(&owner));
	fixture.source = source(131, 2);
	fixture.receipt = (struct swapz_credit_receipt) { SWAPZ_CREDIT_COMMITTED, 181, 2 };
	receipt = swapz_credit_complete(&owner, reservation.token);
	CHECK(receipt.outcome == SWAPZ_CREDIT_COMMITTED && !receipt.actual_release_valid &&
	      !receipt.actual_release_bytes);
	CHECK(fixture.transfers == 1 && fixture.pins_consumed == 1 && fixture.settlements == 1);
	CHECK(swapz_credit_complete(&owner, reservation.token).outcome == SWAPZ_CREDIT_UNPROVEN);
	CHECK(fixture.transfers == 1 && fixture.pins_consumed == 1 && fixture.settlements == 1);
	CHECK(swapz_credit_shutdown(&owner));
}

static void batch_peer_fairness(void)
{
	struct swapz_credit_owner owner = { 0 };
	struct fixture fixture = fresh();
	struct swapz_reclaim_snapshot snapshots[2];
	struct swapz_credit_source sources[2] = { source(2, 1), source(3, 2) };
	struct swapz_credit_token outstanding;
	struct swapz_credit_batch_reservation reservation;

	start(&owner, &fixture);
	outstanding = reserve(&owner, &fixture, 1, 1);
	snapshots[0] = fixture.live;
	snapshots[0].global_used = 1;
	snapshots[0].memcg_used = 1;
	snapshots[0].staging.used_bytes = 100;
	snapshots[0].workspace.used_bytes = 100;
	snapshots[0].pins.used_bytes = 100;
	snapshots[0].gc_debt.used_bytes = 100;
	snapshots[0].free_storage_blocks--;
	snapshots[1] = snapshots[0];
	snapshots[1].memcg_used = 0;
	snapshots[0].cost.released_bytes = 300;
	fixture.source = sources[0];
	fixture.live.cost.released_bytes = 300;
	CHECK(swapz_credit_demand(&owner, 0, 2));
	/* The old winner has now exhausted its fair share. Do not silently
	 * retry the other group, even though that group can still admit. */
	refuse_batch(&owner, &fixture, snapshots, sources, 2, 7, 1, 1);
	snapshots[0].peer_memcg_waiting = 1;
	fixture.source = sources[1];
	fixture.live.cost.released_bytes = 200;
	reservation = reserve_batch(&owner, &fixture, snapshots, sources, 2, 1, 180);
	cancel(&owner, reservation.token, sources[1]);
	/* With the same global usage, a stale memcg charge still refuses even
	 * when both the old and the fresh group counts permit admission. */
	CHECK(swapz_credit_demand(&owner, 0, 0));
	snapshots[0].peer_memcg_waiting = 0;
	snapshots[0].memcg_used = 0;
	fixture.source = sources[0]; fixture.live.cost.released_bytes = 300;
	refuse_batch(&owner, &fixture, snapshots, sources, 2, 7, 1, 1);
	cancel(&owner, outstanding, source(1, 1));
	CHECK(swapz_credit_shutdown(&owner));
}

/* Caller-owned maximum arrays deliberately stay out of the fixture stack. */
static struct capture_entry capture_entries[SWAPZ_RECLAIM_BATCH_MAX];
static struct swapz_credit_source capture_sources[SWAPZ_RECLAIM_BATCH_MAX];
static struct swapz_reclaim_snapshot capture_snapshots[SWAPZ_RECLAIM_BATCH_MAX];

static void prepare_capture(struct fixture *fixture, swapz_u32 count)
{
	fixture->capture_entries = capture_entries;
	fixture->capture_count = count;
	for (swapz_u32 index = 0; index < count; ++index) {
		/* Reverse identities/pins stress bounded insertion; repeated memcgs
		 * retain their native order and share only the group's debt. */
		capture_sources[index] = source(200U + count - index, index % 2U + 1U);
		capture_entries[index] = (struct capture_entry) {
			.requested = capture_sources[index], .live = capture_sources[index],
			.snapshot = fixture->live, .inspect_ok = 1,
		};
		if (index % 2U)
			capture_entries[index].snapshot.eligibility = SWAPZ_RECLAIM_ELIGIBLE_SHMEM;
	}
}

static void capture_refused(struct swapz_credit_owner *owner, struct fixture *fixture,
		swapz_u32 count, swapz_u64 epoch, unsigned int expected_inspections)
{
	unsigned char before[sizeof(*owner)];
	struct swapz_credit_source sources_before[SWAPZ_RECLAIM_BATCH_MAX];
	unsigned int inspections = fixture->inspections, proofs = fixture->proofs;
	unsigned int settlements = fixture->settlements, transfers = fixture->transfers;
	unsigned int consumed = fixture->pins_consumed, returned = fixture->pins_returned;

	memcpy(before, owner, sizeof(before));
	memcpy(sources_before, capture_sources, sizeof(sources_before));
	for (swapz_u32 index = 0; index < count; ++index)
		capture_snapshots[index] = fixture->live;
	CHECK(!swapz_credit_capture_batch(owner, capture_sources, count, epoch, capture_snapshots));
	CHECK(!memcmp(before, owner, sizeof(before)));
	CHECK(!memcmp(sources_before, capture_sources, sizeof(sources_before)));
	CHECK(fixture->inspections - inspections == expected_inspections);
	CHECK(fixture->proofs == proofs && fixture->settlements == settlements &&
	      fixture->transfers == transfers && fixture->pins_consumed == consumed &&
	      fixture->pins_returned == returned);
	for (swapz_u32 index = 0; index < count; ++index)
		CHECK(capture_snapshots[index].epoch == 0);
	CHECK(swapz_reclaim_choose_batch(capture_snapshots, count, 7, 1).status ==
	      SWAPZ_RECLAIM_BATCH_STALE);
}

static void capture_success(struct swapz_credit_owner *owner, struct fixture *fixture,
		swapz_u32 count)
{
	unsigned char before[sizeof(*owner)];
	struct swapz_credit_source sources_before[SWAPZ_RECLAIM_BATCH_MAX];
	unsigned int inspections = fixture->inspections, proofs = fixture->proofs;
	unsigned int settlements = fixture->settlements, transfers = fixture->transfers;
	unsigned int consumed = fixture->pins_consumed, returned = fixture->pins_returned;

	memcpy(before, owner, sizeof(before));
	memcpy(sources_before, capture_sources, sizeof(sources_before));
	CHECK(swapz_credit_capture_batch(owner, capture_sources, count, 7, capture_snapshots) == count);
	CHECK(!memcmp(before, owner, sizeof(before)));
	CHECK(!memcmp(sources_before, capture_sources, sizeof(sources_before)));
	CHECK(fixture->inspections - inspections == count);
	CHECK(fixture->proofs == proofs && fixture->settlements == settlements &&
	      fixture->transfers == transfers && fixture->pins_consumed == consumed &&
	      fixture->pins_returned == returned);
	for (swapz_u32 index = 0; index < count; ++index) {
		CHECK(capture_snapshots[index].epoch == 7);
		CHECK(capture_snapshots[index].eligibility == capture_entries[index].snapshot.eligibility);
		CHECK(capture_snapshots[index].cost.released_bytes == capture_entries[index].snapshot.cost.released_bytes);
	}
}

static void capture_validation(void)
{
	struct swapz_credit_owner owner = { 0 };
	struct fixture fixture = fresh();
	struct capture_entry baseline;
	struct swapz_credit_source original;
	struct swapz_credit_batch_reservation reservation;
	struct swapz_reclaim_batch_advice advice;

	start(&owner, &fixture);
	prepare_capture(&fixture, 3);
	CHECK(!swapz_credit_capture_batch(&owner, NULL, 3, 7, capture_snapshots));
	CHECK(!swapz_credit_capture_batch(&owner, capture_sources, 3, 7, NULL));
	CHECK(!swapz_credit_capture_batch(&owner, capture_sources, 0, 7, capture_snapshots));
	CHECK(!swapz_credit_capture_batch(&owner, capture_sources, UINT64_MAX, 7, capture_snapshots));
	CHECK(!swapz_credit_capture_batch(&owner, capture_sources, SWAPZ_RECLAIM_BATCH_MAX + 1U, 7, capture_snapshots));
	CHECK(!fixture.inspections);
	CHECK(!swapz_credit_capture_batch(NULL, capture_sources, 3, 7, capture_snapshots));
	for (swapz_u32 index = 0; index < 3; ++index)
		CHECK(capture_snapshots[index].epoch == 0);
	owner.last_generation = UINT64_MAX;
	capture_refused(&owner, &fixture, 3, 7, 0);
	owner.last_generation = 0;
	capture_refused(&owner, &fixture, 3, 0, 0);
	capture_refused(&owner, &fixture, 3, 8, 1);
	original = capture_sources[2];
#define BAD_SOURCE(field, value) do { capture_sources[2].field = (value); \
	capture_refused(&owner, &fixture, 3, 7, 0); capture_sources[2] = original; } while (0)
	BAD_SOURCE(identity, 0);
	BAD_SOURCE(generation, 0);
	BAD_SOURCE(memcg, 0);
	BAD_SOURCE(pin_lease, 0);
	BAD_SOURCE(identity, capture_sources[0].identity);
	BAD_SOURCE(pin_lease, capture_sources[1].pin_lease);
#undef BAD_SOURCE
	baseline = capture_entries[2];
#define BAD_ENTRY(field, value, inspected) do { capture_entries[2].field = (value); \
	capture_refused(&owner, &fixture, 3, 7, (inspected)); capture_entries[2] = baseline; } while (0)
	BAD_ENTRY(inspect_ok, 0, 3);
	BAD_ENTRY(inspect_ok, 2, 3);
	BAD_ENTRY(live.identity, 999, 3);
	BAD_ENTRY(live.generation, 2, 3);
	BAD_ENTRY(live.memcg, 2, 3);
	BAD_ENTRY(live.pin_lease, 999, 3);
	BAD_ENTRY(snapshot.epoch, 6, 3);
	BAD_ENTRY(snapshot.candidate_epoch, 6, 3);
	BAD_ENTRY(snapshot.recency_epoch, 6, 3);
	BAD_ENTRY(snapshot.memcg_epoch, 6, 3);
	BAD_ENTRY(snapshot.global_used, 1, 3);
	BAD_ENTRY(snapshot.global_limit, 35, 3);
	BAD_ENTRY(snapshot.ordinary_reserve, 2, 3);
	BAD_ENTRY(snapshot.read_reserve, 2, 3);
	BAD_ENTRY(snapshot.foreground_read_pending, 1, 3);
	BAD_ENTRY(snapshot.staging.used_bytes, 1, 3);
	BAD_ENTRY(snapshot.workspace.limit_bytes, 3199, 3);
	BAD_ENTRY(snapshot.pins.used_bytes, 1, 3);
	BAD_ENTRY(snapshot.gc_debt.limit_bytes, 3199, 3);
	BAD_ENTRY(snapshot.free_storage_blocks, 32, 3);
	BAD_ENTRY(snapshot.storage_reserve_blocks, 2, 3);
	BAD_ENTRY(snapshot.feedback.pressure, 901, 3);
	BAD_ENTRY(snapshot.feedback.pressure_enter, 801, 3);
	BAD_ENTRY(snapshot.feedback.pressure_active, 1, 3);
	BAD_ENTRY(snapshot.feedback.congestion, 1, 3);
	BAD_ENTRY(snapshot.feedback.congestion_blocked, 1, 3);
	BAD_ENTRY(snapshot.memcg_used, 1, 3);
	BAD_ENTRY(snapshot.memcg_limit, 31, 3);
	BAD_ENTRY(snapshot.memcg_fair_limit, 2, 3);
	BAD_ENTRY(snapshot.peer_memcg_waiting, 1, 3);
	BAD_ENTRY(snapshot.peer_memcg_waiting, 2, 3);
	BAD_ENTRY(snapshot.mm_selected, 0, 3);
	BAD_ENTRY(snapshot.source_live, 0, 3);
	BAD_ENTRY(snapshot.profile_valid, 0, 3);
	BAD_ENTRY(snapshot.eligibility, SWAPZ_RECLAIM_EXCLUDED, 3);
	BAD_ENTRY(snapshot.recency, SWAPZ_RECLAIM_REFERENCED, 3);
	BAD_ENTRY(snapshot.facts_valid, 0, 3);
	BAD_ENTRY(snapshot.feedback_valid, 0, 3);
	BAD_ENTRY(snapshot.budgets_valid, 0, 3);
	BAD_ENTRY(snapshot.release_valid, 0, 3);
	BAD_ENTRY(snapshot.costs_valid, 0, 3);
	BAD_ENTRY(snapshot.feedback.refault, 800, 3);
	BAD_ENTRY(snapshot.logical_bytes, 0, 3);
	BAD_ENTRY(snapshot.cost.mapping_bytes, UINT64_MAX, 3);
#undef BAD_ENTRY
	/* Even coherent blocked global feedback/read facts are not capturable. */
#define BLOCK_ALL(field, value, reset) do { \
	for (swapz_u32 index = 0; index < 3; ++index) capture_entries[index].snapshot.field = (value); \
	capture_refused(&owner, &fixture, 3, 7, 3); \
	for (swapz_u32 index = 0; index < 3; ++index) capture_entries[index].snapshot.field = (reset); \
} while (0)
	BLOCK_ALL(feedback.pressure, 799, 900);
	BLOCK_ALL(feedback.congestion, 800, 0);
	BLOCK_ALL(foreground_read_pending, 1, 0);
#undef BLOCK_ALL
	/* A coherent candidate with no gain may be captured but cannot win. */
	capture_entries[0].snapshot.cost.released_bytes = 20;
	capture_entries[1].snapshot.cost.released_bytes = 19;
	capture_entries[2].snapshot.cost.released_bytes = 0;
	capture_success(&owner, &fixture, 3);
	CHECK(swapz_reclaim_choose_batch(capture_snapshots, 3, 7, 1).status == SWAPZ_RECLAIM_BATCH_NO_GAIN);
	capture_entries[0].snapshot.cost.released_bytes = 200;
	capture_entries[2].snapshot.cost.released_bytes = 200;
	capture_entries[1].snapshot.cost.released_bytes = 300;
	capture_success(&owner, &fixture, 3);
	advice = swapz_reclaim_choose_batch(capture_snapshots, 3, 7, 1);
	CHECK(advice.status == SWAPZ_RECLAIM_BATCH_SELECTED && advice.index == 1 && advice.net_gain_bytes == 280);
	/* Even still-positive feedback changes invalidate prior advice. */
	capture_entries[1].snapshot.feedback.refault = 1;
	refuse_batch(&owner, &fixture, capture_snapshots, capture_sources, 3, 7, 1, 1);
	capture_entries[1].snapshot.feedback.refault = 0;
	capture_entries[1].snapshot.eligibility = SWAPZ_RECLAIM_ELIGIBLE_ANON;
	refuse_batch(&owner, &fixture, capture_snapshots, capture_sources, 3, 7, 1, 1);
	capture_entries[1].snapshot.eligibility = SWAPZ_RECLAIM_ELIGIBLE_SHMEM;
	capture_entries[1].snapshot.feedback.congestion = 1;
	refuse_batch(&owner, &fixture, capture_snapshots, capture_sources, 3, 7, 1, 1);
	capture_entries[1].snapshot.feedback.congestion = 0;
	/* Also protect legacy paired-array admission from selected-source aliases. */
	original = capture_sources[2];
	capture_sources[2].pin_lease = capture_sources[1].pin_lease;
	refuse_batch(&owner, &fixture, capture_snapshots, capture_sources, 3, 7, 1, 0);
	capture_sources[2] = original;
	reservation = reserve_batch(&owner, &fixture, capture_snapshots, capture_sources, 3, 1, 280);
	cancel(&owner, reservation.token, capture_sources[1]);
	capture_success(&owner, &fixture, 1);
	reservation = reserve_batch(&owner, &fixture, capture_snapshots, capture_sources, 1, 0, 180);
	cancel(&owner, reservation.token, capture_sources[0]);
	CHECK(swapz_credit_shutdown(&owner));
	capture_refused(&owner, &fixture, 3, 7, 0);
}

static void capture_debt(void)
{
	struct swapz_credit_owner owner = { 0 };
	struct fixture fixture = fresh();
	struct swapz_credit_token tokens[SWAPZ_RECLAIM_SLOTS];
	struct swapz_credit_batch_reservation reservation;
	struct swapz_reclaim_batch_advice advice;
	struct capture_entry baseline;
	struct swapz_credit_source original;
	const swapz_u32 last = SWAPZ_RECLAIM_BATCH_MAX - 1U;

	start(&owner, &fixture);
	for (swapz_u32 index = 0; index < SWAPZ_RECLAIM_SLOTS - 1U; ++index)
		tokens[index] = reserve(&owner, &fixture, index + 1U, 1);
	fixture.source = source(1, 1);
	CHECK(swapz_credit_issue(&owner, tokens[0]));
	fixture.source = source(2, 1);
	CHECK(swapz_credit_issue(&owner, tokens[1]));
	fixture.expected = tokens[1];
	CHECK(swapz_credit_complete(&owner, tokens[1]).outcome == SWAPZ_CREDIT_UNPROVEN);
	CHECK(owner.slots[tokens[1].slot].state == SWAPZ_CREDIT_QUARANTINED);
	CHECK(swapz_credit_demand(&owner, 0, 2));
	prepare_capture(&fixture, SWAPZ_RECLAIM_BATCH_MAX);
	capture_entries[0].snapshot.cost.released_bytes = 500; /* fair-share refused */
	capture_entries[last].snapshot.cost.released_bytes = 300;
	capture_success(&owner, &fixture, SWAPZ_RECLAIM_BATCH_MAX);
	for (swapz_u32 index = 0; index <= last; ++index) {
		const struct swapz_reclaim_snapshot *snapshot = &capture_snapshots[index];

		CHECK(snapshot->global_used == 31 && snapshot->free_storage_blocks == 2);
		CHECK(snapshot->staging.used_bytes == 3100 && snapshot->workspace.used_bytes == 3100 &&
		      snapshot->pins.used_bytes == 3100 && snapshot->gc_debt.used_bytes == 3100);
		CHECK(snapshot->memcg_used == (index % 2U ? 0U : 31U));
		CHECK(snapshot->peer_memcg_waiting == (index % 2U ? 0U : 1U));
	}
	advice = swapz_reclaim_choose_batch(capture_snapshots, SWAPZ_RECLAIM_BATCH_MAX, 7, 1);
	CHECK(advice.status == SWAPZ_RECLAIM_BATCH_SELECTED && advice.index == last && advice.net_gain_bytes == 280);
	/* Unselected aliases with outstanding debt must invalidate capture. */
	original = capture_sources[0]; baseline = capture_entries[0];
	capture_sources[0].identity = 2;
	capture_entries[0].requested = capture_sources[0]; capture_entries[0].live = capture_sources[0];
	capture_refused(&owner, &fixture, SWAPZ_RECLAIM_BATCH_MAX, 7, SWAPZ_RECLAIM_BATCH_MAX);
	capture_sources[0] = original; capture_entries[0] = baseline;
	capture_sources[0].pin_lease = 1;
	capture_entries[0].requested = capture_sources[0]; capture_entries[0].live = capture_sources[0];
	capture_refused(&owner, &fixture, SWAPZ_RECLAIM_BATCH_MAX, 7, SWAPZ_RECLAIM_BATCH_MAX);
	capture_sources[0] = original; capture_entries[0] = baseline;
	/* Raw shared overflow even with coherent identical external facts. */
	for (swapz_u32 index = 0; index <= last; ++index)
		capture_entries[index].snapshot.staging.used_bytes = UINT64_MAX;
	capture_refused(&owner, &fixture, SWAPZ_RECLAIM_BATCH_MAX, 7, SWAPZ_RECLAIM_BATCH_MAX);
	for (swapz_u32 index = 0; index <= last; ++index)
		capture_entries[index].snapshot.staging.used_bytes = 0;
	/* Previously captured effective credits cannot be offered twice. */
	capture_success(&owner, &fixture, SWAPZ_RECLAIM_BATCH_MAX);
	reservation = reserve_batch(&owner, &fixture, capture_snapshots, capture_sources, SWAPZ_RECLAIM_BATCH_MAX, last, 280);
	tokens[31] = reservation.token;
	refuse_batch(&owner, &fixture, capture_snapshots, capture_sources, SWAPZ_RECLAIM_BATCH_MAX, 7, 1, 0);
	/* New distinct source against full ledger; no capture published. */
	capture_sources[last] = source(999, 2);
	capture_entries[last].requested = capture_sources[last]; capture_entries[last].live = capture_sources[last];
	capture_refused(&owner, &fixture, SWAPZ_RECLAIM_BATCH_MAX, 7, SWAPZ_RECLAIM_BATCH_MAX);
	cancel(&owner, tokens[31], source(201, 2));
	for (swapz_u32 index = 2; index < SWAPZ_RECLAIM_SLOTS - 1U; ++index)
		cancel(&owner, tokens[index], source(index + 1U, 1));
	fixture.capture_entries = NULL;
	fixture.source = source(1, 1); fixture.expected = tokens[0];
	fixture.receipt = (struct swapz_credit_receipt) { SWAPZ_CREDIT_ABORTED, 0, 1 };
	CHECK(swapz_credit_complete(&owner, tokens[0]).outcome == SWAPZ_CREDIT_ABORTED);
	fixture.source = source(2, 1); fixture.expected = tokens[1];
	CHECK(swapz_credit_complete(&owner, tokens[1]).outcome == SWAPZ_CREDIT_ABORTED);
	CHECK(fixture.transfers == 2 && fixture.pins_returned == 2 && !fixture.pins_consumed);
	CHECK(swapz_credit_shutdown(&owner));
}

/* Thirty-two distinct groups, nonzero external usage and sparse ledger
 * debt exercise lookup boundaries and exact addition, not just two groups. */
static void capture_group_bounds(void)
{
	struct swapz_credit_owner owner = { 0 };
	struct fixture fixture = fresh();
	struct swapz_credit_token tokens[3];
	struct swapz_credit_batch_reservation reservation;

	start(&owner, &fixture);
	tokens[0] = reserve(&owner, &fixture, 1, 32);
	tokens[1] = reserve(&owner, &fixture, 2, 16);
	tokens[2] = reserve(&owner, &fixture, 3, 1);
	fixture.live.global_used = 5;
	fixture.live.staging.used_bytes = 17;
	fixture.live.workspace.used_bytes = 23;
	fixture.live.pins.used_bytes = 29;
	fixture.live.gc_debt.used_bytes = 31;
	fixture.live.free_storage_blocks = 27;
	prepare_capture(&fixture, SWAPZ_RECLAIM_BATCH_MAX);
	for (swapz_u32 index = 0; index < SWAPZ_RECLAIM_BATCH_MAX; ++index) {
		capture_sources[index].memcg = SWAPZ_RECLAIM_BATCH_MAX - index;
		capture_entries[index].requested = capture_sources[index];
		capture_entries[index].live = capture_sources[index];
		capture_entries[index].snapshot.memcg_used = index == 0 ? 2U : 0U;
	}
	capture_entries[16].snapshot.cost.released_bytes = 400;
	capture_success(&owner, &fixture, SWAPZ_RECLAIM_BATCH_MAX);
	for (swapz_u32 index = 0; index < SWAPZ_RECLAIM_BATCH_MAX; ++index) {
		const struct swapz_reclaim_snapshot *snapshot = &capture_snapshots[index];
		swapz_u32 group = SWAPZ_RECLAIM_BATCH_MAX - index;

		CHECK(snapshot->global_used == 8 && snapshot->free_storage_blocks == 24);
		CHECK(snapshot->staging.used_bytes == 317 && snapshot->workspace.used_bytes == 323 &&
		      snapshot->pins.used_bytes == 329 && snapshot->gc_debt.used_bytes == 331);
		CHECK(snapshot->memcg_used == (index == 0 ? 2U : 0U) +
		      (group == 32 || group == 16 || group == 1 ? 1U : 0U));
	}
	reservation = reserve_batch(&owner, &fixture, capture_snapshots, capture_sources,
		SWAPZ_RECLAIM_BATCH_MAX, 16, 380);
	cancel(&owner, reservation.token, capture_sources[16]);
	/* Cost overflow must refuse even when an earlier credit gate would
	 * otherwise hide it. */
	capture_entries[0].snapshot.memcg_limit = 1;
	capture_entries[0].snapshot.cost.mapping_bytes = UINT64_MAX;
	capture_refused(&owner, &fixture, SWAPZ_RECLAIM_BATCH_MAX, 7, 1);
	for (swapz_u32 index = 0; index < SWAPZ_RECLAIM_BATCH_MAX; ++index)
		capture_entries[index].snapshot.global_used = UINT32_MAX;
	capture_entries[0].snapshot.cost.mapping_bytes = 0;
	capture_refused(&owner, &fixture, SWAPZ_RECLAIM_BATCH_MAX, 7, SWAPZ_RECLAIM_BATCH_MAX);
	cancel(&owner, tokens[0], source(1, 32));
	cancel(&owner, tokens[1], source(2, 16));
	cancel(&owner, tokens[2], source(3, 1));
	CHECK(swapz_credit_shutdown(&owner));
}

/* Paired-array callers must not bypass capture's shared-fact checks. */
static void batch_shared_coherence(void)
{
	struct swapz_credit_owner owner = { 0 };
	struct fixture fixture = fresh();
	static struct swapz_reclaim_snapshot snapshots[SWAPZ_RECLAIM_BATCH_MAX];
	static struct swapz_credit_source sources[SWAPZ_RECLAIM_BATCH_MAX];
	const swapz_u32 last = SWAPZ_RECLAIM_BATCH_MAX - 1U;
	struct swapz_credit_batch_reservation reservation;
	struct swapz_reclaim_snapshot baseline;

	start(&owner, &fixture);
	for (swapz_u32 index = 0; index <= last; ++index) {
		snapshots[index] = fixture.live;
		sources[index] = source(index + 1U, index % 2U + 1U);
	}
	fixture.source = sources[0];
	baseline = snapshots[last];
	/* A still-positive nonwinner cannot contradict shared facts, even
	 * though the selected source's live facts match the original advice. */
#define SHARED_CHANGE(field, value) do { snapshots[last].field = (value); \
	CHECK(swapz_reclaim_choose_batch(snapshots, SWAPZ_RECLAIM_BATCH_MAX, 7, 1).status == \
	      SWAPZ_RECLAIM_BATCH_INVALID); \
	refuse_batch(&owner, &fixture, snapshots, sources, SWAPZ_RECLAIM_BATCH_MAX, 7, 1, 0); \
	snapshots[last] = baseline; } while (0)
	SHARED_CHANGE(workspace.used_bytes, 1);
	SHARED_CHANGE(workspace.limit_bytes, 3199);
	SHARED_CHANGE(staging.used_bytes, 1);
	SHARED_CHANGE(staging.limit_bytes, 3199);
	SHARED_CHANGE(pins.used_bytes, 1);
	SHARED_CHANGE(pins.limit_bytes, 3199);
	SHARED_CHANGE(gc_debt.used_bytes, 1);
	SHARED_CHANGE(gc_debt.limit_bytes, 3199);
	SHARED_CHANGE(feedback.pressure, 901);
	SHARED_CHANGE(feedback.pressure_enter, 801);
	SHARED_CHANGE(feedback.pressure_exit, 501);
	SHARED_CHANGE(feedback.pressure_active, 1);
	SHARED_CHANGE(feedback.congestion, 1);
	SHARED_CHANGE(feedback.congestion_enter, 801);
	SHARED_CHANGE(feedback.congestion_exit, 501);
	SHARED_CHANGE(feedback.congestion_blocked, 1);
#undef SHARED_CHANGE
	/* A skipped candidate still carries shared facts and must not hide
	 * overflowing cost accounting behind an earlier scalar refusal. */
	snapshots[last].eligibility = SWAPZ_RECLAIM_EXCLUDED;
	snapshots[last].workspace.used_bytes = 1;
	refuse_batch(&owner, &fixture, snapshots, sources, SWAPZ_RECLAIM_BATCH_MAX, 7, 1, 0);
	snapshots[last].workspace.used_bytes = 0;
	snapshots[last].cost.mapping_bytes = UINT64_MAX;
	refuse_batch(&owner, &fixture, snapshots, sources, SWAPZ_RECLAIM_BATCH_MAX, 7, 1, 0);
	snapshots[last] = baseline;
	snapshots[last].memcg_limit = 0;
	snapshots[last].cost.mapping_bytes = UINT64_MAX;
	refuse_batch(&owner, &fixture, snapshots, sources, SWAPZ_RECLAIM_BATCH_MAX, 7, 1, 0);
	snapshots[last] = baseline;
	/* Candidate-specific refault and eligibility are not shared; valid
	 * native-order ties, excluded nonwinners and singleton admission stay. */
	snapshots[last].feedback.refault = 1;
	snapshots[last].eligibility = SWAPZ_RECLAIM_ELIGIBLE_SHMEM;
	reservation = reserve_batch(&owner, &fixture, snapshots, sources, SWAPZ_RECLAIM_BATCH_MAX, 0, 180);
	cancel(&owner, reservation.token, sources[0]);
	snapshots[last].eligibility = SWAPZ_RECLAIM_EXCLUDED;
	reservation = reserve_batch(&owner, &fixture, snapshots, sources, SWAPZ_RECLAIM_BATCH_MAX, 0, 180);
	cancel(&owner, reservation.token, sources[0]);
	snapshots[last] = baseline;
	snapshots[last].cost.released_bytes = 300;
	fixture.source = sources[last];
	fixture.live = snapshots[last];
	snapshots[0].workspace.used_bytes = 1;
	refuse_batch(&owner, &fixture, snapshots, sources, SWAPZ_RECLAIM_BATCH_MAX, 7, 1, 0);
	snapshots[0].workspace.used_bytes = 0;
	reservation = reserve_batch(&owner, &fixture, snapshots, sources, SWAPZ_RECLAIM_BATCH_MAX, last, 280);
	cancel(&owner, reservation.token, sources[last]);
	reservation = reserve_batch(&owner, &fixture, &snapshots[last], &sources[last], 1, 0, 280);
	cancel(&owner, reservation.token, sources[last]);
	CHECK(swapz_credit_shutdown(&owner));
}

/* The direct reservation boundary must not trust an uncaptured source array. */
static void direct_batch_source_validation(void)
{
	struct swapz_credit_owner owner = { 0 };
	struct fixture fixture = fresh();
	struct swapz_reclaim_snapshot snapshots[2] = { fixture.live, fixture.live };
	struct swapz_credit_source sources[2] = { source(1, 1), source(2, 1) };

	start(&owner, &fixture);
	snapshots[1].cost.released_bytes = 300;
	fixture.source = sources[1];
	fixture.live = snapshots[1];
	/* Reproduced by A1: the losing snapshot contradicts winner's
	 * same-memcg limit but would otherwise permit a positive reserve. */
	snapshots[0].memcg_limit = 31;
	refuse_batch(&owner, &fixture, snapshots, sources, 2, 7, 1, 0);
	snapshots[0].memcg_limit = 32;
	/* Reproduced by A1: invalid nonwinning incarnation is bypassed. */
	sources[0].generation = 0;
	refuse_batch(&owner, &fixture, snapshots, sources, 2, 7, 1, 0);
	sources[0].generation = 1;
	/* Every incarnation field matters even on excluded, losing entries. */
#define ZERO_LOSER(field) do { swapz_u64 saved = sources[0].field; \
	sources[0].field = 0; refuse_batch(&owner, &fixture, snapshots, sources, 2, 7, 1, 0); \
	sources[0].field = saved; } while (0)
	ZERO_LOSER(identity);
	ZERO_LOSER(generation);
	ZERO_LOSER(memcg);
	ZERO_LOSER(pin_lease);
#undef ZERO_LOSER
	/* Winner is still validated before its authority callback. */
	sources[1].pin_lease = 0;
	refuse_batch(&owner, &fixture, snapshots, sources, 2, 7, 1, 0);
	sources[1].pin_lease = 2;

	/* A conflicting MM group cannot hide behind an excluded member. */
	snapshots[0].eligibility = SWAPZ_RECLAIM_EXCLUDED;
#define GROUP_CHANGE(field, value) do { struct swapz_reclaim_snapshot saved = snapshots[0]; \
	snapshots[0].field = (value); \
	refuse_batch(&owner, &fixture, snapshots, sources, 2, 7, 1, 0); \
	snapshots[0] = saved; } while (0)
	GROUP_CHANGE(memcg_used, 1U);
	GROUP_CHANGE(memcg_limit, 31U);
	GROUP_CHANGE(memcg_fair_limit, 2U);
	GROUP_CHANGE(peer_memcg_waiting, 1U);
#undef GROUP_CHANGE
	snapshots[0].eligibility = SWAPZ_RECLAIM_ELIGIBLE_ANON;
	/* Global ordinary/read headroom and foreground reads still fail without
	 * reinspection, even with coherent two-source group input. */
	{
		struct swapz_reclaim_snapshot old_first = snapshots[0];
		struct swapz_reclaim_snapshot old_second = snapshots[1];

		snapshots[0].ordinary_reserve = 34;
		snapshots[1].ordinary_reserve = 34;
		refuse_batch(&owner, &fixture, snapshots, sources, 2, 7, 1, 0);
		snapshots[0] = old_first;
		snapshots[1] = old_second;
		snapshots[0].read_reserve = 34;
		snapshots[1].read_reserve = 34;
		refuse_batch(&owner, &fixture, snapshots, sources, 2, 7, 1, 0);
		snapshots[0] = old_first;
		snapshots[1] = old_second;
		snapshots[0].foreground_read_pending = 1;
		snapshots[1].foreground_read_pending = 1;
		refuse_batch(&owner, &fixture, snapshots, sources, 2, 7, 1, 0);
		snapshots[0] = old_first;
		snapshots[1] = old_second;
	}
	/* Valid candidate-specific feedback remains distinct within a memcg. */
	snapshots[0].feedback.refault = 100;
	snapshots[0].cost.mapping_bytes = 12;
	{
		struct swapz_credit_batch_reservation reservation =
			reserve_batch(&owner, &fixture, snapshots, sources, 2, 1, 280);

		cancel(&owner, reservation.token, sources[1]);
	}
	CHECK(swapz_credit_shutdown(&owner));
	/* A second independent owner exercises nonwinner/nonwinner collisions and
	 * distinct group feedback, without crossing an owner's closing state. */
	{
		struct swapz_credit_owner next_owner = { 0 };
		static struct swapz_reclaim_snapshot extended[SWAPZ_RECLAIM_BATCH_MAX + 1U];
		static struct swapz_credit_source extended_sources[SWAPZ_RECLAIM_BATCH_MAX + 1U];
		struct swapz_credit_batch_reservation reservation;
		struct swapz_reclaim_snapshot saved_snapshot;
		struct swapz_credit_source saved_source;
		const swapz_u32 last = SWAPZ_RECLAIM_BATCH_MAX - 1U;

		fixture = fresh();
		start(&next_owner, &fixture);
		for (swapz_u32 index = 0; index < SWAPZ_RECLAIM_BATCH_MAX + 1U; ++index) {
			extended_sources[index] = source(index + 1U, index % 2U + 1U);
			extended[index] = fixture.live;
		}
		/* Third source wins; both aliases are strictly nonwinning. */
		extended[2].cost.released_bytes = 300;
		fixture.source = extended_sources[2];
		fixture.live = extended[2];
		saved_source = extended_sources[0];
		extended_sources[0].identity = extended_sources[1].identity;
		refuse_batch(&next_owner, &fixture, extended, extended_sources, 3, 7, 1, 0);
		extended_sources[0] = saved_source;
		extended_sources[0].pin_lease = extended_sources[1].pin_lease;
		refuse_batch(&next_owner, &fixture, extended, extended_sources, 3, 7, 1, 0);
		extended_sources[0] = saved_source;
		/* Same memcg facts are checked for every entry, not only winners. */
		saved_snapshot = extended[0];
		extended[0].memcg_used = 1;
		refuse_batch(&next_owner, &fixture, extended, extended_sources, 3, 7, 1, 0);
		extended[0] = saved_snapshot;
		extended[0].memcg_limit = 31;
		refuse_batch(&next_owner, &fixture, extended, extended_sources, 3, 7, 1, 0);
		extended[0] = saved_snapshot;
		extended[0].memcg_fair_limit = 2;
		refuse_batch(&next_owner, &fixture, extended, extended_sources, 3, 7, 1, 0);
		extended[0] = saved_snapshot;
		extended[0].peer_memcg_waiting = 1;
		refuse_batch(&next_owner, &fixture, extended, extended_sources, 3, 7, 1, 0);
		extended[0] = saved_snapshot;
		/* Different groups may have different MM fair-share facts. */
		extended[1].memcg_limit = 31;
		extended[1].memcg_fair_limit = 2;
		reservation = reserve_batch(&next_owner, &fixture, extended, extended_sources, 3, 2, 280);
		cancel(&next_owner, reservation.token, extended_sources[2]);
		extended[1] = saved_snapshot;
		/* A peer memcg can still win when the other group has no fair
		 * capacity; no cross-group limit equality is required. */
		for (swapz_u32 index = 0; index < 3U; ++index)
			extended[index].global_used = 1;
		extended[0].memcg_used = 1;
		extended[2].memcg_used = 1;
		extended[0].memcg_limit = 1;
		extended[0].memcg_fair_limit = 1;
		extended[2].memcg_limit = 1;
		extended[2].memcg_fair_limit = 1;
		fixture.source = extended_sources[1];
		fixture.live = extended[1];
		reservation = reserve_batch(&next_owner, &fixture, extended, extended_sources, 3, 1, 180);
		cancel(&next_owner, reservation.token, extended_sources[1]);
		/* Count=32 includes the last pair, whereas 33 is an invalid bound. */
		for (swapz_u32 index = 0; index <= last; ++index) {
			extended[index] = fixture.live;
			extended[index].cost.released_bytes = 200;
		}
		extended[last].cost.released_bytes = 300;
		fixture.source = extended_sources[last];
		fixture.live = extended[last];
		reservation = reserve_batch(&next_owner, &fixture, extended, extended_sources,
			SWAPZ_RECLAIM_BATCH_MAX, last, 280);
		cancel(&next_owner, reservation.token, extended_sources[last]);
		refuse_batch(&next_owner, &fixture, extended, extended_sources,
			SWAPZ_RECLAIM_BATCH_MAX + 1U, 7, 1, 0);
		/* An unrelated pair's alias and a same-group contradiction are
		 * invalid even if the 32nd source is the selected candidate. */
		extended_sources[0].pin_lease = extended_sources[30].pin_lease;
		refuse_batch(&next_owner, &fixture, extended, extended_sources,
			SWAPZ_RECLAIM_BATCH_MAX, 7, 1, 0);
		extended_sources[0] = saved_source;
		saved_snapshot = extended[0];
		extended[0].memcg_limit = 31;
		refuse_batch(&next_owner, &fixture, extended, extended_sources,
			SWAPZ_RECLAIM_BATCH_MAX, 7, 1, 0);
		extended[0] = saved_snapshot;
		extended_sources[0].generation = 0;
		refuse_batch(&next_owner, &fixture, extended, extended_sources,
			SWAPZ_RECLAIM_BATCH_MAX, 7, 1, 0);
		extended_sources[0] = saved_source;
		/* No false positive: different candidate demand/cost and eligibility. */
		extended[0].eligibility = SWAPZ_RECLAIM_EXCLUDED;
		extended[0].feedback.refault = 100;
		extended[0].cost.released_bytes = 100;
		reservation = reserve_batch(&next_owner, &fixture, extended, extended_sources,
			SWAPZ_RECLAIM_BATCH_MAX, last, 280);
		cancel(&next_owner, reservation.token, extended_sources[last]);
		CHECK(swapz_credit_shutdown(&next_owner));
	}
}

/* Every candidate lease is checked against the single occupied ledger walk,
 * independently of ranking and eligibility. Input arrays are caller-owned. */
static void refuse_held_batch(struct swapz_credit_owner *owner, struct fixture *fixture,
		const struct swapz_reclaim_snapshot *snapshots,
		const struct swapz_credit_source *sources, swapz_u32 count)
{
	unsigned char snapshot_before[SWAPZ_RECLAIM_BATCH_MAX * sizeof(*snapshots)];
	unsigned char source_before[SWAPZ_RECLAIM_BATCH_MAX * sizeof(*sources)];
	const size_t snapshot_bytes = (size_t)count * sizeof(*snapshots);
	const size_t source_bytes = (size_t)count * sizeof(*sources);

	CHECK(count <= SWAPZ_RECLAIM_BATCH_MAX);
	memcpy(snapshot_before, snapshots, snapshot_bytes);
	memcpy(source_before, sources, source_bytes);
	refuse_batch(owner, fixture, snapshots, sources, count, 7, 1, 0);
	CHECK(!memcmp(snapshot_before, snapshots, snapshot_bytes));
	CHECK(!memcmp(source_before, sources, source_bytes));
}

static void batch_held_lease_boundary(void)
{
	struct swapz_credit_owner owner = { 0 };
	struct fixture fixture = fresh();
	const struct swapz_reclaim_snapshot external = fixture.live;
	const struct swapz_credit_source held_source = source(1, 1);
	struct swapz_credit_source sources[2] = { source(3, 1), source(2, 2) };
	struct swapz_reclaim_snapshot snapshots[2];
	struct swapz_credit_token held;
	struct swapz_credit_batch_reservation reservation;

	start(&owner, &fixture);
	held = reserve(&owner, &fixture, 1, 1);
	for (unsigned int state = SWAPZ_CREDIT_RESERVED; state <= SWAPZ_CREDIT_QUARANTINED; ++state) {
		CHECK(owner.slots[held.slot].state == (enum swapz_credit_state)state);
		/* Account for the held slot in every snapshot; only group 1 has
		 * its memcg charge. The selected authority returns external facts. */
		snapshots[0] = external;
		CHECK(swapz_credit_charge_slot(&snapshots[0], &owner.slots[held.slot]));
		snapshots[1] = snapshots[0];
		snapshots[0].memcg_used = 1;
		for (unsigned int role = 0; role < 3; ++role) {
			/* A1's reproductions are role 0 (loser). Role 1 wins;
			 * role 2 is excluded and cannot win regardless of gain. */
			snapshots[0].eligibility = role == 2 ? SWAPZ_RECLAIM_EXCLUDED : SWAPZ_RECLAIM_ELIGIBLE_ANON;
			snapshots[0].cost.released_bytes = role == 1 ? 300 : 200;
			snapshots[1].cost.released_bytes = role == 1 ? 200 : 300;
			fixture.live = external;
			fixture.live.cost.released_bytes = 300;
			for (unsigned int alias = 0; alias < 3; ++alias) {
				sources[0] = source(3, 1);
				if (alias != 2)
					sources[0].identity = held_source.identity;
				if (alias != 1)
					sources[0].pin_lease = held_source.pin_lease;
				/* A newer claimed incarnation does not release a held lease. */
				sources[0].generation = 2;
				fixture.source = sources[role == 1 ? 0 : 1];
				const struct swapz_reclaim_batch_advice advice =
					swapz_reclaim_choose_batch(snapshots, 2, 7, 1);

				CHECK(advice.status == SWAPZ_RECLAIM_BATCH_SELECTED &&
				      advice.index == (role == 1 ? 0U : 1U));
				refuse_held_batch(&owner, &fixture, snapshots, sources, 2);
			}
		}
		/* Unrelated leases remain valid in every held state, including
		 * an excluded nonwinner. Selection and settlement stay unchanged. */
		sources[0] = source(3, 1);
		fixture.source = sources[1];
		reservation = reserve_batch(&owner, &fixture, snapshots, sources, 2, 1, 280);
		cancel(&owner, reservation.token, sources[1]);
		fixture.source = held_source;
		fixture.live = external;
		fixture.expected = held;
		if (state == SWAPZ_CREDIT_RESERVED)
			CHECK(swapz_credit_issue(&owner, held));
		else if (state == SWAPZ_CREDIT_ISSUED)
			CHECK(swapz_credit_complete(&owner, held).outcome == SWAPZ_CREDIT_UNPROVEN);
		else {
			fixture.receipt.outcome = SWAPZ_CREDIT_ABORTED;
			CHECK(swapz_credit_complete(&owner, held).outcome == SWAPZ_CREDIT_ABORTED);
			CHECK(fixture.transfers == 1 && fixture.pins_returned == 1);
		}
	}
	CHECK(owner.slots[held.slot].state == SWAPZ_CREDIT_FREE);
	/* Only after terminal release may the exact formerly held lease be
	 * reserved again. Equal gain preserves the native first position. */
	sources[0] = held_source;
	snapshots[0] = external;
	snapshots[1] = external;
	fixture.source = sources[0];
	fixture.live = external;
	reservation = reserve_batch(&owner, &fixture, snapshots, sources, 2, 0, 180);
	cancel(&owner, reservation.token, sources[0]);
	CHECK(swapz_credit_shutdown(&owner));
}

static void batch_held_lease_bounds(void)
{
	struct swapz_credit_owner owner = { 0 };
	struct fixture fixture = fresh();
	const struct swapz_reclaim_snapshot external = fixture.live;
	static struct swapz_reclaim_snapshot snapshots[SWAPZ_RECLAIM_BATCH_MAX];
	static struct swapz_credit_source sources[SWAPZ_RECLAIM_BATCH_MAX];
	struct swapz_credit_token held[SWAPZ_RECLAIM_SLOTS - 1U];
	struct swapz_credit_batch_reservation reservation;
	const swapz_u32 last = SWAPZ_RECLAIM_BATCH_MAX - 1U;
	struct swapz_reclaim_snapshot effective = external;

	start(&owner, &fixture);
	refuse_batch(&owner, &fixture, snapshots, sources, 0, 7, 1, 0);
	for (swapz_u32 index = 0; index < SWAPZ_RECLAIM_SLOTS - 1U; ++index) {
		held[index] = reserve(&owner, &fixture, index + 1U, 1);
		CHECK(swapz_credit_charge_slot(&effective, &owner.slots[held[index].slot]));
	}
	for (swapz_u32 index = 0; index <= last; ++index) {
		sources[index] = source(100U + index, 2);
		snapshots[index] = effective;
	}
	/* Exercise both ends of the candidate index and the last occupied
	 * slot, while the 32nd source wins and a real free slot remains. */
	snapshots[last].cost.released_bytes = 300;
	fixture.source = sources[last];
	fixture.live = external;
	fixture.live.cost.released_bytes = 300;
	sources[0].identity = SWAPZ_RECLAIM_SLOTS - 1U;
	refuse_held_batch(&owner, &fixture, snapshots, sources, SWAPZ_RECLAIM_BATCH_MAX);
	sources[0] = source(100, 2);
	sources[last - 1U].pin_lease = SWAPZ_RECLAIM_SLOTS - 1U;
	snapshots[last - 1U].eligibility = SWAPZ_RECLAIM_EXCLUDED;
	refuse_held_batch(&owner, &fixture, snapshots, sources, SWAPZ_RECLAIM_BATCH_MAX);
	sources[last - 1U] = source(100U + last - 1U, 2);
	/* A distinct 32-source batch takes the last slot. Its next request
	 * must refuse the held winner before inspecting, even at full debt. */
	reservation = reserve_batch(&owner, &fixture, snapshots, sources, SWAPZ_RECLAIM_BATCH_MAX, last, 280);
	CHECK(reservation.token.slot == SWAPZ_RECLAIM_SLOTS - 1U);
	refuse_held_batch(&owner, &fixture, snapshots, sources, SWAPZ_RECLAIM_BATCH_MAX);
	cancel(&owner, reservation.token, sources[last]);
	for (swapz_u32 index = 0; index < SWAPZ_RECLAIM_SLOTS - 1U; ++index)
		cancel(&owner, held[index], source(index + 1U, 1));
	CHECK(swapz_credit_shutdown(&owner));
}

/* An issue refusal is not a settlement or an implicit refund. It may inspect
 * the authority exactly once, but it must leave the entire owner unchanged. */
static void refuse_issue(struct swapz_credit_owner *owner, struct fixture *fixture,
			 struct swapz_credit_token token, unsigned int inspections)
{
	unsigned char before[sizeof(*owner)];
	const unsigned int inspected = fixture->inspections, proofs = fixture->proofs;
	const unsigned int settlements = fixture->settlements, transfers = fixture->transfers;
	const unsigned int consumed = fixture->pins_consumed, returned = fixture->pins_returned;

	memcpy(before, owner, sizeof(before));
	CHECK(!swapz_credit_issue(owner, token));
	CHECK(!memcmp(before, owner, sizeof(before)));
	CHECK(fixture->inspections == inspected + inspections);
	CHECK(fixture->proofs == proofs && fixture->settlements == settlements);
	CHECK(fixture->transfers == transfers && fixture->pins_consumed == consumed &&
	      fixture->pins_returned == returned);
}

static void delayed_issue_facts(void)
{
	struct swapz_credit_owner owner = { 0 };
	struct fixture fixture = fresh();
	struct swapz_credit_source returned = { 0 };
	const struct swapz_credit_source selected = source(1, 1);
	struct swapz_credit_token token, forged;
	struct swapz_reclaim_snapshot baseline;
	unsigned int adverse = 0;

	start(&owner, &fixture);
	fixture.live.eligibility = SWAPZ_RECLAIM_ELIGIBLE_SHMEM;
	token = reserve(&owner, &fixture, 1, 1);
	baseline = fixture.live;
#define LATE_FIELD(field, value) do { fixture.live.field = (value); \
	refuse_issue(&owner, &fixture, token, 1); ++adverse; fixture.live = baseline; } while (0)
#define LATE_SOURCE(field) do { ++fixture.source.field; \
	refuse_issue(&owner, &fixture, token, 1); ++adverse; fixture.source = selected; } while (0)
	LATE_SOURCE(identity);
	LATE_SOURCE(generation);
	LATE_SOURCE(memcg);
	LATE_SOURCE(pin_lease);
	fixture.inspect_ok = 0;
	refuse_issue(&owner, &fixture, token, 1); ++adverse;
	fixture.inspect_ok = 2;
	refuse_issue(&owner, &fixture, token, 1); ++adverse;
	fixture.inspect_ok = 1;
	/* A new coherent epoch is still stale for this old reservation. */
	fixture.live.epoch = fixture.live.candidate_epoch = fixture.live.recency_epoch =
		fixture.live.memcg_epoch = 8;
	refuse_issue(&owner, &fixture, token, 1); ++adverse; fixture.live = baseline;
	LATE_FIELD(candidate_epoch, 6);
	LATE_FIELD(recency_epoch, 6);
	LATE_FIELD(memcg_epoch, 6);
	LATE_FIELD(eligibility, SWAPZ_RECLAIM_ELIGIBILITY_UNKNOWN);
	LATE_FIELD(eligibility, SWAPZ_RECLAIM_EXCLUDED);
	LATE_FIELD(eligibility, SWAPZ_RECLAIM_ELIGIBLE_ANON);
	LATE_FIELD(recency, SWAPZ_RECLAIM_REFERENCED);
	LATE_FIELD(recency, SWAPZ_RECLAIM_RECENCY_UNKNOWN);
	LATE_FIELD(source_live, 0);
	LATE_FIELD(mm_selected, 0);
	LATE_FIELD(profile_valid, 0);
	LATE_FIELD(facts_valid, 0);
	LATE_FIELD(release_valid, 0);
	LATE_FIELD(costs_valid, 0);
	LATE_FIELD(budgets_valid, 0);
	LATE_FIELD(feedback_valid, 0);
	LATE_FIELD(feedback.pressure, 799);
	LATE_FIELD(feedback.refault, 800);
	LATE_FIELD(feedback.congestion, 800);
	LATE_FIELD(foreground_read_pending, 1);
	LATE_FIELD(peer_memcg_waiting, 2);
	LATE_FIELD(global_limit, 2);
	LATE_FIELD(ordinary_reserve, 0);
	LATE_FIELD(read_reserve, 0);
	LATE_FIELD(memcg_limit, 0);
	LATE_FIELD(memcg_used, 1);
	LATE_FIELD(staging.limit_bytes, 99);
	LATE_FIELD(workspace.limit_bytes, 99);
	LATE_FIELD(pins.limit_bytes, 99);
	LATE_FIELD(gc_debt.limit_bytes, 99);
	LATE_FIELD(free_storage_blocks, 1);
	LATE_FIELD(storage_reserve_blocks, 33);
	LATE_FIELD(payload_bytes, 99);
	LATE_FIELD(logical_bytes, SWAPZ_BLOCK_BYTES - 1U);
	LATE_FIELD(extent_blocks, 2);
	LATE_FIELD(staging_request_bytes, 101);
	LATE_FIELD(workspace_request_bytes, 101);
	LATE_FIELD(pin_bytes, 101);
	LATE_FIELD(additional_gc_debt_bytes, 101);
	LATE_FIELD(cost.released_bytes, 0);
	LATE_FIELD(cost.released_bytes, 20);
	LATE_FIELD(cost.released_bytes, 201); /* changed gain requires new advice */
	fixture.live.cost.descriptor_bytes = UINT64_MAX;
	LATE_FIELD(cost.mapping_bytes, 1);
	/* Active pressure and blocked refault/congestion use exit hysteresis. */
	fixture.live.feedback.pressure_active = 1;
	LATE_FIELD(feedback.pressure, 500);
	fixture.live.feedback.refault_blocked = 1;
	LATE_FIELD(feedback.refault, 501);
	fixture.live.feedback.congestion_blocked = 1;
	LATE_FIELD(feedback.congestion, 501);
#undef LATE_FIELD
#undef LATE_SOURCE
	forged = token; ++forged.owner;
	refuse_issue(&owner, &fixture, forged, 0);
	forged = token; ++forged.generation;
	refuse_issue(&owner, &fixture, forged, 0);
	forged = token; forged.slot = SWAPZ_RECLAIM_SLOTS;
	refuse_issue(&owner, &fixture, forged, 0);
	/* Pressure can disappear without revoking a valid pin. Return it to
	 * MM exactly once, then obtain a fresh reservation in a new epoch. */
	fixture.live.feedback.pressure = 0;
	refuse_issue(&owner, &fixture, token, 1); ++adverse;
	CHECK(swapz_credit_cancel(&owner, token, &returned));
	CHECK(swapz_credit_same_source(returned, selected));
	CHECK(!swapz_credit_cancel(&owner, token, &returned));
	refuse_issue(&owner, &fixture, token, 0);
	CHECK(!fixture.proofs && !fixture.settlements && !fixture.transfers);
	fixture.live = baseline;
	fixture.live.epoch = fixture.live.candidate_epoch = fixture.live.recency_epoch =
		fixture.live.memcg_epoch = 8;
	CHECK(swapz_credit_reserve(&owner, selected, 8, &forged));
	CHECK(forged.slot == token.slot && forged.generation != token.generation);
	refuse_issue(&owner, &fixture, token, 0);
	fixture.live.feedback.pressure_active = 1;
	fixture.live.feedback.pressure = 501;
	fixture.live.feedback.refault_blocked = 1;
	fixture.live.feedback.refault = 500;
	fixture.live.feedback.congestion_blocked = 1;
	fixture.live.feedback.congestion = 500;
	const unsigned int inspected = fixture.inspections;
	CHECK(swapz_credit_issue(&owner, forged));
	CHECK(fixture.inspections == inspected + 1U);
	refuse_issue(&owner, &fixture, forged, 0);
	CHECK(!swapz_credit_cancel(&owner, forged, &returned));
	fixture.live.feedback.pressure = 0;
	fixture.live.foreground_read_pending = 1;
	fixture.expected = forged;
	fixture.receipt = (struct swapz_credit_receipt) { SWAPZ_CREDIT_ABORTED, 0, 1 };
	CHECK(swapz_credit_complete(&owner, forged).outcome == SWAPZ_CREDIT_ABORTED);
	CHECK(fixture.transfers == 1 && fixture.pins_returned == 1 && !fixture.pins_consumed);
	CHECK(swapz_credit_shutdown(&owner));
	printf("PASS delayed_issue_adverse=%u inspections=%u transfers=%u returned=%u\n",
	       adverse, fixture.inspections, fixture.transfers, fixture.pins_returned);
}

static void delayed_issue_full_debt(void)
{
	struct swapz_credit_owner owner = { 0 };
	struct fixture fixture = fresh();
	struct swapz_credit_token tokens[SWAPZ_RECLAIM_SLOTS];
	struct swapz_reclaim_snapshot baseline;
	struct swapz_credit_source returned = { 0 };
	unsigned int adverse = 0;

	start(&owner, &fixture);
	for (swapz_u32 index = 0; index < SWAPZ_RECLAIM_SLOTS; ++index)
		tokens[index] = reserve(&owner, &fixture, index + 1U, index == 2U ? 2U : 1U);
	/* Exact full capacity: own request must not be added as existing debt. */
	fixture.source = source(1, 1);
	CHECK(swapz_credit_issue(&owner, tokens[0]));
	fixture.expected = tokens[0];
	CHECK(swapz_credit_complete(&owner, tokens[0]).outcome == SWAPZ_CREDIT_UNPROVEN);
	CHECK(owner.slots[tokens[0].slot].state == SWAPZ_CREDIT_QUARANTINED);
	fixture.source = source(2, 1);
	CHECK(swapz_credit_issue(&owner, tokens[1]));
	fixture.source = source(3, 2);
	baseline = fixture.live;
#define LATE_DEBT(field, value) do { fixture.live.field = (value); \
	refuse_issue(&owner, &fixture, tokens[2], 1); ++adverse; fixture.live = baseline; } while (0)
	LATE_DEBT(global_limit, 33);
	LATE_DEBT(global_used, 1);
	LATE_DEBT(staging.limit_bytes, 3199);
	LATE_DEBT(workspace.limit_bytes, 3199);
	LATE_DEBT(pins.limit_bytes, 3199);
	LATE_DEBT(gc_debt.limit_bytes, 3199);
	LATE_DEBT(free_storage_blocks, 32);
	LATE_DEBT(staging.used_bytes, UINT64_MAX);
	LATE_DEBT(global_used, UINT32_MAX);
	/* All 31 other slots belong to a different group; no group double-charge. */
	fixture.live.memcg_limit = 1;
	fixture.live.memcg_fair_limit = 1;
	CHECK(swapz_credit_demand(&owner, 0, 1));
	CHECK(swapz_credit_issue(&owner, tokens[2]));
	CHECK(owner.slots[tokens[0].slot].state == SWAPZ_CREDIT_QUARANTINED);
	CHECK(owner.slots[tokens[1].slot].state == SWAPZ_CREDIT_ISSUED);
	CHECK(!swapz_credit_cancel(&owner, tokens[2], &returned));
	fixture.live = baseline;
	fixture.source = source(4, 1);
	/* This candidate's own group has 30 other debts, including quarantine. */
	fixture.live.memcg_limit = 30;
	refuse_issue(&owner, &fixture, tokens[3], 1); ++adverse;
	fixture.live = baseline;
	CHECK(swapz_credit_demand(&owner, 0, 2));
	refuse_issue(&owner, &fixture, tokens[3], 1); ++adverse;
	CHECK(!swapz_credit_shutdown(&owner));
	refuse_issue(&owner, &fixture, tokens[3], 0);
	for (swapz_u32 index = 3; index < SWAPZ_RECLAIM_SLOTS; ++index)
		cancel(&owner, tokens[index], source(index + 1U, 1));
	for (swapz_u32 index = 0; index < 3; ++index) {
		fixture.source = source(index + 1U, index == 2U ? 2U : 1U);
		fixture.expected = tokens[index];
		fixture.receipt = (struct swapz_credit_receipt) { SWAPZ_CREDIT_ABORTED, 0, 1 };
		CHECK(swapz_credit_complete(&owner, tokens[index]).outcome == SWAPZ_CREDIT_ABORTED);
		CHECK(swapz_credit_complete(&owner, tokens[index]).outcome == SWAPZ_CREDIT_UNPROVEN);
	}
	CHECK(fixture.transfers == 3 && fixture.pins_returned == 3 && !fixture.pins_consumed);
	CHECK(fixture.live.free_storage_blocks == 33);
	CHECK(swapz_credit_shutdown(&owner));
	printf("PASS delayed_issue_full_debt_adverse=%u slots=%u inspections=%u transfers=%u returned=%u\n",
	       adverse, SWAPZ_RECLAIM_SLOTS, fixture.inspections, fixture.transfers, fixture.pins_returned);
#undef LATE_DEBT
}

int main(void)
{
	stale_and_budgets();
	settlement_and_fairness();
	slots_and_generation();
	settlement_replay();
	printf("PASS checks=%u owner=%zu slot=%zu peer=%zu token=%zu snapshot=%zu\n", checks,
	       sizeof(struct swapz_credit_owner), sizeof(struct swapz_credit_slot),
	       sizeof(struct swapz_credit_peer), sizeof(struct swapz_credit_token),
	       sizeof(struct swapz_reclaim_snapshot));
	unsigned int original_checks = checks;
	batch_revalidation();
	batch_debt_and_settlement();
	batch_peer_fairness();
	printf("PASS batch_credit_checks=%u total_checks=%u batch_limit=%u ledger_slots=%u peers=%u reservation=%zu\n",
	       checks - original_checks, checks, SWAPZ_RECLAIM_BATCH_MAX, SWAPZ_RECLAIM_SLOTS,
	       SWAPZ_RECLAIM_PEERS, sizeof(struct swapz_credit_batch_reservation));
	unsigned int prior_checks = checks;
	capture_validation();
	capture_debt();
	capture_group_bounds();
	printf("PASS capture_checks=%u total_checks=%u max_capture=%u ledger_slots=%u\n",
	       checks - prior_checks, checks, SWAPZ_RECLAIM_BATCH_MAX, SWAPZ_RECLAIM_SLOTS);
	prior_checks = checks;
	batch_shared_coherence();
	printf("PASS batch_shared_checks=%u total_checks=%u\n", checks - prior_checks, checks);
	prior_checks = checks;
	direct_batch_source_validation();
	printf("PASS direct_source_checks=%u total_checks=%u\n", checks - prior_checks, checks);
	prior_checks = checks;
	batch_held_lease_boundary();
	batch_held_lease_bounds();
	printf("PASS held_lease_checks=%u total_checks=%u\n", checks - prior_checks, checks);
	prior_checks = checks;
	delayed_issue_facts();
	delayed_issue_full_debt();
	printf("PASS delayed_issue_checks=%u total_checks=%u\n", checks - prior_checks, checks);
	return 0;
}
