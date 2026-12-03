// SPDX-License-Identifier: GPL-2.0-only
#include "authority.h"
#include "gc-cost.h"

#ifdef __KERNEL__
#include <linux/errno.h>
#include <linux/ktime.h>
#include <linux/printk.h>
#include <linux/sched.h>
#include <linux/stddef.h>
#include <linux/string.h>
#else
#include <errno.h>
#include <stddef.h>
#include <string.h>
#endif


#ifdef SWAPZ_SHARED_ORIGINAL_TEST
static int shared_packed_geometry_bounded(const struct swapz_authority *authority)
{
	return authority->logical_pages &&
	       authority->logical_pages <= SWAPZ_SHARED_PACKED_MAX_LOGICAL_PAGES;
}

static struct swapz_shared_original_record *shared_current(
	const struct swapz_authority *a, swapz_u32 logical)
{
	unsigned int index;

	if (!a->original)
		return NULL;
	for (index = 0; index < SWAPZ_SHARED_ORIGINAL_CAPACITY; ++index) {
		struct swapz_shared_original_record *record = &a->original->records[index];

		if (record->is_current && record->spec.logical_page == logical)
			return record;
	}
	return NULL;
}

static int shared_validate(const struct swapz_authority *a, swapz_u32 logical)
{
	const struct swapz_map *map = &a->maps[logical];
	const struct swapz_shared_original_record *record = shared_current(a, logical);

	if (!(map->state & SWAPZ_MAP_ORIGINAL))
		return record ? -EUCLEAN : 0;
	if (!record || !record->decoder || !map->valid || map->raw ||
	    map->extent_blocks != 1U || (map->state & 0x80U) ||
	    memcmp(&record->map, map, sizeof(*map)) ||
	    map->start_block >= a->physical_blocks ||
	    a->extent_classes[map->start_block] != 1U)
		return -EUCLEAN;
	if (!map->shared_extent)
		return map->record_index || map->payload_offset ||
		       a->live_records[map->start_block] != 1U ? -EUCLEAN : 0;
	/* A packed current record remains one exact primary map. Retired
	 * pinned siblings do not contribute to primary liveness. */
	{
		unsigned int index, references = 0;
		swapz_u32 mask = 0;

		if (!map->payload_length || map->payload_length > SWAPZ_MAX_COMPRESSED ||
		    map->payload_length != record->spec.compressed_length ||
		    map->payload_crc32c != record->spec.compressed_crc32c ||
		    map->payload_offset < record->packed_prefix ||
		    map->payload_offset >= SWAPZ_BLOCK_BYTES ||
		    map->payload_length > SWAPZ_BLOCK_BYTES - map->payload_offset)
			return -EUCLEAN;
		for (index = 0; index < SWAPZ_SHARED_ORIGINAL_CAPACITY; ++index) {
			const struct swapz_shared_original_record *sibling =
				&a->original->records[index];
			const struct swapz_map *member = &sibling->map;

			if (member->start_block != map->start_block ||
			    (!sibling->is_current && !sibling->decoder))
				continue;
			if (!sibling->decoder || !member->valid || member->raw ||
			    !member->shared_extent || member->extent_blocks != 1U ||
			    !(member->state & SWAPZ_MAP_ORIGINAL) ||
			    member->payload_length != sibling->spec.compressed_length ||
			    member->payload_crc32c != sibling->spec.compressed_crc32c ||
			    member->payload_offset < sibling->packed_prefix ||
			    member->payload_offset >= SWAPZ_BLOCK_BYTES ||
			    !member->payload_length ||
			    member->payload_length > SWAPZ_BLOCK_BYTES - member->payload_offset ||
			    sibling->sequence != record->sequence ||
			    sibling->packed_prefix != record->packed_prefix ||
			    member->record_index >= SWAPZ_SHARED_ORIGINAL_CAPACITY ||
			    sibling->spec.logical_page >= a->logical_pages ||
			    (sibling->is_current ?
			     memcmp(member, &a->maps[sibling->spec.logical_page], sizeof(*member)) :
			     !sibling->pins) ||
			    (mask & (1U << member->record_index)))
				return -EUCLEAN;
			/* Retired pinned siblings keep immutable ranges. Index order
			 * must agree with descending nonoverlapping offsets. Gaps
			 * are possible after an unpinned sibling retires. */
			if ((!member->record_index &&
			     member->payload_offset + member->payload_length != SWAPZ_BLOCK_BYTES) ||
			    (member->record_index < map->record_index &&
			     map->payload_offset + map->payload_length > member->payload_offset) ||
			    (member->record_index > map->record_index &&
			     member->payload_offset + member->payload_length > map->payload_offset))
				return -EUCLEAN;
			mask |= 1U << member->record_index;
			if (sibling->is_current)
				++references;
		}
		if (!references || references != a->live_records[map->start_block])
			return -EUCLEAN;
	}
	return 0;
}

static void shared_release(struct swapz_shared_original_owner *owner,
			   struct swapz_shared_original_record *record)
{
	if (!record->is_current && !record->pins && record->decoder) {
		owner->decoder_put(owner->context, record->decoder);
		memset(record, 0, sizeof(*record));
	}
}

static void shared_retire(struct swapz_authority *a, swapz_u32 logical)
{
	struct swapz_shared_original_record *record = shared_current(a, logical);

	if (record) {
		record->is_current = 0;
		shared_release(a->original, record);
	}
}

int swapz_shared_original_segment_pinned(const struct swapz_authority *a,
					 swapz_u32 segment)
{
	unsigned int index;

	if (!a || !a->original)
		return 0;
	for (index = 0; index < SWAPZ_SHARED_ORIGINAL_CAPACITY; ++index) {
		const struct swapz_shared_original_record *record = &a->original->records[index];

		if (record->pins &&
		    record->map.start_block / SWAPZ_SEGMENT_BLOCKS == segment)
			return 1;
	}
	return 0;
}

int swapz_shared_original_attach(struct swapz_authority *a,
	struct swapz_shared_original_owner *owner, void *context,
	void (*decoder_put)(void *, void *))
{
	swapz_u32 logical;

	if (!a || !owner || !decoder_put || a->original ||
	    !a->maps || !a->live_records || !a->extent_classes ||
	    a->in_flight || a->batch_pending || a->gc_allocation)
		return -EINVAL;
	for (logical = 0; logical < a->logical_pages; ++logical)
		if (a->maps[logical].state & SWAPZ_MAP_ORIGINAL)
			return -EUCLEAN;
	memset(owner, 0, sizeof(*owner));
	owner->context = context;
	owner->decoder_put = decoder_put;
	a->original = owner;
	return 0;
}

int swapz_shared_original_detach(struct swapz_authority *a)
{
	unsigned int index;

	if (!a || !a->original || a->in_flight || a->batch_pending || a->gc_allocation)
		return -EINVAL;
	for (index = 0; index < SWAPZ_SHARED_ORIGINAL_CAPACITY; ++index)
		if (a->original->records[index].decoder || a->original->pins[index].id)
			return -EBUSY;
	a->original = NULL;
	return 0;
}

static struct swapz_shared_original_record *shared_free(struct swapz_authority *a)
{
	unsigned int index;

	for (index = 0; index < SWAPZ_SHARED_ORIGINAL_CAPACITY; ++index)
		if (!a->original->records[index].decoder)
			return &a->original->records[index];
	return NULL;
}

int swapz_shared_original_preflight(struct swapz_authority *a,
	const struct swapz_authority_import_spec *spec, swapz_u32 generation)
{
	const struct swapz_shared_original_record *old;
	unsigned int index;
	swapz_u8 digest = 0;

	if (!a || !a->original || !spec || spec->logical_page >= a->logical_pages ||
	    !spec->compressed_length || spec->compressed_length > SWAPZ_MAX_COMPRESSED ||
	    (spec->codec != 1U && spec->codec != 2U) || spec->codec_version != 1U ||
	    spec->requested_fua != 1U || !spec->source_entry_identity ||
	    !spec->source_store_generation || !spec->gc_epoch)
		return -EINVAL;
	for (index = 0; index < sizeof(spec->original_sha256); ++index)
		digest |= spec->original_sha256[index];
	if (!digest)
		return -EINVAL;
	if (a->maps[spec->logical_page].generation == ~(swapz_u32)0)
		return -EOVERFLOW;
	if (generation != a->maps[spec->logical_page].generation + 1U)
		return -ESTALE;
	if (shared_validate(a, spec->logical_page))
		return -EUCLEAN;
	if (a->gc_allocation) {
		old = shared_current(a, spec->logical_page);
		if (!old || old->map.start_block / SWAPZ_SEGMENT_BLOCKS !=
			    a->gc_forbidden_victim ||
		    old->spec.gc_epoch >= spec->gc_epoch ||
		    old->spec.source_swap_slot != spec->source_swap_slot ||
		    old->spec.source_entry_identity != spec->source_entry_identity ||
		    old->spec.source_store_generation != spec->source_store_generation ||
		    old->spec.compressed_length != spec->compressed_length ||
		    old->spec.compressed_crc32c != spec->compressed_crc32c ||
		    old->spec.codec != spec->codec ||
		    memcmp(old->spec.original_sha256, spec->original_sha256,
			   sizeof(spec->original_sha256)))
			return -ESTALE;
	}
	return shared_free(a) ? 0 : -ENOSPC;
}

int swapz_shared_original_pin(struct swapz_authority *a, swapz_u32 logical,
			       swapz_u64 *pin)
{
	struct swapz_shared_original_record *record;
	unsigned int index;

	if (!a || !a->original || !pin || logical >= a->logical_pages)
		return -EINVAL;
	if (shared_validate(a, logical))
		return -EUCLEAN;
	record = shared_current(a, logical);
	if (!record)
		return -ENOENT;
	if (a->original->next_pin == ~(swapz_u64)0)
		return -EOVERFLOW;
	for (index = 0; index < SWAPZ_SHARED_ORIGINAL_CAPACITY; ++index)
		if (!a->original->pins[index].id)
			break;
	if (index == SWAPZ_SHARED_ORIGINAL_CAPACITY)
		return -ENOSPC;
	a->original->pins[index].index =
		(swapz_u8)(record - a->original->records);
	a->original->pins[index].id = ++a->original->next_pin;
	++record->pins;
	*pin = a->original->pins[index].id;
	return 0;
}

static int shared_pin_index(const struct swapz_authority *a, swapz_u64 pin)
{
	unsigned int index;

	if (!a || !a->original || !pin)
		return -1;
	for (index = 0; index < SWAPZ_SHARED_ORIGINAL_CAPACITY; ++index)
		if (a->original->pins[index].id == pin)
			return (int)index;
	return -1;
}

const struct swapz_shared_original_record *swapz_shared_original_view(
	const struct swapz_authority *a, swapz_u64 pin)
{
	int index = shared_pin_index(a, pin);
	const struct swapz_shared_original_record *record;
	swapz_u8 slot;

	if (index < 0)
		return NULL;
	slot = a->original->pins[index].index;
	if (slot >= SWAPZ_SHARED_ORIGINAL_CAPACITY)
		return NULL;
	record = &a->original->records[slot];
	if (!record->decoder || !record->pins ||
	    record->map.start_block >= a->physical_blocks ||
	    a->extent_classes[record->map.start_block] != 1U ||
	    (record->is_current && shared_validate(a, record->spec.logical_page)))
		return NULL;
	return record;
}

int swapz_shared_original_put(struct swapz_authority *a, swapz_u64 pin)
{
	int index = shared_pin_index(a, pin);
	struct swapz_shared_original_record *record;

	if (index < 0 || !swapz_shared_original_view(a, pin))
		return -ESTALE;
	record = &a->original->records[a->original->pins[index].index];
	memset(&a->original->pins[index], 0, sizeof(a->original->pins[index]));
	--record->pins;
	shared_release(a->original, record);
	return 0;
}
#endif

static unsigned long long swapz_authority_now_ns(void)
{
#ifdef __KERNEL__
	return ktime_get_ns();
#else
	return 0;
#endif
}

static int swapz_finish_alloc_probe(struct swapz_authority *a,
				    unsigned long long start, int result)
{
	unsigned long long end = swapz_authority_now_ns();

	if (end >= start)
		a->alloc_probe_wall_ns += end - start;
	return result;
}

static swapz_u32 swapz_publish_crc32c(struct swapz_authority *a,
				      const void *bytes, swapz_u32 length)
{
	unsigned long long start = swapz_authority_now_ns();
	swapz_u32 crc = swapz_crc32c_bytes(bytes, length);
	unsigned long long end = swapz_authority_now_ns();

	if (end >= start)
		a->publish_crc_wall_ns += end - start;
	return crc;
}

/*
 * Only the fixed header plus count authoritative record identities participate
 * in staged-transaction ownership. Keep caller-visible transactions fully
 * initialized in swapz_stage(), but avoid repeatedly copying/clearing the
 * unused record tail in the authority-owned immutable snapshot.
 */
static size_t swapz_tx_active_bytes(swapz_u8 count)
{
	if (count > SWAPZ_MAX_RECORDS)
		count = SWAPZ_MAX_RECORDS;
	return offsetof(struct swapz_tx, records) +
		(size_t)count * sizeof(((struct swapz_tx *)0)->records[0]);
}

static swapz_u32 swapz_batch_snapshot_crc32c(struct swapz_authority *a,
					     const struct swapz_tx *tx,
					     unsigned long long *phase_wall_ns)
{
	unsigned long long start = swapz_authority_now_ns();
	swapz_u32 active_bytes = (swapz_u32)swapz_tx_active_bytes(tx->count);
	swapz_u32 crc = swapz_crc32c_bytes(tx, active_bytes);
	unsigned long long end = swapz_authority_now_ns();

	if (end >= start) {
		unsigned long long elapsed = end - start;

		a->batch_snapshot_crc_wall_ns += elapsed;
		*phase_wall_ns += elapsed;
	}
	return crc;
}

static int swapz_legal_class(swapz_u8 blocks)
{
	return blocks == 1U || blocks == 2U || blocks == 4U;
}

#if defined(SWAPZ_ROUND152_LIVE_CENSUS_TEST) && !defined(__KERNEL__)
int swapz_live_census(const struct swapz_authority *a,
		      swapz_u32 expected_sequence, swapz_u64 *scratch,
		      swapz_u32 scratch_blocks, struct swapz_live_census *result)
{
	struct swapz_live_census census = {0};
	swapz_u32 logical, block, reserve;

	if (!a || !a->maps || !a->live_records || !a->extent_classes ||
	    !scratch || !result || !expected_sequence ||
	    !a->logical_pages || a->logical_pages > a->physical_blocks ||
	    a->physical_blocks % SWAPZ_SEGMENT_BLOCKS ||
	    a->physical_blocks > SWAPZ_CENSUS_MAX_BLOCKS ||
	    scratch_blocks < a->physical_blocks ||
	    swapz_authority_validate_geometry(a->logical_pages, a->physical_blocks,
					     &reserve) || a->reserve_blocks != reserve)
		return -EINVAL;
#ifdef SWAPZ_SHARED_ORIGINAL_TEST
	/* Retired typed pins can retain physical references without a map. */
	if (a->original)
		return -EOPNOTSUPP;
#endif
	if (a->in_flight || a->batch_pending || a->batch_replaying ||
	    a->batch_stage_allowed || a->batch_consumed || a->gc_allocation)
		return -EBUSY;
	if (a->next_sequence != expected_sequence)
		return -ESTALE;
	memset(scratch, 0, (size_t)a->physical_blocks * sizeof(*scratch));
	for (logical = 0; logical < a->logical_pages; ++logical) {
		const struct swapz_map *map = &a->maps[logical];
		swapz_u64 record_bit;
		swapz_u16 references;

		census.generation_sum += map->generation;
		if (!map->valid) {
			if (map->state || map->start_block || map->payload_length ||
			    map->record_index || map->raw_crc32c || map->payload_crc32c)
				return -EUCLEAN;
			++census.zero_or_unmapped_pages;
			continue;
		}
		if (map->reserved)
			return -EOPNOTSUPP;
		block = map->start_block;
		if (!map->generation || block >= a->physical_blocks ||
		    !swapz_legal_class(map->extent_blocks) ||
		    map->extent_blocks > a->physical_blocks - block ||
		    block % SWAPZ_SEGMENT_BLOCKS + map->extent_blocks > SWAPZ_SEGMENT_BLOCKS ||
		    a->extent_classes[block] != map->extent_blocks)
			return -EUCLEAN;
		references = a->live_records[block];
		if (!references || references > SWAPZ_MAX_RECORDS ||
		    (!map->shared_extent && references != 1U))
			return -EUCLEAN;
		if (map->raw) {
			if (map->extent_blocks != 1U || map->shared_extent ||
			    map->record_index || map->payload_length != SWAPZ_BLOCK_BYTES ||
			    map->payload_crc32c)
				return -EUCLEAN;
			++census.raw_pages;
		} else {
			if ((!map->shared_extent && swapz_map_record_index(map)) ||
			    (!map->payload_length || map->payload_length > SWAPZ_MAX_COMPRESSED) ||
			    map->payload_offset >= map->extent_blocks * SWAPZ_BLOCK_BYTES ||
			    map->payload_length > map->extent_blocks * SWAPZ_BLOCK_BYTES - map->payload_offset ||
			    ((map->record_index & SWAPZ_MAP_SHUF8_FLAG) &&
			     !(map->record_index & SWAPZ_MAP_DELTA64_FLAG)))
				return -EUCLEAN;
			++census.packed_pages;
		}
		record_bit = (swapz_u64)1U << swapz_map_record_index(map);
		if (scratch[block] & record_bit)
			return -EUCLEAN;
		scratch[block] |= record_bit;
	}
	for (block = 0; block < a->physical_blocks; ++block) {
		swapz_u64 mask = scratch[block];
		swapz_u32 count = 0, offset;
		swapz_u8 blocks = a->extent_classes[block];

		while (mask) {
			mask &= mask - 1U;
			++count;
		}
		if (count != a->live_records[block])
			return -EUCLEAN;
		if (!count)
			continue; /* Dead extent classes are not live capacity. */
		for (offset = 1; offset < blocks; ++offset)
			if (scratch[block + offset] || a->live_records[block + offset] ||
			    a->extent_classes[block + offset])
				return -EUCLEAN;
		census.live_blocks += blocks;
		if (blocks == 1U)
			++census.extents_1;
		else if (blocks == 2U)
			++census.extents_2;
		else
			++census.extents_4;
	}
	/* Sequence is a stale-cut guard, not synchronization. The exclusive
	 * owner also excludes discards, which do not advance next_sequence. */
	if (a->next_sequence != expected_sequence)
		return -ESTALE;
	*result = census;
	return 0;
}
#endif

static int swapz_segment_page_lists_enabled(const struct swapz_authority *a)
{
	return a->segment_first_page || a->segment_last_page ||
	       a->page_prev_in_segment || a->page_next_in_segment;
}

static int swapz_segment_page_lists_complete(const struct swapz_authority *a)
{
	return a->segment_first_page && a->segment_last_page &&
	       a->page_prev_in_segment && a->page_next_in_segment &&
	       a->segment_mapped_pages;
}

static int swapz_page_list_validate_segment(const struct swapz_authority *a,
					    swapz_u32 segment)
{
	const swapz_u32 none = ~(swapz_u32)0;
	swapz_u32 first, last;

	if (!swapz_segment_page_lists_enabled(a))
		return 0;
	if (!swapz_segment_page_lists_complete(a) ||
	    segment >= a->segment_count)
		return -EUCLEAN;
	first = a->segment_first_page[segment];
	last = a->segment_last_page[segment];
	if (!a->segment_mapped_pages[segment])
		return first == none && last == none ? 0 : -EUCLEAN;
	if (first >= a->logical_pages || last >= a->logical_pages)
		return -EUCLEAN;
	if (!a->maps[first].valid || !a->maps[last].valid ||
	    a->maps[first].start_block / SWAPZ_SEGMENT_BLOCKS != segment ||
	    a->maps[last].start_block / SWAPZ_SEGMENT_BLOCKS != segment ||
	    a->page_prev_in_segment[first] != none ||
	    a->page_next_in_segment[last] != none)
		return -EUCLEAN;
	return 0;
}

/*
 * Validate a logical page's intrusive segment-list links. When segment_checked
 * is non-zero, the caller has already validated the containing segment header
 * and tail during the current serialized preflight pass.
 */
static int swapz_page_list_validate_membership(
	const struct swapz_authority *a, swapz_u32 logical, swapz_u32 segment)
{
	const swapz_u32 none = ~(swapz_u32)0;
	const swapz_u32 maximum_segment_pages =
		SWAPZ_SEGMENT_BLOCKS * SWAPZ_MAX_RECORDS;
	swapz_u32 current_logical = logical;
	swapz_u32 visited_pages = 1U;

	if (segment >= a->segment_count ||
	    a->segment_first_page[segment] >= a->logical_pages)
		return -EUCLEAN;

	/*
	 * Local reciprocity alone cannot prove membership: a detached cycle can
	 * satisfy both neighboring links. Walk toward the authoritative head and
	 * bound corruption by the maximum physically possible maps in one segment.
	 */
	while (current_logical != a->segment_first_page[segment]) {
		swapz_u32 previous =
			a->page_prev_in_segment[current_logical];

		if (previous == logical || previous == none ||
		    previous >= a->logical_pages ||
		    visited_pages >= maximum_segment_pages)
			return -EUCLEAN;
		if (!a->maps[previous].valid ||
		    a->maps[previous].start_block >= a->physical_blocks ||
		    a->maps[previous].start_block / SWAPZ_SEGMENT_BLOCKS != segment ||
		    a->page_next_in_segment[previous] != current_logical)
			return -EUCLEAN;
		current_logical = previous;
		visited_pages++;
	}
	return 0;
}

static int swapz_page_list_validate_entry_cached(
	const struct swapz_authority *a, swapz_u32 logical, int segment_checked)
{
	const swapz_u32 none = ~(swapz_u32)0;
	const struct swapz_map *m;
	swapz_u32 segment, prev, next;

	if (!swapz_segment_page_lists_enabled(a))
		return 0;
	if (!swapz_segment_page_lists_complete(a) ||
	    logical >= a->logical_pages)
		return -EUCLEAN;
	m = &a->maps[logical];
	if (!m->valid)
		return a->page_prev_in_segment[logical] == none &&
		       a->page_next_in_segment[logical] == none ? 0 : -EUCLEAN;
	if (m->start_block >= a->physical_blocks)
		return -EUCLEAN;
	segment = m->start_block / SWAPZ_SEGMENT_BLOCKS;
	if (!segment_checked && swapz_page_list_validate_segment(a, segment))
		return -EUCLEAN;
	prev = a->page_prev_in_segment[logical];
	next = a->page_next_in_segment[logical];
	if (prev == none) {
		if (a->segment_first_page[segment] != logical)
			return -EUCLEAN;
	} else if (prev >= a->logical_pages || !a->maps[prev].valid ||
		   a->maps[prev].start_block / SWAPZ_SEGMENT_BLOCKS != segment ||
		   a->page_next_in_segment[prev] != logical) {
		return -EUCLEAN;
	}
	if (next == none) {
		if (a->segment_last_page[segment] != logical)
			return -EUCLEAN;
	} else if (next >= a->logical_pages || !a->maps[next].valid ||
		   a->maps[next].start_block / SWAPZ_SEGMENT_BLOCKS != segment ||
		   a->page_prev_in_segment[next] != logical) {
		return -EUCLEAN;
	}
	return 0;
}

static int swapz_page_list_validate_entry(const struct swapz_authority *a,
					  swapz_u32 logical)
{
	return swapz_page_list_validate_entry_cached(a, logical, 0);
}

/*
 * Full list traversal is reserved for release/reclaim proof boundaries.
 * Ordinary map publication and non-final reference decrements keep the
 * existing O(1) local-link validation.
 */
static int swapz_page_list_validate_segment_complete(
	const struct swapz_authority *a, swapz_u32 segment)
{
	const swapz_u32 none = ~(swapz_u32)0;
	const swapz_u32 maximum_segment_pages =
		SWAPZ_SEGMENT_BLOCKS * SWAPZ_MAX_RECORDS;
	swapz_u32 current_logical, last_logical = none, visited_pages = 0;
	swapz_u32 mapped_pages;
	int error;

	if (!swapz_segment_page_lists_enabled(a))
		return 0;
	error = swapz_page_list_validate_segment(a, segment);
	if (error)
		return error;
	mapped_pages = a->segment_mapped_pages[segment];
	if (!mapped_pages)
		return 0;
	if (mapped_pages > maximum_segment_pages)
		return -EUCLEAN;

	current_logical = a->segment_first_page[segment];
	while (current_logical != none) {
		const struct swapz_map *map;

		if (current_logical >= a->logical_pages ||
		    visited_pages >= mapped_pages ||
		    swapz_page_list_validate_entry_cached(
			    a, current_logical, 1))
			return -EUCLEAN;
		map = &a->maps[current_logical];
		if (!map->valid || map->start_block >= a->physical_blocks ||
		    map->start_block / SWAPZ_SEGMENT_BLOCKS != segment)
			return -EUCLEAN;
		last_logical = current_logical;
		current_logical = a->page_next_in_segment[current_logical];
		visited_pages++;
	}
	return visited_pages == mapped_pages &&
	       last_logical == a->segment_last_page[segment] ? 0 : -EUCLEAN;
}

static void swapz_page_list_unlink_unchecked(struct swapz_authority *a,
					     swapz_u32 logical,
					     swapz_u32 segment)
{
	const swapz_u32 none = ~(swapz_u32)0;
	swapz_u32 prev = a->page_prev_in_segment[logical];
	swapz_u32 next = a->page_next_in_segment[logical];

	if (prev == none)
		a->segment_first_page[segment] = next;
	else
		a->page_next_in_segment[prev] = next;
	if (next == none)
		a->segment_last_page[segment] = prev;
	else
		a->page_prev_in_segment[next] = prev;
	a->page_prev_in_segment[logical] = none;
	a->page_next_in_segment[logical] = none;
}

static void swapz_page_list_append_unchecked(struct swapz_authority *a,
					     swapz_u32 logical,
					     swapz_u32 segment)
{
	const swapz_u32 none = ~(swapz_u32)0;
	swapz_u32 last = a->segment_last_page[segment];

	a->page_prev_in_segment[logical] = last;
	a->page_next_in_segment[logical] = none;
	if (last == none)
		a->segment_first_page[segment] = logical;
	else
		a->page_next_in_segment[last] = logical;
	a->segment_last_page[segment] = logical;
}

static int swapz_gc_accounting_enabled(const struct swapz_authority *a)
{
	return a->segment_gc_live_bytes || a->segment_gc_io_cost ||
	       a->segment_gc_min_live_blocks;
}

/*
 * A segment declared dead by the allocation/recovery path must have no
 * contradictory cached authority. These sidecars are maintained atomically
 * with mapping publication and therefore must reach zero with the last map.
 * Validate them before any recycle hook or GC role exchange can make reuse
 * externally visible.
 */
static int swapz_dead_segment_sidecars_validate(
	const struct swapz_authority *a, swapz_u32 segment)
{
	if (a->segment_mapped_pages &&
	    (segment >= a->segment_count ||
	     a->segment_mapped_pages[segment]))
		return -EUCLEAN;
	if (swapz_page_list_validate_segment(a, segment))
		return -EUCLEAN;
	if (!swapz_gc_accounting_enabled(a))
		return 0;
	if (!a->segment_mapped_pages || !a->segment_gc_live_bytes ||
	    !a->segment_gc_io_cost || !a->segment_gc_min_live_blocks ||
	    segment >= a->segment_count ||
	    a->segment_gc_live_bytes[segment] ||
	    a->segment_gc_io_cost[segment] ||
	    a->segment_gc_min_live_blocks[segment])
		return -EUCLEAN;
	return 0;
}

