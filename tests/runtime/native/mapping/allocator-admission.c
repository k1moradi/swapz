// SPDX-License-Identifier: GPL-2.0-only
/* Test-only admission proof against the exact private engine and authority.
 * No live caller, no production gate, no device I/O. The ordered owner must
 * keep all payloads immutable until the selected run is staged or discarded.
 */
#define main existing_online_packing_main
#include "online-packing.c"
#undef main
#include "../../../../src/kernel/engine.c"
#include "../../../../src/kernel/authority.c"
#include "flush-qual.h"
#include <time.h>

#define SEGMENTS (PHYSICAL_BLOCKS / SWAPZ_SEGMENT_BLOCKS)
static swapz_u32 mapped[SEGMENTS], programs[SEGMENTS];
static swapz_u32 first[SEGMENTS], last[SEGMENTS], prev[LOGICAL_PAGES], next[LOGICAL_PAGES];
static swapz_u32 live_bytes[SEGMENTS], io_cost[SEGMENTS];
static swapz_u16 min_blocks[SEGMENTS];
static swapz_u8 payloads[SWAPZ_MAX_RECORDS][SWAPZ_MAX_COMPRESSED];
static unsigned recycle_calls;
/* Test owner incarnation; never a persistent or cross-owner kernel token. */
static swapz_u64 fixture_owner_epoch;

struct placement {
	/* Indexed by input record, so the two representations can be compared
	 * without relying on contiguous physical segment numbers after wrap. */
	swapz_u32 start[SWAPZ_MAX_RECORDS];
	swapz_u8 blocks[SWAPZ_MAX_RECORDS];
	swapz_u32 extents, holes, requests, groups, payload_reads;
};
struct selection {
	struct placement compressed, raw;
	const struct swapz_authority *owner;
	swapz_u64 owner_epoch;
	swapz_u32 cursor, sequence, open, probe, victim, destination, forbidden_open;
	swapz_u32 gc_remaining, gc_free;
	swapz_u32 generation[SWAPZ_MAX_RECORDS], payload_crc[SWAPZ_MAX_RECORDS];
	swapz_u32 logical[SWAPZ_MAX_RECORDS];
	const swapz_u8 *payload[SWAPZ_MAX_RECORDS];
	swapz_u16 length[SWAPZ_MAX_RECORDS];
	swapz_u8 encoding[SWAPZ_MAX_RECORDS], raw_flag[SWAPZ_MAX_RECORDS], crc_valid[SWAPZ_MAX_RECORDS];
	swapz_u8 count, candidates, cap, gc, bulk_mode, prefer_compressed;
	swapz_dead_segment_recycle_fn recycle;
	void *recycle_opaque;
};

/* A prior published prefix can make a previously live segment dead. Rather
 * than predict future map mutations, refuse that crossing. Fresh-page prefix
 * publication only makes the old OPEN segment live; exclude it explicitly.
 * Every chosen candidate gets the real source's sidecar and primary-map proof.
 * A callback that would run at claim time is unknowable without doing I/O.
 */
static int quote_rotation(const struct swapz_authority *a, swapz_u32 open,
			  const struct swapz_compressed_page *pages,
			  unsigned prefix, swapz_u32 *destination)
{
	swapz_u32 segment = a->next_segment_probe % a->segment_count;
	if (a->gc_allocation)
		return -EAGAIN;
	for (unsigned i = 0; i < prefix; ++i)
		if (a->maps[pages[i].logical_page].valid)
			return -EAGAIN;
	for (swapz_u32 scan = 0; scan < a->segment_count; ++scan,
	     segment = (segment + 1U) % a->segment_count) {
		struct swapz_dead_segment_proof proof;
		int error;

		if ((prefix && segment == open) || !swapz_dead_segment_eligible(a, segment))
			continue;
		/* This fixture has no shared proofs, so nothing is written. */
		error = swapz_prove_dead_segment((struct swapz_authority *)a,
						 segment, &proof);
		if (error) return error;
		if (proof.reclaim_required && a->dead_segment_recycle) return -EAGAIN;
		*destination = segment;
		return 0;
	}
	return -ENOSPC;
}

/* Geometry only, not a promise of lower success. Reconstruct exactly the
 * writer's suffix DP at each run boundary. The <=64-record window and <=64
 * chosen blocks allow at most one new segment claim. No reservations, scratch
 * mutation, callbacks, allocations, or authority counters are touched here.
 */
static int quote_placement_split(const struct swapz_authority *a,
			   const struct swapz_compressed_page *pages, swapz_u8 count,
			   swapz_u8 compressed, swapz_u8 cap, swapz_u8 split,
			   struct placement *out)
{
	swapz_u32 cursor = a->next_block, open = a->open_segment;
	unsigned entry = 0, rotated = 0;
	while (entry < count) {
		swapz_u8 sizes[SWAPZ_MAX_RECORDS], takes[SWAPZ_MAX_RECORDS], groups = 0;
		unsigned run_start_entry = entry;
		unsigned end = split && entry < split ? split : count;
		unsigned compressed_end = compressed < end ? compressed : end;
		unsigned remaining = entry < compressed_end ? compressed_end - entry : 0;
		if (remaining) {
			int err = swapz_engine_plan_bounded_policy(pages + entry,
				remaining, cap, sizes, takes, &groups, 1, 1, cursor);
			if (err) return err;
		}
		++out->requests;
		for (unsigned group = 0; entry < end; ++group) {
			swapz_u8 blocks = group < groups ? sizes[group] : 1;
			swapz_u8 take = group < groups ? takes[group] : 1;
			int fits = open < a->segment_count && cursor < a->physical_blocks &&
				cursor / SWAPZ_SEGMENT_BLOCKS == open &&
				cursor % SWAPZ_SEGMENT_BLOCKS + blocks <= SWAPZ_SEGMENT_BLOCKS;
			if (!fits) {
				swapz_u32 destination;
				int err;
				if (entry != run_start_entry) break;
				if (rotated) return -EAGAIN;
				err = quote_rotation(a, open, pages, entry, &destination);
				if (err) return err;
				if (open < a->segment_count && cursor / SWAPZ_SEGMENT_BLOCKS == open)
					out->holes += SWAPZ_SEGMENT_BLOCKS - cursor % SWAPZ_SEGMENT_BLOCKS;
				open = destination;
				cursor = open * SWAPZ_SEGMENT_BLOCKS;
				rotated = 1;
			}
			for (unsigned i = 0; i < take; ++i) {
				out->start[entry + i] = cursor;
				out->blocks[entry + i] = blocks;
			}
			out->extents += blocks;
			++out->groups;
			if (group < groups) {
				swapz_u32 reads;
				if (swapz_fit_count(pages, entry + take, entry, blocks, cap,
					1, &reads) != take) return -EUCLEAN;
				out->payload_reads += reads;
			} else {
				++out->payload_reads;
			}
			cursor += blocks;
			entry += take;
		}
	}
	return 0;
}

static int quote_placement(const struct swapz_authority *a,
			   const struct swapz_compressed_page *pages, swapz_u8 count,
			   swapz_u8 compressed, swapz_u8 cap, struct placement *out)
{
	return quote_placement_split(a, pages, count, compressed, cap, 0, out);
}

/* Only ordinary, sidecar-backed, serialized batched placement is certified.
 * Zero-elided records are already outside the input. RAW suffix stays in both
 * alternatives, but never contributes to the compressed N or M. */
