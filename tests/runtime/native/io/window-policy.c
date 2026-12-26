// SPDX-License-Identifier: GPL-2.0-only
/*
 * Execute the exact predicates included by the production DM worker. They do
 * not emulate Linux BIO completion or loaded lower I/O.
 */
#include <errno.h>
#include <limits.h>
#include <stdio.h>
#include <string.h>
#include "window-policy.h"

#define CHECK(x) do { if (!(x)) { \
	fprintf(stderr, "%s:%d failed %s\n", __FILE__, __LINE__, #x); \
	return 1; \
} } while (0)

static int test_uniform_compressed_identity_sort_safety(void)
{
	struct swapz_pending_bio batch[SWAPZ_MAX_RECORDS] = { 0 };
	struct swapz_pending_bio snapshot[SWAPZ_MAX_RECORDS];
	swapz_u8 i;

	CHECK(!swapz_window_uniform_compressed(NULL, 1));
	CHECK(!swapz_window_uniform_compressed(batch, 0));
	CHECK(!swapz_window_uniform_compressed(batch, SWAPZ_MAX_RECORDS + 1));
	for (i = 0; i < SWAPZ_MAX_RECORDS; ++i) {
		batch[i].logical = 100 + i;
		batch[i].length = 2073;
	}
	memcpy(snapshot, batch, sizeof(batch));
	CHECK(swapz_window_uniform_compressed(batch, 1));
	CHECK(swapz_window_uniform_compressed(batch, 7));
	CHECK(swapz_window_uniform_compressed(batch, SWAPZ_MAX_RECORDS));
	CHECK(!memcmp(batch, snapshot, sizeof(batch)));
	batch[SWAPZ_MAX_RECORDS - 1].length = 2072;
	CHECK(!swapz_window_uniform_compressed(batch, SWAPZ_MAX_RECORDS));
	CHECK(swapz_window_uniform_compressed(batch, 7));
	batch[SWAPZ_MAX_RECORDS - 1].length = 2073;
	batch[0].raw = 1;
	CHECK(!swapz_window_uniform_compressed(batch, 7));
	batch[0].raw = 0;
	batch[3].raw = 1;
	CHECK(!swapz_window_uniform_compressed(batch, 7));
	batch[3].raw = 0;
	batch[2].length = 0;
	CHECK(!swapz_window_uniform_compressed(batch, 7));
	batch[2].length = 2073;
	batch[0].length = SWAPZ_MAX_COMPRESSED + 1U;
	CHECK(!swapz_window_uniform_compressed(batch, 7));
	/* Tiny uniform compressed payloads may pair into a 4KiB block;
	 * the greedy ordering is still first-then-next, i.e. identity. */
	for (i = 0; i < SWAPZ_MAX_RECORDS; ++i)
		batch[i].length = 500;
	CHECK(swapz_window_uniform_compressed(batch, 8));
	/* RAW controls and mixed entropy retain the greedy fallback. */
	batch[4].length = SWAPZ_BLOCK_BYTES;
	batch[4].raw = 1;
	CHECK(!swapz_window_uniform_compressed(batch, 8));
	return 0;
}

static int test_lower_service_ewma(void)
{
	unsigned long long ewma = 0;

	CHECK(swapz_window_ewma_update(0, 0) == 0);
	ewma = swapz_window_ewma_update(ewma, 160000ULL);
	CHECK(ewma == 160000ULL);
	CHECK(swapz_window_ewma_update(ewma, 0) == ewma);
	ewma = swapz_window_ewma_update(ewma, 240000ULL);
	CHECK(ewma == 170000ULL);
	return 0;
}

static int test_raw_hand_pays_only_for_slow_compression(void)
{
	/* Without both measurements choose RAW. */
	CHECK(swapz_window_raw_hand_pays(0, 38000ULL));
	CHECK(swapz_window_raw_hand_pays(900ULL, 0));
	/* Sub-microsecond LZ4 never beats tens of microseconds per block. */
	CHECK(!swapz_window_raw_hand_pays(900ULL, 38000ULL));
	CHECK(!swapz_window_raw_hand_pays(900ULL, 6500ULL));
	/* Slow compression in front of a fast device prefers RAW. */
	CHECK(swapz_window_raw_hand_pays(4000ULL, 6500ULL));
	/* The 2*LZ4 comparison used to wrap above ULLONG_MAX/2. */
	CHECK(!swapz_window_raw_hand_pays(ULLONG_MAX / 2ULL, ULLONG_MAX));
	CHECK(swapz_window_raw_hand_pays(ULLONG_MAX / 2ULL + 1ULL,
						 ULLONG_MAX));
	CHECK(swapz_window_raw_hand_pays(ULLONG_MAX, ULLONG_MAX));
	CHECK(!swapz_window_raw_hand_pays(3250ULL, 6500ULL));
	CHECK(swapz_window_raw_hand_pays(3251ULL, 6500ULL));
	CHECK(!swapz_window_raw_hand_pays(2ULL, 5ULL));
	CHECK(swapz_window_raw_hand_pays(3ULL, 5ULL));
	return 0;
}

static int test_section_wall_ns_never_underflows(void)
{
	CHECK(swapz_elapsed_ns(100, 170) == 70ULL);
	CHECK(swapz_elapsed_ns(100, 100) == 0ULL);
	CHECK(swapz_elapsed_ns(170, 100) == 0ULL);
	CHECK(swapz_elapsed_ns(0, ULLONG_MAX) == ULLONG_MAX);
	CHECK(swapz_elapsed_ns(ULLONG_MAX, 0) == 0ULL);
	return 0;
}

int main(void)
{
	int passed = 0;

	CHECK(test_uniform_compressed_identity_sort_safety() == 0); passed++;
	CHECK(test_lower_service_ewma() == 0); passed++;
	CHECK(test_raw_hand_pays_only_for_slow_compression() == 0); passed++;
	CHECK(test_section_wall_ns_never_underflows() == 0); passed++;
	printf("SWAPZ_WINDOW_POLICY_TESTS_PASS=%d\n", passed);
	return 0;
}