static int swapz_gc_account_costs(const struct swapz_authority *a,
				  const struct swapz_map *m,
				  swapz_u32 *segment,
				  swapz_u32 *bytes,
				  swapz_u32 *io_cost,
				  swapz_u16 *min_blocks)
{
	swapz_u8 min;

	if (!swapz_gc_accounting_enabled(a))
		return 0;
	if (!a->segment_gc_live_bytes || !a->segment_gc_io_cost ||
	    !a->segment_gc_min_live_blocks || !a->segment_mapped_pages ||
	    !m || !m->valid || m->start_block >= a->physical_blocks)
		return -EUCLEAN;
	*segment = m->start_block / SWAPZ_SEGMENT_BLOCKS;
	if (*segment >= a->segment_count)
		return -EUCLEAN;
	*bytes = swapz_gc_live_byte_cost(m);
	/* swapz_gc_estimated_io_cost(m) evaluates byte cost plus extent read penalty;
	 * reuse the already-computed byte cost via swapz_gc_estimated_io_cost_with_bytes. */
	*io_cost = swapz_gc_estimated_io_cost_with_bytes(m, *bytes);
	min = swapz_gc_min_live_blocks(m);
	if (!*bytes || !*io_cost)
		return -EUCLEAN;
	*min_blocks = min;
	return 0;
}

/*
 * Validate and apply a single-page GC accounting transition in one pass
 * after all other preflight checks in swapz_finish_raw() or
 * swapz_discard_page() have succeeded. This eliminates computing costs
 * three times per page and mutating/undoing the arrays during preflight.
 */
static int swapz_gc_account_transition_commit(struct swapz_authority *a,
					      const struct swapz_map *old,
					      const struct swapz_map *new_map)
{
	swapz_u32 old_seg = 0, old_bytes = 0, old_io = 0;
	swapz_u32 new_seg = 0, new_bytes = 0, new_io = 0;
	swapz_u16 old_min = 0, new_min = 0;
	int have_old = old && old->valid;
	int have_new = new_map && new_map->valid;
	int error;

	if (!swapz_gc_accounting_enabled(a))
		return 0;
	if (have_old) {
		error = swapz_gc_account_costs(a, old, &old_seg, &old_bytes,
					       &old_io, &old_min);
		if (error)
			return error;
		if (a->segment_gc_live_bytes[old_seg] < old_bytes ||
		    a->segment_gc_io_cost[old_seg] < old_io ||
		    a->segment_gc_min_live_blocks[old_seg] < old_min)
			return -EUCLEAN;
	}
	if (have_new) {
		swapz_u32 base_bytes, base_io;
		swapz_u16 base_min;

		error = swapz_gc_account_costs(a, new_map, &new_seg, &new_bytes,
					       &new_io, &new_min);
		if (error)
			return error;
		base_bytes = a->segment_gc_live_bytes[new_seg];
		base_io = a->segment_gc_io_cost[new_seg];
		base_min = a->segment_gc_min_live_blocks[new_seg];
		if (have_old && old_seg == new_seg) {
			base_bytes -= old_bytes;
			base_io -= old_io;
			base_min -= old_min;
		}
		if (base_bytes > ~(swapz_u32)0 - new_bytes ||
		    base_io > ~(swapz_u32)0 - new_io ||
		    base_min > (swapz_u16)~0U - new_min)
			return -EOVERFLOW;
	}
	if (have_old) {
		a->segment_gc_live_bytes[old_seg] -= old_bytes;
		a->segment_gc_io_cost[old_seg] -= old_io;
		a->segment_gc_min_live_blocks[old_seg] -= old_min;
	}
	if (have_new) {
		swapz_u32 segment = new_seg;
		swapz_u32 bytes = new_bytes;
		swapz_u32 io_cost = new_io;
		swapz_u16 min_blocks = new_min;

		a->segment_gc_live_bytes[segment] += bytes;
		a->segment_gc_io_cost[segment] += io_cost;
		a->segment_gc_min_live_blocks[segment] += min_blocks;
	}
	return 0;
}

static int swapz_authority_physical_geometry(swapz_u32 physical_blocks)
{
	if (physical_blocks < 3U * SWAPZ_SEGMENT_BLOCKS ||
	    physical_blocks % SWAPZ_SEGMENT_BLOCKS)
		return -EINVAL;
	return 0;
}

static int swapz_authority_validate_candidate(swapz_u32 logical_pages,
					      swapz_u32 physical_blocks,
					      swapz_u32 *reserve_blocks)
{
	swapz_u32 reserve;
	int error;

	if (!logical_pages)
		return -EINVAL;
	error = swapz_authority_physical_geometry(physical_blocks);
	if (error)
		return error;

	/*
	 * The shared window owns ceil(logical_pages / 8), the two-segment GC
	 * minimum and the independent foreground COW headroom requirement.
	 * Keep userspace mapper planning on this exact same capacity policy.
	 */
	if (!swapz_authority_capacity_window(logical_pages, physical_blocks,
					     &reserve))
		return -ENOSPC;

	/*
	 * Before authority_init() clears arrays, reject an unaddressable byte
	 * count on 32-bit kernels. The map is the widest per-logical-page array;
	 * the u16 liveness index is the widest per-physical-block array.
	 * This is a size_t bound, not a promise that allocation can succeed.
	 */
	if ((swapz_u64)logical_pages * sizeof(struct swapz_map) >
		    (swapz_u64)(size_t)-1 ||
	    (swapz_u64)physical_blocks * sizeof(swapz_u16) >
		    (swapz_u64)(size_t)-1)
		return -EOVERFLOW;
	if (reserve_blocks)
		*reserve_blocks = reserve;
	return 0;
}

int swapz_authority_capacity(swapz_u32 physical_blocks,
			     struct swapz_authority_geometry *geometry)
{
	swapz_u32 low = 1U;
	swapz_u32 high = physical_blocks;
	swapz_u32 maximum = 0;
	swapz_u32 reserve = 0;
	int error;

	if (!geometry)
		return -EINVAL;
	error = swapz_authority_physical_geometry(physical_blocks);
	if (error)
		return error;
	/*
	 * This failure is independent of logical capacity. Detect it before the
	 * binary search so a 32-bit physical-index overflow is not misreported as
	 * an empty but otherwise valid geometry.
	 */
	if ((swapz_u64)physical_blocks * sizeof(swapz_u16) >
	    (swapz_u64)(size_t)-1)
		return -EOVERFLOW;

	while (low <= high) {
		swapz_u32 middle = low + (high - low) / 2U;

		error = swapz_authority_validate_candidate(middle, physical_blocks,
							   NULL);
		if (!error) {
			maximum = middle;
			low = middle + 1U;
			continue;
		}
		if (error != -ENOSPC && error != -EOVERFLOW)
			return error;
		high = middle - 1U;
	}
	if (!maximum)
		return -ENOSPC;
	error = swapz_authority_validate_candidate(maximum, physical_blocks,
						   &reserve);
	if (error)
		return error;

	*geometry = (struct swapz_authority_geometry){
		.usable_physical_blocks = physical_blocks,
		.gc_reserve_blocks = reserve,
		.required_foreground_headroom_blocks =
			SWAPZ_FOREGROUND_HEADROOM_BLOCKS,
		.maximum_logical_pages = maximum,
		.logical_mapper_bytes =
			(swapz_u64)maximum * SWAPZ_BLOCK_BYTES,
		.linux_usable_swap_bytes =
			(swapz_u64)(maximum - SWAPZ_LINUX_SWAP_HEADER_BLOCKS) *
			SWAPZ_BLOCK_BYTES,
	};
	return 0;
}

int swapz_authority_validate_geometry(swapz_u32 logical_pages,
				      swapz_u32 physical_blocks,
				      swapz_u32 *reserve_blocks)
{
	return swapz_authority_validate_candidate(logical_pages, physical_blocks,
						  reserve_blocks);
}

int swapz_authority_init(struct swapz_authority *a,
			 struct swapz_map *maps, swapz_u16 *live_records,
			 swapz_u8 *extent_classes, swapz_u32 logical_pages,
			 swapz_u32 physical_blocks)
{
	swapz_u32 reserve;
	int error;

	if (!a || !maps || !live_records || !extent_classes)
		return -EINVAL;
	error = swapz_authority_validate_geometry(logical_pages, physical_blocks,
						 &reserve);
	if (error)
		return error;

	memset(a, 0, sizeof(*a));
	memset(maps, 0, (size_t)logical_pages * sizeof(*maps));
	memset(live_records, 0,
	       (size_t)physical_blocks * sizeof(*live_records));
	memset(extent_classes, 0,
	       (size_t)physical_blocks * sizeof(*extent_classes));
	a->maps = maps;
	a->live_records = live_records;
	a->extent_classes = extent_classes;
	a->logical_pages = logical_pages;
	a->physical_blocks = physical_blocks;
	a->reserve_blocks = reserve;
	a->open_segment = ~(swapz_u32)0;
	a->gc_forbidden_open = ~(swapz_u32)0;
	a->gc_forbidden_victim = ~(swapz_u32)0;
	a->gc_destination = ~(swapz_u32)0;
	a->batch_segment = ~(swapz_u32)0;
	a->next_sequence = 1;
	return 0;
}

int swapz_enable_extent_sequence_index(struct swapz_authority *a,
				       swapz_u8 *sequence_delta,
				       swapz_u32 *segment_sequence_base,
				       swapz_u32 segment_count)
{
	swapz_u32 expected_segments;

	if (!a || !sequence_delta || !segment_sequence_base ||
	    a->extent_sequence_delta || a->segment_sequence_base ||
	    a->next_block ||
	    a->open_segment != ~(swapz_u32)0 || a->in_flight || a->batch_pending)
		return -EINVAL;
	expected_segments = a->physical_blocks / SWAPZ_SEGMENT_BLOCKS;
	if (!expected_segments || segment_count != expected_segments)
		return -EINVAL;
	memset(sequence_delta, 0,
	       (size_t)a->physical_blocks * sizeof(*sequence_delta));
	memset(segment_sequence_base, 0,
	       (size_t)segment_count * sizeof(*segment_sequence_base));
	a->extent_sequence_delta = sequence_delta;
	a->segment_sequence_base = segment_sequence_base;
	a->sequence_segment_count = segment_count;
	return 0;
}

static int swapz_extent_sequence_delta_for(const struct swapz_authority *a,
					   swapz_u32 start_block,
					   swapz_u32 sequence,
					   swapz_u8 *delta)
{
	swapz_u32 segment, base;

	if (!a || !sequence || !delta)
		return -EINVAL;
	if (!a->extent_sequence_delta && !a->segment_sequence_base) {
		*delta = 0;
		return 0;
	}
	if (!a->extent_sequence_delta || !a->segment_sequence_base ||
	    start_block >= a->physical_blocks)
		return -EUCLEAN;
	segment = start_block / SWAPZ_SEGMENT_BLOCKS;
	if (segment >= a->sequence_segment_count)
		return -EUCLEAN;
	base = a->segment_sequence_base[segment];
	if (!base) {
		*delta = 0;
		return 0;
	}
	if (sequence < base || sequence - base > (swapz_u8)~0U)
		return -EOVERFLOW;
	*delta = (swapz_u8)(sequence - base);
	return 0;
}

int swapz_extent_sequence_lookup(const struct swapz_authority *a,
				swapz_u32 start_block,
				swapz_u32 *sequence)
{
	swapz_u32 segment, base, value;

	if (!a || !sequence || start_block >= a->physical_blocks)
		return -EINVAL;
	*sequence = 0;
	if (!a->extent_sequence_delta || !a->segment_sequence_base ||
	    start_block >= a->physical_blocks ||
	    !a->live_records[start_block] || !a->extent_classes[start_block])
		return -EUCLEAN;
	segment = start_block / SWAPZ_SEGMENT_BLOCKS;
	if (segment >= a->sequence_segment_count)
		return -EUCLEAN;
	base = a->segment_sequence_base[segment];
	if (!base || base > ~(swapz_u32)0 -
	    a->extent_sequence_delta[start_block])
		return -EUCLEAN;
	value = base + a->extent_sequence_delta[start_block];
	if (!value)
		return -EUCLEAN;
	*sequence = value;
	return 0;
}

/*
 * All production full-map authority callers own dm-target.c's ordered_owner
 * mutex on its sleepable WQ_MEM_RECLAIM worker. queue_lock is released before
 * reaching authority; no spinlock, RCU read section, IRQ-disabled region or
 * kmap_local mapping spans the proof. Submitter ->map can stage but cannot
 * claim/recycle a segment or publish mappings. Only the ordered owner mutates
 * maps, physical sidecars and GC roles, including throughout a voluntary yield.
 * A caller holding an atomic lock must never invoke a full-map proof.
 *
 * 4096 map entries per reschedule opportunity bounds uninterrupted scan work;
 * the full proof still covers every logical entry. cond_resched() may return
 * without scheduling and does not impose a wall-clock completion bound.
 */
#define SWAPZ_MAP_PROOF_RESCHED_PAGES 4096U
_Static_assert(
	SWAPZ_MAP_PROOF_RESCHED_PAGES != 0U &&
	!(SWAPZ_MAP_PROOF_RESCHED_PAGES &
	  (SWAPZ_MAP_PROOF_RESCHED_PAGES - 1U)),
	"map proof reschedule interval must be a nonzero power of two");

static inline void swapz_map_proof_resched(swapz_u32 logical)
{
#ifdef __KERNEL__
	if (logical && !(logical & (SWAPZ_MAP_PROOF_RESCHED_PAGES - 1U)))
		cond_resched();
#else
	(void)logical;
#endif
}

static int swapz_map_proof_refuse(const char *transition,
				  const char *category, int error)
{
#ifdef __KERNEL__
	pr_err_ratelimited(
		"swapz: GC transition=%s corruption=%s errno=%d disposition=refused\n",
		transition, category, error);
#else
	(void)transition;
	(void)category;
#endif
	return error;
}

/*
 * A shared compressed extent is physically releasable only after its current
 * authoritative siblings are independently accounted. Production first
 * validates its bounded per-segment page list as a cheap corruption gate, then
 * confirms the would-be final release against the primary logical map. This
 * runs only when a shared extent's physical reference count is about to reach
 * zero, so false-low reverse-index sidecars cannot hide a surviving sibling.
 */
static int swapz_verify_shared_extent_release(
	const struct swapz_authority *a, const struct swapz_map *target,
	swapz_u32 expected_references, const char *transition)
{
	const swapz_u32 none = ~(swapz_u32)0;
	const swapz_u32 maximum_segment_pages =
		SWAPZ_SEGMENT_BLOCKS * SWAPZ_MAX_RECORDS;
	const swapz_u32 target_start = target ? target->start_block : 0U;
	swapz_u32 target_end, target_segment, found = 0;
	swapz_u64 record_mask = 0;

	if (!a || !a->maps || !target || !target->valid || target->raw ||
	    !target->shared_extent || !expected_references ||
	    target_start >= a->physical_blocks ||
	    !swapz_legal_class(target->extent_blocks) ||
	    target->extent_blocks > a->physical_blocks - target_start ||
	    target_start % SWAPZ_SEGMENT_BLOCKS + target->extent_blocks >
		    SWAPZ_SEGMENT_BLOCKS)
		return swapz_map_proof_refuse(
			transition, "invalid_extent_release_request", -EINVAL);

#ifdef SWAPZ_SHARED_ORIGINAL_TEST
	/* Unlike a normal shared release, the dormant packed path also proves
	 * nonfinal replacements. Keep its full-map walk strictly bounded. */
	if ((target->state & SWAPZ_MAP_ORIGINAL) &&
	    !shared_packed_geometry_bounded(a))
		return -E2BIG;
#endif
	target_end = target_start + target->extent_blocks;
	target_segment = target_start / SWAPZ_SEGMENT_BLOCKS;

	if (swapz_segment_page_lists_enabled(a)) {
		swapz_u32 current_logical, last_logical = none, visited_pages = 0;
		swapz_u32 mapped_pages;

		if (!swapz_segment_page_lists_complete(a) ||
		    target_segment >= a->segment_count ||
		    swapz_page_list_validate_segment(a, target_segment))
			return swapz_map_proof_refuse(
				transition, "extent_release_page_list", -EUCLEAN);
		mapped_pages = a->segment_mapped_pages[target_segment];
		if (!mapped_pages || mapped_pages > maximum_segment_pages)
			return swapz_map_proof_refuse(
				transition, "extent_release_page_list", -EUCLEAN);

		current_logical = a->segment_first_page[target_segment];
		while (current_logical != none) {
			const struct swapz_map *map;
			swapz_u32 map_end;
			swapz_u64 record_bit;

			if (current_logical >= a->logical_pages ||
			    visited_pages >= mapped_pages ||
			    swapz_page_list_validate_entry_cached(a, current_logical, 1))
				return swapz_map_proof_refuse(
					transition, "extent_release_page_list",
					-EUCLEAN);
			map = &a->maps[current_logical];
			if (!map->valid ||
			    map->start_block >= a->physical_blocks ||
			    !swapz_legal_class(map->extent_blocks) ||
			    (map->raw &&
			     (map->extent_blocks != 1U || map->shared_extent)) ||
			    (!map->raw && swapz_map_record_index(map) &&
			     !map->shared_extent) ||
			    map->extent_blocks >
				    a->physical_blocks - map->start_block ||
			    map->start_block % SWAPZ_SEGMENT_BLOCKS +
				    map->extent_blocks > SWAPZ_SEGMENT_BLOCKS ||
			    map->start_block / SWAPZ_SEGMENT_BLOCKS !=
				    target_segment)
				return swapz_map_proof_refuse(
					transition, "extent_geometry", -EUCLEAN);
			map_end = map->start_block + map->extent_blocks;
			if (map->start_block < target_end &&
			    map_end > target_start) {
				if (map->start_block != target_start ||
				    map->extent_blocks != target->extent_blocks ||
				    map->raw || !map->shared_extent)
					return swapz_map_proof_refuse(
						transition, "overlapping_extent",
						-EUCLEAN);
				record_bit = (swapz_u64)1U <<
					swapz_map_record_index(map);
				if (record_mask & record_bit)
					return swapz_map_proof_refuse(
						transition, "duplicate_record",
						-EUCLEAN);
				record_mask |= record_bit;
				found++;
				if (found > expected_references)
					return swapz_map_proof_refuse(
						transition, "unexpected_reference",
						-EUCLEAN);
			}
			last_logical = current_logical;
			current_logical = a->page_next_in_segment[current_logical];
			visited_pages++;
		}
		if (visited_pages != mapped_pages ||
		    last_logical != a->segment_last_page[target_segment])
			return swapz_map_proof_refuse(
				transition, "extent_release_page_list", -EUCLEAN);
	}

	/*
	 * The page list and mapped-page count are cached reverse indexes, not
	 * ownership authority. A coordinated stale-low fault can omit a sibling
	 * from both while its primary map remains valid. Recount the overlapping
	 * authoritative maps before the physical reference can reach zero.
	 */
	found = 0;
	record_mask = 0;
	{
		swapz_u32 logical;

		for (logical = 0; logical < a->logical_pages; ++logical) {
			const struct swapz_map *map = &a->maps[logical];
			swapz_u32 map_end;
			swapz_u64 record_bit;

			swapz_map_proof_resched(logical);
			if (!map->valid)
				continue;
			if (map->start_block >= a->physical_blocks ||
			    !swapz_legal_class(map->extent_blocks) ||
			    (map->raw &&
			     (map->extent_blocks != 1U || map->shared_extent)) ||
			    (!map->raw && swapz_map_record_index(map) &&
			     !map->shared_extent) ||
			    map->extent_blocks >
				    a->physical_blocks - map->start_block ||
			    map->start_block % SWAPZ_SEGMENT_BLOCKS +
				    map->extent_blocks > SWAPZ_SEGMENT_BLOCKS)
				return swapz_map_proof_refuse(
					transition, "extent_geometry", -EUCLEAN);
			map_end = map->start_block + map->extent_blocks;
			if (map->start_block >= target_end ||
			    map_end <= target_start)
				continue;
			if (map->start_block != target_start ||
			    map->extent_blocks != target->extent_blocks ||
			    map->raw || !map->shared_extent)
				return swapz_map_proof_refuse(
					transition, "overlapping_extent",
					-EUCLEAN);
			record_bit = (swapz_u64)1U <<
				swapz_map_record_index(map);
			if (record_mask & record_bit)
				return swapz_map_proof_refuse(
					transition, "duplicate_record", -EUCLEAN);
			record_mask |= record_bit;
			found++;
			if (found > expected_references)
				return swapz_map_proof_refuse(
					transition, "unexpected_reference",
					-EUCLEAN);
		}
	}
	if (found != expected_references)
		return swapz_map_proof_refuse(
			transition, "reference_count", -EUCLEAN);
	return 0;
}

/*
 * The safe, strictly limited first swapz GC step: reuse only wholly-dead
 * 1MiB segments. A live object is NEVER copied or overwritten here.
 *
 * The primary logical map is the final ownership authority. Exact segment
 * sidecars reject obvious live candidates cheaply, while every zero-sidecar
 * segment receives an independent full-map proof before reuse. Recovery/role
 * exchange additionally authenticates every surviving map's extent class and
 * start-block liveness; false-zero cached metadata must never weaken either
 * proof at the transition where that metadata is authoritative.
 */
static int swapz_verify_segment_authoritative_maps(
	const struct swapz_authority *a, swapz_u32 segment,
	swapz_u32 expected_logical, swapz_u32 expected_count,
	int verify_physical_metadata, const char *transition)
{
	const swapz_u32 none = ~(swapz_u32)0;
	swapz_u32 logical, start_block, end_block, found_count = 0;

	if (!a || !a->maps || segment >= a->segment_count ||
	    expected_count > a->logical_pages ||
	    (verify_physical_metadata &&
	     (!a->live_records || !a->extent_classes)) ||
	    (expected_logical != none &&
	     (expected_logical >= a->logical_pages || expected_count != 1U)))
		return swapz_map_proof_refuse(transition, "invalid_request", -EINVAL);
	start_block = segment * SWAPZ_SEGMENT_BLOCKS;
	end_block = start_block + SWAPZ_SEGMENT_BLOCKS;

	for (logical = 0; logical < a->logical_pages; ++logical) {
		const struct swapz_map *map = &a->maps[logical];
		swapz_u32 map_end_block;

		swapz_map_proof_resched(logical);
		if (!map->valid)
			continue;
		if (map->start_block >= a->physical_blocks ||
		    !swapz_legal_class(map->extent_blocks) ||
		    (map->raw &&
		     (map->extent_blocks != 1U || map->shared_extent)) ||
		    (!map->raw && swapz_map_record_index(map) &&
		     !map->shared_extent) ||
		    map->extent_blocks > a->physical_blocks - map->start_block ||
		    map->start_block % SWAPZ_SEGMENT_BLOCKS +
			    map->extent_blocks > SWAPZ_SEGMENT_BLOCKS)
			return swapz_map_proof_refuse(
				transition, "extent_geometry", -EUCLEAN);
		if (verify_physical_metadata) {
			swapz_u8 block_offset;

			if (a->extent_classes[map->start_block] !=
				    map->extent_blocks ||
			    !a->live_records[map->start_block])
				return swapz_map_proof_refuse(
					transition, "physical_start", -EUCLEAN);
			/*
			 * Physical descriptors and liveness exist only at an
			 * extent START. Any nonzero interior entry contradicts
			 * this live extent and can also witness an overlapping
			 * physical start. Recovery must reject that state before
			 * publishing a segment-role exchange.
			 */
			for (block_offset = 1U;
			     block_offset < map->extent_blocks;
			     ++block_offset)
				if (a->extent_classes[map->start_block +
						     block_offset] ||
				    a->live_records[map->start_block +
						    block_offset])
					return swapz_map_proof_refuse(
						transition, "physical_interior",
						-EUCLEAN);
		}
		map_end_block = map->start_block + map->extent_blocks;
		if (map->start_block >= end_block || map_end_block <= start_block)
			continue;
		if (expected_logical != none && logical != expected_logical)
			return swapz_map_proof_refuse(
				transition, "unexpected_logical", -EUCLEAN);
		if (found_count >= expected_count)
			return swapz_map_proof_refuse(
				transition, "unexpected_reference", -EUCLEAN);
		found_count++;
	}
	if (found_count != expected_count)
		return swapz_map_proof_refuse(
			transition, "reference_count", -EUCLEAN);
	return 0;
}

struct swapz_dead_segment_proof {
	int scanned;
	int used;
	int reclaim_required;
};

/*
 * Shared deadness proof for the ordered allocator owner. Eligibility/role
 * checks remain with the caller (GC role exchange has different eligibility).
 * This check never changes authority, counters, descriptors or invokes the
 * recycle hook; a successful proof is not a reservation or a hook result.
 * Corruption retains the existing fail-only diagnostics and reschedule points.
 * The owner must serialize validation through claim; the result is not a lease.
 */
static int swapz_prove_dead_segment(const struct swapz_authority *a,
				    swapz_u32 segment,
				    struct swapz_dead_segment_proof *proof)
{
	swapz_u32 start = segment * SWAPZ_SEGMENT_BLOCKS;
	swapz_u32 off, logical, live_total = 0;
	swapz_u8 used_mask = 0;
	const char *transition = a->gc_allocation ?
		"gc_reserve_claim" : "foreground_segment_claim";
	int previously_claimed, blocked = 0;
	int proof_error;

	*proof = (struct swapz_dead_segment_proof){ 0 };
#ifdef SWAPZ_SHARED_ORIGINAL_TEST
	if (swapz_shared_original_segment_pinned(a, segment))
		return -EAGAIN;
#endif
	if (swapz_dead_segment_sidecars_validate(a, segment))
		return swapz_map_proof_refuse(
			transition, "dead_segment_sidecars", -EUCLEAN);
	proof->scanned = 1;
	for (off = 0; off < SWAPZ_SEGMENT_BLOCKS; ++off) {
		live_total += a->live_records[start + off];
		used_mask |= a->extent_classes[start + off];
	}
	proof->used = used_mask != 0;
	previously_claimed = a->segment_program_counts &&
			     a->segment_program_counts[segment];
	proof->reclaim_required = proof->used || previously_claimed;
	if (a->segment_mapped_pages) {
		if (live_total)
			return swapz_map_proof_refuse(
				transition, "physical_live", -EUCLEAN);
		/*
		 * Program counts and extent classes are cached witnesses, not map
		 * authority. Even a seemingly virgin segment needs the primary-map
		 * proof: both cached witnesses may be falsely zero after corruption.
		 */
		proof_error = swapz_verify_segment_authoritative_maps(
			a, segment, ~(swapz_u32)0, 0U, 0, transition);
		if (proof_error)
			return -EUCLEAN;
	} else {
		if (live_total)
			return -EAGAIN;
		for (logical = 0; logical < a->logical_pages; ++logical) {
			const struct swapz_map *map = &a->maps[logical];

			swapz_map_proof_resched(logical);
			if (!map->valid)
				continue;
			/*
			 * The legacy no-sidecar path still owns the full logical map.
			 * Reject malformed extents before deciding whether this candidate
			 * is unreferenced: a corrupt extent starting in the preceding
			 * segment must not overlap a segment that is about to be reused.
			 */
			if (map->start_block >= a->physical_blocks ||
			    !swapz_legal_class(map->extent_blocks) ||
			    (map->raw &&
			     (map->extent_blocks != 1U || map->shared_extent)) ||
			    (!map->raw && swapz_map_record_index(map) &&
			     !map->shared_extent) ||
			    map->extent_blocks >
				    a->physical_blocks - map->start_block ||
			    map->start_block % SWAPZ_SEGMENT_BLOCKS +
				    map->extent_blocks > SWAPZ_SEGMENT_BLOCKS)
				return swapz_map_proof_refuse(
					transition, "extent_geometry", -EUCLEAN);
			if (map->start_block / SWAPZ_SEGMENT_BLOCKS == segment) {
				blocked = 1;
				break;
			}
		}
		if (blocked)
			return -EAGAIN;
	}
	return 0;
}

