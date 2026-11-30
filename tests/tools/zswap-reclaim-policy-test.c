/* SPDX-License-Identifier: GPL-2.0-only */
/* Rootless execution of the actual dormant helper, not native reclaim. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "../../src/kernel/zswap-reclaim-policy.h"

static unsigned checks;
#define CHECK(condition) do { \
	++checks; \
	if (!(condition)) { \
		fprintf(stderr, "FAIL line=%d: %s\n", __LINE__, #condition); \
		exit(EXIT_FAILURE); \
	} \
} while (0)

/* Illustrative caller snapshot, NOT production thresholds or measurements. */
static struct swapz_reclaim_snapshot baseline(void)
{
	return (struct swapz_reclaim_snapshot){
		.epoch = 9, .candidate_epoch = 9, .recency_epoch = 9, .memcg_epoch = 9,
		.eligibility = SWAPZ_RECLAIM_ELIGIBLE_ANON, .recency = SWAPZ_RECLAIM_COLD,
		.payload_bytes = 2210, .logical_bytes = SWAPZ_BLOCK_BYTES, .extent_blocks = 1,
		.facts_valid = 1, .mm_selected = 1, .source_live = 1, .profile_valid = 1,
		.release_valid = 1, .costs_valid = 1, .budgets_valid = 1, .feedback_valid = 1,
		.feedback = { .pressure = 600, .pressure_enter = 600, .pressure_exit = 400,
			.refault = 100, .refault_enter = 300, .refault_exit = 100,
			.congestion = 100, .congestion_enter = 500, .congestion_exit = 200 },
		.global_limit = 8, .ordinary_reserve = 2, .read_reserve = 1,
		.memcg_limit = 4, .memcg_fair_limit = 2,
		.staging = { 0, 16384 }, .workspace = { 0, 131072 },
		.pins = { 0, 16384 }, .gc_debt = { 0, 8192 },
		.staging_request_bytes = SWAPZ_BLOCK_BYTES, .workspace_request_bytes = 4096,
		.pin_bytes = 2274, .additional_gc_debt_bytes = 4096,
		.free_storage_blocks = 8, .storage_reserve_blocks = 2,
		.cost = { .released_bytes = 2274, .descriptor_bytes = 96, .mapping_bytes = 20,
			.queue_bytes = 64, .staging_bytes = 128, .workspace_bytes = 64,
			.extra_pin_bytes = 16, .gc_bytes = 32 },
	};
}

static void expect(const struct swapz_reclaim_snapshot *snapshot,
		   enum swapz_reclaim_reason reason, swapz_u64 gain)
{
	unsigned char before[sizeof(*snapshot)];
	struct swapz_reclaim_advice advice;
	if (snapshot)
		memcpy(before, snapshot, sizeof(before));
	advice = swapz_reclaim_decide(snapshot);
	if (advice.reason != reason)
		fprintf(stderr, "reason actual=%d expected=%d\n", advice.reason, reason);
	CHECK(advice.reason == reason);
	CHECK(advice.net_gain_bytes == gain);
	if (snapshot)
		CHECK(memcmp(before, snapshot, sizeof(before)) == 0);
}

#define CASE(field, value, reason) do { \
	snapshot = baseline(); snapshot.field = (value); \
	expect(&snapshot, SWAPZ_RECLAIM_##reason, 0); \
} while (0)

static void expect_batch(const struct swapz_reclaim_snapshot *snapshots,
			 swapz_u64 count, swapz_u64 epoch, swapz_u8 allowed,
			 enum swapz_reclaim_batch_status status,
			 swapz_u32 index, swapz_u64 gain, swapz_u32 examined)
{
	unsigned char before[SWAPZ_RECLAIM_BATCH_MAX * sizeof(*snapshots)];
	size_t bytes = 0;
	struct swapz_reclaim_batch_advice advice;

	if (snapshots && count <= SWAPZ_RECLAIM_BATCH_MAX) {
		bytes = (size_t)count * sizeof(*snapshots);
		memcpy(before, snapshots, bytes);
	}
	advice = swapz_reclaim_choose_batch(snapshots, count, epoch, allowed);
	CHECK(advice.status == status);
	CHECK(advice.index == index);
	CHECK(advice.net_gain_bytes == gain);
	CHECK(advice.examined == examined);
	if (bytes)
		CHECK(memcmp(before, snapshots, bytes) == 0);
}

