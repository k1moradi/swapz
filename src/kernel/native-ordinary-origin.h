/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef SWAPZ_NATIVE_ORDINARY_ORIGIN_H
#define SWAPZ_NATIVE_ORDINARY_ORIGIN_H

#if defined(SWAPZ_ROUND120_ORDINARY_FACTS_TEST) && defined(SWAPZ_ROUND121_ORDINARY_ORIGIN_TEST)
/* Fixed R121 private core interface; A1 reconciles the staging include path.
 * No positive caller or symbol export is introduced by this declaration. */
#ifndef SWAPZ_ORDINARY_FACTS_HOST_TEST
#include <linux/types.h>
#endif

struct dm_target;
struct bio;
struct swapz_ordinary_origin {
	u64 scope_identity, session, table_epoch, registration_epoch;
	u64 area_epoch, target, slot, operation;
	u32 swap_type, operation_kind;
};
enum swapz_ordinary_origin_kind {
	SWAPZ_ORD_ORIGIN_WRITE = 1,
	SWAPZ_ORD_ORIGIN_READ
};
bool dm_swapz_ordinary_origin_snapshot(struct dm_target *target,
	struct bio *clone, struct swapz_ordinary_origin *origin);
bool dm_swapz_ordinary_map_note(struct dm_target *target,
	struct bio *clone, const struct swapz_ordinary_origin *origin,
	u64 map_generation);
#endif
#endif