static int swapz_claim_dead_segment(struct swapz_authority *a,
				    swapz_u32 segment,
				    unsigned long long probe_start)
{
	swapz_u32 start = segment * SWAPZ_SEGMENT_BLOCKS;
	struct swapz_dead_segment_proof proof;
	int proof_error, reclaim_required;

	proof_error = swapz_prove_dead_segment(a, segment, &proof);
	/* Account only actual claim-time scans, including failed scans. A pure
	 * quotation never increments the allocator's probe telemetry. */
	if (proof.scanned)
		a->alloc_probe_full_scans++;
	if (proof_error == -EAGAIN)
		return proof_error;
	if (proof_error)
		return swapz_finish_alloc_probe(a, probe_start, proof_error);
	reclaim_required = proof.reclaim_required;
	if (reclaim_required && a->dead_segment_recycle) {
		int error = a->dead_segment_recycle(
			a->dead_segment_recycle_opaque, segment);

		if (error)
			return swapz_finish_alloc_probe(a, probe_start, error);
	}
	/*
	 * A prior claim can contain abandoned/uncertain lower writes even when
	 * current extent-class bytes are all zero. Clear every per-segment
	 * physical descriptor before reuse; the recycle hook above is likewise
	 * conservative for that case.
	 */
	if (reclaim_required) {
		memset(a->extent_classes + start, 0,
		       SWAPZ_SEGMENT_BLOCKS * sizeof(*a->extent_classes));
		if (a->extent_sequence_delta)
			memset(a->extent_sequence_delta + start, 0,
			       SWAPZ_SEGMENT_BLOCKS *
			       sizeof(*a->extent_sequence_delta));
		if (a->segment_sequence_base &&
		    segment < a->sequence_segment_count)
			a->segment_sequence_base[segment] = 0;
		if (proof.used)
			a->recycled_dead_segments++;
	}
	if (a->segment_program_counts &&
	    a->segment_program_counts[segment] != ~(swapz_u32)0)
		a->segment_program_counts[segment]++;
	a->next_block = start;
	a->open_segment = segment;
	a->next_segment_probe = (segment + 1U) %
		(a->segment_foreground ? a->segment_count :
		 (a->gc_allocation ? a->physical_blocks :
		  a->physical_blocks - a->reserve_blocks) /
		 SWAPZ_SEGMENT_BLOCKS);
	return swapz_finish_alloc_probe(a, probe_start, 0);
}

static int swapz_dead_segment_eligible(const struct swapz_authority *a,
				       swapz_u32 segment)
{
#ifdef SWAPZ_SHARED_ORIGINAL_TEST
	if (swapz_shared_original_segment_pinned(a, segment))
		return 0;
#endif
	if (a->gc_allocation &&
	    (segment == a->gc_forbidden_open ||
	     segment == a->gc_forbidden_victim))
		return 0;
	if (a->segment_foreground &&
	    (a->gc_allocation ?
	     (a->segment_foreground[segment] ||
	      a->gc_destination != ~(swapz_u32)0) :
	     !a->segment_foreground[segment]))
		return 0;
	return !a->segment_mapped_pages ||
	       !a->segment_mapped_pages[segment];
}

/*
 * Reuse only wholly-dead 1MiB segments. Exact mapped-page counts reject
 * known-live candidates before the 256-block fail-closed verification scan.
 * Optional logical-open balancing scans only the O(segments) sidecars and
 * chooses the least-opened eligible destination; this is allocator fairness,
 * not a claim about NAND wear.
 */
static int swapz_pick_dead_segment(struct swapz_authority *a)
{
	swapz_u32 count = a->segment_foreground ?
			a->segment_count :
			(a->gc_allocation ?
			 a->physical_blocks :
			 a->physical_blocks - a->reserve_blocks) /
			SWAPZ_SEGMENT_BLOCKS;
	unsigned long long probe_start = swapz_authority_now_ns();
	swapz_u32 scan, segment;

	if (!count)
		return swapz_finish_alloc_probe(a, probe_start, -ENOSPC);
	/*
	 * Normalize once, then advance a wrapping cursor instead of dividing
	 * for every examined segment. The tie/claim order is unchanged.
	 */
	for (scan = 0, segment = a->next_segment_probe % count;
	     scan < count;
	     ++scan, segment = segment + 1U == count ? 0U : segment + 1U) {
		int result;

		a->alloc_probe_segments++;
		if (!swapz_dead_segment_eligible(a, segment))
			continue;
		result = swapz_claim_dead_segment(a, segment, probe_start);
		if (result == -EAGAIN)
			continue;
		return result;
	}
	return swapz_finish_alloc_probe(a, probe_start, -ENOSPC);
}

/*
 * The original fixed reserve tail is retained for research callers that
 * do not opt in. The production Device Mapper target supplies a
 * persistent per-segment role array so GC can exchange its just-evacuated
 * foreground victim with its fully written reserved destination.
 */
int swapz_enable_segment_rotation(struct swapz_authority *a,
				  swapz_u8 *roles, swapz_u32 count)
{
	swapz_u32 i, foreground;

	if (!a || !a->maps || !roles || a->segment_foreground ||
	    a->in_flight || a->gc_allocation || a->next_sequence != 1 ||
	    a->next_block || a->open_segment != ~(swapz_u32)0 ||
	    count != a->physical_blocks / SWAPZ_SEGMENT_BLOCKS)
		return -EINVAL;
	foreground = (a->physical_blocks - a->reserve_blocks) /
		     SWAPZ_SEGMENT_BLOCKS;
	if (foreground < 1 || count - foreground < 2)
		return -ENOSPC;
	for (i = 0; i < count; ++i)
		roles[i] = i < foreground ? 1 : 0;
	a->segment_foreground = roles;
	a->segment_count = count;
	a->gc_destination = ~(swapz_u32)0;
	return 0;
}

int swapz_enable_segment_mapping_counts(struct swapz_authority *a,
					swapz_u32 *counts, swapz_u32 count)
{
	if (!a || !counts || a->segment_mapped_pages || !a->segment_foreground ||
	    a->in_flight || a->batch_pending || a->gc_allocation ||
	    a->next_block || a->open_segment != ~(swapz_u32)0 ||
	    count != a->segment_count)
		return -EINVAL;
	memset(counts, 0, (size_t)count * sizeof(*counts));
	a->segment_mapped_pages = counts;
	return 0;
}

int swapz_enable_segment_program_counts(struct swapz_authority *a,
					swapz_u32 *counts, swapz_u32 count)
{
	if (!a || !counts || a->segment_program_counts ||
	    !a->segment_foreground || !a->segment_mapped_pages ||
	    a->in_flight || a->batch_pending || a->gc_allocation ||
	    a->next_block || a->open_segment != ~(swapz_u32)0 ||
	    count != a->segment_count)
		return -EINVAL;
	memset(counts, 0, (size_t)count * sizeof(*counts));
	a->segment_program_counts = counts;
	return 0;
}

int swapz_enable_segment_page_lists(struct swapz_authority *a,
				    swapz_u32 *first_page,
				    swapz_u32 *last_page,
				    swapz_u32 *prev_page,
				    swapz_u32 *next_page,
				    swapz_u32 count,
				    swapz_u32 logical_pages)
{
	if (!a || !first_page || !last_page || !prev_page || !next_page ||
	    swapz_segment_page_lists_enabled(a) || !a->segment_foreground ||
	    !a->segment_mapped_pages || a->in_flight || a->batch_pending ||
	    a->gc_allocation || a->next_block ||
	    a->open_segment != ~(swapz_u32)0 || count != a->segment_count ||
	    logical_pages != a->logical_pages)
		return -EINVAL;
	memset(first_page, 0xff, (size_t)count * sizeof(*first_page));
	memset(last_page, 0xff, (size_t)count * sizeof(*last_page));
	memset(prev_page, 0xff, (size_t)logical_pages * sizeof(*prev_page));
	memset(next_page, 0xff, (size_t)logical_pages * sizeof(*next_page));
	a->segment_first_page = first_page;
	a->segment_last_page = last_page;
	a->page_prev_in_segment = prev_page;
	a->page_next_in_segment = next_page;
	return 0;
}

int swapz_enable_segment_gc_accounting(struct swapz_authority *a,
				       swapz_u32 *live_bytes,
				       swapz_u32 *io_cost,
				       swapz_u16 *min_live_blocks,
				       swapz_u32 count)
{
	if (!a || !live_bytes || !io_cost || !min_live_blocks ||
	    !a->segment_foreground || !a->segment_mapped_pages ||
	    swapz_gc_accounting_enabled(a) || a->in_flight ||
	    a->batch_pending || a->gc_allocation || a->next_block ||
	    a->open_segment != ~(swapz_u32)0 || count != a->segment_count)
		return -EINVAL;
	memset(live_bytes, 0, (size_t)count * sizeof(*live_bytes));
	memset(io_cost, 0, (size_t)count * sizeof(*io_cost));
	memset(min_live_blocks, 0, (size_t)count * sizeof(*min_live_blocks));
	a->segment_gc_live_bytes = live_bytes;
	a->segment_gc_io_cost = io_cost;
	a->segment_gc_min_live_blocks = min_live_blocks;
	return 0;
}

/*
 * Force relocation into ONE verified dead reserve segment. Do not touch
 * the foreground cursor here: the sole DM worker saves it before GC and
 * restores it on any failure. No lower I/O has occurred if this fails.
 */
int swapz_gc_begin_rotation(struct swapz_authority *a, swapz_u32 victim)
{
	int error;

	if (!a || !a->segment_foreground || a->in_flight ||
	    a->batch_pending || a->gc_allocation || victim >= a->segment_count ||
	    !a->segment_foreground[victim] ||
	    victim == a->open_segment)
		return -EINVAL;
	a->gc_allocation = 1;
	a->gc_forbidden_open = a->open_segment;
	a->gc_forbidden_victim = victim;
	a->gc_destination = ~(swapz_u32)0;
	a->open_segment = ~(swapz_u32)0;
	/*
	 * Keep the circular probe inherited from foreground allocation and the
	 * previous committed rotation. Resetting it to segment zero on every
	 * collection biases destination reuse toward low-numbered reserves.
	 */
	error = swapz_pick_dead_segment(a);
	if (error) {
		/* Caller will restore the saved foreground cursor. */
		a->gc_allocation = 0;
		a->gc_forbidden_open = ~(swapz_u32)0;
		a->gc_forbidden_victim = ~(swapz_u32)0;
		return error;
	}
	a->gc_destination = a->open_segment;
	return 0;
}

/*
 * A recovery destination can become physically full after one uncertain block
 * plus all still-authoritative survivors have been relocated. At that point
 * the original victim is dead but commit_rotation() correctly refuses to call
 * the full destination foreground progress.
 *
 * Roll forward without exposing that no-progress role exchange to foreground:
 * first run the original victim through a full-map validator that also
 * authenticates every surviving map's physical start sidecars, then through
 * the same recycle hook used by ordinary allocation. Only after that succeeds do
 * the infallible in-memory role changes below make the full destination the
 * next GC victim and the verified-dead original victim the next destination.
 * No mapping, generation or live refcount changes here.
 */
static int swapz_verify_recovery_victim_dead_for_transition(
	const struct swapz_authority *a, swapz_u32 segment,
	int verify_global_map_physical_metadata, const char *transition)
{
	swapz_u32 start_block, block;
	int error;

	if (!a || !a->live_records || segment >= a->segment_count)
		return swapz_map_proof_refuse(
			transition, "invalid_request", -EINVAL);
#ifdef SWAPZ_SHARED_ORIGINAL_TEST
	if (swapz_shared_original_segment_pinned(a, segment))
		return -EBUSY;
#endif
	error = swapz_verify_segment_authoritative_maps(
		a, segment, ~(swapz_u32)0, 0U,
		verify_global_map_physical_metadata, transition);
	if (error)
		return error;
	if (a->segment_mapped_pages && a->segment_mapped_pages[segment])
		return swapz_map_proof_refuse(
			transition, "dead_segment_mapped_sidecar", -EUCLEAN);

	start_block = segment * SWAPZ_SEGMENT_BLOCKS;
	for (block = 0; block < SWAPZ_SEGMENT_BLOCKS; ++block)
		if (a->live_records[start_block + block])
			return swapz_map_proof_refuse(
				transition, "dead_segment_physical_live", -EUCLEAN);
	return 0;
}

/*
 * Keep recovery advance's original three-argument validation boundary.
 * The other role transitions identify themselves explicitly to the common
 * full-map verifier for category-specific refusal diagnostics.
 */
static int swapz_verify_recovery_victim_dead(
	const struct swapz_authority *a, swapz_u32 segment,
	int verify_global_map_physical_metadata)
{
	return swapz_verify_recovery_victim_dead_for_transition(
		a, segment, verify_global_map_physical_metadata, "gc_advance");
}

/*
 * Continue the same victim into a different reserve when a multi-block
 * relocation cannot fit the current destination tail. Unlike full-destination
 * roll-forward, the original victim can still be live, so it cannot be
 * recycled. Claim another independently dead reserve first; only after that
 * complete proof succeeds may the blocked destination become foreground.
 *
 * This is recovery-only capacity degradation: one reserve role is consumed by
 * the blocked destination. Repeated advances are bounded by the finite reserve
 * pool. No replacement reserve means the caller must fail the owned recovery
 * closed rather than retry the same non-fitting extent forever.
 */
int swapz_gc_advance_rotation_destination(struct swapz_authority *a,
					 swapz_u32 blocked_destination)
{
	swapz_u32 old_next, old_open, old_probe, scan;
	unsigned long long probe_start;
	int error;

	if (!a || !a->segment_foreground || !a->gc_allocation ||
	    a->in_flight || a->batch_pending || a->batch_replaying ||
	    blocked_destination >= a->segment_count ||
	    blocked_destination != a->gc_destination ||
	    a->open_segment != blocked_destination ||
	    a->gc_forbidden_victim >= a->segment_count ||
	    a->gc_forbidden_victim == blocked_destination ||
	    a->gc_forbidden_open == blocked_destination ||
	    a->segment_foreground[blocked_destination] ||
	    !a->segment_foreground[a->gc_forbidden_victim])
		return -EINVAL;
	old_next = a->next_block;
	old_open = a->open_segment;
	old_probe = a->next_segment_probe;
	if (old_next <= blocked_destination * SWAPZ_SEGMENT_BLOCKS ||
	    old_next > (blocked_destination + 1U) * SWAPZ_SEGMENT_BLOCKS)
		return -EINVAL;

	probe_start = swapz_authority_now_ns();
	for (scan = 0; scan < a->segment_count; ++scan) {
		swapz_u32 segment = (old_probe + scan) % a->segment_count;

		a->alloc_probe_segments++;
		if (segment == blocked_destination ||
		    segment == a->gc_forbidden_open ||
		    segment == a->gc_forbidden_victim ||
		    a->segment_foreground[segment])
			continue;
		/*
		 * A reserve should never carry authority unless it is the current
		 * destination. Treat contradictory maps/liveness as corruption, not
		 * as a candidate to skip and silently route around.
		 */
		/*
		 * A destination-role change must not conceal a corrupted physical
		 * descriptor on any surviving logical map, including other segments.
		 */
		error = swapz_verify_recovery_victim_dead(a, segment, 1);
		if (error) {
#ifdef __KERNEL__
			pr_err_ratelimited(
				"swapz: GC advance blocked=%u candidate=%u victim=%u map_proof=%d; roles intact\n",
				blocked_destination, segment,
				a->gc_forbidden_victim, error);
#endif
			return error;
		}
		error = swapz_claim_dead_segment(a, segment, probe_start);
		if (error) {
#ifdef __KERNEL__
			pr_err_ratelimited(
				"swapz: GC advance blocked=%u candidate=%u claim=%d; restoring cursor\n",
				blocked_destination, segment, error);
#endif
			a->next_block = old_next;
			a->open_segment = old_open;
			a->next_segment_probe = old_probe;
			return error;
		}
		if (a->open_segment != segment ||
		    a->next_block != segment * SWAPZ_SEGMENT_BLOCKS ||
		    a->segment_foreground[segment]) {
			/* Claimed only a dead reserve, so fail closed if internal state
			 * contradicts the claim rather than attempting rollback. */
			return swapz_map_proof_refuse(
				"gc_advance", "claimed_cursor_state", -EUCLEAN);
		}
		a->segment_foreground[blocked_destination] = 1;
		a->gc_destination = segment;
		return 0;
	}
	return swapz_finish_alloc_probe(a, probe_start, -ENOSPC);
}

int swapz_gc_roll_forward_rotation(struct swapz_authority *a,
				   swapz_u32 exhausted_destination)
{
	swapz_u32 evacuated_victim;
	unsigned long long probe_start;
	int error;

	if (!a || !a->segment_foreground || !a->gc_allocation ||
	    a->in_flight || a->batch_pending || a->batch_replaying ||
	    exhausted_destination >= a->segment_count ||
	    exhausted_destination != a->gc_destination ||
	    a->open_segment != exhausted_destination ||
	    a->next_block !=
		    (exhausted_destination + 1U) * SWAPZ_SEGMENT_BLOCKS)
		return -EINVAL;

	evacuated_victim = a->gc_forbidden_victim;
	if (evacuated_victim >= a->segment_count ||
	    evacuated_victim == exhausted_destination ||
	    evacuated_victim == a->gc_forbidden_open ||
	    !a->segment_foreground[evacuated_victim] ||
	    a->segment_foreground[exhausted_destination])
		return swapz_map_proof_refuse(
			"gc_roll_forward", "role_state", -EUCLEAN);

	/*
	 * Independently prove the old victim is absent from the authoritative map
	 * array, cached mapped-page sidecar and physical liveness before any recycle
	 * hook can touch it. swapz_claim_dead_segment() then revalidates the normal
	 * dead-segment metadata and performs the only externally fallible hook.
	 * Roles remain unchanged until every check and the hook have succeeded.
	 */
	error = swapz_verify_recovery_victim_dead_for_transition(
		a, evacuated_victim, 1, "gc_roll_forward");
	if (error) {
#ifdef __KERNEL__
		pr_err_ratelimited(
			"swapz: GC roll-forward victim=%u exhausted=%u map_proof=%d; roles intact\n",
			evacuated_victim, exhausted_destination, error);
#endif
		return error;
	}
	probe_start = swapz_authority_now_ns();
	error = swapz_claim_dead_segment(a, evacuated_victim, probe_start);
	if (error) {
#ifdef __KERNEL__
		pr_err_ratelimited(
			"swapz: GC roll-forward victim=%u exhausted=%u claim=%d; roles intact\n",
			evacuated_victim, exhausted_destination, error);
#endif
		return error;
	}

	a->segment_foreground[exhausted_destination] = 1;
	a->segment_foreground[evacuated_victim] = 0;
	a->gc_forbidden_victim = exhausted_destination;
	a->gc_destination = evacuated_victim;
	return 0;
}

/*
 * Commit one evacuated victim -> free reserve, one new GC destination ->
 * foreground. All new physical writes and authority publications have
 * completed before this function is invoked by the sole DM worker.
 * A failed validation must NEVER change roles or re-enable unsafe reuse.
 */
int swapz_gc_commit_rotation(struct swapz_authority *a, swapz_u32 victim)
{
	swapz_u32 dest, logical, block, live_total = 0;
	int error;

	if (!a || !a->segment_foreground || !a->gc_allocation ||
	    a->in_flight || a->batch_pending || victim >= a->segment_count ||
	    victim != a->gc_forbidden_victim)
		return -EINVAL;
#ifdef SWAPZ_SHARED_ORIGINAL_TEST
	if (swapz_shared_original_segment_pinned(a, victim))
		return -EBUSY;
#endif
	dest = a->gc_destination;
	if (dest >= a->segment_count ||
	    !a->segment_foreground[victim] ||
	    a->segment_foreground[dest] || dest == victim ||
	    dest == a->gc_forbidden_open ||
	    a->open_segment != dest ||
	    a->next_block <= dest * SWAPZ_SEGMENT_BLOCKS ||
	    a->next_block > (dest + 1U) * SWAPZ_SEGMENT_BLOCKS)
		return swapz_map_proof_refuse(
			"gc_commit", "role_or_cursor_state", -EUCLEAN);
	/*
	 * GC is invoked because foreground allocation needs capacity.
	 * If survivor relocation consumes all 256 destination blocks, the
	 * role exchange would merely rename a FULL reserve segment as
	 * foreground: no new foreground write could succeed. Fail closed
	 * with no role exchange rather than reporting false GC progress.
	 */
	if (a->next_block == (dest + 1U) * SWAPZ_SEGMENT_BLOCKS)
		return -ENOSPC;
	if (a->segment_mapped_pages) {
		if (a->segment_mapped_pages[victim])
			return swapz_map_proof_refuse(
				"gc_commit", "victim_mapped_sidecar", -EUCLEAN);
	} else {
		for (logical = 0; logical < a->logical_pages; ++logical) {
			const struct swapz_map *m = &a->maps[logical];

			swapz_map_proof_resched(logical);
			if (m->valid && (m->start_block >= a->physical_blocks ||
			    m->start_block / SWAPZ_SEGMENT_BLOCKS == victim))
				return swapz_map_proof_refuse(
					"gc_commit", "victim_reference", -EUCLEAN);
		}
	}
	for (block = victim * SWAPZ_SEGMENT_BLOCKS;
	     block < (victim + 1U) * SWAPZ_SEGMENT_BLOCKS; ++block)
		live_total += a->live_records[block];
	if (live_total || (a->segment_mapped_pages &&
			   live_total != a->segment_mapped_pages[victim]))
		return swapz_map_proof_refuse(
			"gc_commit", "victim_physical_live", -EUCLEAN);
	if (swapz_dead_segment_sidecars_validate(a, victim))
		return swapz_map_proof_refuse(
			"gc_commit", "dead_segment_sidecars", -EUCLEAN);
	/* Cached zero sidecars are not proof of zero authoritative maps.
	 * Verify the primary mapping table before publishing a new GC role. */
	/*
	 * A successful role exchange can immediately expose destination data to
	 * foreground reads. Authenticate class/liveness for EVERY surviving map
	 * before exchanging roles, not just the old victim's deadness.
	 */
	error = swapz_verify_recovery_victim_dead_for_transition(
		a, victim, 1, "gc_commit");
	if (error) {
#ifdef __KERNEL__
		pr_err_ratelimited(
			"swapz: GC commit victim=%u dest=%u cursor=%u map_proof=%d; roles intact\n",
			victim, dest, a->next_block, error);
#endif
		return -EUCLEAN;
	}
	/* Commit both roles without further lower I/O or fallible work. */
	a->segment_foreground[dest] = 1;
	a->segment_foreground[victim] = 0;
	a->gc_allocation = 0;
	a->gc_forbidden_open = ~(swapz_u32)0;
	a->gc_forbidden_victim = ~(swapz_u32)0;
	a->gc_destination = ~(swapz_u32)0;
	/*
	 * Preserve next_segment_probe across successful GC. The allocator's
	 * circular probe is independent of victim identity; resetting it to a
	 * low-numbered victim would bias subsequent dead-segment reuse.
	 */
	/* Deliberately leave OPEN and next_block pointing at GC destination:
	 * subsequent foreground writes use the *same* compacted segment. */
	return 0;
}

static int swapz_stage_policy(struct swapz_authority *a,
			      const swapz_u32 *pages, swapz_u8 count,
			      swapz_u8 blocks, struct swapz_tx *out,
			      int logical_pages_unique)
{
	swapz_u32 limit, start, tail_waste = 0;
	swapz_u8 index;

	if (!a || !a->maps || !pages || !out ||
	    !swapz_legal_class(blocks) || !count || count > SWAPZ_MAX_RECORDS)
		return -EINVAL;
	if (a->in_flight ||
	    (a->batch_pending && !a->batch_stage_allowed))
		return -EBUSY;
	if (!a->next_sequence || a->next_sequence == ~(swapz_u32)0)
		return -EOVERFLOW;
	/*
	 * A lower-write group has already RESERVED physical extents but none
	 * has been published. Do not change its physical segment underneath
	 * the combined IO; the engine flushes the group on -EAGAIN and retries.
	 */
	if (a->batch_pending) {
		swapz_u32 placed = a->next_block;

		if (!a->reuse_dead_segments ||
		    a->open_segment != a->batch_segment ||
		    placed >= a->physical_blocks ||
		    blocks > a->physical_blocks - placed ||
		    placed / SWAPZ_SEGMENT_BLOCKS != a->batch_segment ||
		    placed % SWAPZ_SEGMENT_BLOCKS + blocks >
				SWAPZ_SEGMENT_BLOCKS)
			return -EAGAIN;
	}
	for (index = 0; index < count; ++index) {
		swapz_u32 page = pages[index];
		swapz_u8 earlier;

		if (page >= a->logical_pages)
			return -ERANGE;
		if (a->maps[page].generation == ~(swapz_u32)0)
			return -EOVERFLOW;
		if (!logical_pages_unique)
			for (earlier = 0; earlier < index; ++earlier)
				if (pages[earlier] == page)
					return -EEXIST;
	}

	if (!a->reuse_dead_segments) {
		/* Frozen append-only behavior used by the original extent model. */
		limit = a->physical_blocks - a->reserve_blocks;
		if (a->next_block > limit)
			return -ENOSPC;
		start = a->next_block;
		/*
		 * Packed extents may start at any block, but one extent must stay
		 * inside its 1MiB segment. In append-only mode there is no dead
		 * segment picker to move the cursor, so skip only the unusable tail
		 * of this segment. Keep the candidate local until the complete
		 * extent has also passed the exclusive reserve-bound check below.
		 */
		if (start % SWAPZ_SEGMENT_BLOCKS + blocks >
		    SWAPZ_SEGMENT_BLOCKS) {
			tail_waste = SWAPZ_SEGMENT_BLOCKS -
				(start % SWAPZ_SEGMENT_BLOCKS);
			if (tail_waste > limit - start)
				return -ENOSPC;
			start += tail_waste;
		}
		if (start > limit || blocks > limit - start ||
		    start % SWAPZ_SEGMENT_BLOCKS + blocks > SWAPZ_SEGMENT_BLOCKS)
			return -ENOSPC;
		if (tail_waste) {
			if (a->gc_allocation) {
				a->alignment_hole_blocks_gc += tail_waste;
				a->segment_tail_waste_blocks_gc += tail_waste;
			} else {
				a->alignment_hole_blocks_foreground += tail_waste;
				a->segment_tail_waste_blocks_foreground += tail_waste;
			}
		}
	} else {
		limit = a->segment_foreground ? a->physical_blocks :
			((a->gc_allocation ?
			  a->physical_blocks :
			  a->physical_blocks - a->reserve_blocks) /
			 SWAPZ_SEGMENT_BLOCKS) * SWAPZ_SEGMENT_BLOCKS;
		/*
		 * Reuse the OPEN segment only while the entire placed extent fits.
		 * A crossed segment edge MUST run the mapped-record liveness scan;
		 * merely advancing to the numerically next segment can destroy data
		 * after physical cursor wrap.
		 */
		start = a->next_block;
		{
			swapz_u32 placed = start;

			if (a->open_segment == ~(swapz_u32)0 ||
			    start >= limit || blocks - 1U > limit - start ||
			    placed > limit - blocks ||
			    placed / SWAPZ_SEGMENT_BLOCKS != a->open_segment ||
			    placed % SWAPZ_SEGMENT_BLOCKS + blocks >
				SWAPZ_SEGMENT_BLOCKS) {
				int error;

				/*
				 * Account the blocks abandoned at a real segment edge before
				 * swapz_pick_dead_segment() resets next_block to the new
				 * segment. This is physical placement waste, not media I/O.
				 */
				if (a->open_segment != ~(swapz_u32)0 &&
				    a->next_block / SWAPZ_SEGMENT_BLOCKS ==
					a->open_segment &&
				    a->next_block % SWAPZ_SEGMENT_BLOCKS &&
				    (placed / SWAPZ_SEGMENT_BLOCKS !=
					a->open_segment ||
				     placed % SWAPZ_SEGMENT_BLOCKS + blocks >
					SWAPZ_SEGMENT_BLOCKS))
					tail_waste = SWAPZ_SEGMENT_BLOCKS -
						(a->next_block % SWAPZ_SEGMENT_BLOCKS);
				error = swapz_pick_dead_segment(a);
				if (error)
					return error;
				if (tail_waste) {
					if (a->gc_allocation) {
						a->alignment_hole_blocks_gc += tail_waste;
						a->segment_tail_waste_blocks_gc +=
							tail_waste;
					} else {
						a->alignment_hole_blocks_foreground +=
							tail_waste;
						a->segment_tail_waste_blocks_foreground +=
							tail_waste;
					}
				}
				start = a->next_block;
			}
		}
		if (start >= limit || blocks > limit - start ||
		    start / SWAPZ_SEGMENT_BLOCKS != a->open_segment ||
		    start % SWAPZ_SEGMENT_BLOCKS + blocks > SWAPZ_SEGMENT_BLOCKS)
			return -EUCLEAN;

	}
	memset(out, 0, sizeof(*out));
	out->start_block = start;
	out->sequence = a->next_sequence++;
	out->extent_blocks = blocks;
	out->count = count;
	for (index = 0; index < count; ++index) {
		out->records[index].logical_page = pages[index];
		out->records[index].generation =
			a->maps[pages[index]].generation + 1U;
	}
	/*
	 * Consume the reserved space NOW, before lower submission.  On any
	 * short/torn write it will be quarantined, never reused by this code.
	 */
	a->next_block = start + blocks;
	a->active_start = start;
	a->active_sequence = out->sequence;
	a->active_blocks = blocks;
	a->active_count = count;
	/* All original record identities and generations are now authoritative. */
	memcpy(&a->active_tx, out, swapz_tx_active_bytes(count));
	a->in_flight = 1;
	return 0;
}

