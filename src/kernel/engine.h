/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef SWAPZ_EXTENT_ENGINE_H
#define SWAPZ_EXTENT_ENGINE_H
#include "authority.h"
#define SWAPZ_BULK_BLOCKS 64U
#define SWAPZ_READ_METADATA_CACHE_ENTRIES 512U
#define SWAPZ_READ_METADATA_CACHE_WAYS 4U
#define SWAPZ_READ_METADATA_CACHE_CHOICES 2U
#define SWAPZ_READ_METADATA_CACHE_SETS \
	(SWAPZ_READ_METADATA_CACHE_ENTRIES / SWAPZ_READ_METADATA_CACHE_WAYS)
#define SWAPZ_READ_EXTENT_CACHE_ENTRIES 16U
#define SWAPZ_PARALLEL_READ_SLOTS (2U * SWAPZ_MAX_BLOCKS)

/* Bit-exact 4KiB zero-page test; no false-positive compressed content. */
int swapz_page_is_zero(const swapz_u8 *page);

/*
 * Error-selection only. A negative errno already owned by an earlier phase
 * outranks later cleanup/finalization; a nonnegative first result is not a
 * definitive errno and the later result retains its existing canonicalization.
 * Ownership uncertainty remains a separate fail-closed condition for callers.
 */
static inline int swapz_preserve_first_error(int first_error, int later_error)
{
	return first_error < 0 ? first_error : later_error;
}

/*
 * Experimental synchronous lower-I/O boundary for an ORDERED worker.
 * It is NOT a Device Mapper callback yet. All memory is preallocated by
 * the caller. Every write callback MUST return only after full lower I/O
 * completion, never after mere submission.
 */
struct swapz_io {
	void *opaque;
	int (*write_extent)(void *opaque, swapz_u32 start_block, swapz_u8 blocks,
			     const swapz_u8 *bytes, swapz_u8 *completed_blocks);
	/* Optional single synchronous lower write for a 1..64-block
	 * concatenation of independently valid payload-only compressed extents
	 * and raw blocks. The authority publishes NONE before this callback has
	 * returned full confirmed completion. See swapz_batch_pause()/resume(). */
	int (*write_run)(void *opaque, swapz_u32 start_block, swapz_u16 blocks,
			 const swapz_u8 *bytes, swapz_u16 *completed_blocks);
	/*
	 * Optional observation hooks for synchronous engine-owned WRITE paths.
	 * write_sealed runs after the exact logical run is immutable and before
	 * lower submission; write_published runs only after authority publication
	 * succeeds. Neither may fail, block, allocate or influence engine policy.
	 */
	void (*write_sealed)(void *opaque, swapz_u8 sealed_pages);
	void (*write_published)(void *opaque, swapz_u8 published_pages);
	int (*read_blocks)(void *opaque, swapz_u32 start_block, swapz_u8 blocks,
			    swapz_u8 *destination);
};

struct swapz_read_metadata_tag {
	swapz_u32 start_block;
	swapz_u32 age;
	swapz_u32 epoch;
	swapz_u8 extent_blocks;
	swapz_u8 reserved[3];
};

struct swapz_compressed_page {
	swapz_u32 logical_page;
	const swapz_u8 *payload;
	swapz_u32 payload_crc32c;
	swapz_u16 length;
	swapz_u8 encoding;
	/* When set, payload_crc32c was computed over exactly payload/length
	 * before serialized packing. Final bulk_scratch is still CRC-verified
	 * again by authority publication after lower I/O. */
	swapz_u8 payload_crc32c_valid;
	/* True for an uncompressed 4096-byte page. Raw entries follow all
	 * compressed entries in a mixed physical write window. */
	swapz_u8 raw;
};

/*
 * One immutable packed lower run. The caller owns bytes/tx storage for the
 * complete lifetime from staging through confirmed lower-I/O completion and
 * authority replay. Upper BIO ownership intentionally stays in dm-target.c so
 * the portable engine never depends on Linux bio types.
 */