static int select_placement(const struct swapz_compressed_page *pages,
			    swapz_u8 count, swapz_u8 cap, struct selection *out)
{
	const struct swapz_authority *a = &authority;
	struct selection result;
	swapz_u8 compressed, raw;
	int err;
	memset(out, 0, sizeof(*out));
	memset(&result, 0, sizeof(result));
	if (!pages || !count || count > SWAPZ_MAX_RECORDS || cap > 3) return -EINVAL;
	if (engine.authority != a || !engine.bulk_enabled || !engine.bulk_scratch || !engine.bulk_txs || !engine.io.write_run ||
	    engine.verify_after_write || !a->reuse_dead_segments ||
	    !a->segment_foreground || !a->segment_mapped_pages || !a->segment_program_counts ||
	    !a->segment_count || a->physical_blocks % SWAPZ_SEGMENT_BLOCKS ||
	    a->segment_count != a->physical_blocks / SWAPZ_SEGMENT_BLOCKS ||
	    a->in_flight || a->batch_pending || a->batch_replaying)
		return -EAGAIN;
	if (!a->next_sequence || count > ~(swapz_u32)0 - a->next_sequence) return -EOVERFLOW;
	err = swapz_validate_batched_pages(&engine, pages, count, &compressed, &raw);
	if (err) return err;
	if (!compressed) return -EINVAL;
	if (a->open_segment < a->segment_count &&
	    (a->gc_allocation ? (a->segment_foreground[a->open_segment] ||
	     a->open_segment != a->gc_destination || a->open_segment == a->gc_forbidden_victim ||
	     a->open_segment == a->gc_forbidden_open) : !a->segment_foreground[a->open_segment]))
		return -EAGAIN;
	if (a->gc_allocation) {
		swapz_u32 remaining = 0, free_blocks;
		if (a->gc_forbidden_victim >= a->segment_count || a->open_segment >= a->segment_count ||
		    a->next_block >= a->physical_blocks || a->next_block / SWAPZ_SEGMENT_BLOCKS != a->open_segment)
			return -EAGAIN;
		for (swapz_u32 i = 0; i < a->logical_pages; ++i) {
			if (a->maps[i].valid && a->maps[i].start_block / SWAPZ_SEGMENT_BLOCKS == a->gc_forbidden_victim) {
				if (a->maps[i].generation == ~(swapz_u32)0) return -EOVERFLOW;
				++remaining;
			}
		}
		free_blocks = SWAPZ_SEGMENT_BLOCKS - a->next_block % SWAPZ_SEGMENT_BLOCKS;
		if (remaining != a->segment_mapped_pages[a->gc_forbidden_victim] || remaining >= free_blocks ||
		    remaining > ~(swapz_u32)0 - a->next_sequence)
			return -EAGAIN;
		result.gc_remaining = remaining; result.gc_free = free_blocks;
		if (swapz_page_list_validate_segment(a, a->gc_forbidden_victim) ||
		    swapz_verify_segment_authoritative_maps(a, a->gc_forbidden_victim,
			~(swapz_u32)0, remaining, 1, "admission_gc_headroom"))
			return -EUCLEAN;
		for (unsigned i = 0; i < count; ++i)
			if (!a->maps[pages[i].logical_page].valid ||
			    a->maps[pages[i].logical_page].start_block / SWAPZ_SEGMENT_BLOCKS != a->gc_forbidden_victim)
				return -EAGAIN;
	}
	err = quote_placement(a, pages, count, compressed, cap, &result.compressed);
	if (!err) err = quote_placement(a, pages, count, 0, cap, &result.raw);
	if (err) return err;
	result.owner = a; result.owner_epoch = fixture_owner_epoch;
	result.count = count; result.candidates = compressed; result.cap = cap;
	result.cursor = a->next_block; result.sequence = a->next_sequence;
	result.open = a->open_segment; result.probe = a->next_segment_probe;
	result.victim = a->gc_forbidden_victim; result.destination = a->gc_destination;
	result.forbidden_open = a->gc_forbidden_open; result.bulk_mode = engine.bulk_enabled;
	result.gc = a->gc_allocation; result.recycle = a->dead_segment_recycle;
	result.recycle_opaque = a->dead_segment_recycle_opaque;
	for (unsigned i = 0; i < count; ++i) {
		result.logical[i] = pages[i].logical_page;
		result.generation[i] = a->maps[pages[i].logical_page].generation;
		result.payload[i] = pages[i].payload; result.length[i] = pages[i].length;
		result.encoding[i] = pages[i].encoding; result.raw_flag[i] = pages[i].raw;
		result.payload_crc[i] = pages[i].payload_crc32c;
		result.crc_valid[i] = pages[i].payload_crc32c_valid;
	}
	result.prefer_compressed = result.compressed.extents - raw < compressed &&
		result.compressed.extents + result.compressed.holes < result.raw.extents + result.raw.holes;
	memcpy(out, &result, sizeof(result));
	return 0;
}

/* Re-evaluate against the ordered owner, including eligibility and all
 * candidate generations. Never use this token to claim or retry a suffix. */
static int selection_current(const struct swapz_compressed_page *pages,
			     swapz_u8 count, swapz_u8 cap, const struct selection *old)
{
	struct selection fresh;
	if (!old->count || old->owner != engine.authority ||
	    old->owner_epoch != fixture_owner_epoch ||
	    count != old->count || cap != old->cap ||
	    select_placement(pages, count, cap, &fresh) ||
	    memcmp(old, &fresh, sizeof(fresh))) return -ESTALE;
	return 0;
}

static int recycle_failure(void *opaque, swapz_u32 segment)
{
	(void)opaque; (void)segment;
	++recycle_calls;
	return -EIO;
}

static int recycle_skip(void *opaque, swapz_u32 segment)
{
	(void)opaque; (void)segment;
	++recycle_calls;
	return -EAGAIN;
}

static int write_run(void *opaque, swapz_u32 start, swapz_u16 blocks,
		     const swapz_u8 *bytes, swapz_u16 *completed)
{
	swapz_u8 done = 0;
	int err = lower_write(opaque, start, blocks, bytes, &done);
	*completed = done;
	return err;
}

static int fill_raw_until(swapz_u32 cursor)
{
	swapz_u32 logical = LOGICAL_PAGES - 1U;
	while (authority.next_block < cursor) {
		struct swapz_tx tx;
		swapz_u8 done;
		CHECK(swapz_stage(&authority, &logical, 1, 1, &tx) == 0);
		CHECK(lower_write(&disk, tx.start_block, 1, padding_raw_page, &done) == 0);
		CHECK(swapz_finish_raw(&authority, &tx, padding_raw_page, done, 0) == 0);
	}
	return 0;
}

static int fixture(swapz_u32 prefix)
{
	CHECK(fixture_owner_epoch != ~(swapz_u64)0);
	++fixture_owner_epoch;
	CHECK(setup() == 0);
	authority.reuse_dead_segments = 1;
	CHECK(swapz_enable_segment_rotation(&authority, padding_segment_roles, SEGMENTS) == 0);
	CHECK(swapz_enable_segment_mapping_counts(&authority, mapped, SEGMENTS) == 0);
	CHECK(swapz_enable_segment_program_counts(&authority, programs, SEGMENTS) == 0);
	CHECK(swapz_enable_segment_page_lists(&authority, first, last, prev, next, SEGMENTS, LOGICAL_PAGES) == 0);
	CHECK(swapz_enable_segment_gc_accounting(&authority, live_bytes, io_cost, min_blocks, SEGMENTS) == 0);
	engine.bulk_enabled = 2; engine.bulk_scratch = padding_run_bytes;
	engine.bulk_txs = padding_run_transactions; engine.io.write_run = write_run;
	memset(padding_raw_page, 0x7a, sizeof(padding_raw_page));
	CHECK(fill_raw_until(prefix) == 0);
	return 0;
}

static void candidates(struct swapz_compressed_page *pages, const swapz_u16 *lengths, unsigned count)
{
	for (unsigned i = 0; i < count; ++i) {
		memset(payloads[i], i + 1, sizeof(payloads[i]));
		pages[i] = (struct swapz_compressed_page){.logical_page = i,
			.payload = payloads[i], .length = lengths[i], .encoding = SWAPZ_ENCODING_LZ4};
	}
}

/* Exact byte snapshots of every bounded fixture sidecar. They are never
 * production tokens and have no dependency on an unbounded map copy. */
#define SIDECARS(X) X(mapped) X(programs) X(first) X(last) X(prev) X(next) \
	X(live_bytes) X(io_cost) X(min_blocks) X(live) X(classes) \
	X(extent_sequence_delta) X(segment_sequence_base) X(padding_segment_roles)
#define SIDECAR_SIZE(array) + sizeof(array)
#define SIDECAR_BYTES (0 SIDECARS(SIDECAR_SIZE))
static void snapshot_sidecars(swapz_u8 *out)
{
#define COPY_SIDECAR(array) memcpy(out, array, sizeof(array)); out += sizeof(array);
	SIDECARS(COPY_SIDECAR)
#undef COPY_SIDECAR
}

/* A successful recycle callback is a RAM fixture receipt, not device I/O. */
static int recycle_success(void *opaque, swapz_u32 segment)
{
	swapz_u32 start = segment * SWAPZ_SEGMENT_BLOCKS;
	(void)opaque;
	++recycle_calls;
	/* The hook must observe the old cursor and prior descriptor witnesses. */
	if (authority.next_block != 255 || authority.open_segment != 0 ||
	    programs[segment] != 1 || extent_sequence_delta[start] != 7 ||
	    segment_sequence_base[segment] != 10)
		return -EUCLEAN;
	return 0;
}

/* Exercise the real claim wrapper on the same state the pure proof sees.
 * Compare complete bounded metadata, exact scan accounting, hook order and
 * descriptor clearing. Legacy callers without mapped counts retain their
 * existing EAGAIN versus EUCLEAN distinction. */