static void batch_tests(void)
{
	/* Caller-owned test storage; never a native kernel stack allocation. */
	static struct swapz_reclaim_snapshot candidates[SWAPZ_RECLAIM_BATCH_MAX];
	const swapz_u32 none = SWAPZ_RECLAIM_BATCH_NO_INDEX;
	unsigned before = checks;

	for (swapz_u32 index = 0; index < SWAPZ_RECLAIM_BATCH_MAX; ++index)
		candidates[index] = baseline();
	expect_batch(NULL, 1, 9, 1, SWAPZ_RECLAIM_BATCH_INVALID, none, 0, 0);
	expect_batch(candidates, 0, 9, 1, SWAPZ_RECLAIM_BATCH_INVALID, none, 0, 0);
	expect_batch(candidates, SWAPZ_RECLAIM_BATCH_MAX + 1U, 9, 1,
		     SWAPZ_RECLAIM_BATCH_INVALID, none, 0, 0);
	expect_batch(candidates, UINT64_MAX, 9, 1, SWAPZ_RECLAIM_BATCH_INVALID, none, 0, 0);
	expect_batch(candidates, 1, 0, 1, SWAPZ_RECLAIM_BATCH_INVALID, none, 0, 0);
	expect_batch(candidates, 1, 9, 2, SWAPZ_RECLAIM_BATCH_INVALID, none, 0, 0);
	expect_batch(candidates, 2, 9, 0, SWAPZ_RECLAIM_BATCH_ORDER_RESTRICTED, none, 0, 0);
	expect_batch(candidates, 1, 9, 1, SWAPZ_RECLAIM_BATCH_SELECTED, 0, 1854, 1);
	candidates[1].eligibility = SWAPZ_RECLAIM_ELIGIBLE_SHMEM;
	expect_batch(candidates, 2, 9, 1, SWAPZ_RECLAIM_BATCH_SELECTED, 0, 1854, 2);
	candidates[1].cost.released_bytes++;
	expect_batch(candidates, 2, 9, 1, SWAPZ_RECLAIM_BATCH_SELECTED, 1, 1855, 2);
	candidates[0].cost.released_bytes++;
	expect_batch(candidates, 2, 9, 1, SWAPZ_RECLAIM_BATCH_SELECTED, 0, 1855, 2);
	/* A later incoherent entry must invalidate an already found winner. */
#define BATCH_STALE(field) do { \
	candidates[1].field = 8; \
	expect_batch(candidates, 2, 9, 1, SWAPZ_RECLAIM_BATCH_STALE, none, 0, 2); \
	candidates[1].field = 9; \
} while (0)
	BATCH_STALE(epoch);
	BATCH_STALE(candidate_epoch);
	BATCH_STALE(recency_epoch);
	BATCH_STALE(memcg_epoch);
#undef BATCH_STALE
#define BATCH_INVALID(field, value) do { \
	candidates[1] = baseline(); candidates[1].field = (value); \
	expect_batch(candidates, 2, 9, 1, SWAPZ_RECLAIM_BATCH_INVALID, none, 0, 2); \
} while (0)
	BATCH_INVALID(facts_valid, 0);
	BATCH_INVALID(cost.descriptor_bytes, UINT64_MAX);
	BATCH_INVALID(global_used, 1);
	BATCH_INVALID(global_limit, 9);
	BATCH_INVALID(ordinary_reserve, 1);
	BATCH_INVALID(read_reserve, 2);
	BATCH_INVALID(foreground_read_pending, 1);
	BATCH_INVALID(free_storage_blocks, 9);
	BATCH_INVALID(storage_reserve_blocks, 3);
	BATCH_INVALID(staging.used_bytes, 1);
	BATCH_INVALID(staging.limit_bytes, 16383);
	BATCH_INVALID(workspace.used_bytes, 1);
	BATCH_INVALID(workspace.limit_bytes, 131071);
	BATCH_INVALID(pins.used_bytes, 1);
	BATCH_INVALID(pins.limit_bytes, 16383);
	BATCH_INVALID(gc_debt.used_bytes, 1);
	BATCH_INVALID(gc_debt.limit_bytes, 8191);
	BATCH_INVALID(feedback.pressure, 601);
	BATCH_INVALID(feedback.pressure_enter, 599);
	BATCH_INVALID(feedback.pressure_exit, 399);
	BATCH_INVALID(feedback.pressure_active, 1);
	BATCH_INVALID(feedback.congestion, 101);
	BATCH_INVALID(feedback.congestion_enter, 501);
	BATCH_INVALID(feedback.congestion_exit, 201);
	BATCH_INVALID(feedback.congestion_blocked, 1);