struct swapz_io_run {
	swapz_u8 *bytes; /* at least SWAPZ_BULK_BLOCKS * SWAPZ_BLOCK_BYTES */
	struct swapz_tx *txs; /* at least SWAPZ_MAX_RECORDS transactions */
	swapz_u16 offsets[SWAPZ_MAX_RECORDS];
	swapz_u8 takes[SWAPZ_MAX_RECORDS];
	swapz_u8 raw[SWAPZ_MAX_RECORDS];
	swapz_u32 start_block;
	swapz_u16 blocks;
	swapz_u8 extent_count;
	swapz_u8 page_count;
};

struct swapz_engine {
	struct swapz_authority *authority;
	struct swapz_io io;
	swapz_u8 *write_scratch; /* at least 16384 bytes */
	swapz_u8 *read_scratch;  /* at least 16384 bytes */
	/*
	 * Optional, preallocated batch path. 64 lower blocks = 256KiB.
	 * When absent (or write verification enabled), use the original
	 * exact per-extent synchronous implementation unchanged.
	 */
	swapz_u8 *bulk_scratch; /* at least 64*4096 bytes */
	struct swapz_tx *bulk_txs; /* at least SWAPZ_MAX_RECORDS transactions */
	swapz_u16 bulk_offsets[SWAPZ_MAX_RECORDS];
	swapz_u8 bulk_takes[SWAPZ_MAX_RECORDS];
	/* Snapshot publication is type-specific: compressed or raw CRC. */
	swapz_u8 bulk_raw[SWAPZ_MAX_RECORDS];
	/* 0=per-extent; 1=adjacent only, no added bytes (default);
	 * 2=also coalesce aligned padding gaps, count extra write bytes. */
	swapz_u8 bulk_enabled;
	swapz_u32 bulk_writes;
	swapz_u32 bulk_extents;
	/*
	 * Lifetime 4KiB blocks of padding STAGED by the serialized write owner,
	 * including prepared runs later aborted or failed. This is not committed
	 * foreground/GC accounting. Saturates at UINT32_MAX: zero means padding
	 * has never been staged; a saturated nonzero value never wraps to zero.
	 */
	swapz_u32 bulk_padding_blocks;
	/* Adjacent-only runs closed because extent alignment inserted a gap. */
	swapz_u32 run_splits_by_hole;
	/* Successful fully published runs by media composition, not a claim
	 * about block-layer merged/split requests. */
	swapz_u32 bulk_mixed_runs;
	swapz_u32 bulk_raw_only_runs;
	swapz_u32 bulk_raw_entries;
	/*
	 * Kernel wall-time attribution for serialized write-engine CPU/memory
	 * phases. Userspace codec/unit builds leave these at zero. These are
	 * diagnostics only and never participate in correctness decisions.
	 */
	unsigned long long plan_wall_ns;
	unsigned long long pack_wall_ns;
	unsigned long long publish_wall_ns;
	swapz_u32 prehashed_records;
	/* Context-owned scratch, never a >1KiB frame on the kernel worker stack. */
	struct swapz_tx pending;
	swapz_u32 logical_scratch[SWAPZ_MAX_RECORDS];
	swapz_u8 plan_classes[SWAPZ_MAX_RECORDS];
	swapz_u8 plan_takes[SWAPZ_MAX_RECORDS];
	/*
	 * Optional diagnostic: read back each whole completed extent and
	 * byte-compare it BEFORE publishing mappings. Expensive; OFF by default.
	 * This tests immediate write/read consistency, not power-loss durability.
	 */
	int verify_after_write;
	/*
	 * 0 = byte-minimal planner; 1..3 = physical 4KiB payload blocks per
	 * compressed record, including an uncached first extent-data block when
	 * the selected payload overlaps it. This is a planning policy, not a
	 * hardware latency guarantee.
	 */
	swapz_u8 max_read_blocks_per_record;
	swapz_u32 write_verify_read_blocks;
	swapz_u32 submitted_blocks;
	/* Credible lower-completed blocks, even on a failed/short WRITE run;
	 * NOT a published-map count. Impossible lower reports count as zero;
	 * batched aggregation preserves a definitive nonzero lower errno. */
	swapz_u32 completed_blocks;
	swapz_u32 physical_read_blocks;
	/* Legacy counter name: successful first extent-data-block requests.
	 * Production lower media has no swapz header/descriptor block; this is
	 * payload data residency only. Diagnostics do not own I/O or mappings. */
	swapz_u32 read_metadata_requests;
	swapz_u32 read_payload_requests;
	swapz_u32 read_payload_blocks;
	/* One-extent read cache in preallocated read_scratch. The block mask
	 * records exactly which 4KiB blocks were successfully fetched for the
	 * current immutable extent. The serialized caller invalidates all
	 * residency before any mutation. */
	swapz_u32 read_cached_start_block;
	swapz_u8 read_cached_extent_blocks;
	swapz_u8 read_cache_valid;
	swapz_u8 read_cached_full;
	swapz_u8 read_cached_block_mask;
	/* Blocks inserted by an ID63 combined lower read but not yet validated
	 * by a constituent record. Residency is not cache-hit evidence. */
	swapz_u8 read_coalesced_block_mask;
	swapz_u32 read_metadata_cache_hits;
	/* Set only after a successful authoritative payload CRC verification;
	 * GC relocation may reuse this exact CRC instead of hashing again. */
	swapz_u32 read_validated_payload_crc32c;
	/*
	 * Legacy member name: owner-preallocated first extent-data-block cache.
	 * Capacity remains 512 immutable 4KiB payload blocks in 128 sets x 4
	 * ways. It is a lower-data residency optimization, never swapz metadata
	 * authority. Each key has two distinct set choices: primary hits touch
	 * four tags at most; secondary lookup/replacement inspect at most eight.
	 * Replacement uses the oldest of the two sets' eligible ways.
	 */
	swapz_u8 *read_metadata_cache; /* entries * 4096 payload bytes */
	/*
	 * Four 16-byte tags make one 64-byte set. Align the directory so one
	 * four-way lookup/replacement is contained in one Core-2 cache line.
	 * epoch makes normal mutation invalidation O(1); stale tags are ignored.
	 */
	struct swapz_read_metadata_tag
		read_metadata_tags[SWAPZ_READ_METADATA_CACHE_ENTRIES]
		__attribute__((aligned(64)));
	swapz_u32 read_metadata_epoch;
	swapz_u32 read_metadata_lru_clock;
	swapz_u32 read_metadata_lru_hits;
	unsigned long long read_metadata_segment_mask;
	unsigned long long read_metadata_set_lookups;
	unsigned long long read_metadata_set_hits;
	unsigned long long read_metadata_primary_hits;
	unsigned long long read_metadata_secondary_hits;
	unsigned long long read_metadata_set_probes;
	unsigned long long read_metadata_set_replacements;
	/* Bytes copied from cached block zero into read_scratch solely because
	 * the selected payload overlaps block zero; never count lower-I/O copies. */
	unsigned long long read_metadata_copy_bytes;
	/* Ordered-owner shared extent residency. Each fixed slot stores only
	 * blocks proven fetched for one immutable 4/8/16KiB extent. Helpers are
	 * primed from this cache before dispatch and absorbed only after join. */
	swapz_u8 *read_extent_cache; /* entries * SWAPZ_MAX_EXTENT_BYTES */
	swapz_u32 read_extent_lru_start_blocks[SWAPZ_READ_EXTENT_CACHE_ENTRIES];
	swapz_u32 read_extent_lru_ages[SWAPZ_READ_EXTENT_CACHE_ENTRIES];
	swapz_u8 read_extent_lru_extent_blocks[SWAPZ_READ_EXTENT_CACHE_ENTRIES];
	swapz_u8 read_extent_lru_block_masks[SWAPZ_READ_EXTENT_CACHE_ENTRIES];
	swapz_u8 read_extent_lru_valid[SWAPZ_READ_EXTENT_CACHE_ENTRIES];
	swapz_u32 read_extent_lru_clock;
	unsigned long long read_extent_segment_mask;
	/* Lower callbacks, not block-queue requests; byte deltas are independent. */
	swapz_u32 read_full_extent_requests;
	swapz_u32 read_full_extent_cache_hits;
	/* Cold two-block records proven wholly inside the first extent-data
	 * block; avoiding a speculative second block does not skip CRC validation. */
	swapz_u32 read_two_block_skips;
};

