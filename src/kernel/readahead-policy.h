/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef SWAPZ_READAHEAD_POLICY_H
#define SWAPZ_READAHEAD_POLICY_H

#include "codec.h"

/*
 * A USB stick or SD card takes about as long for 128 KiB as for 4 KiB, because
 * it executes one command at a time. Pages that were swapped out together are
 * packed together and usually return together, so one larger read can replace
 * many commands. On a fast drive the larger read costs more than it saves.
 *
 * Decide from measurements, never from the device type: read a whole chunk
 * when recent misses were close to each other, and only while the commands that
 * chunks really saved cost more time than the chunks.
 */
#define SWAPZ_READAHEAD_BLOCKS 32U
/*
 * Programs that were swapped out side by side come back at different speeds, and
 * each chunk holds pages of several. With 16 copies a chunk was dropped before
 * the slower ones got there. 64 copies (8 MiB) saved 10% to 70% of the commands.
 *
 * Only the first few always have memory. The others get it when a chunk is read
 * while memory is free, and give it back once nobody has used them for a while.
 * A shrinker would not do: with the multi-generational LRU, Linux 7.0 asked the
 * system-wide shrinkers in 2 of 8586 passes and never got the idle copies.
 */
#define SWAPZ_READAHEAD_ENTRIES 64U
#define SWAPZ_READAHEAD_KEPT_ENTRIES 8U
#define SWAPZ_READAHEAD_IDLE_SECONDS 30U
#define SWAPZ_READAHEAD_CHECK_SECONDS 10U
#define SWAPZ_READAHEAD_COPY_BYTES (SWAPZ_READAHEAD_BLOCKS * SWAPZ_BLOCK_BYTES)
#define SWAPZ_READAHEAD_RECENT 16U
/* Expected savings before the first measurement, and how often to try again
 * after chunks stopped paying off. */
#define SWAPZ_READAHEAD_INITIAL_SAVED 4U
#define SWAPZ_READAHEAD_PROBE 64U

struct swapz_readahead_policy {
	swapz_u64 command_ns;	/* average cost of one exact read */
	swapz_u64 chunk_ns;	/* average cost of one chunk */
	swapz_u32 saved_x16;	/* average exact reads that a chunk replaced */
	swapz_u32 refused;
	swapz_u32 recent[SWAPZ_READAHEAD_RECENT]; /* missed chunk + 1, or 0 */
	swapz_u8 next;
};

static inline void swapz_readahead_init(struct swapz_readahead_policy *policy)
{
	swapz_u8 index;

	policy->command_ns = policy->chunk_ns = 0;
	policy->saved_x16 = 16U * SWAPZ_READAHEAD_INITIAL_SAVED;
	policy->refused = 0;
	policy->next = 0;
	for (index = 0; index < SWAPZ_READAHEAD_RECENT; ++index)
		policy->recent[index] = 0;
}

static inline swapz_u64 swapz_readahead_average(swapz_u64 average,
						swapz_u64 sample)
{
	if (!average)
		return sample ? sample : 1U;
	average = average - average / 8U + sample / 8U;
	return average ? average : 1U;
}

/* commands exact reads completed within elapsed_ns, possibly in parallel. */
static inline void swapz_readahead_note_exact(
	struct swapz_readahead_policy *policy, swapz_u64 elapsed_ns,
	swapz_u32 commands)
{
	if (commands)
		policy->command_ns = swapz_readahead_average(
			policy->command_ns, elapsed_ns / commands);
}

static inline void swapz_readahead_note_chunk(
	struct swapz_readahead_policy *policy, swapz_u64 elapsed_ns)
{
	policy->chunk_ns = swapz_readahead_average(policy->chunk_ns, elapsed_ns);
}

/* A chunk left the cache after replacing `saved` further exact reads. */
static inline void swapz_readahead_note_saved(
	struct swapz_readahead_policy *policy, swapz_u32 saved)
{
	policy->saved_x16 = policy->saved_x16 - policy->saved_x16 / 4U +
			    4U * saved;
}

static inline void swapz_readahead_note_miss(
	struct swapz_readahead_policy *policy, swapz_u32 chunk)
{
	policy->recent[policy->next] = chunk + 1U;
	policy->next = (swapz_u8)((policy->next + 1U) % SWAPZ_READAHEAD_RECENT);
}

/* The miss itself is already recorded, so locality needs a second one. */
static inline int swapz_readahead_is_local(
	const struct swapz_readahead_policy *policy, swapz_u32 chunk)
{
	swapz_u32 near = 0;
	swapz_u8 index;

	/* Stored as chunk + 1: the same chunk or either neighbour. */
	for (index = 0; index < SWAPZ_READAHEAD_RECENT; ++index)
		if (policy->recent[index] && policy->recent[index] >= chunk &&
		    policy->recent[index] <= chunk + 2U)
			near++;
	return near >= 2U;
}

/* newest_saved: what the newest chunk has saved so far. A stream proves its
 * worth there long before its first chunk leaves the cache. */
static inline int swapz_readahead_pays(struct swapz_readahead_policy *policy,
				       swapz_u32 newest_saved)
{
	swapz_u64 gain, cost;
	swapz_u32 saved_x16 = policy->saved_x16;

	if (!policy->command_ns || !policy->chunk_ns)
		return 1;
	if (saved_x16 < 16U * newest_saved)
		saved_x16 = 16U * newest_saved;
	/* One command for the request itself plus the ones it is likely to save.
	 * Ask for a clear gain: the cache copy and wasted transfer cost CPU. */
	gain = policy->command_ns * (16U + saved_x16);
	cost = policy->chunk_ns * 18U;
	if (gain >= cost) {
		policy->refused = 0;
		return 1;
	}
	if (++policy->refused < SWAPZ_READAHEAD_PROBE)
		return 0;
	policy->refused = 0;
	return 1;
}

#endif