#undef BATCH_INVALID
	/* The higher-gain entry cannot bypass any per-candidate refusal.
	 * Native noswap/locked/pinned exclusions arrive as EXCLUDED, not a
	 * filesystem-derived heuristic. Neither fixture proves native facts.
	 */
	candidates[0] = baseline();
#define BATCH_SKIP(field, value) do { \
	candidates[1] = baseline(); candidates[1].cost.released_bytes = 5000; \
	candidates[1].field = (value); \
	expect_batch(candidates, 2, 9, 1, SWAPZ_RECLAIM_BATCH_SELECTED, 0, 1854, 2); \
} while (0)
	BATCH_SKIP(eligibility, SWAPZ_RECLAIM_EXCLUDED);
	BATCH_SKIP(mm_selected, 0);
	BATCH_SKIP(recency, SWAPZ_RECLAIM_REFERENCED);
	BATCH_SKIP(source_live, 0);
	BATCH_SKIP(feedback.refault, 300);
	BATCH_SKIP(extent_blocks, 3);
	BATCH_SKIP(cost.released_bytes, 420);
	BATCH_SKIP(cost.released_bytes, 419);
	BATCH_SKIP(staging_request_bytes, 0);
	BATCH_SKIP(workspace_request_bytes, 131073);
	BATCH_SKIP(pin_bytes, 16385);
	BATCH_SKIP(additional_gc_debt_bytes, 8193);
#undef BATCH_SKIP
	/* Exercise hysteresis through the batch path, not merely the scalar path. */
	candidates[1] = baseline(); candidates[1].cost.released_bytes = 5000;
	candidates[0].feedback.pressure_active = candidates[1].feedback.pressure_active = 1;
	candidates[0].feedback.pressure = candidates[1].feedback.pressure = 401;
	expect_batch(candidates, 2, 9, 1, SWAPZ_RECLAIM_BATCH_SELECTED, 1, 4580, 2);
	candidates[0].feedback.pressure = candidates[1].feedback.pressure = 400;
	expect_batch(candidates, 2, 9, 1, SWAPZ_RECLAIM_BATCH_NO_GAIN, none, 0, 2);
	candidates[0] = baseline();
	candidates[1] = baseline(); candidates[1].cost.released_bytes = 5000;
	candidates[1].feedback.refault_blocked = 1;
	candidates[1].feedback.refault = 101;
	expect_batch(candidates, 2, 9, 1, SWAPZ_RECLAIM_BATCH_SELECTED, 0, 1854, 2);
	candidates[1].feedback.refault = 100;
	expect_batch(candidates, 2, 9, 1, SWAPZ_RECLAIM_BATCH_SELECTED, 1, 4580, 2);
	candidates[0].feedback.congestion_blocked = candidates[1].feedback.congestion_blocked = 1;
	candidates[0].feedback.congestion = candidates[1].feedback.congestion = 201;
	expect_batch(candidates, 2, 9, 1, SWAPZ_RECLAIM_BATCH_NO_GAIN, none, 0, 2);
	candidates[0].feedback.congestion = candidates[1].feedback.congestion = 200;
	expect_batch(candidates, 2, 9, 1, SWAPZ_RECLAIM_BATCH_SELECTED, 1, 4580, 2);
	/* A hot shmem page and a native-excluded (e.g. noswap) entry cannot win. */
	candidates[1].eligibility = SWAPZ_RECLAIM_ELIGIBLE_SHMEM;
	candidates[1].recency = SWAPZ_RECLAIM_REFERENCED;
	expect_batch(candidates, 2, 9, 1, SWAPZ_RECLAIM_BATCH_SELECTED, 0, 1854, 2);
	candidates[1].eligibility = SWAPZ_RECLAIM_EXCLUDED;
	candidates[1].recency = SWAPZ_RECLAIM_COLD;
	candidates[0].eligibility = SWAPZ_RECLAIM_EXCLUDED;
	expect_batch(candidates, 2, 9, 1, SWAPZ_RECLAIM_BATCH_NO_GAIN, none, 0, 2);
	/* Exclusion and other early scalar refusals cannot hide a contradictory
	 * shared snapshot or overflowing retained cost. */
	candidates[0] = baseline();
	for (swapz_u32 index = 0; index < 2; ++index) {
		candidates[1] = baseline();
		candidates[1].eligibility = index ? SWAPZ_RECLAIM_ELIGIBLE_SHMEM : SWAPZ_RECLAIM_EXCLUDED;
		candidates[1].recency = SWAPZ_RECLAIM_REFERENCED;
#define SKIPPED_INVALID(field, value) do { \
	struct swapz_reclaim_snapshot saved = candidates[1]; \
	candidates[1].field = (value); \
	expect_batch(candidates, 2, 9, 1, SWAPZ_RECLAIM_BATCH_INVALID, none, 0, 2); \
	candidates[1] = saved; \
} while (0)
		SKIPPED_INVALID(staging.used_bytes, 1);
		SKIPPED_INVALID(workspace.limit_bytes, 0);
		SKIPPED_INVALID(pins.used_bytes, 1);
		SKIPPED_INVALID(gc_debt.limit_bytes, 0);
		SKIPPED_INVALID(feedback.pressure, 599);
		SKIPPED_INVALID(feedback.congestion, 500);
		SKIPPED_INVALID(cost.mapping_bytes, UINT64_MAX);