/* Owner-serialized, allocation-free saturation of staged 4KiB padding blocks.
 * The INFO consumer uses the zero/nonzero distinction, not the exact count. */
static inline void swapz_engine_account_staged_padding(
				       struct swapz_engine *engine,
				       swapz_u16 padding_blocks)
{
	swapz_u32 remaining_blocks = ~(swapz_u32)0 -
		engine->bulk_padding_blocks;

	engine->bulk_padding_blocks += padding_blocks < remaining_blocks ?
		padding_blocks : remaining_blocks;
}

/* CPU-only finite-window selection, 4/8/16KiB; output classes 1/2/4. */
int swapz_engine_plan_bounded(const struct swapz_compressed_page *pages,
			     swapz_u8 count, swapz_u8 max_read_blocks,
			     swapz_u8 *classes, swapz_u8 *records_per_extent,
			     swapz_u8 *extent_count);
/* Largest lower uniform-payload threshold that can add one more record to a
 * 4/8/16KiB payload-only extent. Zero means no useful lower cliff within 64 records. */
swapz_u16 swapz_engine_next_uniform_pack_limit(swapz_u16 length);
/*
 * Optional batched physically adjacent extent/raw writer. Stages multiple
 * logically independent records but publishes no mapping until ONE
 * confirmed lower write completes. Respects 1MiB segment boundary,
 * a 256KiB memory/I/O cap, and the prior committed-page-prefix ABI.
 */