static int shared_dead_segment_proof(void)
{
	enum proof_case {
		VIRGIN, USED_ONLY, PRIOR_ONLY, RECYCLE_SUCCESS, PRIOR_SUCCESS,
		LIVE_PHYSICAL, MAPPED_SIDECAR, LIST_SIDECAR, COST_SIDECAR,
		FALSE_DEAD_MAP, LEGACY_VIRGIN, LEGACY_LIVE, LEGACY_MAP,
		LEGACY_GEOMETRY
	};
	static const struct {
		enum proof_case kind;
		int proof_error, scanned, used, reclaim, claim_error, calls;
	} cases[] = {
		{VIRGIN, 0, 1, 0, 0, 0, 0},
		{USED_ONLY, 0, 1, 1, 1, -EIO, 1},
		{PRIOR_ONLY, 0, 1, 0, 1, -EAGAIN, 1},
		{RECYCLE_SUCCESS, 0, 1, 1, 1, 0, 1},
		{PRIOR_SUCCESS, 0, 1, 0, 1, 0, 1},
		{LIVE_PHYSICAL, -EUCLEAN, 1, 0, 0, -EUCLEAN, 0},
		{MAPPED_SIDECAR, -EUCLEAN, 0, 0, 0, -EUCLEAN, 0},
		{LIST_SIDECAR, -EUCLEAN, 0, 0, 0, -EUCLEAN, 0},
		{COST_SIDECAR, -EUCLEAN, 0, 0, 0, -EUCLEAN, 0},
		{FALSE_DEAD_MAP, -EUCLEAN, 1, 0, 0, -EUCLEAN, 0},
		{LEGACY_VIRGIN, 0, 1, 0, 0, 0, 0},
		{LEGACY_LIVE, -EAGAIN, 1, 0, 0, -EAGAIN, 0},
		{LEGACY_MAP, -EAGAIN, 1, 0, 0, -EAGAIN, 0},
		{LEGACY_GEOMETRY, -EUCLEAN, 1, 0, 0, -EUCLEAN, 0},
	};
	const swapz_u32 segment = 1, start = SWAPZ_SEGMENT_BLOCKS;
	struct swapz_authority snapshot;
	struct swapz_map old_maps[LOGICAL_PAGES];
	swapz_u8 before_sidecars[SIDECAR_BYTES], after_sidecars[SIDECAR_BYTES];

	for (unsigned index = 0; index < sizeof(cases)/sizeof(cases[0]); ++index) {
		struct swapz_dead_segment_proof proof;
		enum proof_case kind = cases[index].kind;
		swapz_u32 writes;
		int error;

		if (kind < LEGACY_VIRGIN) {
			CHECK(fixture(255) == 0);
		} else {
			CHECK(setup() == 0);
			authority.reuse_dead_segments = 1;
			CHECK(!authority.segment_mapped_pages);
		}
		authority.dead_segment_recycle = recycle_failure;
		recycle_calls = 0;
		switch (kind) {
		case USED_ONLY:
			classes[start] = 1;
			break;
		case PRIOR_ONLY:
			programs[segment] = 1;
			authority.dead_segment_recycle = recycle_skip;
			break;
		case RECYCLE_SUCCESS:
			classes[start] = 1;
			/* fall through */
		case PRIOR_SUCCESS:
			programs[segment] = 1;
			extent_sequence_delta[start] = 7;
			segment_sequence_base[segment] = 10;
			authority.dead_segment_recycle = recycle_success;
			break;
		case LIVE_PHYSICAL:
		case LEGACY_LIVE:
			live[start] = 1;
			break;
		case MAPPED_SIDECAR:
			mapped[segment] = 1;
			break;
		case LIST_SIDECAR:
			first[segment] = 0;
			break;
		case COST_SIDECAR:
			live_bytes[segment] = 1;
			break;
		case FALSE_DEAD_MAP:
		case LEGACY_MAP:
		case LEGACY_GEOMETRY:
			maps[0].valid = 1;
			maps[0].raw = 1;
			maps[0].extent_blocks = 1;
			maps[0].start_block = kind == LEGACY_GEOMETRY ? PHYSICAL_BLOCKS : start;
			break;
		default:
			break;
		}
		memcpy(&snapshot, &authority, sizeof(snapshot));
		memcpy(old_maps, maps, sizeof(old_maps));
		snapshot_sidecars(before_sidecars);
		writes = disk.write_calls;
		error = swapz_prove_dead_segment(&authority, segment, &proof);
		CHECK(error == cases[index].proof_error && proof.scanned == cases[index].scanned);
		CHECK(proof.used == cases[index].used && proof.reclaim_required == cases[index].reclaim);
		snapshot_sidecars(after_sidecars);
		CHECK(!memcmp(&snapshot, &authority, sizeof(snapshot)) && !memcmp(old_maps, maps, sizeof(old_maps)));
		CHECK(!memcmp(before_sidecars, after_sidecars, sizeof(before_sidecars)) && !recycle_calls && disk.write_calls == writes);
		error = swapz_claim_dead_segment(&authority, segment, 0);
		CHECK(error == cases[index].claim_error && recycle_calls == (unsigned)cases[index].calls);
		CHECK(authority.alloc_probe_full_scans == snapshot.alloc_probe_full_scans + (unsigned)cases[index].scanned);
		CHECK(!memcmp(old_maps, maps, sizeof(old_maps)) && disk.write_calls == writes);
		if (error) {
			snapshot.alloc_probe_full_scans += cases[index].scanned;
			snapshot_sidecars(after_sidecars);
			CHECK(!memcmp(&snapshot, &authority, sizeof(snapshot)));
			CHECK(!memcmp(before_sidecars, after_sidecars, sizeof(before_sidecars)));
		} else {
			CHECK(authority.open_segment == segment && authority.next_block == start);
			CHECK(authority.recycled_dead_segments == snapshot.recycled_dead_segments + (unsigned)cases[index].used);
			if (kind == RECYCLE_SUCCESS || kind == PRIOR_SUCCESS) {
				CHECK(!classes[start] && !extent_sequence_delta[start] && !segment_sequence_base[segment]);
				CHECK(programs[segment] == 2);
			}
		}
	}
	printf("SHARED_DEAD_SEGMENT_PROOF_PASS cases=%zu\n", sizeof(cases)/sizeof(cases[0]));
	return 0;
}

/* Identical cursor, sequence and map generations are not an owner identity. */
static int stale_owner_refusal(void)
{
	const swapz_u16 lengths[] = {1000, 1000};
	struct swapz_compressed_page pages[2];
	struct selection token, refused;
	struct swapz_authority other;

	CHECK(fixture(1) == 0);
	candidates(pages, lengths, 2);
	CHECK(select_placement(pages, 2, 0, &token) == 0);
	memcpy(&other, &authority, sizeof(other));
	engine.authority = &other;
	CHECK(selection_current(pages, 2, 0, &token) == -ESTALE);
	CHECK(select_placement(pages, 2, 0, &refused) == -EAGAIN && !refused.count);
	engine.authority = &authority;
	CHECK(selection_current(pages, 2, 0, &token) == 0);
	CHECK(fixture(1) == 0);
	CHECK(authority.next_block == token.cursor && authority.next_sequence == token.sequence);
	CHECK(maps[0].generation == token.generation[0] && maps[1].generation == token.generation[1]);
	CHECK(selection_current(pages, 2, 0, &token) == -ESTALE);
	puts("STALE_OWNER_REFUSAL_PASS");
	return 0;
}

/* Offline split selection only: two existing ordered writer calls, never
 * a new production admission policy. No altered greedy fit, format or cap.
 * Equal M and nonincreasing cold payload reads/groups/requests are mandatory;
 * capacity must improve strictly against both baseline and exact RAW quote. */
struct capacity_choice {
	struct placement placement;
	swapz_u8 split;
};

static swapz_u32 capacity(const struct placement *placement)
{
	return placement->extents + placement->holes;
}

static int choose_capacity_split(const struct swapz_compressed_page *pages,
				 const struct selection *baseline,
				 struct capacity_choice *choice)
{
	const struct placement *current = &baseline->compressed;
	unsigned raw = baseline->count - baseline->candidates;
	memset(choice, 0, sizeof(*choice));
	if (baseline->gc || !current->holes || current->extents < raw ||
	    current->extents - raw >= baseline->candidates)
		return 0;
	for (swapz_u8 split = 1; split < baseline->candidates; ++split) {
		struct placement alternative = {0};
		int error = quote_placement_split(&authority, pages, baseline->count,
			baseline->candidates, baseline->cap, split, &alternative);
		/* Unknown alternative does not invalidate the ordinary baseline. */
		if (error || alternative.extents != current->extents ||
		    alternative.payload_reads > current->payload_reads ||
		    alternative.groups > current->groups ||
		    alternative.requests > current->requests ||
		    capacity(&alternative) >= capacity(current) ||
		    capacity(&alternative) >= capacity(&baseline->raw))
			continue;
		if (!choice->split || capacity(&alternative) < capacity(&choice->placement) ||
		    (capacity(&alternative) == capacity(&choice->placement) &&
		     alternative.payload_reads < choice->placement.payload_reads)) {
			choice->placement = alternative;
			choice->split = split;
		}
	}
	return 0;
}