/*
 * Read-only placement proof for a caller that must never wait for lower I/O.
 * Returns 1 only when swapz_stage_policy() would place one `blocks` extent in
 * the CURRENT open segment: no dead-segment pick (whose recycle callback may
 * issue a synchronous DISCARD), no append-only tail skip and no -ENOSPC.
 * Any staged/in-flight transaction, GC allocation or unknown cursor returns 0.
 * The caller owns the serialized authority; this mutates nothing.
 */
int swapz_open_segment_fits(const struct swapz_authority *a, swapz_u8 blocks)
{
	swapz_u32 limit, start;

	if (!a || !a->maps || !swapz_legal_class(blocks) || a->in_flight ||
	    a->batch_pending || a->gc_allocation ||
	    !a->next_sequence || a->next_sequence == ~(swapz_u32)0)
		return 0;
	start = a->next_block;
	if (!a->reuse_dead_segments) {
		limit = a->physical_blocks - a->reserve_blocks;
		return start <= limit && blocks <= limit - start &&
		       start % SWAPZ_SEGMENT_BLOCKS + blocks <= SWAPZ_SEGMENT_BLOCKS;
	}
	limit = a->segment_foreground ? a->physical_blocks :
		((a->physical_blocks - a->reserve_blocks) /
		 SWAPZ_SEGMENT_BLOCKS) * SWAPZ_SEGMENT_BLOCKS;
	return a->open_segment != ~(swapz_u32)0 && start < limit &&
	       blocks <= limit - start &&
	       start / SWAPZ_SEGMENT_BLOCKS == a->open_segment &&
	       start % SWAPZ_SEGMENT_BLOCKS + blocks <= SWAPZ_SEGMENT_BLOCKS;
}

int swapz_stage(struct swapz_authority *a, const swapz_u32 *pages,
		swapz_u8 count, swapz_u8 blocks, struct swapz_tx *out)
{
	return swapz_stage_policy(a, pages, count, blocks, out, 0);
}

static int swapz_is_active(const struct swapz_authority *a,
			   const struct swapz_tx *tx)
{
	swapz_u8 index;

	if (!a || !tx || !a->in_flight ||
	    tx->start_block != a->active_start ||
	    tx->sequence != a->active_sequence ||
	    tx->extent_blocks != a->active_blocks ||
	    tx->count != a->active_count ||
	    tx->start_block != a->active_tx.start_block ||
	    tx->sequence != a->active_tx.sequence ||
	    tx->extent_blocks != a->active_tx.extent_blocks ||
	    tx->count != a->active_tx.count ||
	    tx->compressed_data_only != a->active_tx.compressed_data_only ||
	    !swapz_legal_class(tx->extent_blocks) ||
	    !tx->count || tx->count > SWAPZ_MAX_RECORDS)
		return 0;

	/* batch_resume() has already authenticated and copied this exact
	 * authority-owned snapshot. External caller handles still require the
	 * full record-by-record identity comparison below. */
	if (tx == &a->active_tx)
		return 1;

	/* Compare fields, not padding, and NEVER trust a caller-mutated
	 * transaction record before the authority-owned identity check.
	 * A rejected forged handle leaves the original transaction in flight.
	 */
	for (index = 0; index < tx->count; ++index) {
		const struct swapz_tx_record *caller = &tx->records[index];
		const struct swapz_tx_record *owned = &a->active_tx.records[index];

		if (caller->logical_page != owned->logical_page ||
		    caller->generation != owned->generation ||
		    caller->compressed_metadata_bound !=
			    owned->compressed_metadata_bound)
			return 0;
		if (caller->compressed_metadata_bound &&
		    (caller->payload_crc32c != owned->payload_crc32c ||
		     caller->payload_offset != owned->payload_offset ||
		     caller->payload_length != owned->payload_length ||
		     caller->encoding != owned->encoding))
			return 0;
	}
	return 1;
}

int swapz_bind_compressed_record(struct swapz_authority *a,
			       struct swapz_tx *tx, swapz_u8 record_index,
			       swapz_u16 payload_offset,
			       swapz_u16 payload_length,
			       swapz_u32 payload_crc32c,
			       swapz_u8 encoding)
{
	struct swapz_tx_record *caller, *owned;
	swapz_u32 bytes_total;

	if (!a || !tx || record_index >= tx->count)
		return -EINVAL;
	if (!swapz_is_active(a, tx))
		return -ESTALE;
	if (tx->compressed_data_only)
		return -ESTALE;
#ifdef SWAPZ_SHARED_ORIGINAL_TEST
	if (a->shared_packed_sequence)
		return -EBUSY;
#endif
	if (!payload_length || payload_length > SWAPZ_MAX_COMPRESSED ||
	    (encoding != SWAPZ_ENCODING_LZ4 &&
	     encoding != SWAPZ_ENCODING_DELTA64 &&
	     encoding != SWAPZ_ENCODING_DELTA64_SHUF8))
		return -EINVAL;
	bytes_total = (swapz_u32)tx->extent_blocks * SWAPZ_BLOCK_BYTES;
	if (payload_offset >= bytes_total ||
	    payload_length > bytes_total - payload_offset)
		return -EINVAL;

	caller = &tx->records[record_index];
	owned = &a->active_tx.records[record_index];
	if (caller->compressed_metadata_bound ||
	    owned->compressed_metadata_bound) {
		if (caller->compressed_metadata_bound &&
		    owned->compressed_metadata_bound &&
		    caller->payload_crc32c == payload_crc32c &&
		    owned->payload_crc32c == payload_crc32c &&
		    caller->payload_offset == payload_offset &&
		    owned->payload_offset == payload_offset &&
		    caller->payload_length == payload_length &&
		    owned->payload_length == payload_length &&
		    caller->encoding == encoding && owned->encoding == encoding)
			return 0;
		return -ESTALE;
	}

	caller->payload_crc32c = payload_crc32c;
	caller->payload_offset = payload_offset;
	caller->payload_length = payload_length;
	caller->encoding = encoding;
	caller->compressed_metadata_bound = 1;
	*owned = *caller;
	return 0;
}

int swapz_mark_compressed_data_only(struct swapz_authority *a,
				    struct swapz_tx *tx)
{
	swapz_u8 index;

	if (!a || !tx || !swapz_is_active(a, tx))
		return -ESTALE;
	for (index = 0; index < tx->count; ++index)
		if (!tx->records[index].compressed_metadata_bound)
			return -EINVAL;
	tx->compressed_data_only = 1;
	a->active_tx.compressed_data_only = 1;
	return 0;
}

/*
 * The sole worker may keep up to 64 staged extents in an isolated
 * preallocated RAM run. Pausing clears the active identity but DOES NOT
 * report success, mutate any logical mapping or free the physical blocks.
 * All paused extents remain reserved in one physical segment.
 */
/*
 * No normal stage/discard/GC operation may enter while lower-batch
 * snapshots exist. The engine calls this explicit serialized wrapper
 * for the second and later reservation of an unpublished group.
 */
int swapz_stage_batch(struct swapz_authority *a, const swapz_u32 *pages,
		      swapz_u8 count, swapz_u8 blocks, struct swapz_tx *tx)
{
	int error;

	if (!a || a->batch_stage_allowed || a->batch_replaying)
		return -EBUSY;
	a->batch_stage_allowed = 1;
	error = swapz_stage_policy(a, pages, count, blocks, tx, 0);
	a->batch_stage_allowed = 0;
	return error;
}

int swapz_stage_batch_unique(struct swapz_authority *a,
			     const swapz_u32 *pages, swapz_u8 count,
			     swapz_u8 blocks, struct swapz_tx *tx)
{
	int error;

	if (!a || a->batch_stage_allowed || a->batch_replaying)
		return -EBUSY;
	a->batch_stage_allowed = 1;
	error = swapz_stage_policy(a, pages, count, blocks, tx, 1);
	a->batch_stage_allowed = 0;
	return error;
}

static int swapz_batch_pause_representation(struct swapz_authority *a,
					   const struct swapz_tx *tx,
					   swapz_u8 raw)
{
	swapz_u32 segment;
	swapz_u16 snapshot_index;

	if (!swapz_is_active(a, tx) || raw > 1U || !a->reuse_dead_segments ||
	    a->batch_replaying)
		return -EINVAL;
	snapshot_index = (swapz_u16)a->batch_consumed + a->batch_pending;
	if (snapshot_index >= SWAPZ_MAX_RECORDS)
		return -EINVAL;
	segment = tx->start_block / SWAPZ_SEGMENT_BLOCKS;
	if (a->batch_pending) {
		if (segment != a->batch_segment ||
		    tx->sequence != a->batch_first_sequence + a->batch_pending)
			return -EUCLEAN;
	} else {
		a->batch_first_sequence = tx->sequence;
		a->batch_segment = segment;
		a->batch_consumed = 0;
		snapshot_index = 0;
	}
	a->batch_hashes[snapshot_index] =
		swapz_batch_snapshot_crc32c(a, tx,
					    &a->batch_pause_crc_wall_ns);
	a->batch_raw[snapshot_index] = raw;
	a->batch_pending++;
	memset(&a->active_tx, 0, swapz_tx_active_bytes(a->active_count));
	a->in_flight = 0;
	a->active_sequence = 0;
	a->active_blocks = 0;
	a->active_count = 0;
	return 0;
}

int swapz_batch_pause(struct swapz_authority *a, const struct swapz_tx *tx)
{
	return swapz_batch_pause_representation(a, tx, 0);
}

int swapz_batch_pause_run(struct swapz_authority *a,
			 const struct swapz_tx *tx, swapz_u8 raw)
{
	return swapz_batch_pause_representation(a, tx, raw);
}

int swapz_batch_abort_tail(struct swapz_authority *a,
			   const struct swapz_tx *tx)
{
	swapz_u32 index;
	swapz_u32 expected_sequence;

	/*
	 * Tail cancellation is deliberately narrower than replay/abort. It is
	 * valid only before the oldest paused snapshot has been consumed, which
	 * lets a failed second-run preparation roll back without publishing or
	 * disturbing the older run.
	 */
	if (!a || !tx || a->in_flight || a->batch_replaying ||
	    !a->batch_pending || a->batch_consumed)
		return -EINVAL;
	index = a->batch_pending - 1U;
	expected_sequence = a->batch_first_sequence + index;
	if (tx->sequence != expected_sequence ||
	    tx->start_block / SWAPZ_SEGMENT_BLOCKS != a->batch_segment ||
	    a->batch_hashes[index] !=
		swapz_batch_snapshot_crc32c(a, tx,
					    &a->batch_resume_crc_wall_ns))
		return -ESTALE;
	a->batch_hashes[index] = 0;
	a->batch_raw[index] = 0;
	a->batch_pending--;
	a->abandoned_blocks += tx->extent_blocks;
	if (!a->batch_pending) {
		a->batch_segment = ~(swapz_u32)0;
		a->batch_consumed = 0;
	}
	return 0;
}

/* A saved snapshot can only be rearmed in exactly increasing staged
 * sequence order. Reusing a stage never fabricates physical completion.
 * The caller MUST subsequently finish/abort the rearmed transaction. */

/*
 * Read-only authentication of every paused snapshot in one immutable lower
 * run. A valid oldest sequence is insufficient: a later damaged snapshot
 * must not be discovered only after an earlier mapping was published.
 * The ordered owner holds transaction storage and authority serialization.
 */
int swapz_batch_authenticate_run(struct swapz_authority *a,
				 const struct swapz_tx *transactions,
				 const swapz_u8 *raw_entries,
				 swapz_u8 extent_count)
{
	swapz_u8 index;

	if (!a || !transactions || !raw_entries || a->in_flight ||
	    a->batch_replaying || !extent_count ||
	    extent_count > a->batch_pending ||
	    (swapz_u16)a->batch_consumed + a->batch_pending >
		    SWAPZ_MAX_RECORDS)
		return -ESTALE;
	for (index = 0; index < extent_count; ++index) {
		const struct swapz_tx *transaction = &transactions[index];
		swapz_u16 snapshot_index =
			(swapz_u16)a->batch_consumed + index;

		if (raw_entries[index] > 1U ||
		    a->batch_raw[snapshot_index] != raw_entries[index] ||
		    transaction->sequence != a->batch_first_sequence + index ||
		    transaction->start_block / SWAPZ_SEGMENT_BLOCKS !=
			    a->batch_segment ||
		    !swapz_legal_class(transaction->extent_blocks) ||
		    !transaction->count || transaction->count > SWAPZ_MAX_RECORDS ||
		    transaction->start_block >= a->physical_blocks ||
		    transaction->extent_blocks >
			    a->physical_blocks - transaction->start_block ||
		    transaction->start_block + transaction->extent_blocks >
			    a->next_block ||
		    a->batch_hashes[snapshot_index] !=
			    swapz_batch_snapshot_crc32c(
				    a, transaction, &a->batch_resume_crc_wall_ns))
			return -ESTALE;
	}
	return 0;
}

int swapz_batch_resume(struct swapz_authority *a, const struct swapz_tx *tx)
{
	swapz_u8 i;

	if (!a || !tx || a->in_flight || !a->batch_pending ||
	    a->batch_replaying || tx->sequence != a->batch_first_sequence ||
	    tx->start_block / SWAPZ_SEGMENT_BLOCKS != a->batch_segment ||
	    (tx->extent_blocks != 1 && tx->extent_blocks != 2 &&
	     tx->extent_blocks != 4) ||
	    !tx->count || tx->count > SWAPZ_MAX_RECORDS ||
	    tx->start_block >= a->physical_blocks ||
	    tx->extent_blocks > a->physical_blocks - tx->start_block ||
	    tx->start_block + tx->extent_blocks > a->next_block ||
	    a->batch_consumed >= SWAPZ_MAX_RECORDS ||
	    a->batch_hashes[a->batch_consumed] !=
			swapz_batch_snapshot_crc32c(
				a, tx, &a->batch_resume_crc_wall_ns))
		return -ESTALE;
	for (i = 0; i < tx->count; ++i)
		if (tx->records[i].logical_page >= a->logical_pages ||
		    tx->records[i].generation !=
		    a->maps[tx->records[i].logical_page].generation + 1U)
			return -ESTALE;
	memcpy(&a->active_tx, tx, swapz_tx_active_bytes(tx->count));
	a->active_start = tx->start_block;
	a->active_sequence = tx->sequence;
	a->active_blocks = tx->extent_blocks;
	a->active_count = tx->count;
	a->in_flight = 1;
	a->batch_replaying = 1;
	return 0;
}

static void swapz_forget_active(struct swapz_authority *a, int published)
{
	if (a->batch_replaying) {
		a->batch_replaying = 0;
		a->batch_hashes[a->batch_consumed] = 0;
		a->batch_raw[a->batch_consumed] = 0;
		a->batch_pending--;
		a->batch_first_sequence++;
		a->batch_consumed++;
		if (!a->batch_pending) {
			a->batch_segment = ~(swapz_u32)0;
			a->batch_consumed = 0;
		}
	}
	if (!published)
		a->abandoned_blocks += a->active_blocks;
	else if (published > 0)
		a->committed_blocks += a->active_blocks;
#ifdef SWAPZ_SHARED_ORIGINAL_TEST
	/* A negative disposition is reserved for proven never-issued cancellation. */
	a->shared_unissued_sequence = 0;
	a->shared_packed_sequence = 0;
#endif
	memset(&a->active_tx, 0, swapz_tx_active_bytes(a->active_count));
	a->in_flight = 0;
	a->active_sequence = 0;
	a->active_blocks = 0;
	a->active_count = 0;
}

int swapz_abort(struct swapz_authority *a, const struct swapz_tx *tx)
{
	if (!swapz_is_active(a, tx))
		return -ESTALE;
#ifdef SWAPZ_SHARED_ORIGINAL_TEST
	if (a->shared_packed_sequence)
		return -EBUSY;
#endif
	swapz_forget_active(a, 0);
	return 0;
}

#ifdef SWAPZ_SHARED_ORIGINAL_TEST
int swapz_shared_original_reservation_preflight(const struct swapz_authority *a)
{
	swapz_u32 segment, base, sequence_delta, remaining;

	/* A decline may never rotate/recycle a segment or allocate a new one. */
	if (!swapz_open_segment_fits(a, 1U))
		return -ENOSPC;
	if (!a->original || a->shared_unissued_sequence || a->batch_replaying ||
	    a->batch_stage_allowed)
		return -EBUSY;
	if (!a->live_records || !a->extent_classes ||
	    a->live_records[a->next_block] || a->extent_classes[a->next_block])
		return -EUCLEAN;
	/* No repeated sequence consumption without intervening real allocator
	 * progress. Preserve one sequence for the ordinary fallback as well. */
	if ((a->shared_cancelled_sequence &&
	     a->next_sequence == a->shared_cancelled_sequence + 1U) ||
	    a->next_sequence >= ~(swapz_u32)0 - 1U)
		return -EAGAIN;

	/* A returned physical block must not silently consume the sequence
	 * range needed by ordinary compressed writes in the same segment.
	 * Budget one cancelled sequence plus one per remaining physical block. */
	if (!a->extent_sequence_delta && !a->segment_sequence_base)
		return 0;
	segment = a->next_block / SWAPZ_SEGMENT_BLOCKS;
	if (!a->extent_sequence_delta || !a->segment_sequence_base ||
	    segment >= a->sequence_segment_count)
		return -EUCLEAN;
	base = a->segment_sequence_base[segment];
	if (!base)
		return 0;
	if (a->next_sequence < base)
		return -EUCLEAN;
	sequence_delta = a->next_sequence - base;
	remaining = SWAPZ_SEGMENT_BLOCKS - a->next_block % SWAPZ_SEGMENT_BLOCKS;
	if (sequence_delta > 255U || remaining > 255U - sequence_delta)
		return -EAGAIN;
	return 0;
}

int swapz_shared_original_stage_reserved(struct swapz_authority *a,
	swapz_u32 logical_page, struct swapz_tx *tx)
{
	int error = swapz_shared_original_reservation_preflight(a);

	if (error)
		return error;
	error = swapz_stage(a, &logical_page, 1U, 1U, tx);
	if (!error)
		a->shared_unissued_sequence = tx->sequence;
	return error;
}

static int swapz_shared_original_unissued_tail(const struct swapz_authority *a,
	const struct swapz_tx *tx)
{
	swapz_u32 start, page;

	if (!swapz_is_active(a, tx) || !a->original ||
	    a->shared_unissued_sequence != tx->sequence ||
	    a->batch_pending || a->batch_replaying || a->batch_stage_allowed ||
	    a->gc_allocation || tx->count != 1U || tx->extent_blocks != 1U ||
	    tx->compressed_data_only || tx->records[0].compressed_metadata_bound)
		return 0;
	start = tx->start_block;
	page = tx->records[0].logical_page;
	return start < a->physical_blocks && page < a->logical_pages &&
	       a->next_block == start + 1U &&
	       a->next_sequence == tx->sequence + 1U &&
	       (!a->reuse_dead_segments ||
		start / SWAPZ_SEGMENT_BLOCKS == a->open_segment) &&
	       !a->live_records[start] && !a->extent_classes[start] &&
	       a->maps[page].generation != ~(swapz_u32)0 &&
	       a->maps[page].generation + 1U == tx->records[0].generation;
}

int swapz_shared_original_issue_reserved(struct swapz_authority *a,
	const struct swapz_tx *tx)
{
	if (!swapz_shared_original_unissued_tail(a, tx))
		return -ESTALE;
	a->shared_unissued_sequence = 0;
	return 0;
}

int swapz_shared_original_cancel_unissued(struct swapz_authority *a,
	const struct swapz_tx *tx)
{
	if (!swapz_shared_original_unissued_tail(a, tx))
		return -ESTALE;
	/* Sole owner, exact active tail, no lower submission/publication.
	 * The extent can be reused; its transaction identity never can. */
	a->next_block = tx->start_block;
	a->shared_cancelled_sequence = tx->sequence;
	swapz_forget_active(a, -1);
	return 0;
}
#endif

/*
 * Both raw fallbacks and compressed extents share one physical-log allocator.
 * Raw writes never publish on short or failed lower I/O.  The raw marker is
 * held exclusively in volatile mappings, NEVER guessed from media content.
 */
static int swapz_finish_single(struct swapz_authority *a, const struct swapz_tx *tx,
			     const void *raw_page, swapz_u8 completed_blocks, int io_error
#ifdef SWAPZ_SHARED_ORIGINAL_TEST
			     , const struct swapz_authority_import_spec *spec, void *decoder
#endif
			     )
{
	struct swapz_map *old;
	struct swapz_map new_map;
	swapz_u32 page, old_segment = 0, new_segment;
	int error;
#ifdef SWAPZ_SHARED_ORIGINAL_TEST
	struct swapz_shared_original_record *slot = NULL;
	swapz_u8 sequence_delta = 0;
#endif

	if (!swapz_is_active(a, tx))
		return -ESTALE;
#ifdef SWAPZ_SHARED_ORIGINAL_TEST
	if (a->shared_unissued_sequence || a->shared_packed_sequence)
		return -EBUSY;
#endif
	if (tx->compressed_data_only ||
	    tx->count != 1 || tx->extent_blocks != 1) {
		error = -EINVAL;
		goto fail;
	}
	if (!io_error && completed_blocks == 1 && !raw_page) {
		error = -EINVAL;
		goto fail;
	}
	if (io_error || completed_blocks != 1) {
		error = io_error < 0 ? io_error : -EIO;
		goto fail;
	}
	page = tx->records[0].logical_page;
	if (page >= a->logical_pages) {
		error = -ERANGE;
		goto fail;
	}
	old = &a->maps[page];
#ifdef SWAPZ_SHARED_ORIGINAL_TEST
	error = shared_validate(a, page);
	if (error)
		goto fail;
	if (!spec && a->gc_allocation && (old->state & SWAPZ_MAP_ORIGINAL)) {
		error = -EOPNOTSUPP;
		goto fail;
	}
	if (spec) {
		error = swapz_shared_original_preflight(a, spec, tx->records[0].generation);
		if (error)
			goto fail;
		if (!decoder || spec->logical_page != page) {
			error = -EINVAL;
			goto fail;
		}
		slot = shared_free(a);
		error = swapz_extent_sequence_delta_for(a, tx->start_block,
							tx->sequence, &sequence_delta);
		if (error)
			goto fail;
	}
#endif
	new_segment = tx->start_block / SWAPZ_SEGMENT_BLOCKS;
	if (old->generation == ~(swapz_u32)0 ||
	    old->generation + 1U != tx->records[0].generation ||
	    a->live_records[tx->start_block] ||
	    a->extent_classes[tx->start_block]) {
		error = -EUCLEAN;
		goto fail;
	}
	if (old->valid &&
	    (old->start_block >= a->physical_blocks ||
	     !swapz_legal_class(old->extent_blocks) ||
	     (old->raw &&
	      (old->extent_blocks != 1U || old->shared_extent)) ||
	     (!old->raw && swapz_map_record_index(old) &&
	      !old->shared_extent) ||
	     old->extent_blocks > a->physical_blocks - old->start_block ||
	     old->start_block % SWAPZ_SEGMENT_BLOCKS +
	         old->extent_blocks > SWAPZ_SEGMENT_BLOCKS ||
	     a->extent_classes[old->start_block] != old->extent_blocks ||
	     !a->live_records[old->start_block])) {
		error = -EUCLEAN;
		goto fail;
	}
	new_map = (struct swapz_map){
		.start_block = tx->start_block,
		.generation = tx->records[0].generation,
#ifdef SWAPZ_SHARED_ORIGINAL_TEST
		.raw_crc32c = spec ? 0U : swapz_publish_crc32c(a, raw_page, SWAPZ_BLOCK_BYTES),
#else
		.raw_crc32c = swapz_publish_crc32c(a, raw_page, SWAPZ_BLOCK_BYTES),
#endif
		.payload_length = SWAPZ_BLOCK_BYTES,
		.extent_blocks = 1,
		.record_index = 0,
		.raw = 1,
		.valid = 1,
	};
#ifdef SWAPZ_SHARED_ORIGINAL_TEST
	if (spec) {
		/* Same one-map accounting, distinct typed representation. */
		new_map.raw = 0;
		new_map.state |= SWAPZ_MAP_ORIGINAL;
		new_map.payload_offset = 0;
		new_map.payload_length = spec->compressed_length;
		new_map.payload_crc32c = spec->compressed_crc32c;
	}
#endif
	if (a->segment_mapped_pages) {
		if (new_segment >= a->segment_count) {
			error = -EUCLEAN;
			goto fail;
		}
		if (old->valid) {
			old_segment = old->start_block / SWAPZ_SEGMENT_BLOCKS;
			if (old_segment >= a->segment_count ||
			    !a->segment_mapped_pages[old_segment]) {
				error = -EUCLEAN;
				goto fail;
			}
		}
		if ((!old->valid || old_segment != new_segment) &&
		    a->segment_mapped_pages[new_segment] == ~(swapz_u32)0) {
			error = -EOVERFLOW;
			goto fail;
		}
	}
	if (swapz_page_list_validate_entry(a, page)) {
		error = -EUCLEAN;
		goto fail;
	}
	if ((!old->valid || old_segment != new_segment) &&
	    swapz_page_list_validate_segment(a, new_segment)) {
		error = -EUCLEAN;
		goto fail;
	}
	/*
	 * Replacing a closed segment's apparent final map can expose a physical
	 * early-TRIM to the caller. A false-one mapped count must not make an
	 * unmentioned surviving logical map disappear from physical storage.
	 */
	if (old->valid && old->shared_extent &&
	    (a->live_records[old->start_block] == 1U ||
#ifdef SWAPZ_SHARED_ORIGINAL_TEST
	     (old->state & SWAPZ_MAP_ORIGINAL)
#else
	     0
#endif
	    )) {
		/* A packed predecessor must be proved on every replacement.
		 * Verifying only the final release allows a conflicting ordinary
		 * alias to survive and decrements physical liveness incorrectly. */
		error = swapz_verify_shared_extent_release(
			a, old, a->live_records[old->start_block],
			a->gc_allocation ? "gc_raw_extent_release" :
			"raw_extent_release");
		if (error)
			goto fail;
	}
	if (a->segment_mapped_pages && old->valid &&
	    old_segment != new_segment &&
	    a->segment_mapped_pages[old_segment] == 1U &&
	    swapz_verify_segment_authoritative_maps(
		    a, old_segment, page, 1U, 0,
		    a->gc_allocation ? "gc_raw_final_map" : "raw_final_map")) {
		error = -EUCLEAN;
		goto fail;
	}
	error = swapz_gc_account_transition_commit(a, old, &new_map);
	if (error)
		goto fail;
	a->live_records[tx->start_block] = 1;
	a->extent_classes[tx->start_block] = 1;
	if (old->valid)
		a->live_records[old->start_block]--;
	if (a->segment_mapped_pages &&
	    (!old->valid || old_segment != new_segment)) {
		if (old->valid)
			a->segment_mapped_pages[old_segment]--;
		a->segment_mapped_pages[new_segment]++;
	}
	if (swapz_segment_page_lists_enabled(a)) {
		if (old->valid)
			swapz_page_list_unlink_unchecked(a, page, old_segment);
		swapz_page_list_append_unchecked(a, page, new_segment);
	}
#ifdef SWAPZ_SHARED_ORIGINAL_TEST
	shared_retire(a, page);
	if (spec) {
		if (a->extent_sequence_delta) {
			if (!a->segment_sequence_base[new_segment])
				a->segment_sequence_base[new_segment] = tx->sequence;
			a->extent_sequence_delta[tx->start_block] = sequence_delta;
		}
		*slot = (struct swapz_shared_original_record) {
			.spec = *spec, .map = new_map, .decoder = decoder,
			.sequence = tx->sequence, .is_current = 1,
		};
	}
#endif
	*old = new_map;
	swapz_forget_active(a, 1);
	return 0;
fail:
	swapz_forget_active(a, 0);
	return error;
}