/*
 * Explicit planning-only cold-read cap for an otherwise identical batched
 * write. This selects a less read-amplifying 4/8/16KiB layout without
 * changing the target's runtime read policy or lower publication contract.
 */
/*
 * Split batched write ownership for asynchronous lower-I/O callers.
 * prepare reserves/stages and packs one bounded physical run but publishes
 * no mapping. complete may run only after the caller has a definitive lower
 * completion result. A failed/uncertain run quarantines every reservation.
 */
int swapz_engine_prepare_batched_run(
				    struct swapz_engine *engine,
				    const struct swapz_compressed_page *pages,
				    swapz_u8 count, struct swapz_io_run *run,
				    swapz_u8 *prepared_pages,
				    swapz_u8 plan_read_blocks);
int swapz_engine_complete_batched_run(
				    struct swapz_engine *engine,
				    const struct swapz_io_run *run,
				    swapz_u16 completed_blocks, int io_error,
				    swapz_u8 *committed_pages);
/*
 * Cancel a prepared run that is still the newest paused authority tail.
 * Used only when a second lower-run submission fails before dm_io owns it.
 */
int swapz_engine_abort_batched_run_tail(struct swapz_engine *engine,
				      const struct swapz_io_run *run);

int swapz_engine_write_window_batched_read_cap(
				    struct swapz_engine *engine,
				    const struct swapz_compressed_page *pages,
				    swapz_u8 count, swapz_u8 *committed_pages,
				    swapz_u8 plan_read_blocks);
int swapz_engine_write_window_batched(struct swapz_engine *engine,
				    const struct swapz_compressed_page *pages,
				    swapz_u8 count, swapz_u8 *committed_pages);
/* Caller-owned and serialized: invalidate before writes, discards and barriers.
 * Never invalidate from a concurrent preparation producer. */
void swapz_engine_invalidate_read_cache(struct swapz_engine *engine);
void swapz_engine_invalidate_read_range(struct swapz_engine *engine,
				     swapz_u32 start_block,
				     swapz_u16 blocks);