/* The committed prefix is never retried. Requote the suffix after its real
 * predecessor publishes; a changed/unknown quote leaves ordinary ownership
 * of the untouched suffix with the caller. No I/O is performed on refusal. */
static int execute_capacity_split(const struct swapz_compressed_page *pages,
				  const struct selection *baseline,
				  const struct capacity_choice *choice,
				  swapz_u8 *committed)
{
	struct capacity_choice current;
	struct placement suffix = {0};
	swapz_u8 done = 0;
	int error;
	*committed = 0;
	if (!choice->split || selection_current(pages, baseline->count,
		baseline->cap, baseline) || choose_capacity_split(pages, baseline, &current) ||
	    choice->split != current.split ||
	    memcmp(&choice->placement, &current.placement, sizeof(current.placement)))
		return -ESTALE;
	error = swapz_engine_write_window_batched_read_cap(&engine, pages,
		choice->split, &done, baseline->cap);
	*committed = done;
	if (error) return error;
	if (done != choice->split) return -EUCLEAN;
	for (unsigned i = 0; i < done; ++i)
		if (maps[pages[i].logical_page].start_block != choice->placement.start[i] ||
		    maps[pages[i].logical_page].extent_blocks != choice->placement.blocks[i])
			return -EUCLEAN;
	error = quote_placement(&authority, pages + done, baseline->count - done,
		baseline->candidates - done, baseline->cap, &suffix);
	if (error) return error;
	for (unsigned i = done; i < baseline->count; ++i)
		if (suffix.start[i - done] != choice->placement.start[i] ||
		    suffix.blocks[i - done] != choice->placement.blocks[i])
			return -ESTALE;
	done = 0;
	error = swapz_engine_write_window_batched_read_cap(&engine, pages + *committed,
		baseline->count - *committed, &done, baseline->cap);
	*committed += done;
	return error;
}

/* Exact independent bounded geometry oracle. Each legal class and EVERY
 * positive fitting take is enumerated (not just production greedy maxima).
 * Given M <= 64 there is at most one segment edge and at most three holes.
 * State is (ordered prefix, used blocks, holes); the offset is determined by
 * these, including wrap. No allocator eligibility is inferred from this
 * arithmetic bound. DP stores read-block count then group count in 16 bits.
 * Static scratch is fixture-private, serialized, no per-window allocation. */
#define ORACLE_HOLES 4U
#define ORACLE_RADIX 128U
static swapz_u16 oracle_dp[SWAPZ_MAX_RECORDS + 1U][SWAPZ_MAX_RECORDS + 1U][ORACLE_HOLES];
struct oracle_cost {
	unsigned capacity, blocks, reads, groups, same_m_capacity;
};

static void oracle_consider(struct oracle_cost *best, unsigned blocks, unsigned holes,
			    unsigned reads, unsigned groups, unsigned budget)
{
	unsigned cost = blocks + holes;
	if (blocks == budget && cost < best->same_m_capacity)
		best->same_m_capacity = cost;
	if (cost < best->capacity || (cost == best->capacity &&
	    (blocks < best->blocks || (blocks == best->blocks &&
	    (reads < best->reads || (reads == best->reads && groups < best->groups)))))) {
		best->capacity = cost;
		best->blocks = blocks;
		best->reads = reads;
		best->groups = groups;
	}
}

static unsigned oracle_tail(unsigned cursor, unsigned used, unsigned holes, unsigned blocks)
{
	unsigned offset = (cursor + used + holes) % SWAPZ_SEGMENT_BLOCKS;
	return offset + blocks > SWAPZ_SEGMENT_BLOCKS ? SWAPZ_SEGMENT_BLOCKS - offset : 0;
}

/* Direct byte-range geometry, independent of swapz_fit_count. */
static unsigned oracle_record_reads(unsigned end, unsigned length)
{
	return (end - 1U) / SWAPZ_BLOCK_BYTES - (end - length) / SWAPZ_BLOCK_BYTES + 1U;
}

static struct oracle_cost oracle_solve(const struct swapz_compressed_page *pages,
				       unsigned count, unsigned cap, unsigned cursor,
				       unsigned budget)
{
	struct oracle_cost best = {~0U, ~0U, ~0U, ~0U, ~0U};
	memset(oracle_dp, 0xff, (count + 1U) * sizeof(oracle_dp[0]));
	oracle_dp[0][0][0] = 0;
	for (unsigned entry = 0; entry < count; ++entry)
		for (unsigned used = 0; used < budget; ++used)
			for (unsigned holes = 0; holes < ORACLE_HOLES; ++holes) {
				unsigned value = oracle_dp[entry][used][holes];
				if (value == UINT16_MAX) continue;
				for (unsigned blocks = 1; blocks <= 4 && blocks <= budget - used; blocks *= 2) {
					unsigned end = blocks * SWAPZ_BLOCK_BYTES, reads = 0;
					unsigned new_holes = holes + oracle_tail(cursor, used, holes, blocks);
					if (new_holes >= ORACLE_HOLES) continue;
					for (unsigned next_entry = entry; next_entry < count; ++next_entry) {
						unsigned length = pages[next_entry].length, record_reads, score;
						swapz_u16 *destination;
						if (!length || length > end) break;
						record_reads = oracle_record_reads(end, length);
						if (cap && record_reads > cap) break;
						reads += record_reads;
						end -= length;
						score = value + reads * ORACLE_RADIX + 1U;
						destination = &oracle_dp[next_entry + 1U][used + blocks][new_holes];
						if (score < *destination) *destination = (swapz_u16)score;
					}
				}
			}
	for (unsigned used = 1; used <= budget; ++used)
		for (unsigned holes = 0; holes < ORACLE_HOLES; ++holes) {
			unsigned value = oracle_dp[count][used][holes];
			if (value != UINT16_MAX)
				oracle_consider(&best, used, holes, value / ORACLE_RADIX,
					value % ORACLE_RADIX, budget);
		}
	return best;
}

/* Independent exhaustive recursion for tiny windows, used to validate the
 * bounded DP rather than to select real writer plans. No greedy pruning. */
static void oracle_exhaustive(const struct swapz_compressed_page *pages,
			      unsigned count, unsigned cap, unsigned cursor, unsigned budget,
			      unsigned entry, unsigned used, unsigned holes, unsigned reads,
			      unsigned groups, struct oracle_cost *best)
{
	if (entry == count) {
		oracle_consider(best, used, holes, reads, groups, budget);
		return;
	}
	for (unsigned blocks = 1; blocks <= 4 && blocks <= budget - used; blocks *= 2) {
		unsigned end = blocks * SWAPZ_BLOCK_BYTES, local_reads = 0;
		unsigned new_holes = holes + oracle_tail(cursor, used, holes, blocks);
		for (unsigned next_entry = entry; next_entry < count; ++next_entry) {
			unsigned length = pages[next_entry].length, record_reads;
			if (!length || length > end) break;
			record_reads = oracle_record_reads(end, length);
			if (cap && record_reads > cap) break;
			local_reads += record_reads;
			end -= length;
			oracle_exhaustive(pages, count, cap, cursor, budget, next_entry + 1U,
				used + blocks, new_holes, reads + local_reads, groups + 1U, best);
		}
	}
}

struct capacity_totals {
	unsigned cases, oracle_better, same_m_better, oracle_less_m, alternatives, rescues, optimal;
	unsigned baseline_blocks, baseline_holes, oracle_blocks, oracle_holes, chosen_blocks, chosen_holes;
	unsigned baseline_requests, chosen_requests, baseline_payload_reads, chosen_payload_reads;
	unsigned baseline_cold, chosen_cold, baseline_scan, chosen_scan;
	clock_t baseline_quote_ticks, oracle_ticks, selection_ticks;
	clock_t baseline_write_ticks, chosen_write_ticks;
};
static struct capacity_totals matched_totals, tiny_totals, directed_totals;