#undef SKIPPED_INVALID
	}
	candidates[1] = baseline();
	candidates[1].memcg_limit = 0;
	candidates[1].cost.mapping_bytes = UINT64_MAX;
	expect_batch(candidates, 2, 9, 1, SWAPZ_RECLAIM_BATCH_INVALID, none, 0, 2);
	candidates[1] = baseline();
	candidates[1].staging_request_bytes = 0;
	candidates[1].cost.mapping_bytes = UINT64_MAX;
	expect_batch(candidates, 2, 9, 1, SWAPZ_RECLAIM_BATCH_INVALID, none, 0, 2);
	/* Peer fairness: identical global credits, distinct group usage. */
	candidates[0] = baseline(); candidates[0].global_used = 2;
	candidates[0].peer_memcg_waiting = 1;
	candidates[1] = candidates[0]; candidates[1].memcg_used = 2;
	candidates[1].cost.released_bytes = 5000;
	expect_batch(candidates, 2, 9, 1, SWAPZ_RECLAIM_BATCH_SELECTED, 0, 1854, 2);
	candidates[1].memcg_used = 1;
	expect_batch(candidates, 2, 9, 1, SWAPZ_RECLAIM_BATCH_SELECTED, 1, 4580, 2);
	candidates[0].foreground_read_pending = candidates[1].foreground_read_pending = 1;
	expect_batch(candidates, 2, 9, 1, SWAPZ_RECLAIM_BATCH_NO_GAIN, none, 0, 2);
	candidates[0].foreground_read_pending = candidates[1].foreground_read_pending = 0;
	candidates[0].global_used = candidates[1].global_used = 5;
	expect_batch(candidates, 2, 9, 1, SWAPZ_RECLAIM_BATCH_NO_GAIN, none, 0, 2);
	/* Shared budget exhaustion is a coherent refusal, not a mismatch. */
#define SHARED_EXHAUSTED(field, value) do { \
	candidates[0] = candidates[1] = baseline(); \
	candidates[0].field = candidates[1].field = (value); \
	expect_batch(candidates, 2, 9, 1, SWAPZ_RECLAIM_BATCH_NO_GAIN, none, 0, 2); \
} while (0)
	SHARED_EXHAUSTED(staging.used_bytes, 16384);
	SHARED_EXHAUSTED(workspace.limit_bytes, 0);
	SHARED_EXHAUSTED(pins.limit_bytes, 0);
	SHARED_EXHAUSTED(gc_debt.limit_bytes, 0);
	SHARED_EXHAUSTED(foreground_read_pending, 1);
