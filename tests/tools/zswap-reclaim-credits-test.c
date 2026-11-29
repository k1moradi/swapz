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
};

static int inspect(void *context, const struct swapz_credit_source *requested,
		   struct swapz_credit_source *live, struct swapz_reclaim_snapshot *snapshot)
{
	struct fixture *fixture = context;

	(void)requested;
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
	return 0;
}