static int compare_capacity(const struct swapz_compressed_page *pages,
			    const struct selection *baseline, struct capacity_choice *choice,
			    struct capacity_totals *totals, int exhaustive)
{
	const struct placement *current = &baseline->compressed, *chosen;
	unsigned raw = baseline->count - baseline->candidates;
	struct oracle_cost oracle;
	struct selection verified;
	clock_t start;
	CHECK(current->extents >= raw && current->extents <= baseline->count);
	start = clock();
	CHECK(select_placement(pages, baseline->count, baseline->cap, &verified) == 0);
	totals->baseline_quote_ticks += clock() - start;
	CHECK(!memcmp(baseline, &verified, sizeof(verified)));
	start = clock();
	oracle = oracle_solve(pages, baseline->candidates, baseline->cap,
		baseline->cursor, current->extents - raw);
	totals->oracle_ticks += clock() - start;
	if (exhaustive) {
		struct oracle_cost brute = {~0U, ~0U, ~0U, ~0U, ~0U};
		oracle_exhaustive(pages, baseline->candidates, baseline->cap, baseline->cursor,
			current->extents - raw, 0, 0, 0, 0, 0, &brute);
		CHECK(!memcmp(&brute, &oracle, sizeof(oracle)));
	}
	CHECK(oracle.capacity + raw <= capacity(current));
	CHECK(oracle.same_m_capacity + raw <= capacity(current));
	start = clock();
	CHECK(choose_capacity_split(pages, baseline, choice) == 0);
	totals->selection_ticks += clock() - start;
	chosen = choice->split ? &choice->placement : current;
	CHECK(oracle.capacity + raw <= capacity(chosen));
	CHECK(oracle.same_m_capacity + raw <= capacity(chosen));
	++totals->cases;
	totals->oracle_better += oracle.capacity + raw < capacity(current);
	totals->same_m_better += oracle.same_m_capacity + raw < capacity(current);
	totals->oracle_less_m += oracle.blocks + raw < current->extents;
	totals->alternatives += !!choice->split;
	totals->rescues += choice->split && !baseline->prefer_compressed;
	totals->optimal += capacity(chosen) == oracle.capacity + raw;
	totals->baseline_blocks += current->extents;
	totals->baseline_holes += current->holes;
	totals->oracle_blocks += oracle.blocks + raw;
	totals->oracle_holes += oracle.capacity - oracle.blocks;
	totals->chosen_blocks += chosen->extents;
	totals->chosen_holes += chosen->holes;
	totals->baseline_requests += current->requests;
	totals->chosen_requests += chosen->requests;
	totals->baseline_payload_reads += current->payload_reads;
	totals->chosen_payload_reads += chosen->payload_reads;
	return 0;
}

static void print_capacity(const char *name, const struct capacity_totals *t)
{
	printf("CAPACITY %s cases=%u oracle_better=%u same_m_better=%u oracle_less_m=%u alternatives=%u rescues=%u optimal=%u "
	       "baseline_M=%u baseline_tail=%u oracle_M=%u oracle_tail=%u chosen_M=%u chosen_tail=%u "
	       "baseline_requests=%u chosen_requests=%u baseline_payload_reads=%u chosen_payload_reads=%u "
	       "baseline_cold=%u chosen_cold=%u baseline_scan=%u chosen_scan=%u baseline_quote_cpu_s=%.6f oracle_cpu_s=%.6f selection_cpu_s=%.6f baseline_write_cpu_s=%.6f chosen_write_cpu_s=%.6f\n",
	       name, t->cases, t->oracle_better, t->same_m_better, t->oracle_less_m, t->alternatives,
	       t->rescues, t->optimal, t->baseline_blocks, t->baseline_holes, t->oracle_blocks, t->oracle_holes,
	       t->chosen_blocks, t->chosen_holes, t->baseline_requests, t->chosen_requests,
	       t->baseline_payload_reads, t->chosen_payload_reads, t->baseline_cold, t->chosen_cold,
	       t->baseline_scan, t->chosen_scan, (double)t->baseline_quote_ticks / CLOCKS_PER_SEC,
	       (double)t->oracle_ticks / CLOCKS_PER_SEC, (double)t->selection_ticks / CLOCKS_PER_SEC,
	       (double)t->baseline_write_ticks / CLOCKS_PER_SEC, (double)t->chosen_write_ticks / CLOCKS_PER_SEC);
}

/* Measure actual lower block counts; the synthetic payloads authenticate
 * exactly, but are not claimed to be decodable compressed originals. */
static int measure_payload_reads(const struct swapz_compressed_page *pages, unsigned count,
				 unsigned cap, unsigned *cold, unsigned *scan)
{
	swapz_u8 bytes[SWAPZ_MAX_COMPRESSED];
	engine.max_read_blocks_per_record = cap;
	for (unsigned mode = 0; mode < 2; ++mode) {
		unsigned before = disk.read_blocks;
		swapz_engine_invalidate_read_cache(&engine);
		for (unsigned index = 0; index < count; ++index) {
			swapz_u16 length;
			if (!mode) swapz_engine_invalidate_read_cache(&engine);
			CHECK(!pages[index].raw);
			CHECK(swapz_engine_read_page(&engine, pages[index].logical_page,
				bytes, sizeof(bytes), &length) == 0);
			CHECK(length == pages[index].length && !memcmp(bytes, pages[index].payload, length));
		}
		if (!mode) *cold += disk.read_blocks - before;
		else *scan += disk.read_blocks - before;
	}
	return 0;
}

static int match_alternative(const struct swapz_compressed_page *pages, unsigned count,
			     unsigned cap, unsigned prefix, struct capacity_totals *totals,
			     const struct capacity_choice *expected)
{
	struct selection baseline;
	struct capacity_choice choice;
	swapz_u8 done;
	unsigned blocks, requests;
	unsigned long long holes;
	clock_t start;
	CHECK(fixture(prefix) == 0);
	CHECK(select_placement(pages, count, cap, &baseline) == 0);
	CHECK(choose_capacity_split(pages, &baseline, &choice) == 0);
	CHECK(choice.split == expected->split && choice.split);
	CHECK(!memcmp(&choice.placement, &expected->placement, sizeof(choice.placement)));
	blocks = disk.write_blocks; requests = disk.write_calls; holes = authority.alignment_hole_blocks_foreground;
	start = clock();
	CHECK(execute_capacity_split(pages, &baseline, &choice, &done) == 0 && done == count);
	totals->chosen_write_ticks += clock() - start;
	CHECK(disk.write_blocks - blocks == choice.placement.extents && disk.write_calls - requests == choice.placement.requests);
	CHECK(authority.alignment_hole_blocks_foreground - holes == choice.placement.holes);
	for (unsigned index = 0; index < count; ++index)
		CHECK(maps[pages[index].logical_page].valid && maps[pages[index].logical_page].start_block == choice.placement.start[index] &&
			maps[pages[index].logical_page].extent_blocks == choice.placement.blocks[index]);
	CHECK(measure_payload_reads(pages, count, cap, &totals->chosen_cold, &totals->chosen_scan) == 0);
	return 0;
}

static int matched(const swapz_u16 *lengths, swapz_u8 count, swapz_u8 cap,
		   swapz_u32 prefix, unsigned *strict, unsigned *neutral, unsigned *tail)
{
	struct swapz_compressed_page pages[SWAPZ_MAX_RECORDS];
	struct selection token;
	struct capacity_choice choice;
	struct swapz_authority snapshot;
	struct swapz_map old_maps[LOGICAL_PAGES];
	swapz_u8 before_sidecars[SIDECAR_BYTES], after_sidecars[SIDECAR_BYTES];
	swapz_u32 before_writes;
	CHECK(fixture(prefix) == 0);
	candidates(pages, lengths, count);
	memcpy(&snapshot, &authority, sizeof(snapshot));
	memcpy(old_maps, maps, sizeof(old_maps));
	snapshot_sidecars(before_sidecars); before_writes = disk.write_calls;
	CHECK(select_placement(pages, count, cap, &token) == 0);
	CHECK(selection_current(pages, count, cap, &token) == 0);
	CHECK(compare_capacity(pages, &token, &choice, &matched_totals, 0) == 0);
	CHECK(!memcmp(&snapshot, &authority, sizeof(snapshot)) && !memcmp(old_maps, maps, sizeof(old_maps)));
	snapshot_sidecars(after_sidecars);
	CHECK(!memcmp(before_sidecars, after_sidecars, sizeof(before_sidecars)) && before_writes == disk.write_calls);
	for (unsigned raw = 0; raw < 2; ++raw) {
		const struct placement *expected = raw ? &token.raw : &token.compressed;
		swapz_u8 done;
		swapz_u32 writes, requests;
		unsigned long long holes;
		clock_t start;
		if (raw) {
			CHECK(fixture(prefix) == 0);
			for (unsigned i = 0; i < count; ++i) {
				pages[i].raw = 1; pages[i].length = SWAPZ_BLOCK_BYTES;
				pages[i].payload = padding_raw_page;
			}
		}
		writes = disk.write_blocks; requests = disk.write_calls; holes = authority.alignment_hole_blocks_foreground;
		start = clock();
		CHECK(swapz_engine_write_window_batched_read_cap(&engine, pages, count, &done, cap) == 0 && done == count);
		if (!raw && choice.split) matched_totals.baseline_write_ticks += clock() - start;
		CHECK(disk.write_blocks - writes == expected->extents);
		CHECK(disk.write_calls - requests == expected->requests);
		CHECK(authority.alignment_hole_blocks_foreground - holes == expected->holes);
		for (unsigned i = 0; i < count; ++i)
			CHECK(maps[i].valid && maps[i].start_block == expected->start[i] && maps[i].extent_blocks == expected->blocks[i]);
		if (!raw) {
			CHECK(selection_current(pages, count, cap, &token) == -ESTALE);
			if (choice.split)
				CHECK(measure_payload_reads(pages, count, cap, &matched_totals.baseline_cold,
					&matched_totals.baseline_scan) == 0);
		}
	}
	if (choice.split) {
		candidates(pages, lengths, count);
		CHECK(match_alternative(pages, count, cap, prefix, &matched_totals, &choice) == 0);
	}
	if (token.prefer_compressed) ++*strict;
	else if (token.compressed.extents == count) ++*neutral;
	else ++*tail;
	return 0;
}