#undef SHARED_EXHAUSTED
	candidates[1].cost.mapping_bytes = UINT64_MAX;
	expect_batch(candidates, 2, 9, 1, SWAPZ_RECLAIM_BATCH_INVALID, none, 0, 2);
	/* Maximum bounded traversal and late stale refusal; all equal ties
	 * preserve index zero, and one later gain wins exactly once.
	 */
	for (swapz_u32 index = 0; index < SWAPZ_RECLAIM_BATCH_MAX; ++index)
		candidates[index] = baseline();
	expect_batch(candidates, SWAPZ_RECLAIM_BATCH_MAX, 9, 1,
		     SWAPZ_RECLAIM_BATCH_SELECTED, 0, 1854, SWAPZ_RECLAIM_BATCH_MAX);
	candidates[SWAPZ_RECLAIM_BATCH_MAX - 1U].cost.released_bytes = UINT64_MAX;
	expect_batch(candidates, SWAPZ_RECLAIM_BATCH_MAX, 9, 1, SWAPZ_RECLAIM_BATCH_SELECTED,
		     SWAPZ_RECLAIM_BATCH_MAX - 1U, UINT64_MAX - 420U, SWAPZ_RECLAIM_BATCH_MAX);
	candidates[SWAPZ_RECLAIM_BATCH_MAX - 1U].epoch = 8;
	expect_batch(candidates, SWAPZ_RECLAIM_BATCH_MAX, 9, 1,
		     SWAPZ_RECLAIM_BATCH_STALE, none, 0, SWAPZ_RECLAIM_BATCH_MAX);
	for (swapz_u32 index = 0; index < SWAPZ_RECLAIM_BATCH_MAX; ++index) {
		candidates[index] = baseline(); candidates[index].cost.released_bytes = 420;
	}
	expect_batch(candidates, SWAPZ_RECLAIM_BATCH_MAX, 9, 1,
		     SWAPZ_RECLAIM_BATCH_NO_GAIN, none, 0, SWAPZ_RECLAIM_BATCH_MAX);
	printf("PASS batch_assertions=%u max_examined=%u batch_advice=%zu caller_batch=%zu\n",
	       checks - before, SWAPZ_RECLAIM_BATCH_MAX, sizeof(struct swapz_reclaim_batch_advice),
	       sizeof(candidates));
}

