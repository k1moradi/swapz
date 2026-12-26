/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef SWAPZ_WINDOW_POLICY_H
#define SWAPZ_WINDOW_POLICY_H

#include "codec.h"

struct bio;

/* A window of more records than this does not wait for its lower WRITE. */
#define SWAPZ_WINDOW_DETACH_MIN_RECORDS 4U
/* With this many records staged, an idle device gets them at once. */
#define SWAPZ_WORK_CONSERVING_HAND_RECORDS 8U

/* Prepared bytes and upper completion ownership remain with the worker. */
struct swapz_pending_bio {
	struct bio *bio;
	swapz_u32 logical;
	swapz_u32 payload_crc32c;
	swapz_u16 length;
	swapz_u8 payload_crc32c_valid;
	swapz_u8 encoding;
	/* True only for the complete 4KiB incompressible fallback. */
	swapz_u8 raw;
};

/*
 * Equal-length accepted compressed records retain their exact input order
 * under the production greedy ordering: largest is always the earliest
 * remaining record and, when a 4KiB complement exists, the chosen partner
 * is the next earliest remaining record. This permits a linear identity
 * mapping instead of repeated O(n^2) greedy scans for common homogeneous
 * workloads, with unchanged plan, physical placement and BIO ordering.
 *
 * Caller has already fenced duplicate logical pages and barriers before
 * preparing this bounded window. RAW or invalid lengths use the original
 * general sorting path, not an assumed compressed record.
 */
static inline int swapz_window_uniform_compressed(
		const struct swapz_pending_bio *pending, swapz_u8 count)
{
	swapz_u16 length;
	swapz_u8 index;

	if (!pending || !count || count > SWAPZ_MAX_RECORDS ||
	    pending[0].raw || !pending[0].length ||
	    pending[0].length > SWAPZ_MAX_COMPRESSED)
		return 0;
	length = pending[0].length;
	for (index = 1; index < count; ++index)
		if (pending[index].raw || pending[index].length != length)
			return 0;
	return 1;
}

/*
 * RAW-for-latency trade. Skipping inline LZ4 for an unprepared head saves
 * that page's compression time of lower idle, but a RAW record occupies a
 * whole block where the compressed one needs about half, so it costs about
 * half a block of extra lower WRITE service (and host writes) later. Per-block
 * service measured from whole requests includes fixed latency and is an upper
 * bound on the marginal block cost, so this errs toward RAW when compression
 * is slow. Without both samples it chooses RAW.
 */
static inline int swapz_window_raw_hand_pays(
		unsigned long long lz4_page_ewma_ns,
		unsigned long long block_service_ewma_ns)
{
	if (!lz4_page_ewma_ns || !block_service_ewma_ns)
		return 1;
	/* Equivalent threshold without overflowing a 64-bit timing sample. */
	return lz4_page_ewma_ns > block_service_ewma_ns / 2U;
}

/* 1/8 EWMA for ordered-owner lower service and observed LZ4 page samples. */
static inline unsigned long long swapz_window_ewma_update(
		unsigned long long ewma_ns, unsigned long long sample_ns)
{
	if (!sample_ns)
		return ewma_ns;
	if (!ewma_ns)
		return sample_ns;
	return ewma_ns - ewma_ns / 8U + sample_ns / 8U;
}

/*
 * Report elapsed wall-time for a completed synchronous section. The Linux
 * monotonic clock normally advances; a reversed sample is NOT elapsed work
 * and must not underflow an unsigned counter. This does not measure CPU
 * cycles, host device saturation, or upper BIO queueing.
 */
static inline unsigned long long swapz_elapsed_ns(unsigned long long start_ns,
						 unsigned long long end_ns)
{
	return end_ns >= start_ns ? end_ns - start_ns : 0;
}

#endif