static int rotation_faults(void)
{
	const swapz_u8 cap = 0, count = 3;
	const swapz_u16 lengths[] = {2500,2500,2500};
	struct swapz_compressed_page pages[3];
	struct selection token;
	struct swapz_tx tx;
	swapz_u32 logical = LOGICAL_PAGES - 1U;
	swapz_u8 done;
	CHECK(fixture(255) == 0);
	candidates(pages, lengths, 3);
	CHECK(select_placement(pages, 3, 0, &token) == 0 && !token.prefer_compressed);
	CHECK(token.compressed.extents == 2 && token.compressed.holes == 1 && token.raw.extents == 3);
	/* Install a prior-claim witness in the real next destination. No hook
	 * is invoked by the quote, even when it could predict the geometry. */
	programs[1] = 1;
	authority.dead_segment_recycle = recycle_failure;
	recycle_calls = 0;
	CHECK(selection_current(pages, count, cap, &token) == -ESTALE && !recycle_calls);
	CHECK(select_placement(pages, 3, 0, &token) == -EAGAIN && !token.count && !recycle_calls);
	CHECK(swapz_engine_write_window_batched(&engine, pages, 3, &done) == -EIO && !done);
	CHECK(recycle_calls == 1 && authority.next_block == 255 && !authority.in_flight && !authority.batch_pending);
	CHECK(!maps[0].valid && !maps[1].valid && !maps[2].valid);
	authority.dead_segment_recycle = NULL;
	CHECK(select_placement(pages, 3, 0, &token) == 0);
	/* Abandoned reservation consumes the tail and invalidates the token. */
	CHECK(swapz_stage(&authority, &logical, 1, 1, &tx) == 0);
	CHECK(swapz_abort(&authority, &tx) == 0);
	CHECK(selection_current(pages, count, cap, &token) == -ESTALE && authority.abandoned_blocks == 1);
	CHECK(select_placement(pages, 3, 0, &token) == 0 && token.prefer_compressed);
	/* Real generation mutation invalidates even when the cursor stays put. */
	CHECK(swapz_discard_page(&authority, 0) == 0);
	CHECK(selection_current(pages, count, cap, &token) == -ESTALE);
	return 0;
}

static int recycle_skip_and_overwrite(void)
{
	const swapz_u16 lengths[] = {2500,2500,2500};
	struct swapz_compressed_page pages[3];
	struct selection token;
	swapz_u8 done;
	CHECK(fixture(255) == 0);
	candidates(pages, lengths, 3);
	programs[1] = 1;
	authority.dead_segment_recycle = recycle_skip;
	recycle_calls = 0;
	CHECK(select_placement(pages, 3, 0, &token) == -EAGAIN && !recycle_calls);
	CHECK(swapz_engine_write_window_batched(&engine, pages, 3, &done) == 0 && done == 3);
	CHECK(recycle_calls == 1 && maps[0].start_block == 512);
	/* A prefix overwriting a live page may change the future dead-segment
	 * scan. Do not assume eligibility from the pre-publication view. */
	CHECK(fixture(255) == 0);
	candidates(pages, (const swapz_u16[]){3500,3500}, 2);
	pages[0].logical_page = LOGICAL_PAGES - 1U;
	CHECK(select_placement(pages, 2, 0, &token) == -EAGAIN && !token.count);
	CHECK(swapz_engine_write_window_batched(&engine, pages, 2, &done) == 0 && done == 2);
	return 0;
}

static int fence_failure(void *opaque)
{
	unsigned *calls = opaque;
	++*calls;
	return -EIO;
}

static int mixed_zero_and_fua(void)
{
	const swapz_u16 lengths[] = {1000, 1000};
	struct swapz_compressed_page pages[3];
	struct selection token;
	struct swapz_io_run run = {.bytes = padding_run_bytes, .txs = padding_run_transactions};
	swapz_u8 prepared, published;
	swapz_u16 written;
	unsigned long long holes;
	unsigned fence_calls = 0;
	CHECK(fixture(254) == 0);
	candidates(pages, lengths, 2);
	pages[2] = (struct swapz_compressed_page){.logical_page = 2, .raw = 1,
		.payload = padding_raw_page, .length = SWAPZ_BLOCK_BYTES};
	CHECK(swapz_discard_page(&authority, 3) == 0);
	CHECK(select_placement(pages, 3, 0, &token) == 0 && token.prefer_compressed);
	CHECK(token.candidates == 2 && token.compressed.extents == 2 && token.raw.extents == 3);
	CHECK(selection_current(pages, 3, 1, &token) == -ESTALE);
	CHECK(selection_current(pages, 2, 0, &token) == -ESTALE);
	pages[0].payload_crc32c_valid = 1;
	CHECK(selection_current(pages, 3, 0, &token) == -ESTALE);
	pages[0].payload_crc32c_valid = 0;
	CHECK(selection_current(pages, 3, 0, &token) == 0);
	holes = authority.alignment_hole_blocks_foreground;
	CHECK(swapz_engine_prepare_batched_run(&engine, pages, 3, &run, &prepared, 0) == 0 && prepared == 3);
	CHECK(selection_current(pages, 3, 0, &token) == -ESTALE);
	CHECK(!maps[0].valid && !maps[1].valid && !maps[2].valid && !maps[3].valid);
	CHECK(write_run(&disk, run.start_block, run.blocks, run.bytes, &written) == 0);
	/* Synchronous portable failure boundary, not detached FUA: a failed
	 * required fence must become an error before publication. */
	CHECK(swapz_write_flush_before_publish(0, 1, fence_failure, &fence_calls) == -EIO);
	CHECK(fence_calls == 1 && !maps[0].valid && !maps[1].valid && !maps[2].valid);
	CHECK(swapz_engine_complete_batched_run(&engine, &run, written, -EIO, &published) == -EIO);
	CHECK(!published && !maps[0].valid && !maps[1].valid && !maps[2].valid);
	CHECK(authority.abandoned_blocks == 2 && authority.next_block == 256 &&
		authority.alignment_hole_blocks_foreground == holes);
	CHECK(select_placement(pages, 3, 0, &token) == 0 && token.prefer_compressed);
	CHECK(swapz_engine_write_window_batched(&engine, pages, 3, &published) == 0 && published == 3);
	CHECK(maps[0].generation == 1 && maps[1].generation == 1 && maps[2].raw && !maps[3].valid);
	return 0;
}

static int prefix_recycle_retry(void)
{
	const swapz_u16 lengths[] = {3500, 3500};
	struct swapz_compressed_page pages[2];
	struct selection token;
	swapz_u8 done;
	CHECK(fixture(255) == 0);
	candidates(pages, lengths, 2);
	programs[1] = 1;
	authority.dead_segment_recycle = recycle_failure;
	recycle_calls = 0;
	CHECK(select_placement(pages, 2, 0, &token) == -EAGAIN && !token.count && !recycle_calls);
	CHECK(swapz_engine_write_window_batched(&engine, pages, 2, &done) == -EIO && done == 1);
	CHECK(maps[0].valid && maps[0].generation == 1 && !maps[1].valid && recycle_calls == 1);
	authority.dead_segment_recycle = NULL;
	CHECK(select_placement(pages + 1, 1, 0, &token) == 0 && !token.prefer_compressed);
	CHECK(swapz_engine_write_window_batched(&engine, pages + 1, 1, &done) == 0 && done == 1);
	CHECK(maps[0].generation == 1 && maps[1].generation == 1 && maps[1].start_block == 256);
	return 0;
}

