/* SPDX-License-Identifier: GPL-2.0-only */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "../../src/kernel/zswap-reclaim-credits.h"

static unsigned int checks;
#define CHECK(condition) do { ++checks; if (!(condition)) { \
	fprintf(stderr, "FAIL line %d: %s\n", __LINE__, #condition); exit(1); } \
} while (0)

struct fixture {
	struct swapz_reclaim_snapshot live;
	struct swapz_credit_source source;
	struct swapz_credit_receipt receipt;
	struct swapz_credit_token expected;
	unsigned int proofs, settlements, transfers, pins_consumed, pins_returned;
	int inspect_ok, settle_ok;
	unsigned int inspections;
	struct swapz_credit_source inspected;
};

static int inspect(void *context, const struct swapz_credit_source *requested,
		   struct swapz_credit_source *live, struct swapz_reclaim_snapshot *snapshot)
{
	struct fixture *fixture = context;

	++fixture->inspections;
	fixture->inspected = *requested;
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
	unsigned int prior_inspections = fixture->inspections;
	unsigned int prior_proofs = fixture->proofs;
	unsigned int prior_settlements = fixture->settlements;
	unsigned int prior_transfers = fixture->transfers;
	unsigned int prior_consumed = fixture->pins_consumed;
	unsigned int prior_returned = fixture->pins_returned;

	memcpy(before, owner, sizeof(before));
	CHECK(!swapz_credit_reserve_batch(owner, snapshots, sources, count, epoch, allowed, &reservation));
	CHECK(!memcmp(before, owner, sizeof(before)));
	CHECK(reservation.token.owner == 99 && reservation.token.generation == 99 &&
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
	refuse_batch(&owner, &fixture, snapshots, sources, 2, 7, 1, 1);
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
	 * late overflow, even though the remaining entries have positive gain. */
	fixture.source.identity = 1;
	sources[SWAPZ_RECLAIM_BATCH_MAX - 1U].identity = 1;
	refuse_batch(&owner, &fixture, snapshots, sources, SWAPZ_RECLAIM_BATCH_MAX, 7, 1, 1);
	fixture.source = source(131, 2);
	sources[SWAPZ_RECLAIM_BATCH_MAX - 1U] = fixture.source;
	fixture.source.pin_lease = 1;
	sources[SWAPZ_RECLAIM_BATCH_MAX - 1U].pin_lease = 1;
	refuse_batch(&owner, &fixture, snapshots, sources, SWAPZ_RECLAIM_BATCH_MAX, 7, 1, 1);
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
	return 0;
}