int swapz_finish_raw(struct swapz_authority *a, const struct swapz_tx *tx,
		     const void *raw_page, swapz_u8 completed_blocks, int io_error)
{
	return swapz_finish_single(a, tx, raw_page, completed_blocks, io_error
#ifdef SWAPZ_SHARED_ORIGINAL_TEST
				   , NULL, NULL
#endif
				   );
}

#ifdef SWAPZ_SHARED_ORIGINAL_TEST
int swapz_shared_original_finish(struct swapz_authority *a, const struct swapz_tx *tx,
	const struct swapz_authority_import_spec *spec, const swapz_u8 *image,
	swapz_u32 bytes, swapz_u8 completed_blocks, int lower_error,
	int flush_completed, void *decoder)
{
	swapz_u32 offset;
	int error = lower_error < 0 ? lower_error : 0;

	if (!swapz_is_active(a, tx))
		return -ESTALE;
	if (a->shared_unissued_sequence || a->shared_packed_sequence)
		return -EBUSY;
	if (!error && (lower_error || completed_blocks != 1U || !flush_completed))
		error = -EIO;
	if (!error && (!spec || !decoder || !image || bytes != SWAPZ_BLOCK_BYTES ||
		       tx->count != 1U || tx->extent_blocks != 1U ||
		       !spec->compressed_length || spec->compressed_length > SWAPZ_MAX_COMPRESSED))
		error = -EINVAL;
	if (!error && swapz_crc32c_bytes(image, spec->compressed_length) !=
		      spec->compressed_crc32c)
		error = -EBADMSG;
	if (!error)
		for (offset = spec->compressed_length; offset < bytes; ++offset)
			if (image[offset]) {
				error = -EBADMSG;
				break;
			}
	if (error) {
		swapz_forget_active(a, 0);
		return error;
	}
	return swapz_finish_single(a, tx, image, completed_blocks, 0, spec, decoder);
}

/* The first packed profile deliberately refuses every optional accounting
 * or reuse sidecar. Do not turn this into a rotating allocator by omission:
 * uncertain issued blocks remain abandoned for the authority lifetime. */
static int shared_packed_mode(const struct swapz_authority *a)
{
	return a && a->original && a->maps && a->live_records && a->extent_classes &&
	       a->reserve_blocks < a->physical_blocks &&
	       !a->reuse_dead_segments && !a->gc_allocation && !a->dead_segment_recycle &&
	       !a->segment_foreground && !a->segment_mapped_pages &&
	       !a->segment_program_counts && !a->segment_first_page &&
	       !a->segment_last_page && !a->page_prev_in_segment &&
	       !a->page_next_in_segment && !a->segment_gc_live_bytes &&
	       !a->segment_gc_io_cost && !a->segment_gc_min_live_blocks &&
	       !a->extent_sequence_delta && !a->segment_sequence_base &&
	       !a->batch_pending && !a->batch_replaying && !a->batch_stage_allowed;
}

/* The ranges exactly tile the suffix. There is no inter-record gap or
 * serialized metadata; all untouched prefix bytes must be zero. */
static int shared_packed_image(const struct swapz_shared_original_packed_item *items,
	swapz_u8 count, const swapz_u8 *image, swapz_u32 bytes, swapz_u16 *prefix)
{
	swapz_u32 remaining = SWAPZ_BLOCK_BYTES;
	swapz_u8 index;

	if (!items || !image || !prefix || bytes != SWAPZ_BLOCK_BYTES ||
	    count < 2U || count > SWAPZ_SHARED_ORIGINAL_CAPACITY)
		return -EINVAL;
	for (index = 0; index < count; ++index) {
		swapz_u32 length = items[index].spec.compressed_length;

		if (!length || length > SWAPZ_MAX_COMPRESSED || length > remaining ||
		    items[index].offset != remaining - length)
			return -EINVAL;
		remaining -= length;
		if (swapz_crc32c_bytes(image + remaining, length) !=
		    items[index].spec.compressed_crc32c)
			return -EBADMSG;
	}
	for (swapz_u32 offset = 0; offset < remaining; ++offset)
		if (image[offset])
			return -EBADMSG;
	*prefix = (swapz_u16)remaining;
	return 0;
}

/* Prove all affected blocks in one primary-map pass, not one pass per
 * predecessor. No overlapping ordinary extent may hide a live reference.
 * This remains dormant-only O(logical_pages) work; never reclaim here.
 * Above 256 maps, refuse rather than trust incomplete reverse metadata. */
struct shared_packed_reference {
	swapz_u32 start, expected, found;
};

static int shared_packed_reference_set(const struct swapz_authority *a,
	struct shared_packed_reference *references, swapz_u8 count)
{
	swapz_u32 page;
	swapz_u8 index;

	if (!shared_packed_geometry_bounded(a))
		return -E2BIG;
	if (!count || count > SWAPZ_SHARED_ORIGINAL_CAPACITY + 1U)
		return -EINVAL;
	for (page = 0; page < a->logical_pages; ++page) {
		const struct swapz_map *map = &a->maps[page];

		swapz_map_proof_resched(page);
		if ((map->state & SWAPZ_MAP_ORIGINAL) && shared_validate(a, page))
			return -EUCLEAN;
		if (!map->valid)
			continue;
		if (map->start_block >= a->physical_blocks ||
		    !swapz_legal_class(map->extent_blocks) ||
		    map->extent_blocks > a->physical_blocks - map->start_block ||
		    map->start_block % SWAPZ_SEGMENT_BLOCKS + map->extent_blocks >
			    SWAPZ_SEGMENT_BLOCKS)
			return -EUCLEAN;
		for (index = 0; index < count; ++index) {
			struct shared_packed_reference *reference = &references[index];
			swapz_u32 start = reference->start;

			if (start < map->start_block || start - map->start_block >= map->extent_blocks)
				continue;
			if (map->start_block != start || map->extent_blocks != 1U ||
			    !(map->state & SWAPZ_MAP_ORIGINAL) ||
			    ++reference->found > reference->expected)
				return -EUCLEAN;
		}
	}
	for (index = 0; index < count; ++index)
		if (references[index].found != references[index].expected)
			return -EUCLEAN;
	return 0;
}

static int shared_packed_references(const struct swapz_authority *a,
	swapz_u32 start, swapz_u32 expected)
{
	struct shared_packed_reference reference = { .start = start, .expected = expected };

	return shared_packed_reference_set(a, &reference, 1U);
}

static int shared_packed_records(struct swapz_authority *a,
	const struct swapz_shared_original_packed_item *items, swapz_u8 count,
	swapz_u32 start)
{
	unsigned int free_count = 0, slot;
	swapz_u8 index, checked_count = 1U;
	struct shared_packed_reference references[SWAPZ_SHARED_ORIGINAL_CAPACITY + 1U] = {
		{ .start = start },
	};

	if (!shared_packed_geometry_bounded(a))
		return -E2BIG;
	if (start >= a->physical_blocks - a->reserve_blocks ||
	    (swapz_u64)a->committed_blocks + a->abandoned_blocks > start ||
	    a->live_records[start] || a->extent_classes[start])
		return -EUCLEAN;
	for (slot = 0; slot < SWAPZ_SHARED_ORIGINAL_CAPACITY; ++slot) {
		const struct swapz_shared_original_record *record = &a->original->records[slot];
		unsigned int pin_count = 0, pin_index;

		/* Existing sidecar ownership must be coherent before reserving any
		 * independent decoder debt. Retired readers may occupy slots. */
		for (pin_index = 0; pin_index < SWAPZ_SHARED_ORIGINAL_CAPACITY; ++pin_index) {
			const struct swapz_shared_original_pin *pin = &a->original->pins[pin_index];

			if (!pin->id)
				continue;
			if (pin->index >= SWAPZ_SHARED_ORIGINAL_CAPACITY ||
			    pin->id > a->original->next_pin)
				return -EUCLEAN;
			if (pin->index == slot)
				++pin_count;
		}
		if (pin_count != record->pins)
			return -EUCLEAN;
		if (!record->decoder) {
			if (record->is_current || record->pins)
				return -EUCLEAN;
			++free_count;
		} else if (record->is_current) {
			if (record->spec.logical_page >= a->logical_pages ||
			    shared_current(a, record->spec.logical_page) != record ||
			    shared_validate(a, record->spec.logical_page))
				return -EUCLEAN;
		} else if (!record->pins || record->spec.logical_page >= a->logical_pages ||
			   !record->map.valid || record->map.raw ||
			   !(record->map.state & SWAPZ_MAP_ORIGINAL) ||
			   record->map.start_block >= start ||
			   a->extent_classes[record->map.start_block] != 1U) {
			return -EUCLEAN;
		}
	}
	if (free_count < count)
		return -ENOSPC;
	for (index = 0; index < count; ++index) {
		const struct swapz_authority_import_spec *spec = &items[index].spec;
		const struct swapz_map *old;
		const struct swapz_shared_original_record *previous;
		int error = swapz_shared_original_preflight(a, spec, items[index].generation);

		if (error)
			return error;
		old = &a->maps[spec->logical_page];
		previous = shared_current(a, spec->logical_page);
		/* No ordinary predecessor or native GC handoff in this profile. */
		if (old->valid && (!previous || old->start_block >= start))
			return -EOPNOTSUPP;
		if (previous &&
		    (previous->spec.source_swap_slot != spec->source_swap_slot ||
		     spec->source_store_generation <= previous->spec.source_store_generation ||
		     spec->gc_epoch < previous->spec.gc_epoch))
			return -ESTALE;
		if (old->valid) {
			swapz_u8 checked;

			for (checked = 0; checked < checked_count; ++checked)
				if (references[checked].start == old->start_block)
					break;
			if (checked == checked_count) {
				references[checked_count++] = (struct shared_packed_reference) {
					.start = old->start_block,
					.expected = a->live_records[old->start_block],
				};
			}
		}
		for (swapz_u8 earlier = 0; earlier < index; ++earlier) {
			const struct swapz_authority_import_spec *other = &items[earlier].spec;

			if (other->logical_page == spec->logical_page ||
			    other->source_swap_slot == spec->source_swap_slot ||
			    other->source_entry_identity == spec->source_entry_identity)
				return -EEXIST;
		}
		for (slot = 0; slot < SWAPZ_SHARED_ORIGINAL_CAPACITY; ++slot) {
			const struct swapz_shared_original_record *other = &a->original->records[slot];

			/* A retired reader remains an outstanding identity/decoder
			 * debt. Do not permit a different logical page to alias it. */
			if (!other->decoder)
				continue;
			if (other->spec.logical_page == spec->logical_page) {
				if (other->spec.source_swap_slot != spec->source_swap_slot ||
				    other->spec.source_store_generation >= spec->source_store_generation ||
				    other->spec.gc_epoch > spec->gc_epoch)
					return -ESTALE;
			} else if (other->spec.source_swap_slot == spec->source_swap_slot ||
				   other->spec.source_entry_identity == spec->source_entry_identity) {
				return -EEXIST;
			}
		}
	}
	return shared_packed_reference_set(a, references, checked_count);
}

int swapz_shared_original_packed_preflight(struct swapz_authority *a,
	const struct swapz_shared_original_packed_item *items, swapz_u8 count,
	const swapz_u8 *image, swapz_u32 bytes)
{
	swapz_u16 prefix;
	int error;

	if (!shared_packed_mode(a))
		return -EOPNOTSUPP;
	if (!shared_packed_geometry_bounded(a))
		return -E2BIG;
	if (a->original->packed_count || a->shared_packed_sequence)
		return -EBUSY;
	error = swapz_shared_original_reservation_preflight(a);
	if (error)
		return error;
	error = shared_packed_image(items, count, image, bytes, &prefix);
	return error ? error : shared_packed_records(a, items, count, a->next_block);
}

int swapz_shared_original_stage_packed(struct swapz_authority *a,
	const struct swapz_shared_original_packed_item *items, swapz_u8 count,
	const swapz_u8 *image, swapz_u32 bytes, struct swapz_tx *tx)
{
	swapz_u32 pages[SWAPZ_SHARED_ORIGINAL_CAPACITY];
	swapz_u8 index;
	int error = swapz_shared_original_packed_preflight(a, items, count, image, bytes);

	if (error)
		return error;
	if (!tx)
		return -EINVAL;
	for (index = 0; index < count; ++index) {
		if (!items[index].decoder)
			return -EINVAL;
		pages[index] = items[index].spec.logical_page;
	}
	error = swapz_stage(a, pages, count, 1U, tx);
	if (error)
		return error;
	memcpy(a->original->packed, items, count * sizeof(*items));
	a->original->packed_count = count;
	a->shared_packed_sequence = tx->sequence;
	a->shared_unissued_sequence = tx->sequence;
	return 0;
}

static int shared_packed_tail(const struct swapz_authority *a, const struct swapz_tx *tx)
{
	return shared_packed_mode(a) && swapz_is_active(a, tx) &&
	       !memcmp(tx, &a->active_tx, swapz_tx_active_bytes(tx->count)) &&
	       a->shared_packed_sequence == tx->sequence &&
	       tx->count >= 2U && tx->count <= SWAPZ_SHARED_ORIGINAL_CAPACITY &&
	       a->original->packed_count == tx->count &&
	       tx->extent_blocks == 1U && !tx->compressed_data_only &&
	       tx->start_block < a->physical_blocks - a->reserve_blocks &&
	       a->next_block == tx->start_block + 1U &&
	       a->next_sequence == tx->sequence + 1U;
}

static void shared_packed_drop(struct swapz_authority *a, int disposition)
{
	struct swapz_shared_original_owner *owner = a->original;
	swapz_u8 count = owner->packed_count, index;

	owner->packed_count = 0;
	swapz_forget_active(a, disposition);
	for (index = 0; index < count; ++index) {
		void *decoder = owner->packed[index].decoder;

		memset(&owner->packed[index], 0, sizeof(owner->packed[index]));
		if (decoder)
			owner->decoder_put(owner->context, decoder);
	}
}

int swapz_shared_original_issue_packed(struct swapz_authority *a, const struct swapz_tx *tx)
{
	if (!shared_packed_tail(a, tx) || a->shared_unissued_sequence != tx->sequence)
		return -ESTALE;
	if (!shared_packed_geometry_bounded(a))
		return -E2BIG;
	a->shared_unissued_sequence = 0U;
	return 0;
}

int swapz_shared_original_cancel_packed(struct swapz_authority *a, const struct swapz_tx *tx)
{
	if (!shared_packed_tail(a, tx) || a->shared_unissued_sequence != tx->sequence ||
	    a->live_records[tx->start_block] || a->extent_classes[tx->start_block] ||
	    shared_packed_references(a, tx->start_block, 0))
		return -ESTALE;
	/* shared_packed_tail proved the exact one-block tail. */
	--a->next_block;
	a->shared_cancelled_sequence = tx->sequence;
	shared_packed_drop(a, -1);
	return 0;
}

int swapz_shared_original_finish_packed(struct swapz_authority *a, const struct swapz_tx *tx,
	const swapz_u8 *image, swapz_u32 bytes, swapz_u8 completed_blocks,
	int lower_error, int flush_completed)
{
	struct swapz_shared_original_owner *owner;
	struct swapz_shared_original_record *slots[SWAPZ_SHARED_ORIGINAL_CAPACITY];
	struct swapz_shared_original_record *old_slots[SWAPZ_SHARED_ORIGINAL_CAPACITY];
	swapz_u8 index, free_count = 0;
	swapz_u16 prefix;
	int error;

	if (!shared_packed_tail(a, tx))
		return -ESTALE;
	if (a->shared_unissued_sequence)
		return -EBUSY;
	owner = a->original;
	if (lower_error || completed_blocks != 1U || flush_completed != 1) {
		error = lower_error < 0 ? lower_error : -EIO;
		goto fail;
	}
	error = shared_packed_image(owner->packed, tx->count, image, bytes, &prefix);
	if (!error)
		error = shared_packed_records(a, owner->packed, tx->count, tx->start_block);
	if (error)
		goto fail;
	for (index = 0; index < tx->count; ++index) {
		const struct swapz_shared_original_packed_item *item = &owner->packed[index];

		if (!item->decoder || item->spec.logical_page != tx->records[index].logical_page ||
		    item->generation != tx->records[index].generation) {
			error = -ESTALE;
			goto fail;
		}
		old_slots[index] = shared_current(a, item->spec.logical_page);
	}
	for (index = 0; index < SWAPZ_SHARED_ORIGINAL_CAPACITY && free_count < tx->count; ++index)
		if (!owner->records[index].decoder)
			slots[free_count++] = &owner->records[index];
	if (free_count != tx->count) {
		error = -ENOSPC;
		goto fail;
	}
	/* Irreversible transition: all checks above, one full ordered receipt.
	 * No callback, allocation, lower I/O, or fallible work until every
	 * primary map, physical count and decoder sidecar has been committed. */
	a->live_records[tx->start_block] = tx->count;
	a->extent_classes[tx->start_block] = 1U;
	for (index = 0; index < tx->count; ++index) {
		struct swapz_shared_original_packed_item *item = &owner->packed[index];
		struct swapz_map *map = &a->maps[item->spec.logical_page];
		struct swapz_map new_map = {
			.start_block = tx->start_block, .generation = item->generation,
			.payload_offset = item->offset, .payload_length = item->spec.compressed_length,
			.payload_crc32c = item->spec.compressed_crc32c,
			.extent_blocks = 1U, .record_index = index, .shared_extent = 1U, .valid = 1U,
		};

		new_map.state = new_map.state | SWAPZ_MAP_ORIGINAL;
		if (map->valid)
			--a->live_records[map->start_block];
		if (old_slots[index])
			old_slots[index]->is_current = 0;
		*slots[index] = (struct swapz_shared_original_record) {
			.spec = item->spec, .map = new_map, .decoder = item->decoder,
			.sequence = tx->sequence, .is_current = 1U, .packed_prefix = prefix,
		};
		*map = new_map;
		item->decoder = NULL; /* sidecar now owns the reference */
	}
	shared_packed_drop(a, 1);
	/* All maps are visible before even infallible decoder-put callbacks.
	 * Native source debt is never released here. Old pinned readers keep
	 * their independent reference and segment protection until final put. */
	for (index = 0; index < free_count; ++index)
		if (old_slots[index])
			shared_release(owner, old_slots[index]);
	return 0;
fail:
	shared_packed_drop(a, 0);
	return error;
}
#endif

/*
 * The raw-page format deliberately consumes exactly one full 4KiB lower
 * block; any on-media checksum would force a second write. The volatile
 * mapping authority retains the CRC32C instead. This is NOT persistent
 * metadata and does not provide crash recovery.
 */
int swapz_verify_raw(const struct swapz_authority *a, swapz_u32 logical_page,
		     const void *raw_page)
{
	const struct swapz_map *m;

	if (!a || !a->maps || !raw_page || logical_page >= a->logical_pages)
		return -EINVAL;
	m = &a->maps[logical_page];
	if (!m->valid || !m->raw || m->extent_blocks != 1 ||
	    m->payload_length != SWAPZ_BLOCK_BYTES ||
	    m->start_block >= a->physical_blocks ||
	    a->extent_classes[m->start_block] != 1 ||
	    !a->live_records[m->start_block])
		return -EUCLEAN;
	if (swapz_crc32c_bytes(raw_page, SWAPZ_BLOCK_BYTES) != m->raw_crc32c)
		return -EBADMSG;
	return 0;
}


/*
 * Validate every authority-side failure condition which can be known before a
 * multi-page upper DISCARD starts publishing generation changes. The ordered
 * owner is the only mutator. Temporary physical-liveness, mapped and GC
 * accounting is restored before return; maps, generations and page lists are
 * never changed.
 *
 * The final full-map pass is required only when the range would make a closed
 * segment appear dead. It treats logical pages inside this authenticated range
 * as the pending removals, so a false-low mapped count or hidden survivor is
 * refused before the first swapz_discard_page() commit.
 */
int swapz_prevalidate_discard_range(struct swapz_authority *a,
				    swapz_u32 first_logical,
				    swapz_u32 page_count)
{
	swapz_u32 processed = 0;
	int error = 0;
	int needs_full_map_proof = 0;
	int needs_shared_extent_page_list_proof = 0;
	int gc_enabled;

	if (!a || !a->maps || first_logical >= a->logical_pages ||
	    page_count > a->logical_pages - first_logical)
		return -EINVAL;
	if (!page_count)
		return 0;
	if (a->in_flight || a->batch_pending)
		return -EBUSY;

#ifdef SWAPZ_SHARED_ORIGINAL_TEST
	/* Append-only packed authority has no segment-count sidecar.
	 * Ordinary compound preflight temporarily decrements liveness and
	 * assumes a segment index on final shared release. Use a read-only
	 * proof for one packed logical retirement; refuse compounds. */
	for (swapz_u32 index = 0; index < page_count; ++index) {
		const struct swapz_map *map = &a->maps[first_logical + index];

		if (!(map->state & SWAPZ_MAP_ORIGINAL) || !map->shared_extent)
			continue;
		if (page_count != 1U || !shared_packed_mode(a))
			return -EOPNOTSUPP;
		if (shared_validate(a, first_logical))
			return -EUCLEAN;
		if (map->generation == ~(swapz_u32)0)
			return -EOVERFLOW;
		return shared_packed_references(a, map->start_block,
					       a->live_records[map->start_block]);
	}
#endif
	gc_enabled = swapz_gc_accounting_enabled(a);
	while (processed < page_count) {
		swapz_u32 logical = first_logical + processed;
		const struct swapz_map *map = &a->maps[logical];
		swapz_u32 segment = 0, live_bytes = 0, io_cost = 0;
		swapz_u16 min_live_blocks = 0;

#ifdef SWAPZ_SHARED_ORIGINAL_TEST
		if (shared_validate(a, logical)) {
			error = -EUCLEAN;
			break;
		}
#endif
		if (map->generation == ~(swapz_u32)0) {
			error = -EOVERFLOW;
			break;
		}
		if (map->valid) {
			if (map->start_block >= a->physical_blocks ||
			    !swapz_legal_class(map->extent_blocks) ||
			    (map->raw &&
			     (map->extent_blocks != 1U || map->shared_extent)) ||
			    (!map->raw && swapz_map_record_index(map) &&
			     !map->shared_extent) ||
			    map->extent_blocks >
				    a->physical_blocks - map->start_block ||
			    map->start_block % SWAPZ_SEGMENT_BLOCKS +
				    map->extent_blocks > SWAPZ_SEGMENT_BLOCKS ||
			    a->extent_classes[map->start_block] !=
				    map->extent_blocks ||
			    !a->live_records[map->start_block]) {
				error = -EUCLEAN;
				break;
			}
			segment = map->start_block / SWAPZ_SEGMENT_BLOCKS;
			if (a->segment_mapped_pages &&
			    (segment >= a->segment_count ||
			     !a->segment_mapped_pages[segment])) {
				error = -EUCLEAN;
				break;
			}
		}
		if (swapz_page_list_validate_entry(a, logical)) {
			error = -EUCLEAN;
			break;
		}
		if (map->valid && swapz_segment_page_lists_enabled(a) &&
		    swapz_page_list_validate_membership(a, logical, segment)) {
			error = -EUCLEAN;
			break;
		}
		if (!map->valid) {
			processed++;
			continue;
		}
		if (gc_enabled) {
			error = swapz_gc_account_costs(a, map, &segment,
						       &live_bytes, &io_cost,
						       &min_live_blocks);
			if (error)
				break;
			if (a->segment_gc_live_bytes[segment] < live_bytes ||
			    a->segment_gc_io_cost[segment] < io_cost ||
			    a->segment_gc_min_live_blocks[segment] <
				    min_live_blocks) {
				error = -EUCLEAN;
				break;
			}
		}

		/*
		 * Model the exact post-DISCARD physical and cached state without
		 * publishing it. If this is the final logical map in a closed
		 * segment, the later dead-segment callback will require every
		 * physical START/interior liveness entry in that 1MiB segment to
		 * be zero. Prove that now, before any generation can advance.
		 */
		a->live_records[map->start_block]--;
		if (!a->live_records[map->start_block] && map->shared_extent) {
			needs_full_map_proof = 1;
			needs_shared_extent_page_list_proof = 1;
		}
		if (a->segment_mapped_pages)
			a->segment_mapped_pages[segment]--;
		if (gc_enabled) {
			a->segment_gc_live_bytes[segment] -= live_bytes;
			a->segment_gc_io_cost[segment] -= io_cost;
			a->segment_gc_min_live_blocks[segment] -=
				min_live_blocks;
		}
		processed++;
		/*
		 * An empty logical segment must have empty exact GC accounting too.
		 * A positive remainder is corruption just as an underflow is; refuse
		 * before any generation or persistent reference change is published.
		 */
		if (a->segment_mapped_pages &&
		    !a->segment_mapped_pages[segment] && gc_enabled &&
		    (a->segment_gc_live_bytes[segment] ||
		     a->segment_gc_io_cost[segment] ||
		     a->segment_gc_min_live_blocks[segment])) {
			error = -EUCLEAN;
			break;
		}
		if (a->segment_mapped_pages &&
		    !a->segment_mapped_pages[segment] &&
		    segment != a->open_segment) {
			swapz_u32 block;
			swapz_u32 segment_start =
				segment * SWAPZ_SEGMENT_BLOCKS;

			for (block = segment_start;
			     block < segment_start + SWAPZ_SEGMENT_BLOCKS;
			     ++block)
				if (a->live_records[block]) {
					error = -EUCLEAN;
					break;
				}
			if (error)
				break;
			needs_full_map_proof = 1;
		}
	}

	if (!error && needs_full_map_proof) {
		swapz_u32 logical;

		for (logical = 0; logical < a->logical_pages; ++logical) {
			const struct swapz_map *map = &a->maps[logical];
			swapz_u32 segment;

			swapz_map_proof_resched(logical);
			if (!map->valid)
				continue;
			if (map->start_block >= a->physical_blocks ||
			    !swapz_legal_class(map->extent_blocks) ||
			    (map->raw &&
			     (map->extent_blocks != 1U || map->shared_extent)) ||
			    (!map->raw && swapz_map_record_index(map) &&
			     !map->shared_extent) ||
			    map->extent_blocks >
				    a->physical_blocks - map->start_block ||
			    map->start_block % SWAPZ_SEGMENT_BLOCKS +
				    map->extent_blocks > SWAPZ_SEGMENT_BLOCKS) {
				error = swapz_map_proof_refuse(
					"discard_range", "extent_geometry",
					-EUCLEAN);
				break;
			}
			/*
			 * The later final shared-release proof rejects physical overlap.
			 * Detect the same contradiction here so a preceding range page
			 * cannot commit before that final-page check runs.
			 */
			if (a->extent_classes[map->start_block] !=
			    map->extent_blocks) {
				error = swapz_map_proof_refuse(
					"discard_range", "physical_start", -EUCLEAN);
				break;
			}
			{
				swapz_u8 block_offset;

				for (block_offset = 1U;
				     block_offset < map->extent_blocks;
				     ++block_offset)
					if (a->extent_classes[map->start_block +
							     block_offset] ||
					    a->live_records[map->start_block +
							    block_offset]) {
						error = swapz_map_proof_refuse(
							"discard_range",
							"physical_interior", -EUCLEAN);
						break;
					}
				if (error)
					break;
			}
			segment = map->start_block / SWAPZ_SEGMENT_BLOCKS;
			if (segment >= a->segment_count) {
				error = swapz_map_proof_refuse(
					"discard_range", "segment_index",
					-EUCLEAN);
				break;
			}
			if (!a->live_records[map->start_block] &&
			    (logical < first_logical ||
			     logical - first_logical >= page_count)) {
				error = swapz_map_proof_refuse(
					"discard_range", "hidden_extent_reference",
					-EUCLEAN);
				break;
			}
			if (a->segment_mapped_pages &&
			    !a->segment_mapped_pages[segment] &&
			    (logical < first_logical ||
			     logical - first_logical >= page_count)) {
				error = swapz_map_proof_refuse(
					"discard_range", "hidden_survivor",
					-EUCLEAN);
				break;
			}
		}
	}

	while (processed) {
		swapz_u32 logical = first_logical + --processed;
		const struct swapz_map *map = &a->maps[logical];
		swapz_u32 segment, live_bytes, io_cost;
		swapz_u16 min_live_blocks;

		if (!map->valid)
			continue;
		segment = map->start_block / SWAPZ_SEGMENT_BLOCKS;
		a->live_records[map->start_block]++;
		if (a->segment_mapped_pages)
			a->segment_mapped_pages[segment]++;
		if (!gc_enabled)
			continue;
		live_bytes = swapz_gc_live_byte_cost(map);
		io_cost = swapz_gc_estimated_io_cost_with_bytes(map, live_bytes);
		min_live_blocks = swapz_gc_min_live_blocks(map);
		a->segment_gc_live_bytes[segment] += live_bytes;
		a->segment_gc_io_cost[segment] += io_cost;
		a->segment_gc_min_live_blocks[segment] += min_live_blocks;
	}

	/*
	 * Modeling temporarily changes mapped-page counts while list links remain
	 * untouched, so complete-list validation must run only after rollback.
	 * This is needed only when a shared extent would be physically released.
	 */
	if (!error && needs_shared_extent_page_list_proof &&
	    swapz_segment_page_lists_enabled(a)) {
		swapz_u32 segment;

		for (segment = 0; segment < a->segment_count; ++segment)
			if (swapz_page_list_validate_segment_complete(a, segment)) {
				error = swapz_map_proof_refuse(
					"discard_range",
					"extent_release_page_list", -EUCLEAN);
				break;
			}
	}

	return error;
}