static int gc_headroom_and_retry(void)
{
	const swapz_u16 lengths[] = {1000, 1000};
	struct swapz_compressed_page pages[2];
	struct selection token;
	struct swapz_tx tx;
	swapz_u32 logical = LOGICAL_PAGES - 1U, dest;
	swapz_u8 done;
	CHECK(fixture(0) == 0);
	candidates(pages, lengths, 2);
	CHECK(swapz_engine_write_window_batched(&engine, pages, 2, &done) == 0 && done == 2);
	CHECK(fill_raw_until(257) == 0);
	CHECK(swapz_gc_begin_rotation(&authority, 0) == 0);
	dest = authority.gc_destination;
	for (unsigned i = 0; i < 253; ++i) {
		CHECK(swapz_stage(&authority, &logical, 1, 1, &tx) == 0);
		CHECK(swapz_abort(&authority, &tx) == 0);
	}
	CHECK(mapped[0] == 2 && authority.next_block == dest * SWAPZ_SEGMENT_BLOCKS + 253);
	CHECK(select_placement(pages, 2, 0, &token) == 0 && token.prefer_compressed);
	disk.fail_write_on_call = disk.write_calls + 1;
	CHECK(swapz_engine_write_window_batched(&engine, pages, 2, &done) == -EIO && !done);
	CHECK(maps[0].generation == 1 && maps[1].generation == 1 && authority.abandoned_blocks == 254);
	CHECK(selection_current(pages, 2, 0, &token) == -ESTALE);
	CHECK(select_placement(pages, 2, 0, &token) == -EAGAIN && !token.count);
	/* UNKNOWN is not a new admission or an instruction to fail ordinary GC.
	 * Existing compressed relocation can still make real foreground room. */
	disk.fail_write_on_call = 0;
	CHECK(swapz_engine_write_window_batched(&engine, pages, 2, &done) == 0 && done == 2);
	CHECK(swapz_gc_commit_rotation(&authority, 0) == 0);
	CHECK(!authority.gc_allocation && authority.next_block == (dest + 1U) * SWAPZ_SEGMENT_BLOCKS - 1U);
	CHECK(maps[0].generation == 2 && maps[1].generation == 2);
	return 0;
}

static int corrupt_or_changed_eligibility(void)
{
	const swapz_u16 lengths[] = {2500,2500,2500};
	struct swapz_compressed_page pages[3];
	struct selection token;
	CHECK(fixture(255) == 0);
	candidates(pages, lengths, 3);
	CHECK(select_placement(pages, 3, 0, &token) == 0);
	padding_segment_roles[1] = 0;
	CHECK(selection_current(pages, 3, 0, &token) == -ESTALE);
	CHECK(select_placement(pages, 3, 0, &token) == 0 && token.compressed.start[0] == 512);
	padding_segment_roles[1] = 1;
	/* False-dead sidecar: retain a valid primary map in segment 1 while
	 * all its sidecars still claim empty. Quote must fail closed. */
	maps[4] = maps[LOGICAL_PAGES - 1U];
	maps[4].start_block = 256;
	CHECK(select_placement(pages, 3, 0, &token) == -EUCLEAN && !token.count);
	return 0;
}

static int enospc_gc_suffix_retry(void)
{
	const swapz_u16 lengths[] = {3500, 3500};
	struct swapz_compressed_page pages[2], survivor;
	struct selection token;
	swapz_u8 done;
	swapz_u32 foreground = 0;
	CHECK(fixture(0) == 0);
	for (swapz_u32 segment = 0; segment < SEGMENTS && padding_segment_roles[segment]; ++segment)
		++foreground;
	CHECK(foreground > 1 && foreground + 2U <= SEGMENTS);
	/* Keep one independent authoritative RAW mapping in each foreground
	 * segment so the dead-segment picker really has no eligible target. */
	for (swapz_u32 segment = 0; segment < foreground; ++segment) {
		swapz_u32 logical = 16U + segment;
		unsigned limit = segment + 1U == foreground ? SWAPZ_SEGMENT_BLOCKS - 1U : SWAPZ_SEGMENT_BLOCKS;
		for (unsigned block = 0; block < limit; ++block) {
			struct swapz_tx tx;
			CHECK(swapz_stage(&authority, &logical, 1, 1, &tx) == 0);
			CHECK(tx.start_block == segment * SWAPZ_SEGMENT_BLOCKS + block);
			CHECK(lower_write(&disk, tx.start_block, 1, padding_raw_page, &done) == 0);
			CHECK(swapz_finish_raw(&authority, &tx, padding_raw_page, done, 0) == 0);
		}
	}
	candidates(pages, lengths, 2);
	CHECK(select_placement(pages, 2, 0, &token) == -ENOSPC && !token.count);
	CHECK(swapz_engine_write_window_batched(&engine, pages, 2, &done) == -ENOSPC && done == 1);
	CHECK(maps[0].valid && maps[0].generation == 1 && !maps[1].valid);
	CHECK(swapz_gc_begin_rotation(&authority, 0) == 0);
	survivor = (struct swapz_compressed_page){.logical_page = 16, .raw = 1,
		.payload = padding_raw_page, .length = SWAPZ_BLOCK_BYTES};
	CHECK(swapz_engine_write_window_batched(&engine, &survivor, 1, &done) == 0 && done == 1);
	CHECK(swapz_gc_commit_rotation(&authority, 0) == 0);
	CHECK(select_placement(pages + 1, 1, 0, &token) == 0 && !token.prefer_compressed);
	CHECK(swapz_engine_write_window_batched(&engine, pages + 1, 1, &done) == 0 && done == 1);
	CHECK(maps[0].generation == 1 && maps[1].generation == 1 && maps[16].raw);
	return 0;
}

static int invalid_input_and_wrap_recycle(void)
{
	const swapz_u16 lengths[] = {2500, 2500, 2500};
	struct swapz_compressed_page pages[3];
	struct selection token;
	swapz_u8 done;
	swapz_u32 cursor, foreground = 0;
	CHECK(fixture(0) == 0);
	candidates(pages, lengths, 3);
	CHECK(select_placement(pages, 3, 0, &token) == 0);
	engine.bulk_enabled = 1;
	CHECK(selection_current(pages, 3, 0, &token) == -ESTALE);
	engine.bulk_enabled = 2;
	engine.verify_after_write = 1;
	CHECK(select_placement(pages, 3, 0, &token) == -EAGAIN && !token.count);
	engine.verify_after_write = 0;
	pages[1].logical_page = 0;
	CHECK(select_placement(pages, 3, 0, &token) == -EEXIST && !token.count);
	pages[1].logical_page = 1;
	maps[1].generation = ~(swapz_u32)0;
	CHECK(select_placement(pages, 3, 0, &token) == -EOVERFLOW && !token.count);
	maps[1].generation = 0;
	authority.next_sequence = ~(swapz_u32)0;
	CHECK(select_placement(pages, 3, 0, &token) == -EOVERFLOW && !token.count);
	for (swapz_u32 segment = 0; segment < SEGMENTS && padding_segment_roles[segment]; ++segment)
		++foreground;
	CHECK(foreground > 1);
	cursor = foreground * SWAPZ_SEGMENT_BLOCKS - 1U;
	CHECK(fixture(cursor) == 0 && programs[0] && !mapped[0]);
	authority.dead_segment_recycle = recycle_failure;
	recycle_calls = 0;
	CHECK(select_placement(pages, 3, 0, &token) == -EAGAIN && !recycle_calls);
	CHECK(swapz_engine_write_window_batched(&engine, pages, 3, &done) == -EIO && !done);
	CHECK(recycle_calls == 1 && authority.next_block == cursor && !maps[0].valid);
	authority.dead_segment_recycle = NULL;
	CHECK(select_placement(pages, 3, 0, &token) == 0 && token.compressed.start[0] == 0);
	CHECK(swapz_engine_write_window_batched(&engine, pages, 3, &done) == 0 && done == 3);
	CHECK(maps[0].start_block == 0 && authority.recycled_dead_segments);
	return 0;
}

/* All 1..5-record ordered tuples over four length cliffs, four read caps,
 * and six allocator positions. The exact allocator is unchanged throughout
 * each group; compare the independent bounded oracle against enumeration. */
static int tiny_capacity_oracle(void)
{
	static const swapz_u16 lengths[] = {1,1000,2500,3568};
	static const swapz_u32 prefixes[] = {0,251,252,253,254,255};
	struct swapz_compressed_page pages[5];
	struct selection baseline;
	struct capacity_choice choice;
	for (unsigned p = 0; p < sizeof(prefixes)/sizeof(prefixes[0]); ++p) {
		CHECK(fixture(prefixes[p]) == 0);
		for (unsigned count = 1, combinations = 4; count <= 5; ++count, combinations *= 4)
			for (unsigned value = 0; value < combinations; ++value) {
				unsigned digits = value;
				for (unsigned index = 0; index < count; ++index) {
					pages[index] = (struct swapz_compressed_page){.logical_page = index,
						.payload = payloads[index], .length = lengths[digits % 4], .encoding = SWAPZ_ENCODING_LZ4};
					digits /= 4;
				}
				for (swapz_u8 cap = 0; cap <= 3; ++cap) {
					CHECK(select_placement(pages, count, cap, &baseline) == 0);
					CHECK(compare_capacity(pages, &baseline, &choice, &tiny_totals, 1) == 0);
				}
			}
	}
	CHECK(tiny_totals.cases == 32736);
	print_capacity("tiny", &tiny_totals);
	return 0;
}

/* Adversarial same-M ordered split witnesses found by bounded search.
 * Include the lower-error boundary, stale token, callback uncertainty and
 * unchanged ordinary GC headroom (existing directed tests remain mandatory). */