/* Serialized owner transfers diagnostic read counters from a private read
 * engine after its bounded concurrent operation has joined. Cache residency
 * and authority pointers are intentionally not transferred. */
void swapz_engine_merge_read_telemetry(struct swapz_engine *destination,
					struct swapz_engine *source);
/* Ordered-owner cache synchronization for private read engines. Neither helper
 * performs lower I/O or changes mapping authority. */
void swapz_engine_prime_read_slot(const struct swapz_engine *master,
				  struct swapz_engine *slot,
				  swapz_u32 start_block,
				  swapz_u8 extent_blocks);
void swapz_engine_absorb_read_slot(struct swapz_engine *master,
				   struct swapz_engine *slot);
/*
 * ID63 helpers. required_read_range computes the exact contiguous lower range
 * still missing for one immutable extent after caller-side cache priming.
 * required_read_range_cached performs the same calculation directly against
 * the ordered owner's direct/LRU residency without copying cached blocks into a
 * private slot. coalesced_span accepts only zero-gap, same-segment ranges.
 * coalesce_read_chain performs exactly one lower callback for two through eight
 * exact contiguous missing ranges within the existing eight-block/32KiB bound,
 * then seeds each private engine. The pair wrapper preserves the qualified
 * two-range API. Normal per-record generation/CRC validation remains mandatory
 * before shared cache publication.
 * The non-cached range, span and pair wrappers are host-fixture-only.
 */
#ifndef __KERNEL__
int swapz_engine_required_read_range(
				    const struct swapz_engine *engine,
				    const swapz_u32 *logical_pages,
				    swapz_u8 count,
				    swapz_u32 start_block,
				    swapz_u8 extent_blocks,
				    swapz_u8 *first_block,
				    swapz_u8 *blocks);
#endif /* !__KERNEL__ */
int swapz_engine_required_read_range_cached(
				    const struct swapz_engine *engine,
				    const swapz_u32 *logical_pages,
				    swapz_u8 count,
				    swapz_u32 start_block,
				    swapz_u8 extent_blocks,
				    swapz_u8 *first_block,
				    swapz_u8 *blocks);
#ifndef __KERNEL__
int swapz_engine_coalesced_span(
				    swapz_u32 start0, swapz_u8 extent0,
				    swapz_u8 first0, swapz_u8 blocks0,
				    swapz_u32 start1, swapz_u8 extent1,
				    swapz_u8 first1, swapz_u8 blocks1,
				    swapz_u32 *combined_start,
				    swapz_u8 *combined_blocks);
#endif /* !__KERNEL__ */
int swapz_engine_seed_read_range(struct swapz_engine *engine,
				  swapz_u32 start_block,
				  swapz_u8 extent_blocks,
				  swapz_u8 first_block,
				  swapz_u8 blocks);

int swapz_engine_coalesce_read_chain(
				    struct swapz_engine *const *engines,
				    const swapz_u32 *start_blocks,
				    const swapz_u8 *extent_blocks,
				    const swapz_u8 *first_blocks,
				    const swapz_u8 *blocks,
				    swapz_u8 count,
				    swapz_u8 *scratch,
				    swapz_u8 scratch_blocks);
#ifndef __KERNEL__
int swapz_engine_coalesce_read_pair(
				    struct swapz_engine *first,
				    struct swapz_engine *second,
				    swapz_u32 start0, swapz_u8 extent0,
				    swapz_u8 first0, swapz_u8 blocks0,
				    swapz_u32 start1, swapz_u8 extent1,
				    swapz_u8 first1, swapz_u8 blocks1,
				    swapz_u8 *scratch,
				    swapz_u8 scratch_blocks);
#endif /* !__KERNEL__ */
/* Targeted READ: RAM descriptors locate only the required lower payload blocks. */
int swapz_engine_read_page(struct swapz_engine *engine, swapz_u32 logical_page,
			  swapz_u8 *payload, swapz_u16 payload_capacity,
			  swapz_u16 *payload_length);

#endif