int swapz_discard_page(struct swapz_authority *a, swapz_u32 logical_page)
{
	struct swapz_map *old;
	swapz_u32 generation, old_segment = 0;

	if (!a || !a->maps || logical_page >= a->logical_pages)
		return -EINVAL;
	if (a->in_flight || a->batch_pending)
		return -EBUSY;
	old = &a->maps[logical_page];
#ifdef SWAPZ_SHARED_ORIGINAL_TEST
	if (shared_validate(a, logical_page))
		return -EUCLEAN;
	if ((old->state & SWAPZ_MAP_ORIGINAL) && old->shared_extent) {
		int reference_error;

		if (!shared_packed_mode(a))
			return -EOPNOTSUPP;
		reference_error = shared_packed_references(a, old->start_block,
							 a->live_records[old->start_block]);
		if (reference_error)
			return reference_error;
	}
#endif
	if (old->generation == ~(swapz_u32)0)
		return -EOVERFLOW;
	if (old->valid &&
	    (old->start_block >= a->physical_blocks ||
	     !swapz_legal_class(old->extent_blocks) ||
	     (old->raw &&
	      (old->extent_blocks != 1U || old->shared_extent)) ||
	     (!old->raw && swapz_map_record_index(old) &&
	      !old->shared_extent) ||
	     old->extent_blocks > a->physical_blocks - old->start_block ||
	     old->start_block % SWAPZ_SEGMENT_BLOCKS +
	         old->extent_blocks > SWAPZ_SEGMENT_BLOCKS ||
	     a->extent_classes[old->start_block] != old->extent_blocks ||
	     !a->live_records[old->start_block]))
		return -EUCLEAN;
	generation = old->generation + 1U;
	if (a->segment_mapped_pages && old->valid) {
		old_segment = old->start_block / SWAPZ_SEGMENT_BLOCKS;
		if (old_segment >= a->segment_count ||
		    !a->segment_mapped_pages[old_segment])
			return -EUCLEAN;
		/*
		 * The DM worker may issue immediate whole-segment DISCARD when this
		 * appears to be the last mapping in a CLOSED segment. Prove from the
		 * primary map that this logical page really is the sole reference
		 * before mutating the sidecars that make that reclaim admissible.
		 */
		if (old_segment != a->open_segment &&
		    a->segment_mapped_pages[old_segment] == 1U &&
		    swapz_verify_segment_authoritative_maps(
			    a, old_segment, logical_page, 1U, 0,
			    a->gc_allocation ? "gc_discard_final_map" :
			    "discard_final_map"))
			return -EUCLEAN;
	}
	if (swapz_page_list_validate_entry(a, logical_page))
		return -EUCLEAN;
	if (old->valid && swapz_segment_page_lists_enabled(a) &&
	    swapz_page_list_validate_membership(a, logical_page, old_segment))
		return -EUCLEAN;
	if (old->valid && old->shared_extent &&
	    a->live_records[old->start_block] == 1U) {
		int reference_error = swapz_verify_shared_extent_release(
			a, old, 1U,
			a->gc_allocation ? "gc_discard_extent_release" :
			"discard_extent_release");

		if (reference_error)
			return reference_error;
	}
	if (old->valid) {
		int score_error =
			swapz_gc_account_transition_commit(a, old, NULL);

		if (score_error)
			return score_error;
		a->live_records[old->start_block]--;
	}
	if (a->segment_mapped_pages && old->valid)
		a->segment_mapped_pages[old_segment]--;
	if (old->valid && swapz_segment_page_lists_enabled(a))
		swapz_page_list_unlink_unchecked(a, logical_page, old_segment);
#ifdef SWAPZ_SHARED_ORIGINAL_TEST
	shared_retire(a, logical_page);
#endif
	memset(old, 0, sizeof(*old));
	old->generation = generation;
	return 0;
}

#ifndef __KERNEL__
static swapz_u32 swapz_disk_sequence(const swapz_u8 *bytes)
{
	/* Sequence bytes 8-11, always LE, no unaligned u32 access. */
	return (swapz_u32)bytes[8] | ((swapz_u32)bytes[9] << 8) |
		((swapz_u32)bytes[10] << 16) | ((swapz_u32)bytes[11] << 24);
}

#endif /* !__KERNEL__ */

static struct swapz_finish_extent_delta *
swapz_finish_extent_delta_get(struct swapz_authority *a, swapz_u8 *count,
			      swapz_u32 start_block)
{
	swapz_u8 index;

	for (index = *count; index > 0; --index)
		if (a->finish_extent_deltas[index - 1U].start_block == start_block)
			return &a->finish_extent_deltas[index - 1U];
	if (*count >= SWAPZ_MAX_RECORDS)
		return NULL;
	a->finish_extent_deltas[*count] = (struct swapz_finish_extent_delta){
		.start_block = start_block,
	};
	return &a->finish_extent_deltas[(*count)++];
}

static struct swapz_finish_segment_delta *
swapz_finish_segment_delta_get(struct swapz_authority *a, swapz_u8 *count,
			       swapz_u32 segment, int *is_new)
{
	swapz_u8 index;

	if (is_new)
		*is_new = 0;
	for (index = *count; index > 0; --index)
		if (a->finish_segment_deltas[index - 1U].segment == segment)
			return &a->finish_segment_deltas[index - 1U];
	if (*count >= SWAPZ_MAX_RECORDS)
		return NULL;
	if (is_new)
		*is_new = 1;
	a->finish_segment_deltas[*count] = (struct swapz_finish_segment_delta){
		.segment = segment,
	};
	return &a->finish_segment_deltas[(*count)++];
}

int swapz_finish(struct swapz_authority *a, const struct swapz_tx *tx,
		 const void *extent, swapz_u32 bytes_total,
		 swapz_u8 completed_blocks, int io_error)
{
	const swapz_u8 *image = extent;
	swapz_u32 payload_crc32cs[SWAPZ_MAX_RECORDS];
	swapz_u16 payload_lengths[SWAPZ_MAX_RECORDS];
	swapz_u16 payload_offsets[SWAPZ_MAX_RECORDS];
	swapz_u8 payload_encodings[SWAPZ_MAX_RECORDS];
	swapz_u32 new_segment;
	swapz_u32 previous_end;
#ifndef __KERNEL__
	swapz_u32 metadata_end;
#endif
	swapz_u8 new_sequence_delta = 0;
	swapz_u32 new_gc_live_bytes = 0, new_gc_io_cost = 0;
	swapz_u16 new_gc_min_live_blocks = 0;
	swapz_u8 extent_delta_count = 0, segment_delta_count = 0;
	swapz_u8 index;
	int gc_enabled, page_lists_enabled;
	int data_only;
	int error = 0;

	/* swapz_is_active() validates the staged extent class as 1/2/4,
	 * so no dynamic 8-bit value outside the 3-bit map domain is published. */
	if (!swapz_is_active(a, tx))
		return -ESTALE;

#ifdef SWAPZ_SHARED_ORIGINAL_TEST
	if (a->shared_packed_sequence)
		return -EBUSY;
#endif
	if (io_error || completed_blocks != tx->extent_blocks ||
	    bytes_total != (swapz_u32)tx->extent_blocks * SWAPZ_BLOCK_BYTES ||
	    !image) {
		error = io_error < 0 ? io_error : -EIO;
		goto fail;
	}
	data_only = tx->compressed_data_only != 0;
#ifdef __KERNEL__
	/* Production compressed publication is RAM-authoritative only. */
	if (!data_only) {
		error = -EUCLEAN;
		goto fail;
	}
#else
	if (!data_only) {
		/* Userspace-only legacy authority fixtures remain readable while
		 * their direct serialized tests are migrated independently. */
		error = swapz_validate_metadata_crc(image, bytes_total);
		if (error)
			goto fail;
	}
#endif
	new_segment = tx->start_block / SWAPZ_SEGMENT_BLOCKS;
	gc_enabled = swapz_gc_accounting_enabled(a);
	page_lists_enabled = swapz_segment_page_lists_enabled(a);
	if ((a->segment_mapped_pages || gc_enabled || page_lists_enabled) &&
	    new_segment >= a->segment_count) {
		error = -EUCLEAN;
		goto fail;
	}
	if (gc_enabled &&
	    (!a->segment_gc_live_bytes || !a->segment_gc_io_cost ||
	     !a->segment_gc_min_live_blocks || !a->segment_mapped_pages)) {
		error = -EUCLEAN;
		goto fail;
	}
#ifndef __KERNEL__
	if (!data_only &&
	    (image[7] != tx->count || swapz_disk_sequence(image) != tx->sequence)) {
		error = -EUCLEAN;
		goto fail;
	}
#endif
	error = swapz_extent_sequence_delta_for(a, tx->start_block,
						 tx->sequence,
						 &new_sequence_delta);
	if (error)
		goto fail;
#ifndef __KERNEL__
	if (data_only) {
		metadata_end = 0;
	} else {
		/*
		 * Metadata arithmetic starts at size_t width. Check against the
		 * complete u32 extent BEFORE narrowing; a malformed legacy header
		 * must never wrap its first permissible payload offset.
		 */
		swapz_u64 metadata_bytes =
			sizeof(struct swapz_header) +
			(swapz_u64)tx->count * sizeof(struct swapz_record);

		if (metadata_bytes > bytes_total) {
			error = -EUCLEAN;
			goto fail;
		}
		metadata_end = (swapz_u32)metadata_bytes;
	}
#endif
	previous_end = bytes_total;

	/*
	 * Phase 1. Validate every RAM descriptor, payload CRC, generation and old
	 * liveness while accumulating bounded per-extent/per-segment deltas.
	 * Global authority and GC accounting remain untouched until all checks
	 * have succeeded.
	 */
	for (index = 0; index < tx->count; ++index) {
		struct swapz_decoded decoded;
		const swapz_u8 *payload;
		const struct swapz_map *old;
		struct swapz_finish_extent_delta *extent_delta;
		struct swapz_finish_segment_delta *segment_delta = NULL;
		swapz_u32 logical = tx->records[index].logical_page;
		swapz_u32 old_segment;
		int is_new_segment_delta = 0;

#ifndef __KERNEL__
		if (data_only)
#endif
		{
			const struct swapz_tx_record *record = &tx->records[index];

			if (!record->compressed_metadata_bound ||
			    !record->payload_length ||
			    record->payload_length > SWAPZ_MAX_COMPRESSED ||
			    record->payload_offset >= bytes_total ||
			    record->payload_length >
				    bytes_total - record->payload_offset ||
			    (record->encoding != SWAPZ_ENCODING_LZ4 &&
			     record->encoding != SWAPZ_ENCODING_DELTA64 &&
			     record->encoding != SWAPZ_ENCODING_DELTA64_SHUF8)) {
				error = -EUCLEAN;
				goto fail;
			}
			decoded = (struct swapz_decoded) {
				.logical_page = record->logical_page,
				.generation = record->generation,
				.payload_crc32c = record->payload_crc32c,
				.payload_offset = record->payload_offset,
				.payload_length = record->payload_length,
				.encoding = record->encoding,
			};
			payload = image + record->payload_offset;
		}
#ifndef __KERNEL__
		else {
			error = swapz_lookup_validated_descriptor(
				image, bytes_total, index, &decoded, &payload);
			if (error)
				goto fail;
		}
#endif
		if (
#ifndef __KERNEL__
		    decoded.payload_offset < metadata_end ||
#endif
		    (swapz_u32)decoded.payload_offset + decoded.payload_length !=
			    previous_end) {
			error = -EUCLEAN;
			goto fail;
		}
		previous_end = decoded.payload_offset;
		if (swapz_publish_crc32c(a, payload, decoded.payload_length) !=
		    decoded.payload_crc32c) {
			error = -EBADMSG;
			goto fail;
		}
#ifndef __KERNEL__
		if (tx->records[index].compressed_metadata_bound)
#endif
		{
			const struct swapz_tx_record *record = &tx->records[index];

			if (decoded.payload_crc32c != record->payload_crc32c ||
			    decoded.payload_offset != record->payload_offset ||
			    decoded.payload_length != record->payload_length ||
			    decoded.encoding != record->encoding) {
				error = -EUCLEAN;
				goto fail;
			}
			payload_crc32cs[index] = record->payload_crc32c;
			payload_lengths[index] = record->payload_length;
			payload_offsets[index] = record->payload_offset;
			payload_encodings[index] = record->encoding;
		}
#ifndef __KERNEL__
		else {
			/* Legacy direct-authority tests remain readable during the
			 * migration; production engine transactions are always bound. */
			payload_crc32cs[index] = decoded.payload_crc32c;
			payload_lengths[index] = decoded.payload_length;
			payload_offsets[index] = decoded.payload_offset;
			payload_encodings[index] = decoded.encoding;
		}
#endif
		if (!payload_lengths[index] ||
		    payload_lengths[index] > SWAPZ_MAX_COMPRESSED) {
			error = -EUCLEAN;
			goto fail;
		}
		if (logical >= a->logical_pages ||
		    decoded.logical_page != logical ||
		    decoded.generation != tx->records[index].generation) {
			error = -EUCLEAN;
			goto fail;
		}
		old = &a->maps[logical];
#ifdef SWAPZ_SHARED_ORIGINAL_TEST
		error = shared_validate(a, logical);
		if (error)
			goto fail;
		if (a->gc_allocation && (old->state & SWAPZ_MAP_ORIGINAL)) {
			error = -EOPNOTSUPP;
			goto fail;
		}
#endif
		if (old->generation == ~(swapz_u32)0 ||
		    old->generation + 1U != decoded.generation) {
			error = -ESTALE;
			goto fail;
		}

		if (gc_enabled) {
			swapz_u32 payload_first =
				payload_offsets[index] >> SWAPZ_BLOCK_SHIFT;
			swapz_u32 payload_last =
				((swapz_u32)payload_offsets[index] +
				 payload_lengths[index] - 1U) >>
				SWAPZ_BLOCK_SHIFT;
			swapz_u32 candidate_bytes = payload_lengths[index];
			swapz_u32 candidate_io = candidate_bytes +
				(payload_last - payload_first + 1U) *
					SWAPZ_BLOCK_BYTES;
			swapz_u16 candidate_min_blocks =
				payload_lengths[index] >=
				SWAPZ_GC_UNSHAREABLE_MIN_LENGTH ? 1U : 0U;

			if (new_gc_live_bytes > ~(swapz_u32)0 - candidate_bytes ||
			    new_gc_io_cost > ~(swapz_u32)0 - candidate_io ||
			    new_gc_min_live_blocks >
			    (swapz_u16)~0U - candidate_min_blocks) {
				error = -EOVERFLOW;
				goto fail;
			}
			new_gc_live_bytes += candidate_bytes;
			new_gc_io_cost += candidate_io;
			new_gc_min_live_blocks += candidate_min_blocks;
		}
		if (!old->valid) {
			if (page_lists_enabled &&
			    swapz_page_list_validate_entry_cached(a, logical, 1)) {
				error = -EUCLEAN;
				goto fail;
			}
			continue;
		}
		if (old->start_block >= a->physical_blocks ||
		    !swapz_legal_class(old->extent_blocks) ||
		    (old->raw &&
		     (old->extent_blocks != 1U || old->shared_extent)) ||
		    (!old->raw && swapz_map_record_index(old) &&
		     !old->shared_extent) ||
		    old->extent_blocks > a->physical_blocks - old->start_block ||
		    old->start_block % SWAPZ_SEGMENT_BLOCKS +
		        old->extent_blocks > SWAPZ_SEGMENT_BLOCKS ||
		    a->extent_classes[old->start_block] != old->extent_blocks) {
			error = -EUCLEAN;
			goto fail;
		}
		extent_delta = swapz_finish_extent_delta_get(
			a, &extent_delta_count, old->start_block);
		if (!extent_delta ||
		    extent_delta->references == (swapz_u8)~0U) {
			error = -EOVERFLOW;
			goto fail;
		}
		extent_delta->references++;
		if (a->live_records[old->start_block] < extent_delta->references) {
			error = -EUCLEAN;
			goto fail;
		}

		old_segment = old->start_block / SWAPZ_SEGMENT_BLOCKS;
		if ((a->segment_mapped_pages || gc_enabled || page_lists_enabled) &&
		    old_segment >= a->segment_count) {
			error = -EUCLEAN;
			goto fail;
		}
		if (a->segment_mapped_pages || gc_enabled || page_lists_enabled) {
			segment_delta = swapz_finish_segment_delta_get(
				a, &segment_delta_count, old_segment,
				&is_new_segment_delta);
			if (!segment_delta) {
				error = -EOVERFLOW;
				goto fail;
			}
		}
		if (page_lists_enabled) {
			if (is_new_segment_delta &&
			    swapz_page_list_validate_segment(a, old_segment)) {
				error = -EUCLEAN;
				goto fail;
			}
			if (swapz_page_list_validate_entry_cached(a, logical, 1)) {
				error = -EUCLEAN;
				goto fail;
			}
		}
		if (a->segment_mapped_pages) {
			if (segment_delta->mapped_pages == (swapz_u8)~0U) {
				error = -EOVERFLOW;
				goto fail;
			}
			segment_delta->mapped_pages++;
			if (a->segment_mapped_pages[old_segment] <
			    segment_delta->mapped_pages) {
				error = -EUCLEAN;
				goto fail;
			}
		}
		if (gc_enabled) {
			swapz_u32 live_bytes = swapz_gc_live_byte_cost(old);
			swapz_u32 io_cost;
			swapz_u16 min_live_blocks;

			if (!live_bytes) {
				error = -EUCLEAN;
				goto fail;
			}
			io_cost = swapz_gc_estimated_io_cost(old);
			if (!io_cost) {
				error = -EUCLEAN;
				goto fail;
			}
			min_live_blocks = swapz_gc_min_live_blocks(old);
			if (segment_delta->live_bytes >
			    ~(swapz_u32)0 - live_bytes ||
			    segment_delta->io_cost > ~(swapz_u32)0 - io_cost ||
			    segment_delta->min_live_blocks >
			    (swapz_u16)~0U - min_live_blocks) {
				error = -EOVERFLOW;
				goto fail;
			}
			segment_delta->live_bytes += live_bytes;
			segment_delta->io_cost += io_cost;
			segment_delta->min_live_blocks += min_live_blocks;
			if (a->segment_gc_live_bytes[old_segment] <
				segment_delta->live_bytes ||
			    a->segment_gc_io_cost[old_segment] <
				segment_delta->io_cost ||
			    a->segment_gc_min_live_blocks[old_segment] <
				segment_delta->min_live_blocks) {
				error = -EUCLEAN;
				goto fail;
			}
		}
	}
	if (page_lists_enabled &&
	    swapz_page_list_validate_segment(a, new_segment)) {
		error = -EUCLEAN;
		goto fail;
	}
	/*
	 * A stale-low physical reference count must not let COW publication
	 * release a shared compressed extent while an authoritative sibling
	 * survives. Only the would-be final physical release needs this proof.
	 */
	for (index = 0; index < extent_delta_count; ++index) {
		const struct swapz_finish_extent_delta *delta =
			&a->finish_extent_deltas[index];
		const struct swapz_map *release_map = NULL;
		swapz_u8 record_index;

		/* Preserve production's final-release-only scan; the guarded
		 * dormant packed profile additionally proves nonfinal replacements. */
#ifndef SWAPZ_SHARED_ORIGINAL_TEST
		if (a->live_records[delta->start_block] != delta->references)
			continue;
#endif
		for (record_index = 0; record_index < tx->count; ++record_index) {
			const struct swapz_map *candidate =
				&a->maps[tx->records[record_index].logical_page];

			if (candidate->valid && candidate->shared_extent &&
			    candidate->start_block == delta->start_block) {
				release_map = candidate;
				break;
			}
		}
		if (!release_map)
			continue;
#ifdef SWAPZ_SHARED_ORIGINAL_TEST
		if (a->live_records[delta->start_block] != delta->references &&
		    !(release_map->state & SWAPZ_MAP_ORIGINAL))
			continue;
#endif
		error = swapz_verify_shared_extent_release(
			a, release_map, a->live_records[delta->start_block],
			a->gc_allocation ? "gc_batch_extent_release" :
			"batch_extent_release");
		if (error)
			goto fail;
	}
	/*
	 * Publishing a batch can zero several cached source-segment counts.
	 * Before any such count becomes visible to early-TRIM or GC, independently
	 * prove that the batch replaces every map still in each source segment.
	 * The phase-1 delta already contains distinct validated source mappings.
	 */
	if (a->segment_mapped_pages) {
		swapz_u8 delta_index;

		for (delta_index = 0; delta_index < segment_delta_count;
		     ++delta_index) {
			const struct swapz_finish_segment_delta *delta =
				&a->finish_segment_deltas[delta_index];

			if (delta->segment != new_segment &&
			    a->segment_mapped_pages[delta->segment] ==
				    delta->mapped_pages &&
			    swapz_verify_segment_authoritative_maps(
				    a, delta->segment, ~(swapz_u32)0,
				    delta->mapped_pages, 0,
				    a->gc_allocation ? "gc_batch_final_map" :
				    "batch_final_map")) {
				error = -EUCLEAN;
				goto fail;
			}
		}
	}
	if (a->segment_mapped_pages || gc_enabled) {
		const struct swapz_finish_segment_delta *new_seg_delta = NULL;
		swapz_u8 delta_index;

		for (delta_index = 0; delta_index < segment_delta_count;
		     ++delta_index)
			if (a->finish_segment_deltas[delta_index].segment ==
			    new_segment) {
				new_seg_delta =
					&a->finish_segment_deltas[delta_index];
				break;
			}
		if (a->segment_mapped_pages) {
			swapz_u32 mapped_base =
				a->segment_mapped_pages[new_segment] -
				(new_seg_delta ? new_seg_delta->mapped_pages : 0U);

			if ((swapz_u32)tx->count > ~(swapz_u32)0 - mapped_base) {
				error = -EOVERFLOW;
				goto fail;
			}
		}
		if (gc_enabled) {
			swapz_u32 live_base =
				a->segment_gc_live_bytes[new_segment] -
				(new_seg_delta ? new_seg_delta->live_bytes : 0U);
			swapz_u32 io_base =
				a->segment_gc_io_cost[new_segment] -
				(new_seg_delta ? new_seg_delta->io_cost : 0U);
			swapz_u32 min_base;
			/* Widen the existing 16-bit saturation limit before subtracting
			 * its 16-bit delta, avoiding an int/unsigned comparison. */
			const swapz_u32 maximum_min_live_blocks = (swapz_u16)~0U;

			/* The accounting sidecar is RAM authority, not a hint:
			 * reject a corrupt decrement before unsigned subtraction. */
			if (new_seg_delta &&
			    a->segment_gc_min_live_blocks[new_segment] <
				    new_seg_delta->min_live_blocks) {
				error = -EUCLEAN;
				goto fail;
			}
			min_base = a->segment_gc_min_live_blocks[new_segment] -
				(new_seg_delta ? new_seg_delta->min_live_blocks : 0U);

			if (live_base > ~(swapz_u32)0 - new_gc_live_bytes ||
			    io_base > ~(swapz_u32)0 - new_gc_io_cost ||
			    min_base > maximum_min_live_blocks - new_gc_min_live_blocks) {
				error = -EOVERFLOW;
				goto fail;
			}
		}
	}
	if (a->live_records[tx->start_block] ||
	    a->extent_classes[tx->start_block]) {
		error = -EUCLEAN;
		goto fail;
	}

	/*
	 * Phase 2. Apply each prevalidated aggregate once, then publish the
	 * distinct logical mappings and page-list links. No rollback is needed
	 * because no operation below can fail.
	 */
	if (a->extent_sequence_delta) {
		if (!a->segment_sequence_base[new_segment])
			a->segment_sequence_base[new_segment] = tx->sequence;
		a->extent_sequence_delta[tx->start_block] = new_sequence_delta;
	}
	a->live_records[tx->start_block] = tx->count;
	a->extent_classes[tx->start_block] = tx->extent_blocks;
	for (index = 0; index < extent_delta_count; ++index)
		a->live_records[a->finish_extent_deltas[index].start_block] -=
			a->finish_extent_deltas[index].references;
	for (index = 0; index < segment_delta_count; ++index) {
		const struct swapz_finish_segment_delta *delta =
			&a->finish_segment_deltas[index];

		if (a->segment_mapped_pages)
			a->segment_mapped_pages[delta->segment] -=
				delta->mapped_pages;
		if (gc_enabled) {
			a->segment_gc_live_bytes[delta->segment] -=
				delta->live_bytes;
			a->segment_gc_io_cost[delta->segment] -= delta->io_cost;
			a->segment_gc_min_live_blocks[delta->segment] -=
				delta->min_live_blocks;
		}
	}
	if (a->segment_mapped_pages)
		a->segment_mapped_pages[new_segment] += tx->count;
	if (gc_enabled) {
		a->segment_gc_live_bytes[new_segment] += new_gc_live_bytes;
		a->segment_gc_io_cost[new_segment] += new_gc_io_cost;
		a->segment_gc_min_live_blocks[new_segment] +=
			new_gc_min_live_blocks;
	}
	for (index = 0; index < tx->count; ++index) {
		swapz_u32 logical = tx->records[index].logical_page;
		struct swapz_map *entry = &a->maps[logical];
		struct swapz_map new_map = {
			.start_block = tx->start_block,
			.generation = tx->records[index].generation,
			.payload_crc32c = payload_crc32cs[index],
			.payload_length = payload_lengths[index],
			.payload_offset = payload_offsets[index],
			/* Domain proved by swapz_is_active(); literal classes fit 3-bit ABI
			 * without narrowing a dynamic 8-bit expression. */
			.extent_blocks = tx->extent_blocks == 1U ? 1U :
					tx->extent_blocks == 2U ? 2U : 4U,
			.shared_extent = tx->count > 1U,
			.record_index = swapz_map_pack_record_index(
				index, payload_encodings[index]),
			.valid = 1,
		};

		if (page_lists_enabled) {
			if (entry->valid)
				swapz_page_list_unlink_unchecked(
					a, logical,
					entry->start_block /
					SWAPZ_SEGMENT_BLOCKS);
			swapz_page_list_append_unchecked(a, logical, new_segment);
		}
#ifdef SWAPZ_SHARED_ORIGINAL_TEST
		shared_retire(a, logical);
#endif
		*entry = new_map;
	}
	swapz_forget_active(a, 1);
	return 0;
fail:
	swapz_forget_active(a, 0);
	return error;
}

