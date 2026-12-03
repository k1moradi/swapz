/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef SWAPZ_NATIVE_ORDINARY_FACTS_H
#define SWAPZ_NATIVE_ORDINARY_FACTS_H

#ifdef SWAPZ_ROUND120_ORDINARY_FACTS_TEST
#ifdef SWAPZ_ORDINARY_FACTS_HOST_TEST
#include "native-ordinary-facts-host.h"
#else
#include <linux/types.h>
#endif

enum swapz_ordinary_fact_stage {
	SWAPZ_ORD_FACT_STORED = 1,
	SWAPZ_ORD_FACT_EVICT_SELECTED,
	SWAPZ_ORD_FACT_MAP_PUBLISHED,
	SWAPZ_ORD_FACT_WRITE_COMPLETE,
	SWAPZ_ORD_FACT_READ_COMPLETE
};
struct swapz_ordinary_fact {
	u64 area_epoch, target, slot, store, cookie, operation, map_generation;
	u32 swap_type, generation, stage, status, logical_bytes;
};
/* Hint only. Producers must hold their real objects/views through append. */
bool swapz_ordinary_facts_active(void);
u64 swapz_ordinary_facts_mint(void);
bool swapz_ordinary_facts_append(const struct swapz_ordinary_fact *fact,
				const void *page, size_t length);
void swapz_ordinary_facts_invalidate(void);

#define SWAPZ_ORD_FACT_MAX_PAGES 16U
#define SWAPZ_ORD_FACT_MAX_OPERATIONS 32U
#define SWAPZ_ORD_FACT_MAX_RECORDS 274U
#define SWAPZ_ORD_FACT_PAGE_BYTES 4096U

/* Internal memory records, not a wire ABI. No native binding or durability. */
struct swapz_ordinary_fact_record {
	struct swapz_ordinary_fact fact;
	u32 sequence, page_length;
	u8 page[SWAPZ_ORD_FACT_PAGE_BYTES];
};

/* Cold, private owner calls only; no positive caller is installed. Serialized
 * internally. Scope is a value, not an admission grant. No restart, even
 * after release. Init failure before allocation may be retried.
 *
 * Stop closes the permanent gate. Join callback must actually revoke producer
 * entry and join ALL pre-entry/deferred callers (including inactive hints)
 * before returning true. It may sleep but must not reenter cold APIs. Failed
 * join retains storage and permanently loses evidence; retry is for safe
 * release only. The gate never retains a borrowed pointer outside its lock.
 * Export copies only sealed records into private, disjoint owner storage;
 * owner must scrub that copy. No callback, allocation, logging or I/O on the
 * hot path. Supported hot contexts: process/softirq/hardirq, not NMI.
 */
bool swapz_ordinary_facts_init(u64 area_epoch, u64 target, u32 swap_type,
			       u32 capacity);
bool swapz_ordinary_facts_start(void);
bool swapz_ordinary_facts_stop(void);
bool swapz_ordinary_facts_join(bool (*revoke_and_join)(void *), void *context);
bool swapz_ordinary_facts_seal(void);
u32 swapz_ordinary_facts_export(struct swapz_ordinary_fact_record *output,
			       u32 capacity);
bool swapz_ordinary_facts_lost(void);
bool swapz_ordinary_facts_release(void);
#ifdef SWAPZ_ROUND152_OWNER_TEST
/* Source-composed test owner only. Cold calls are serialized by the caller.
 * Acquire a single-use lease BEFORE scheduling a callback (including deferred
 * work); transfer it exclusively, return it after the last callback access.
 * The permanent gate outlives refused entrants. No native caller installed.
 * Join failure is terminal for evidence, retry only permits safe release.
 */
#define SWAPZ_ORD_OWNER_MAX_ENTRANTS 64U
bool swapz_ordinary_test_owner_start(u64 area_epoch, u64 target, u32 swap_type,
                                    u32 capacity);
u32 swapz_ordinary_test_owner_enter(void);
bool swapz_ordinary_test_owner_leave(u32 lease);
bool swapz_ordinary_test_owner_stop(void);
bool swapz_ordinary_test_owner_join(void);
#endif
#endif /* SWAPZ_ROUND120_ORDINARY_FACTS_TEST */
#endif /* SWAPZ_NATIVE_ORDINARY_FACTS_H */