static int capacity_split_cases(void)
{
	static const struct {
		swapz_u16 lengths[16];
		swapz_u8 count, cap;
		swapz_u32 cursor;
	} cases[] = {
		{{3238,2429,2393,1374,370,3472,724,454,2188,279,2421,2164,619,1902,1447,1689},16,2,251},
		{{1404,1189,3025,2335,1296,2871,2399,3203,2900,1267,3361},11,0,253},
		{{1740,3017,2033,759,3237,3115,3472,1243,2233,1951,405,2456,1811,2641,999,2503},16,2,248},
		{{2980,2688,1621,2075,712,3288,1208,2263,378,2151,424,332,3476,797,1666,635},16,2,251},
		{{505,2499,3515,1307,847,3521,1430,2038,1045,2290,633,1264,105,3519},14,3,253},
	};
	struct swapz_compressed_page pages[SWAPZ_MAX_RECORDS];
	struct selection baseline;
	struct capacity_choice choice;
	swapz_u8 done;
	unsigned first_selected = 0;
	for (unsigned index = 0; index < sizeof(cases)/sizeof(cases[0]); ++index) {
		const unsigned count = cases[index].count, cap = cases[index].cap, cursor = cases[index].cursor;
		unsigned before_blocks, before_requests;
		unsigned long long before_holes;
		clock_t start;
		CHECK(fixture(cursor) == 0);
		candidates(pages, cases[index].lengths, count);
		CHECK(select_placement(pages, count, cap, &baseline) == 0);
		CHECK(compare_capacity(pages, &baseline, &choice, &directed_totals, 0) == 0);
		if (!choice.split) continue;
		if (!first_selected) first_selected = index + 1U;
		before_blocks = disk.write_blocks; before_requests = disk.write_calls;
		before_holes = authority.alignment_hole_blocks_foreground;
		start = clock();
		CHECK(swapz_engine_write_window_batched_read_cap(&engine, pages, count, &done, cap) == 0 && done == count);
		directed_totals.baseline_write_ticks += clock() - start;
		CHECK(disk.write_blocks - before_blocks == baseline.compressed.extents);
		CHECK(disk.write_calls - before_requests == baseline.compressed.requests);
		CHECK(authority.alignment_hole_blocks_foreground - before_holes == baseline.compressed.holes);
		CHECK(measure_payload_reads(pages, count, cap, &directed_totals.baseline_cold, &directed_totals.baseline_scan) == 0);
		CHECK(match_alternative(pages, count, cap, cursor, &directed_totals, &choice) == 0);
		printf("CAPACITY_WITNESS case=%u count=%u cap=%u cursor=%u split=%u M=%u C_before=%u C_after=%u\n",
			index, count, cap, cursor, choice.split, choice.placement.extents, capacity(&baseline.compressed), capacity(&choice.placement));
	}
	CHECK(first_selected);
	{
		unsigned index = first_selected - 1U;
		unsigned count = cases[index].count, cap = cases[index].cap, cursor = cases[index].cursor;
		unsigned writes;
		CHECK(fixture(cursor) == 0);
		candidates(pages, cases[index].lengths, count);
		CHECK(select_placement(pages, count, cap, &baseline) == 0);
		CHECK(choose_capacity_split(pages, &baseline, &choice) == 0 && choice.split);
		/* A generation change without cursor movement must refuse before I/O. */
		writes = disk.write_calls;
		CHECK(swapz_discard_page(&authority, pages[0].logical_page) == 0);
		CHECK(execute_capacity_split(pages, &baseline, &choice, &done) == -ESTALE && !done);
		CHECK(disk.write_calls == writes);
		CHECK(fixture(cursor) == 0);
		CHECK(select_placement(pages, count, cap, &baseline) == 0);
		CHECK(choose_capacity_split(pages, &baseline, &choice) == 0 && choice.split);
		/* An installed hook is required if the rotation target has a prior
		 * claim. Revalidation refuses without invoking it. */
		programs[1] = 1;
		authority.dead_segment_recycle = recycle_failure; recycle_calls = 0;
		CHECK(execute_capacity_split(pages, &baseline, &choice, &done) == -ESTALE && !done && !recycle_calls);
		CHECK(fixture(cursor) == 0);
		CHECK(select_placement(pages, count, cap, &baseline) == 0);
		CHECK(choose_capacity_split(pages, &baseline, &choice) == 0 && choice.split);
		disk.fail_write_on_call = disk.write_calls + 2U;
		CHECK(execute_capacity_split(pages, &baseline, &choice, &done) == -EIO && done == choice.split);
		for (unsigned i = 0; i < done; ++i)
			CHECK(maps[i].valid && maps[i].generation == 1 && maps[i].start_block == choice.placement.start[i]);
		for (unsigned i = done; i < count; ++i) CHECK(!maps[i].valid);
		CHECK(!authority.in_flight && !authority.batch_pending);
		/* The abandoned reservation invalidates the old geometry. Retry
		 * only the untouched suffix with the ordinary writer. */
		disk.fail_write_on_call = 0;
		{
			swapz_u8 retried = 0;
			CHECK(swapz_engine_write_window_batched_read_cap(&engine, pages + done, count - done, &retried, cap) == 0);
			CHECK(retried == count - done);
		}
		for (unsigned i = 0; i < count; ++i) CHECK(maps[i].valid && maps[i].generation == 1);
	}
	print_capacity("directed", &directed_totals);
	puts("CAPACITY_SPLIT_FAULTS_PASS stale_generation callback_refusal committed_prefix_EIO suffix_only_retry");
	return 0;
}

/* Allow the separately compiled real-byte corpus to reuse the private
 * fixture without rewriting the existing online-packing main macro. */
#ifndef SWAPZ_ALLOCATOR_ADMISSION_ENTRY
#define SWAPZ_ALLOCATOR_ADMISSION_ENTRY main
#endif
int SWAPZ_ALLOCATOR_ADMISSION_ENTRY(void)
{
	static const swapz_u16 palette[] = {1,64,256,512,900,1024,1500,1800,2000,2500,3000,3276,3277,3400,3500,3568};
	static const swapz_u32 prefixes[] = {0,1,252,253,254,255,256};
	unsigned strict = 0, neutral = 0, tail = 0;
	uint32_t seed = 0x143c0ffeU;
	disk.storage = calloc(PHYSICAL_BLOCKS, SWAPZ_BLOCK_BYTES);
	CHECK(disk.storage);
	CHECK(shared_dead_segment_proof() == 0);
	CHECK(stale_owner_refusal() == 0);
	CHECK(rotation_faults() == 0);
	CHECK(prefix_recycle_retry() == 0);
	CHECK(recycle_skip_and_overwrite() == 0);
	CHECK(mixed_zero_and_fua() == 0);
	CHECK(gc_headroom_and_retry() == 0);
	CHECK(corrupt_or_changed_eligibility() == 0);
	CHECK(enospc_gc_suffix_retry() == 0);
	CHECK(invalid_input_and_wrap_recycle() == 0);
	CHECK(tiny_capacity_oracle() == 0);
	CHECK(capacity_split_cases() == 0);
	puts("allocator faults PASS: recycle EIO/EAGAIN, real wrap, ENOSPC/GC suffix retry, overwrite uncertainty, mixed/zero, FUA fault, GC headroom, stale and invalid input");
	/* Wrap to the already-written, now dead first foreground segment. */
	CHECK(matched((const swapz_u16[]){2500,2500,2500}, 3, 0,
		6U * SWAPZ_SEGMENT_BLOCKS - 1U, &strict, &neutral, &tail) == 0);
	for (unsigned batch = 0; batch < 128; ++batch) {
		swapz_u16 lengths[16];
		seed ^= seed << 13; seed ^= seed >> 17; seed ^= seed << 5;
		swapz_u8 count = 1 + seed % 16;
		for (unsigned i = 0; i < count; ++i) {
			seed ^= seed << 13; seed ^= seed >> 17; seed ^= seed << 5;
			lengths[i] = palette[seed % 16];
		}
		for (swapz_u8 cap = 0; cap <= 3; ++cap)
			for (unsigned p = 0; p < sizeof(prefixes)/sizeof(prefixes[0]); ++p)
				CHECK(matched(lengths, count, cap, prefixes[p], &strict, &neutral, &tail) == 0);
	}
	print_capacity("matched", &matched_totals);
	printf("CAPACITY_SCRATCH oracle_dp_bytes=%zu choice_bytes=%zu selection_bytes=%zu retained_raw_bytes_new=0\n", sizeof(oracle_dp), sizeof(struct capacity_choice), sizeof(struct selection));
	free(disk.storage);
	printf("ALLOCATOR_ADMISSION_PASS cases=%u strict=%u neutral=%u tail_erased=%u\n", strict+neutral+tail, strict, neutral, tail);
	return 0;
}