static int swapz_read_observed_authority(
			   const struct swapz_authority *a,
			   swapz_u32 logical_page, const struct swapz_map *observed,
			   const struct swapz_map **current_out)
{
	const struct swapz_map *current_map;

	/* A partially initialized authority is never readable. */
	if (!a || !a->maps || !observed || !current_out ||
	    logical_page >= a->logical_pages)
		return -EINVAL;
	current_map = &a->maps[logical_page];
#ifdef SWAPZ_SHARED_ORIGINAL_TEST
	if ((current_map->state | observed->state) & SWAPZ_MAP_ORIGINAL)
		return -EOPNOTSUPP;
#endif
	if (!current_map->valid || !observed->valid ||
	    current_map->start_block != observed->start_block ||
	    current_map->generation != observed->generation ||
	    current_map->extent_blocks != observed->extent_blocks ||
	    current_map->raw != observed->raw ||
	    current_map->shared_extent != observed->shared_extent ||
	    current_map->record_index != observed->record_index ||
	    current_map->payload_length != observed->payload_length)
		return -ESTALE;
	if (current_map->raw) {
		if (current_map->raw_crc32c != observed->raw_crc32c)
			return -ESTALE;
		return -EOPNOTSUPP;
	}
	if (current_map->payload_offset != observed->payload_offset ||
	    current_map->payload_crc32c != observed->payload_crc32c)
		return -ESTALE;
	*current_out = current_map;
	return 0;
}

int swapz_read_authoritative_payload(const struct swapz_authority *a,
				   swapz_u32 logical_page,
				   const struct swapz_map *observed,
				   const swapz_u8 *stored,
				   const swapz_u8 **payload)
{
	const struct swapz_map *current_map;
	int error;

	if (!payload)
		return -EINVAL;
	/* Clear a borrowed result even when the supplied storage is absent. */
	*payload = NULL;
	if (!stored)
		return -EINVAL;
	error = swapz_read_observed_authority(
		a, logical_page, observed, &current_map);
	if (error)
		return error;
	/*
	 * Check volatile descriptor geometry before hashing caller-provided
	 * readback. Corrupted physical placement, segment containment or payload
	 * offsets/lengths must fail before any caller-provided bytes are hashed.
	 */
	{
		const swapz_u32 extent_bytes =
			(swapz_u32)current_map->extent_blocks << SWAPZ_BLOCK_SHIFT;

		if ((current_map->extent_blocks != 1U &&
		     current_map->extent_blocks != 2U &&
		     current_map->extent_blocks != 4U) ||
		    current_map->start_block >= a->physical_blocks ||
		    current_map->extent_blocks >
			    a->physical_blocks - current_map->start_block ||
		    current_map->start_block % SWAPZ_SEGMENT_BLOCKS >
			    SWAPZ_SEGMENT_BLOCKS - current_map->extent_blocks ||
		    !current_map->payload_length ||
		    current_map->payload_length > SWAPZ_MAX_COMPRESSED ||
		    current_map->payload_offset >= extent_bytes ||
		    current_map->payload_length >
			    extent_bytes - current_map->payload_offset)
			return -EUCLEAN;
	}
	if (swapz_crc32c_bytes(stored, current_map->payload_length) !=
	    current_map->payload_crc32c)
		return -EBADMSG;
	*payload = stored;
	return 0;
}

#ifndef __KERNEL__
int swapz_read_authoritative_peeked_payload(
				  const struct swapz_authority *a,
				  swapz_u32 logical_page,
				  const struct swapz_map *observed,
				  const void *metadata, swapz_u32 bytes_total,
				  const struct swapz_decoded *peeked,
				  const swapz_u8 *stored,
				  const swapz_u8 **payload)
{
	const struct swapz_map *current_map;
	swapz_u32 expected_sequence;
	int error;
	if (!payload)
		return -EINVAL;
	*payload = NULL;
	if (!observed || !peeked || !stored || !metadata)
		return -EINVAL;
	if (bytes_total != (swapz_u32)observed->extent_blocks * SWAPZ_BLOCK_BYTES)
		return -EINVAL;
	error = swapz_read_observed_authority(
		a, logical_page, observed, &current_map);
	if (error) return error;
	error = swapz_extent_sequence_lookup(a, current_map->start_block,
					     &expected_sequence);
	if (error)
		return error;
	if (peeked->logical_page != logical_page ||
	    peeked->generation != current_map->generation ||
	    peeked->encoding != swapz_map_encoding(current_map) ||
	    peeked->payload_length != current_map->payload_length ||
	    peeked->payload_offset != current_map->payload_offset ||
	    peeked->payload_crc32c != current_map->payload_crc32c ||
	    !peeked->payload_length ||
	    peeked->payload_length > SWAPZ_MAX_COMPRESSED ||
	    peeked->payload_offset >= bytes_total ||
	    peeked->payload_length > bytes_total - peeked->payload_offset ||
	    swapz_disk_sequence(metadata) != expected_sequence)
		return -EUCLEAN;
	if (swapz_crc32c_bytes(stored, peeked->payload_length) != peeked->payload_crc32c)
		return -EBADMSG;
	*payload = stored;
	return 0;
}

int swapz_read_authoritative_peeked(const struct swapz_authority *a,
				  swapz_u32 logical_page,
				  const struct swapz_map *observed,
				  const void *extent, swapz_u32 bytes_total,
				  const struct swapz_decoded *peeked,
				  const swapz_u8 **payload)
{
	if (!extent || !peeked || peeked->payload_offset >= bytes_total) return -EINVAL;
	return swapz_read_authoritative_peeked_payload(
		a, logical_page, observed, extent, bytes_total, peeked,
		(const swapz_u8 *)extent + peeked->payload_offset, payload);
}

#endif /* !__KERNEL__ */

#if defined(SWAPZ_ROUND059_AUTHORITY_IMPORT_LIFETIME_TEST) || \
    defined(SWAPZ_ROUND066_IMPORT_DISK_TEST)
/*
 * This code binds a bounded prospective import to REAL swapz_stage() state.
 * It has no live callsite, performs no lower I/O and never publishes a map.
 * Test-supplied lower/flush callbacks remain modeled observations; there is
 * no source->accepted-target lease, authenticated stable decoder or real ACK.
 */
static struct swapz_authority_import_record *
swapz_authority_import_find(struct swapz_authority_import_pool *pool,
			    swapz_u64 ticket)
{
	swapz_u8 index;

	if (!pool || !ticket)
		return NULL;
	for (index = 0; index < SWAPZ_AUTHORITY_IMPORT_CAPACITY; ++index) {
		struct swapz_authority_import_record *record = &pool->records[index];

		if (record->state != SWAPZ_AUTHORITY_IMPORT_EMPTY &&
		    record->ticket == ticket)
			return record;
	}
	return NULL;
}

static int swapz_authority_import_current(
		const struct swapz_authority_import_pool *pool,
		const struct swapz_authority_import_record *record)
{
	const struct swapz_authority *authority;
	const struct swapz_tx *active;
	const struct swapz_map *current_mapping;

	if (!pool || !record || !pool->authority)
		return -EINVAL;
	authority = pool->authority;
	if (!authority->maps ||
	    record->spec.logical_page >= authority->logical_pages ||
	    !authority->in_flight)
		return -ESTALE;
	active = &authority->active_tx;
	current_mapping = &authority->maps[record->spec.logical_page];
	if (active->count != 1U ||
	    active->records[0].logical_page != record->spec.logical_page ||
	    active->records[0].generation != record->generation ||
	    active->sequence != record->sequence ||
	    active->start_block != record->start_block ||
	    active->extent_blocks != record->extent_blocks ||
	    current_mapping->generation == ~(swapz_u32)0 ||
	    current_mapping->generation + 1U != record->generation)
		return -ESTALE;
	return 0;
}

void swapz_authority_import_init(struct swapz_authority_import_pool *pool,
				const struct swapz_authority *authority)
{
	if (!pool)
		return;
	memset(pool, 0, sizeof(*pool));
	pool->authority = authority;
	pool->next_ticket = 1U;
}

/*
 * The real allocator owns the physical reservation; this witness cannot
 * recycle it. A staged data block 0 addresses physical SWAPSPACE2 block 1.
 */
int swapz_authority_import_begin(struct swapz_authority_import_pool *pool,
				 const struct swapz_tx *transaction,
				 const struct swapz_authority_import_spec *spec,
				 swapz_u64 *ticket)
{
	const struct swapz_authority *authority;
	const struct swapz_map *old;
	swapz_u8 index, digest = 0U;
	int empty = -1;

	if (!pool || !transaction || !spec || !ticket || !pool->authority)
		return -EINVAL;
	*ticket = 0U;
	authority = pool->authority;
	if (pool->closing || pool->staged >= SWAPZ_AUTHORITY_IMPORT_STAGING_LIMIT)
		return -EBUSY;
	if (!authority->maps || !authority->in_flight ||
	    transaction->count != 1U || transaction->compressed_data_only ||
	    (transaction->extent_blocks != 1U &&
	     transaction->extent_blocks != 2U &&
	     transaction->extent_blocks != 4U) ||
	    transaction->start_block != authority->active_tx.start_block ||
	    transaction->sequence != authority->active_tx.sequence ||
	    transaction->count != authority->active_tx.count ||
	    transaction->extent_blocks != authority->active_tx.extent_blocks ||
	    transaction->records[0].logical_page !=
		    authority->active_tx.records[0].logical_page ||
	    transaction->records[0].generation !=
		    authority->active_tx.records[0].generation ||
	    spec->logical_page != transaction->records[0].logical_page ||
	    spec->logical_page >= authority->logical_pages ||
	    transaction->start_block >= authority->physical_blocks ||
	    transaction->extent_blocks >
		    authority->physical_blocks - transaction->start_block ||
	    transaction->start_block % SWAPZ_SEGMENT_BLOCKS +
		    transaction->extent_blocks > SWAPZ_SEGMENT_BLOCKS)
		return -ESTALE;
	old = &authority->maps[spec->logical_page];
	if (old->generation == ~(swapz_u32)0 ||
	    old->generation + 1U != transaction->records[0].generation ||
	    !spec->source_swap_slot || !spec->source_entry_identity ||
	    !spec->source_store_generation || !spec->gc_epoch ||
	    !spec->compressed_length ||
	    spec->compressed_length > SWAPZ_MAX_COMPRESSED ||
	    (spec->codec != SWAPZ_AUTHORITY_IMPORT_LZ4 &&
	     spec->codec != SWAPZ_AUTHORITY_IMPORT_LZO1X) ||
	    spec->codec_version != 1U || spec->requested_fua > 1U)
		return -EINVAL;
	for (index = 0; index < sizeof(spec->original_sha256); ++index)
		digest |= spec->original_sha256[index];
	if (!digest)
		return -ENODATA;
	for (index = 0; index < SWAPZ_AUTHORITY_IMPORT_CAPACITY; ++index) {
		const struct swapz_authority_import_record *record =
			&pool->records[index];

		if (record->state == SWAPZ_AUTHORITY_IMPORT_EMPTY) {
			if (empty < 0)
				empty = (int)index;
			continue;
		}
		if (record->spec.logical_page == spec->logical_page)
			return -EBUSY; /* Retired reader still owns its old descriptor. */
	}
	if (empty < 0)
		return -ENOSPC;
	if (pool->next_ticket == ~(swapz_u64)0)
		return -EOVERFLOW;
	{
		struct swapz_authority_import_record *record =
			&pool->records[empty];

		memset(record, 0, sizeof(*record));
		record->spec = *spec;
		record->ticket = ++pool->next_ticket;
		record->generation = transaction->records[0].generation;
		record->start_block = transaction->start_block;
		record->sequence = transaction->sequence;
		record->extent_blocks = transaction->extent_blocks;
		record->state = SWAPZ_AUTHORITY_IMPORT_RESERVED;
		++pool->staged;
		*ticket = record->ticket;
	}
	return 0;
}

int swapz_authority_import_submit(struct swapz_authority_import_pool *pool,
				  swapz_u64 ticket)
{
	struct swapz_authority_import_record *record =
		swapz_authority_import_find(pool, ticket);

	if (!record || pool->closing ||
	    record->state != SWAPZ_AUTHORITY_IMPORT_RESERVED ||
	    swapz_authority_import_current(pool, record))
		return -ESTALE;
	record->state = SWAPZ_AUTHORITY_IMPORT_SUBMITTED;
	return 0;
}

/*
 * A callback is consumed at most once. A failed/short/undurable observation
 * quarantines the record; only real swapz_abort/finish owns extent retirement.
 * Passing flush_completed is NOT a proof of stable media in a host test.
 */
int swapz_authority_import_lower_done(struct swapz_authority_import_pool *pool,
				      swapz_u64 ticket, int lower_error,
				      swapz_u8 completed_blocks,
				      int flush_completed)
{
	struct swapz_authority_import_record *record =
		swapz_authority_import_find(pool, ticket);
	int error;

	if (!record || record->state != SWAPZ_AUTHORITY_IMPORT_SUBMITTED)
		return -ESTALE; /* one_terminal_callback */
	--pool->staged;
	error = swapz_authority_import_current(pool, record);
	if (pool->closing || error || lower_error ||
	    completed_blocks != record->extent_blocks || /* complete_extent */
	    (record->spec.requested_fua && !flush_completed)) { /* needs_fua */
		record->state = SWAPZ_AUTHORITY_IMPORT_QUARANTINED;
		if (pool->closing)
			return -ECANCELED;
		if (error)
			return error;
		return lower_error < 0 ? lower_error : -EIO;
	}
	record->state = SWAPZ_AUTHORITY_IMPORT_LOWER_CONFIRMED;
	return 0;
}

int swapz_authority_import_try_publish(struct swapz_authority_import_pool *pool,
				       swapz_u64 ticket)
{
	struct swapz_authority_import_record *record =
		swapz_authority_import_find(pool, ticket);

	if (!record || pool->closing ||
	    record->state != SWAPZ_AUTHORITY_IMPORT_LOWER_CONFIRMED ||
	    swapz_authority_import_current(pool, record))
		return -ESTALE;
	/*
	 * This real 20B map has no independently owned import representation
	 * tag / decoder sidecar / atomic GC read lease or native BIO ACK. Never
	 * call swapz_finish() with imported source bytes or fake normal LZ4.
	 */
	return -EOPNOTSUPP; /* imported_map_publication_UNAVAILABLE */
}

/* Pin only a diagnostic retained descriptor, NOT an upper read mapping. */
int swapz_authority_import_pin_witness(struct swapz_authority_import_pool *pool,
				       swapz_u64 ticket,
				       struct swapz_authority_import_spec *view)
{
	struct swapz_authority_import_record *record =
		swapz_authority_import_find(pool, ticket);

	if (!record || !view || pool->closing ||
	    record->state != SWAPZ_AUTHORITY_IMPORT_LOWER_CONFIRMED ||
	    swapz_authority_import_current(pool, record))
		return -ESTALE;
	if (record->reader_pins == 255U)
		return -EOVERFLOW;
	++record->reader_pins;
	*view = record->spec;
	return 0;
}

int swapz_authority_import_put_witness(struct swapz_authority_import_pool *pool,
				       swapz_u64 ticket)
{
	struct swapz_authority_import_record *record =
		swapz_authority_import_find(pool, ticket);

	if (!record || !record->reader_pins)
		return -ESTALE;
	--record->reader_pins;
	if (!record->reader_pins &&
	    record->state == SWAPZ_AUTHORITY_IMPORT_RETIRED)
		memset(record, 0, sizeof(*record));
	return 0;
}

/* Without a tagged current map, GC cannot move or ACK this record. */
int swapz_authority_import_gc_move(struct swapz_authority_import_pool *pool,
				   swapz_u64 ticket, swapz_u64 next_gc_epoch)
{
	struct swapz_authority_import_record *record =
		swapz_authority_import_find(pool, ticket);

	if (!record || pool->closing ||
	    record->state != SWAPZ_AUTHORITY_IMPORT_LOWER_CONFIRMED ||
	    !next_gc_epoch || next_gc_epoch <= record->spec.gc_epoch ||
	    swapz_authority_import_current(pool, record))
		return -ESTALE;
	if (record->reader_pins)
		return -EBUSY; /* immutable_reader_gc_fence */
	return -EOPNOTSUPP;
}

int swapz_authority_import_abort(struct swapz_authority_import_pool *pool,
				 swapz_u64 ticket)
{
	struct swapz_authority_import_record *record =
		swapz_authority_import_find(pool, ticket);

	if (!record)
		return -ESTALE;
	if (record->state == SWAPZ_AUTHORITY_IMPORT_SUBMITTED)
		return -EBUSY; /* callback remains owner of inflight lower I/O */
	if (record->state == SWAPZ_AUTHORITY_IMPORT_RETIRED)
		return -ESTALE; /* abort is monotonic, never a second terminal receipt */
	if (record->state == SWAPZ_AUTHORITY_IMPORT_RESERVED)
		--pool->staged;
	record->state = SWAPZ_AUTHORITY_IMPORT_RETIRED;
	if (!record->reader_pins)
		memset(record, 0, sizeof(*record));
	return 0;
}

/*
 * Target teardown fences new reservation/pins immediately. A submitted lower
 * callback or retained pin must drain before the pool can be freed. The
 * single owner calls this again after callbacks and pins release.
 */
int swapz_authority_import_close(struct swapz_authority_import_pool *pool)
{
	swapz_u8 index;
	int busy = 0;

	if (!pool)
		return -EINVAL;
	pool->closing = 1U;
	for (index = 0; index < SWAPZ_AUTHORITY_IMPORT_CAPACITY; ++index) {
		struct swapz_authority_import_record *record =
			&pool->records[index];

		if (record->state == SWAPZ_AUTHORITY_IMPORT_EMPTY)
			continue;
		if (record->state == SWAPZ_AUTHORITY_IMPORT_SUBMITTED) {
			busy = 1;
			continue;
		}
		if (record->state == SWAPZ_AUTHORITY_IMPORT_RESERVED)
			--pool->staged;
		record->state = SWAPZ_AUTHORITY_IMPORT_RETIRED;
		if (record->reader_pins) {
			busy = 1; /* hold_descriptor_until_put */
			continue;
		}
		memset(record, 0, sizeof(*record));
	}
	return busy ? -EBUSY : 0;
}

#if defined(SWAPZ_ROUND066_IMPORT_DISK_TEST)
/*
 * Real swapz_stage() places every candidate in the existing physical allocator.
 * Unlike the Round059 witness, only a completed modeled lower receipt may
 * transfer that reservation into the REAL live_records/extent_classes arrays.
 * These private records form a distinct volatile tagged map and are NEVER
 * interpreted by the ordinary 20-byte swapz_map, GC worker, DM or upper BIO.
 * Caller serializes ALL methods with the existing authority ordered owner.
 */
static struct swapz_import_disk_record *
swapz_import_disk_find(struct swapz_import_disk_pool *pool, swapz_u64 ticket)
{
	swapz_u8 index;

	if (!pool || !ticket)
		return NULL;
	for (index = 0; index < SWAPZ_IMPORT_DISK_CAPACITY; ++index)
		if (pool->records[index].state != SWAPZ_IMPORT_DISK_EMPTY &&
		    pool->records[index].ticket == ticket)
			return &pool->records[index];
	return NULL;
}

static int swapz_import_disk_owned_valid(
	const struct swapz_import_disk_pool *pool,
	const struct swapz_import_disk_record *record)
{
	const struct swapz_authority *authority;

	if (!pool || !pool->authority || !record || !record->live_owned)
		return -ESTALE;
	authority = pool->authority;
	if (!authority->maps || !authority->live_records ||
	    !authority->extent_classes ||
	    record->spec.logical_page >= authority->logical_pages ||
	    authority->maps[record->spec.logical_page].valid ||
	    authority->maps[record->spec.logical_page].generation ==
		    ~(swapz_u32)0 ||
	    authority->maps[record->spec.logical_page].generation + 1U !=
		    record->ordinary_generation ||
	    record->start_block >= authority->physical_blocks ||
	    record->extent_blocks > authority->physical_blocks -
		    record->start_block ||
	    record->start_block % SWAPZ_SEGMENT_BLOCKS +
		    record->extent_blocks > SWAPZ_SEGMENT_BLOCKS ||
	    authority->live_records[record->start_block] != 1U ||
	    authority->extent_classes[record->start_block] !=
		    record->extent_blocks)
		return -ESTALE;
	return 0;
}

/* Never relinquish the real physical liveness count while readers exist.
 * Leave extent_classes as a "previously written" recycle witness after free;
 * actual GC/allocator reuse still requires the original dead-segment proof. */
static int swapz_import_disk_release(struct swapz_import_disk_pool *pool,
				     struct swapz_import_disk_record *record)
{
	if (record->reader_pins)
		return -EBUSY;
	if (record->live_owned) {
		int error = swapz_import_disk_owned_valid(pool, record);

		if (error)
			return error;
		pool->authority->live_records[record->start_block] = 0U;
	}
	memset(record, 0, sizeof(*record));
	return 0;
}

void swapz_import_disk_init(struct swapz_import_disk_pool *pool,
			    struct swapz_authority *authority)
{
	if (!pool)
		return;
	memset(pool, 0, sizeof(*pool));
	pool->authority = authority;
	pool->next_ticket = 1U;
}

/*
 * Allocate exactly ONCE from the actual authority allocator and keep the
 * original ordinary map untouched. No concurrent ordinary target operations
 * are permitted in this isolated test fixture; there is NO runtime map router.
 */
int swapz_import_disk_stage(struct swapz_import_disk_pool *pool,
			    const struct swapz_authority_import_spec *spec,
			    swapz_u8 extent_blocks, swapz_u64 replaces_ticket,
			    struct swapz_tx *transaction, swapz_u64 *ticket)
{
	struct swapz_import_disk_record *slot = NULL;
	struct swapz_import_disk_record *previous = NULL;
	struct swapz_authority *authority;
	swapz_u8 index, digest = 0U;
	int error;

	if (!pool || !pool->authority || !spec || !transaction || !ticket)
		return -EINVAL;
	*ticket = 0U;
	authority = pool->authority;
	if (pool->closing || authority->in_flight || authority->batch_pending ||
	    authority->gc_allocation)
		return -EBUSY;
	if (!authority->maps || !authority->live_records ||
	    !authority->extent_classes ||
	    spec->logical_page >= authority->logical_pages ||
	    authority->maps[spec->logical_page].valid ||
	    authority->maps[spec->logical_page].generation == ~(swapz_u32)0 ||
	    !swapz_legal_class(extent_blocks) ||
	    !spec->source_swap_slot || !spec->source_entry_identity ||
	    !spec->source_store_generation || !spec->gc_epoch ||
	    !spec->compressed_length ||
	    spec->compressed_length > SWAPZ_MAX_COMPRESSED ||
	    spec->compressed_length >
		    (swapz_u32)extent_blocks * SWAPZ_BLOCK_BYTES ||
	    (spec->codec != SWAPZ_AUTHORITY_IMPORT_LZ4 &&
	     spec->codec != SWAPZ_AUTHORITY_IMPORT_LZO1X) ||
	    spec->codec_version != 1U || spec->requested_fua != 1U)
		return -EINVAL;
	for (index = 0; index < sizeof(spec->original_sha256); ++index)
		digest |= spec->original_sha256[index];
	if (!digest)
		return -ENODATA;
	if (pool->next_ticket == ~(swapz_u64)0)
		return -EOVERFLOW;
	if (replaces_ticket) {
		previous = swapz_import_disk_find(pool, replaces_ticket);
		if (!previous || previous->state != SWAPZ_IMPORT_DISK_OWNED ||
		    swapz_import_disk_owned_valid(pool, previous) ||
		    previous->spec.logical_page != spec->logical_page ||
		    previous->spec.source_swap_slot != spec->source_swap_slot ||
		    previous->spec.source_entry_identity !=
			    spec->source_entry_identity ||
		    previous->spec.source_store_generation !=
			    spec->source_store_generation ||
		    previous->spec.codec != spec->codec ||
		    previous->spec.codec_version != spec->codec_version ||
		    previous->spec.compressed_length != spec->compressed_length ||
		    previous->spec.compressed_crc32c != spec->compressed_crc32c ||
		    memcmp(previous->spec.original_sha256, spec->original_sha256,
			   sizeof(spec->original_sha256)) ||
		    previous->spec.gc_epoch >= spec->gc_epoch)
			return -ESTALE;
	}
	for (index = 0; index < SWAPZ_IMPORT_DISK_CAPACITY; ++index) {
		struct swapz_import_disk_record *record = &pool->records[index];

		if (record->state == SWAPZ_IMPORT_DISK_EMPTY) {
			if (!slot)
				slot = record;
			continue;
		}
		if (record->spec.logical_page != spec->logical_page)
			continue;
		/* Only the exact previous OWNED ticket may coexist with a
		 * pending modeled GC relocation, and only while still live. */
		if (!previous || record != previous)
			return -EBUSY;
	}
	if (!slot)
		return -ENOSPC;
	error = swapz_stage(authority, &spec->logical_page, 1U,
			    extent_blocks, transaction);
	if (error)
		return error;
	memset(slot, 0, sizeof(*slot));
	slot->spec = *spec;
	slot->ticket = ++pool->next_ticket;
	slot->replaces_ticket = replaces_ticket;
	slot->start_block = transaction->start_block;
	slot->sequence = transaction->sequence;
	slot->ordinary_generation = transaction->records[0].generation;
	slot->extent_blocks = transaction->extent_blocks;
	slot->state = SWAPZ_IMPORT_DISK_RESERVED;
	*ticket = slot->ticket;
	return 0;
}