int main(void)
{
	struct swapz_reclaim_snapshot snapshot = {0};
	unsigned directed = 0;
	expect(NULL, SWAPZ_RECLAIM_UNKNOWN, 0);
	expect(&snapshot, SWAPZ_RECLAIM_UNKNOWN, 0);
	snapshot = baseline();
	expect(&snapshot, SWAPZ_RECLAIM_OPTIONAL_ADVICE, 1854);
	CASE(facts_valid, 0, UNKNOWN);
	CASE(release_valid, 0, UNKNOWN);
	CASE(costs_valid, 0, UNKNOWN);
	CASE(budgets_valid, 0, UNKNOWN);
	CASE(feedback_valid, 0, UNKNOWN);
	CASE(epoch, 0, STALE);
	CASE(candidate_epoch, 8, STALE);
	CASE(recency_epoch, 8, STALE);
	CASE(memcg_epoch, 8, STALE);
	CASE(mm_selected, 0, MM_INELIGIBLE);
	CASE(source_live, 0, MM_INELIGIBLE);
	CASE(profile_valid, 0, MM_INELIGIBLE);
	CASE(eligibility, SWAPZ_RECLAIM_ELIGIBILITY_UNKNOWN, MM_INELIGIBLE);
	CASE(eligibility, SWAPZ_RECLAIM_EXCLUDED, MM_INELIGIBLE);
	CASE(recency, SWAPZ_RECLAIM_RECENCY_UNKNOWN, HOT);
	CASE(recency, SWAPZ_RECLAIM_REFERENCED, HOT);
	snapshot = baseline(); snapshot.eligibility = SWAPZ_RECLAIM_ELIGIBLE_SHMEM;
	expect(&snapshot, SWAPZ_RECLAIM_OPTIONAL_ADVICE, 1854);
	snapshot.recency = SWAPZ_RECLAIM_REFERENCED;
	expect(&snapshot, SWAPZ_RECLAIM_HOT, 0);
	snapshot.eligibility = SWAPZ_RECLAIM_EXCLUDED;
	expect(&snapshot, SWAPZ_RECLAIM_MM_INELIGIBLE, 0);
	CASE(payload_bytes, 0, LENGTH);
	CASE(payload_bytes, SWAPZ_MAX_COMPRESSED + 1U, LENGTH);
	CASE(logical_bytes, SWAPZ_BLOCK_BYTES - 1U, LENGTH);
	CASE(extent_blocks, 0, LENGTH);
	CASE(extent_blocks, 3, LENGTH);
	CASE(extent_blocks, SWAPZ_MAX_BLOCKS + 1U, LENGTH);
	snapshot = baseline(); snapshot.payload_bytes = SWAPZ_MAX_COMPRESSED;
	snapshot.pin_bytes = SWAPZ_MAX_COMPRESSED; snapshot.extent_blocks = SWAPZ_MAX_BLOCKS;
	expect(&snapshot, SWAPZ_RECLAIM_OPTIONAL_ADVICE, 1854);
	CASE(feedback.pressure, 599, PRESSURE);
	CASE(feedback.pressure, 1001, UNKNOWN);
	CASE(feedback.pressure_exit, 600, UNKNOWN);
	CASE(feedback.pressure_active, 2, UNKNOWN);
	snapshot = baseline(); snapshot.feedback.pressure_active = 1;
	snapshot.feedback.pressure = 401;
	expect(&snapshot, SWAPZ_RECLAIM_OPTIONAL_ADVICE, 1854);
	snapshot.feedback.pressure = 400;
	expect(&snapshot, SWAPZ_RECLAIM_PRESSURE, 0);
	CASE(feedback.refault, 300, REFAULT);
	CASE(feedback.refault_enter, 1001, UNKNOWN);
	snapshot = baseline(); snapshot.feedback.refault_blocked = 1; snapshot.feedback.refault = 101;
	expect(&snapshot, SWAPZ_RECLAIM_REFAULT, 0);
	snapshot.feedback.refault = 100;
	expect(&snapshot, SWAPZ_RECLAIM_OPTIONAL_ADVICE, 1854);
	CASE(feedback.congestion, 500, CONGESTION);
	CASE(feedback.congestion_exit, 500, UNKNOWN);
	snapshot = baseline(); snapshot.feedback.congestion_blocked = 1; snapshot.feedback.congestion = 201;
	expect(&snapshot, SWAPZ_RECLAIM_CONGESTION, 0);
	snapshot.feedback.congestion = 200;
	expect(&snapshot, SWAPZ_RECLAIM_OPTIONAL_ADVICE, 1854);
	CASE(foreground_read_pending, 1, READ_PRIORITY);
	CASE(foreground_read_pending, 2, UNKNOWN);
	CASE(ordinary_reserve, 0, GLOBAL_CREDIT);
	CASE(read_reserve, 0, GLOBAL_CREDIT);
	CASE(global_limit, 0, GLOBAL_CREDIT);
	CASE(ordinary_reserve, UINT32_MAX, GLOBAL_CREDIT);
	CASE(read_reserve, UINT32_MAX, GLOBAL_CREDIT);
	CASE(global_used, 5, GLOBAL_CREDIT);
	CASE(memcg_limit, 0, MEMCG_CREDIT);
	CASE(memcg_used, 1, MEMCG_CREDIT);
	CASE(memcg_fair_limit, 5, MEMCG_CREDIT);
	CASE(staging_request_bytes, 2209, STAGING);
	CASE(staging.used_bytes, 12289, STAGING);
	CASE(staging.used_bytes, UINT64_MAX, STAGING);
	CASE(workspace_request_bytes, 63, WORKSPACE);
	CASE(cost.decoder_bytes, 4096, WORKSPACE);
	CASE(workspace.limit_bytes, 4095, WORKSPACE);
	CASE(pin_bytes, 2209, PIN);
	CASE(cost.extra_pin_bytes, 2275, PIN);
	CASE(pins.limit_bytes, 2273, PIN);
	CASE(gc_debt.used_bytes, 4097, GC_DEBT);
	CASE(additional_gc_debt_bytes, UINT64_MAX, GC_DEBT);
	CASE(free_storage_blocks, 2, STORAGE);
	CASE(storage_reserve_blocks, UINT64_MAX, STORAGE);
	CASE(cost.descriptor_bytes, UINT64_MAX, OVERFLOW);
	CASE(cost.released_bytes, 0, NO_GAIN);
	CASE(cost.released_bytes, 419, NO_GAIN);
	CASE(cost.released_bytes, 420, NO_GAIN);
	snapshot = baseline(); snapshot.cost.released_bytes = 421;
	expect(&snapshot, SWAPZ_RECLAIM_OPTIONAL_ADVICE, 1);
	snapshot = baseline(); snapshot.cost.released_bytes = UINT64_MAX;
	expect(&snapshot, SWAPZ_RECLAIM_OPTIONAL_ADVICE, UINT64_MAX - 420U);
	snapshot = baseline(); snapshot.cost.descriptor_bytes = UINT64_MAX - 324U;
	expect(&snapshot, SWAPZ_RECLAIM_NO_GAIN, 0); /* exact sum UINT64_MAX */
	snapshot.cost.descriptor_bytes++;
	expect(&snapshot, SWAPZ_RECLAIM_OVERFLOW, 0);
	/* No incremental source pin double-count, zero-cost preprovisioned
	 * staging still consumes real capacity. */
	snapshot = baseline(); snapshot.cost = (struct swapz_reclaim_cost){.released_bytes = 1};
	expect(&snapshot, SWAPZ_RECLAIM_OPTIONAL_ADVICE, 1);
	snapshot.staging.used_bytes = snapshot.staging.limit_bytes;
	expect(&snapshot, SWAPZ_RECLAIM_STAGING, 0);
	/* Dedicated R126 decoder overhead defeats tiny offered work; these
	 * are host-size inputs, never measured native allocator release. */
	snapshot = baseline(); snapshot.cost.decoder_bytes = 95992;
	snapshot.workspace_request_bytes = 100088;
	expect(&snapshot, SWAPZ_RECLAIM_NO_GAIN, 0);
	/* Two groups share one optional credit pool. Caller owns all mutations. */
	snapshot = baseline(); snapshot.peer_memcg_waiting = 1;
	snapshot.global_used = 2; snapshot.memcg_used = 2;
	expect(&snapshot, SWAPZ_RECLAIM_MEMCG_CREDIT, 0);
	snapshot.memcg_used = 0;
	expect(&snapshot, SWAPZ_RECLAIM_OPTIONAL_ADVICE, 1854);
	snapshot.global_used = 4; snapshot.memcg_used = 2;
	expect(&snapshot, SWAPZ_RECLAIM_MEMCG_CREDIT, 0);
	snapshot.memcg_used = 1;
	expect(&snapshot, SWAPZ_RECLAIM_OPTIONAL_ADVICE, 1854);
	snapshot.global_used = 5;
	expect(&snapshot, SWAPZ_RECLAIM_GLOBAL_CREDIT, 0);
	/* Ranking advice preserves ordering by positive conservative gain. */
	snapshot = baseline();
	struct swapz_reclaim_advice low = swapz_reclaim_decide(&snapshot);
	snapshot.cost.released_bytes++;
	struct swapz_reclaim_advice high = swapz_reclaim_decide(&snapshot);
	CHECK(high.net_gain_bytes > low.net_gain_bytes);
	directed = checks;
	/* Exhaustive small credit geometry: verify refusal precedence and
	 * all reserve/fair caps with independent widened reference arithmetic. */
	unsigned combinations = 0;
	for (swapz_u32 limit = 0; limit <= 8; ++limit)
	for (swapz_u32 ordinary = 0; ordinary <= 3; ++ordinary)
	for (swapz_u32 read = 0; read <= 3; ++read)
	for (swapz_u32 used = 0; used <= 9; ++used)
	for (swapz_u32 group = 0; group <= 5; ++group)
	for (swapz_u8 waiting = 0; waiting <= 1; ++waiting) {
		snapshot = baseline(); snapshot.global_limit = limit;
		snapshot.ordinary_reserve = ordinary; snapshot.read_reserve = read;
		snapshot.global_used = used; snapshot.memcg_used = group;
		snapshot.peer_memcg_waiting = waiting;
		enum swapz_reclaim_reason expected = SWAPZ_RECLAIM_OPTIONAL_ADVICE;
		if (!ordinary || !read || (swapz_u64)used + ordinary + read >= limit)
			expected = SWAPZ_RECLAIM_GLOBAL_CREDIT;
		else if (group > used || group >= 4U || (waiting && group >= 2U))
			expected = SWAPZ_RECLAIM_MEMCG_CREDIT;
		expect(&snapshot, expected, expected == SWAPZ_RECLAIM_OPTIONAL_ADVICE ? 1854U : 0U);
		++combinations;
	}
	printf("PASS directed_assertions=%u credit_combinations=%u assertions=%u snapshot=%zu advice=%zu cost=%zu feedback=%zu budget=%zu\n",
	       directed, combinations, checks, sizeof(snapshot), sizeof(struct swapz_reclaim_advice),
	       sizeof(struct swapz_reclaim_cost), sizeof(struct swapz_reclaim_feedback), sizeof(struct swapz_reclaim_budget));
	batch_tests();
	return 0;
}
