/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef SWAPZ_TRIM_POLICY_H
#define SWAPZ_TRIM_POLICY_H

#include "codec.h"

/*
 * When is a TRIM worth sending? Only if it tells the device something new and
 * the device can act on it:
 *  - the device supports DISCARD and has not failed it repeatedly;
 *  - the range covers whole device units (often 4 MiB on SD cards), because
 *    devices ignore the rest;
 *  - the data is not about to be overwritten, which has the same effect;
 *  - no accepted I/O waits, and TRIM stays below 1/20 of the time.
 */
#define SWAPZ_TRIM_PROOF_PAGES_PER_SEGMENT 131072U
#define SWAPZ_TRIM_COMMAND_SEGMENTS 64U
#define SWAPZ_TRIM_PASS_NS 20000000ULL
#define SWAPZ_TRIM_TIME_SHARE 20U
#define SWAPZ_TRIM_MAX_FAILURES 3U

/* Dead segments to collect until one scan of the map is worth its cost. */
static inline swapz_u32 swapz_trim_batch_segments(swapz_u32 logical_pages)
{
	swapz_u32 segments = logical_pages / SWAPZ_TRIM_PROOF_PAGES_PER_SEGMENT;

	return segments ? segments : 1U;
}

/* All positions are sectors of one block device. Its units start at
 * phase + n * unit, with phase < unit. */
struct swapz_trim_range {
	swapz_u64 start;
	swapz_u64 end;
};

static inline swapz_u64 swapz_trim_round_down(swapz_u64 sector, swapz_u32 unit,
					      swapz_u32 phase)
{
	if (sector < phase)
		return 0;
	return sector - (sector - phase) % unit;
}

static inline swapz_u64 swapz_trim_round_up(swapz_u64 sector, swapz_u32 unit,
					    swapz_u32 phase)
{
	swapz_u64 down;

	if (sector <= phase)
		return phase;
	down = swapz_trim_round_down(sector, unit, phase);
	return down == sector ? sector : down + unit;
}

/*
 * [run_start, run_end) is contiguous and entirely dead. The segments that begin
 * at first..last inside it still need TRIM. Return the whole units inside the
 * run that serve them; start == end means that no unit is completely dead yet.
 */
static inline struct swapz_trim_range swapz_trim_select(
	swapz_u64 run_start, swapz_u64 run_end, swapz_u64 first, swapz_u64 last,
	swapz_u32 segment_sectors, swapz_u32 unit, swapz_u32 phase)
{
	swapz_u64 inner_start = swapz_trim_round_up(run_start, unit, phase);
	swapz_u64 inner_end = swapz_trim_round_down(run_end, unit, phase);
	struct swapz_trim_range range;

	if (unit < segment_sectors) {
		range.start = swapz_trim_round_down(first, unit, phase);
		range.end = swapz_trim_round_up(last + segment_sectors, unit,
						phase);
	} else {
		/* A segment belongs to the unit that holds its middle. */
		range.start = swapz_trim_round_down(
			first + segment_sectors / 2U, unit, phase);
		range.end = swapz_trim_round_up(
			last + segment_sectors / 2U + 1U, unit, phase);
	}
	if (range.start < inner_start)
		range.start = inner_start;
	if (range.end > inner_end)
		range.end = inner_end;
	if (range.start >= range.end)
		range.start = range.end = 0;
	return range;
}

/* A segment counts as trimmed once the unit holding its middle was sent. */
static inline int swapz_trim_covers(struct swapz_trim_range range,
				    swapz_u64 segment_start,
				    swapz_u32 segment_sectors)
{
	swapz_u64 middle = segment_start + segment_sectors / 2U;

	return middle >= range.start && middle < range.end;
}

#endif