int swapz_import_disk_submit(struct swapz_import_disk_pool *pool,
			     swapz_u64 ticket)
{
	struct swapz_import_disk_record *record =
		swapz_import_disk_find(pool, ticket);

	if (!record || pool->closing ||
	    record->state != SWAPZ_IMPORT_DISK_RESERVED)
		return -ESTALE;
	record->state = SWAPZ_IMPORT_DISK_SUBMITTED;
	return 0;
}

int swapz_import_disk_complete(struct swapz_import_disk_pool *pool,
			       swapz_u64 ticket,
			       const struct swapz_tx *transaction,
			       int lower_error, swapz_u8 completed_blocks,
			       int flush_completed)
{
	struct swapz_import_disk_record *record =
		swapz_import_disk_find(pool, ticket);
	struct swapz_import_disk_record *previous = NULL;
	struct swapz_authority *authority;
	int error;

	if (!record || !pool->authority || !transaction ||
	    record->state != SWAPZ_IMPORT_DISK_SUBMITTED)
		return -ESTALE; /* one lower callback, including requeue/close */
	authority = pool->authority;
	if (!swapz_is_active(authority, transaction) ||
	    transaction->count != 1U ||
	    transaction->start_block != record->start_block ||
	    transaction->sequence != record->sequence ||
	    transaction->extent_blocks != record->extent_blocks ||
	    transaction->records[0].logical_page != record->spec.logical_page ||
	    transaction->records[0].generation != record->ordinary_generation)
		return -ESTALE;
	if (record->replaces_ticket) {
		previous = swapz_import_disk_find(pool, record->replaces_ticket);
		if (!previous || previous->state != SWAPZ_IMPORT_DISK_OWNED ||
		    swapz_import_disk_owned_valid(pool, previous))
			return -ESTALE;
	}
	error = pool->closing ? -ECANCELED : lower_error < 0 ? lower_error :
		(lower_error || completed_blocks != record->extent_blocks ||
		 !flush_completed) ? -EIO : 0;
	if (!error &&
	    (authority->maps[record->spec.logical_page].valid ||
	     authority->maps[record->spec.logical_page].generation ==
		     ~(swapz_u32)0 ||
	     authority->maps[record->spec.logical_page].generation + 1U !=
		     record->ordinary_generation ||
	     authority->live_records[record->start_block] ||
	     authority->extent_classes[record->start_block]))
		error = -ESTALE;
	if (error) {
		/*
		 * An uncertain/short write consumes the REAL reservation.
		 * Keep its class as a conservative programmed-space witness;
		 * later allocator recycling must validate and reclaim the
		 * entire segment, never this individual partially written block.
		 */
		if (swapz_abort(authority, transaction))
			return -ESTALE;
		if (lower_error || completed_blocks)
			authority->extent_classes[record->start_block] =
				record->extent_blocks;
		record->state = SWAPZ_IMPORT_DISK_QUARANTINED;
		return error;
	}
	/* Transfer the actual physical start liveness to the isolated tagged
	 * record, NOT to the ordinary map or a fabricated upper ACK. */
	authority->live_records[record->start_block] = 1U;
	authority->extent_classes[record->start_block] =
		record->extent_blocks;
	record->live_owned = 1U;
	swapz_forget_active(authority, 1);
	record->state = SWAPZ_IMPORT_DISK_OWNED;
	if (previous) {
		previous->state = SWAPZ_IMPORT_DISK_RETIRED;
		if (!previous->reader_pins) {
			/*
			 * This cannot fail under the serialized owner after
			 * the validated previous state; a failure stays
			 * fail-closed and retains its real physical pin.
			 */
			error = swapz_import_disk_release(pool, previous);
			if (error)
				return error;
		}
	}
	return 0;
}

int swapz_import_disk_pin(struct swapz_import_disk_pool *pool,
			  swapz_u64 ticket, struct swapz_import_disk_view *view)
{
	struct swapz_import_disk_record *record =
		swapz_import_disk_find(pool, ticket);

	if (!record || !view || pool->closing ||
	    record->state != SWAPZ_IMPORT_DISK_OWNED ||
	    swapz_import_disk_owned_valid(pool, record))
		return -ESTALE;
	if (record->reader_pins == (swapz_u8)~0U)
		return -EOVERFLOW;
	++record->reader_pins;
	*view = (struct swapz_import_disk_view) {
		.spec = record->spec,
		.ticket = record->ticket,
		.start_block = record->start_block,
		.sequence = record->sequence,
		.ordinary_generation = record->ordinary_generation,
		.extent_blocks = record->extent_blocks,
	};
	return 0;
}

int swapz_import_disk_put(struct swapz_import_disk_pool *pool,
			  swapz_u64 ticket)
{
	struct swapz_import_disk_record *record =
		swapz_import_disk_find(pool, ticket);

	if (!record || !record->live_owned || !record->reader_pins)
		return -ESTALE;
	--record->reader_pins;
	if (!record->reader_pins &&
	    record->state == SWAPZ_IMPORT_DISK_RETIRED)
		return swapz_import_disk_release(pool, record);
	return 0;
}

int swapz_import_disk_retire(struct swapz_import_disk_pool *pool,
			     swapz_u64 ticket)
{
	struct swapz_import_disk_record *record =
		swapz_import_disk_find(pool, ticket);

	if (!record || record->state != SWAPZ_IMPORT_DISK_OWNED ||
	    swapz_import_disk_owned_valid(pool, record))
		return -ESTALE;
	record->state = SWAPZ_IMPORT_DISK_RETIRED;
	if (!record->reader_pins)
		return swapz_import_disk_release(pool, record);
	return 0;
}

/* Release RESERVED reservations through the real allocator. A SUBMITTED
 * callback must finish or close first; never race an outstanding lower owner. */
int swapz_import_disk_abort(struct swapz_import_disk_pool *pool,
			    swapz_u64 ticket)
{
	struct swapz_import_disk_record *record =
		swapz_import_disk_find(pool, ticket);
	int error;

	if (!record)
		return -ESTALE;
	if (record->state == SWAPZ_IMPORT_DISK_SUBMITTED)
		return -EBUSY;
	if (record->state == SWAPZ_IMPORT_DISK_RESERVED) {
		struct swapz_tx *active = &pool->authority->active_tx;

		if (!swapz_is_active(pool->authority, active) ||
		    active->sequence != record->sequence)
			return -ESTALE;
		error = swapz_abort(pool->authority, active);
		if (error)
			return error;
	} else if (record->state != SWAPZ_IMPORT_DISK_QUARANTINED) {
		return -ESTALE;
	}
	memset(record, 0, sizeof(*record));
	return 0;
}

int swapz_import_disk_close(struct swapz_import_disk_pool *pool)
{
	swapz_u8 index;
	int busy = 0;

	if (!pool)
		return -EINVAL;
	pool->closing = 1U;
	for (index = 0; index < SWAPZ_IMPORT_DISK_CAPACITY; ++index) {
		struct swapz_import_disk_record *record = &pool->records[index];
		int error;

		switch (record->state) {
		case SWAPZ_IMPORT_DISK_EMPTY:
			break;
		case SWAPZ_IMPORT_DISK_SUBMITTED:
			busy = 1; /* Keep pool alive until callback. */
			break;
		case SWAPZ_IMPORT_DISK_RESERVED:
		case SWAPZ_IMPORT_DISK_QUARANTINED:
			error = swapz_import_disk_abort(pool, record->ticket);
			if (error)
				return error;
			break;
		case SWAPZ_IMPORT_DISK_OWNED:
			record->state = SWAPZ_IMPORT_DISK_RETIRED;
			/* Preserve the intentional OWNED-to-RETIRED close transition. */
			/* fall through */
			__attribute__((__fallthrough__));
		case SWAPZ_IMPORT_DISK_RETIRED:
			if (record->reader_pins) {
				busy = 1;
				break;
			}
			error = swapz_import_disk_release(pool, record);
			if (error)
				return error;
			break;
		}
	}
	return busy ? -EBUSY : 0;
}

#if defined(SWAPZ_ROUND067_IMPORT_DISK_PAYLOAD_TEST)
/*
 * The ONLY accepting transition for the Round067 memory-backed fixture.
 * It proves exact compressed bytes and zero padding were in a caller-owned
 * complete RAM extent before the *modeled* completion receipt; then delegates
 * authentic reservation accounting to Round066's real allocator owner.
 *
 * A malformed extent cannot strand a live stage: consume its real reservation
 * with a negative lower completion and conservatively quarantine the extent.
 */
int swapz_import_disk_complete_payload(struct swapz_import_disk_pool *pool,
					swapz_u64 ticket,
					const struct swapz_tx *transaction,
					const swapz_u8 *lower_extent,
					swapz_u32 actual_extent_bytes,
					int lower_error, swapz_u8 completed_blocks,
					int flush_completed)
{
	struct swapz_import_disk_record *record =
		swapz_import_disk_find(pool, ticket);
	swapz_u32 extent_bytes, offset;
	int error = 0;

	if (!record || !pool->authority || !transaction ||
	    record->state != SWAPZ_IMPORT_DISK_SUBMITTED)
		return -ESTALE;
	extent_bytes = (swapz_u32)record->extent_blocks * SWAPZ_BLOCK_BYTES;
	if (!lower_error && completed_blocks == record->extent_blocks &&
	    flush_completed && !pool->closing) {
		if (!lower_extent || actual_extent_bytes != extent_bytes ||
		    record->spec.compressed_length > extent_bytes)
			error = -EMSGSIZE; /* round067_exact_extent_bytes */
		else if (swapz_crc32c_bytes(lower_extent,
					    record->spec.compressed_length) !=
			 record->spec.compressed_crc32c)
			error = -EBADMSG; /* round067_write_compressed_crc */
		else
			for (offset = record->spec.compressed_length;
			     offset < extent_bytes; ++offset)
				if (lower_extent[offset]) {
					error = -EBADMSG; /* round067_write_zero_pad */
					break;
				}
	}
	return swapz_import_disk_complete(pool, ticket, transaction,
					  error ? error : lower_error,
					  completed_blocks, flush_completed);
}

/* Authenticate a pre-pinned exact volatile snapshot before copying any
 * compressed bytes out of a simulated full-block lower READ. Old snapshots
 * remain readable while RETIRED only if their retained pin still owns the
 * real physical start. After last put, ticket reuse is forbidden.
 *
 * Check BEFORE copying: error leaves destination byte-for-byte untouched.
 * Actual original LZO1X/LZ4 decode and full original SHA256 are independent
 * tests in the caller and never use a fabricated product ACK.
 */
int swapz_import_disk_read_pinned(struct swapz_import_disk_pool *pool,
				  const struct swapz_import_disk_view *view,
				  const swapz_u8 *lower_extent,
				  swapz_u32 actual_read_bytes,
				  swapz_u8 *compressed_destination,
				  swapz_u32 destination_capacity)
{
	const struct swapz_import_disk_record *record;
	const struct swapz_authority_import_spec *expected, *observed;
	const unsigned long source_address = (unsigned long)lower_extent;
	const unsigned long destination_address =
		(unsigned long)compressed_destination;
	swapz_u32 extent_bytes, offset;

	if (!pool || !view || !lower_extent || !compressed_destination)
		return -EINVAL;
	record = swapz_import_disk_find(pool, view->ticket);
	if (!record || !record->reader_pins ||
	    (record->state != SWAPZ_IMPORT_DISK_OWNED &&
	     record->state != SWAPZ_IMPORT_DISK_RETIRED) ||
	    swapz_import_disk_owned_valid(pool, record) ||
	    record->ticket != view->ticket || /* round067_exact_reader_ticket */
	    record->start_block != view->start_block ||
	    record->sequence != view->sequence ||
	    record->ordinary_generation != view->ordinary_generation ||
	    record->extent_blocks != view->extent_blocks ||
	    record->spec.logical_page != view->spec.logical_page)
		return -ESTALE;
	expected = &record->spec;
	observed = &view->spec;
	if (expected->source_swap_slot != observed->source_swap_slot ||
	    expected->source_entry_identity != observed->source_entry_identity ||
	    expected->source_store_generation !=
		    observed->source_store_generation ||
	    expected->gc_epoch != observed->gc_epoch || /* round067_gc_epoch */
	    expected->codec != observed->codec ||
	    expected->codec_version != observed->codec_version ||
	    expected->compressed_length != observed->compressed_length ||
	    expected->compressed_crc32c != observed->compressed_crc32c ||
	    expected->requested_fua != observed->requested_fua ||
	    memcmp(expected->original_sha256, observed->original_sha256,
		   sizeof(expected->original_sha256))) /* round067_exact_digest */
		return -ESTALE;
	extent_bytes = (swapz_u32)record->extent_blocks * SWAPZ_BLOCK_BYTES;
	if (actual_read_bytes != extent_bytes || /* round067_exact_lower_read */
	    !expected->compressed_length ||
	    expected->compressed_length > SWAPZ_MAX_COMPRESSED ||
	    destination_capacity < expected->compressed_length)
		return -EMSGSIZE;
	/* Do not memcpy overlapping source/destination (including partial).
	 * Compare integer-address differences without ordering unrelated C
	 * pointers or subtracting beyond an object. */
	if (source_address <= destination_address ?
	    destination_address - source_address < extent_bytes :
	    source_address - destination_address < destination_capacity)
		return -EINVAL;
	if (swapz_crc32c_bytes(lower_extent, expected->compressed_length) !=
	    expected->compressed_crc32c) /* round067_read_compressed_crc */
		return -EBADMSG;
	for (offset = expected->compressed_length;
	     offset < extent_bytes; ++offset)
		if (lower_extent[offset]) /* round067_read_zero_pad */
			return -EBADMSG;
	memcpy(compressed_destination, lower_extent,
	       expected->compressed_length);
	return 0;
}

#if defined(SWAPZ_ROUND068_IMPORT_LOWER_BIO_TEST)
/*
 * Typed scalar BIO-shaped request ownership over the genuine staged product
 * disk extent. The native KUnit separately executes actual struct bio/bvec
 * and bio_endio callbacks on the original pinned kernel. Here the host lower
 * is a synchronous fake memory sink with a deliberately delayed callback.
 * Never claim physical persistence or upper-endio from these model receipts.
 */
static int swapz_import_lower_next(struct swapz_import_lower_bio_owner *owner,
				   swapz_u32 opf, swapz_u32 bytes,
				   swapz_u64 sector,
				   struct swapz_import_lower_bio_request *request)
{
	if (owner->next_token == ~(swapz_u64)0)
		return -EOVERFLOW;
	owner->pending = (struct swapz_import_lower_bio_request) {
		.token = ++owner->next_token,
		.sector = sector, .opf = opf, .bytes = bytes,
	};
	*request = owner->pending;
	return 0;
}

static int swapz_import_lower_matches(
	const struct swapz_import_lower_bio_owner *owner,
	const struct swapz_import_lower_bio_request *observed,
	enum swapz_import_lower_phase phase)
{
	return owner && observed && owner->phase == (swapz_u8)phase &&
	       owner->pending.token == observed->token &&
	       owner->pending.sector == observed->sector &&
	       owner->pending.opf == observed->opf &&
	       owner->pending.bytes == observed->bytes;
}

/* Reserve the original physical block zero: data start is start_block+1.
 * Externally supplied byte/sector geometry is always checked before use. */
static int swapz_import_lower_geometry(const struct swapz_authority *authority,
					swapz_u32 start_block,
					swapz_u8 extent_blocks,
					swapz_u64 *sector, swapz_u32 *bytes)
{
	if (!authority || !sector || !bytes ||
	    (extent_blocks != 1U && extent_blocks != 2U &&
	     extent_blocks != 4U) ||
	    start_block >= authority->physical_blocks ||
	    (swapz_u32)extent_blocks >
		    authority->physical_blocks - start_block ||
	    start_block % SWAPZ_SEGMENT_BLOCKS +
		    extent_blocks > SWAPZ_SEGMENT_BLOCKS)
		return -ERANGE;
	*sector = ((swapz_u64)start_block +
		   SWAPZ_LINUX_SWAP_HEADER_BLOCKS) *
		  SWAPZ_IMPORT_LOWER_SECTORS_PER_BLOCK;
	*bytes = (swapz_u32)extent_blocks * SWAPZ_BLOCK_BYTES;
	return 0;
}

void swapz_import_lower_init(struct swapz_import_lower_bio_owner *owner,
			      struct swapz_import_disk_pool *pool)
{
	if (!owner)
		return;
	memset(owner, 0, sizeof(*owner));
	owner->pool = pool;
	owner->next_token = 1U;
}

int swapz_import_lower_begin_write(struct swapz_import_lower_bio_owner *owner,
				    const struct swapz_tx *transaction,
				    swapz_u64 ticket, int fua_supported,
				    struct swapz_import_lower_bio_request *request)
{
	struct swapz_import_disk_record *record;
	swapz_u64 sector;
	swapz_u32 bytes;
	int error;

	if (!owner || !owner->pool || !owner->pool->authority ||
	    !transaction || !request || !ticket)
		return -EINVAL;
	if (owner->closing || owner->pool->closing ||
	    (owner->phase != SWAPZ_IMPORT_LOWER_IDLE &&
	     owner->phase != SWAPZ_IMPORT_LOWER_TERMINAL) || owner->has_pin)
		return -EBUSY;
	record = swapz_import_disk_find(owner->pool, ticket);
	if (!record || record->state != SWAPZ_IMPORT_DISK_SUBMITTED ||
	    !swapz_is_active(owner->pool->authority, transaction) ||
	    record->ticket != ticket ||
	    record->start_block != transaction->start_block ||
	    record->sequence != transaction->sequence ||
	    record->extent_blocks != transaction->extent_blocks)
		return -ESTALE;
	error = swapz_import_lower_geometry(owner->pool->authority,
					     record->start_block,
					     record->extent_blocks,
					     &sector, &bytes);
	if (error)
		return error;
	error = swapz_import_lower_next(owner,
					SWAPZ_IMPORT_LOWER_OP_WRITE |
					(fua_supported ?
					 SWAPZ_IMPORT_LOWER_REQ_FUA : 0U),
					bytes, sector, request);
	if (error)
		return error;
	/* SNAPSHOT owns all 64 transaction records; no borrowed stack tx. */
	owner->transaction = *transaction;
	owner->ticket = ticket;
	owner->direct_fua = fua_supported != 0;
	owner->phase = SWAPZ_IMPORT_LOWER_WRITE_PENDING;
	return 0;
}

/* Force any failed or short callback through the real allocator's
 * swapz_abort. Even a sub-4096 partial write MAY have programmed the medium,
 * so round UP completed physical-block count to retain the extent-class
 * witness against premature recycling. Only one terminal callback consumes
 * this transaction. */
static int swapz_import_lower_fail_write(struct swapz_import_lower_bio_owner *owner,
					 int error, swapz_u32 completed_bytes,
					 const swapz_u8 *lower_extent)
{
	const swapz_u32 bounded_bytes =
		completed_bytes > owner->transaction.extent_blocks *
		    SWAPZ_BLOCK_BYTES ?
		owner->transaction.extent_blocks * SWAPZ_BLOCK_BYTES :
		completed_bytes;
	swapz_u8 touched_blocks =
		(swapz_u8)((bounded_bytes + SWAPZ_BLOCK_BYTES - 1U) /
			   SWAPZ_BLOCK_BYTES);
	int final_error;
	final_error = swapz_import_disk_complete_payload(owner->pool,
			owner->ticket, &owner->transaction, lower_extent,
			owner->pending.bytes, error, touched_blocks, 0);
	owner->phase = SWAPZ_IMPORT_LOWER_TERMINAL;
	return final_error;
}

int swapz_import_lower_end_write(struct swapz_import_lower_bio_owner *owner,
				  const struct swapz_import_lower_bio_request *observed,
				  swapz_u32 completed_bytes, int lower_error,
				  const swapz_u8 *lower_extent,
				  struct swapz_import_lower_bio_request *postflush)
{
	swapz_u32 extent_bytes;
	int error;

	if (!swapz_import_lower_matches(owner, observed,
					SWAPZ_IMPORT_LOWER_WRITE_PENDING))
		return -ESTALE; /* round068_exact_write_callback */
	extent_bytes = owner->pending.bytes;
	if (owner->closing || lower_error || completed_bytes != extent_bytes)
		return swapz_import_lower_fail_write(owner,
			owner->closing ? -ECANCELED :
			lower_error < 0 ? lower_error : -EIO,
			completed_bytes, lower_extent); /* round068_write_failure */
	if (!lower_extent)
		return swapz_import_lower_fail_write(owner, -EINVAL,
						     completed_bytes, NULL);
	if (owner->direct_fua) {
		error = swapz_import_disk_complete_payload(owner->pool,
				owner->ticket, &owner->transaction, lower_extent,
				extent_bytes, 0, owner->transaction.extent_blocks,
				1); /* round068_write_fua_required */
		owner->phase = SWAPZ_IMPORT_LOWER_TERMINAL;
		return error;
	}
	/* A preflush is NOT a postwrite persistence barrier. Unsupported FUA
	 * must receive a separate, successful later lower FLUSH callback. */
	if (!postflush)
		return swapz_import_lower_fail_write(owner, -EINVAL,
						     completed_bytes, lower_extent);
	error = swapz_import_lower_next(owner,
					SWAPZ_IMPORT_LOWER_OP_FLUSH |
					SWAPZ_IMPORT_LOWER_REQ_PREFLUSH,
					0U, owner->pending.sector, postflush);
	if (error)
		return swapz_import_lower_fail_write(owner, error,
						     completed_bytes, lower_extent);
	owner->phase = SWAPZ_IMPORT_LOWER_POSTFLUSH_PENDING;
	return -EINPROGRESS; /* round068_flush_barrier */
}

int swapz_import_lower_end_flush(struct swapz_import_lower_bio_owner *owner,
				  const struct swapz_import_lower_bio_request *observed,
				  int lower_error, const swapz_u8 *lower_extent)
{
	int error;

	if (!swapz_import_lower_matches(owner, observed,
					SWAPZ_IMPORT_LOWER_POSTFLUSH_PENDING))
		return -ESTALE; /* round068_exact_flush_callback */
	if (owner->closing || lower_error)
		return swapz_import_lower_fail_write(owner,
			owner->closing ? -ECANCELED :
			lower_error < 0 ? lower_error : -EIO,
			owner->transaction.extent_blocks * SWAPZ_BLOCK_BYTES,
			lower_extent);
	/* No FUA support was modeled, but a separate postwrite flush
	 * completed. We still do NOT claim a physical durability proof. */
	error = swapz_import_disk_complete_payload(owner->pool, owner->ticket,
			&owner->transaction, lower_extent,
			owner->transaction.extent_blocks * SWAPZ_BLOCK_BYTES,
			0, owner->transaction.extent_blocks, 1);
	owner->phase = SWAPZ_IMPORT_LOWER_TERMINAL;
	return error;
}

int swapz_import_lower_begin_read(struct swapz_import_lower_bio_owner *owner,
				   swapz_u64 ticket,
				   struct swapz_import_lower_bio_request *request)
{
	struct swapz_import_disk_view view;
	swapz_u64 sector;
	swapz_u32 bytes;
	int error;

	if (!owner || !owner->pool || !owner->pool->authority || !request)
		return -EINVAL;
	if (owner->closing || owner->pool->closing || owner->has_pin ||
	    (owner->phase != SWAPZ_IMPORT_LOWER_IDLE &&
	     owner->phase != SWAPZ_IMPORT_LOWER_TERMINAL))
		return -EBUSY;
	error = swapz_import_disk_pin(owner->pool, ticket, &view);
	if (error)
		return error;
	error = swapz_import_lower_geometry(owner->pool->authority,
					     view.start_block,
					     view.extent_blocks,
					     &sector, &bytes);
	if (!error)
		error = swapz_import_lower_next(owner,
					SWAPZ_IMPORT_LOWER_OP_READ,
					bytes, sector, request);
	if (error) {
		(void)swapz_import_disk_put(owner->pool, ticket);
		return error;
	}
	owner->pinned_view = view;
	owner->ticket = ticket;
	owner->has_pin = 1U; /* round068_read_pin_before_lower */
	owner->phase = SWAPZ_IMPORT_LOWER_READ_PENDING;
	return 0;
}

int swapz_import_lower_end_read(struct swapz_import_lower_bio_owner *owner,
				 const struct swapz_import_lower_bio_request *observed,
				 swapz_u32 completed_bytes, int lower_error,
				 const swapz_u8 *lower_extent,
				 swapz_u8 *compressed_destination,
				 swapz_u32 destination_capacity)
{
	int error, put_error;

	if (!swapz_import_lower_matches(owner, observed,
					SWAPZ_IMPORT_LOWER_READ_PENDING) ||
	    !owner->has_pin)
		return -ESTALE; /* round068_exact_read_callback */
	error = owner->closing ? -ECANCELED :
		lower_error ? -EIO :
		completed_bytes != owner->pending.bytes ? -EIO :
		swapz_import_disk_read_pinned(owner->pool, &owner->pinned_view,
				lower_extent, completed_bytes,
				compressed_destination, destination_capacity);
	put_error = swapz_import_disk_put(owner->pool, owner->ticket);
	owner->has_pin = 0U;
	owner->phase = SWAPZ_IMPORT_LOWER_TERMINAL;
	return put_error ? put_error : error;
}

int swapz_import_lower_close(struct swapz_import_lower_bio_owner *owner)
{
	if (!owner)
		return -EINVAL;
	owner->closing = 1U; /* round068_close_fence */
	/* This does NOT release a BIO/page or parent authority while queued.
	 * The matching terminal callback MUST arrive to drain the retained pin.
	 */
	return (owner->phase == SWAPZ_IMPORT_LOWER_WRITE_PENDING ||
		owner->phase == SWAPZ_IMPORT_LOWER_POSTFLUSH_PENDING ||
		owner->phase == SWAPZ_IMPORT_LOWER_READ_PENDING ||
		owner->has_pin) ? -EBUSY : 0;
}
#endif /* SWAPZ_ROUND068_IMPORT_LOWER_BIO_TEST */
#endif /* SWAPZ_ROUND067_IMPORT_DISK_PAYLOAD_TEST */
#endif /* SWAPZ_ROUND066_IMPORT_DISK_TEST */

#endif /* SWAPZ_ROUND059_AUTHORITY_IMPORT_LIFETIME_TEST */
