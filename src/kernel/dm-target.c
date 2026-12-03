// SPDX-License-Identifier: GPL-2.0-only
/*
 * dm-swapz - EXPERIMENTAL swapz volatile Device Mapper swap target.
 *
 * Uses payload-only swapz 4/8/16KiB extents, 4KiB logical pages, LZ4 and bounded
 * size-aware write windows. Write publication stays on one serialized
 * WQ_MEM_RECLAIM owner; bounded private read slots may overlap up to eight
 * independent compressed or RAW lower READs without publishing authority.
 *
 * Physical backing is opt-in and requires an existing SWAPSPACE2 header in
 * protected block zero; null_blk remains the default qualification path.
 * Synthetic SWZ-header rehearsals are not real physical admission.
 * Capacity exhaustion
 * fails only the affected write BIOs so committed pages remain readable.
 */
#define DM_MSG_PREFIX "swapz"
#include <linux/bio.h>
#include <linux/bitmap.h>
#include <linux/blkdev.h>
#include <linux/cache.h>
#include <linux/device-mapper.h>
#include <linux/dm-io.h>
#include <linux/highmem.h>
#include <linux/hrtimer.h>
#include <linux/ioprio.h>
#include <linux/kernel.h>
#include <linux/completion.h>
#include <linux/ktime.h>
#include <linux/lz4.h>
#include <linux/module.h>
#include <linux/mutex.h>
#include <linux/cpumask.h>
#include <linux/preempt.h>
#include <linux/refcount.h>
#include <linux/slab.h>
#include <linux/sched.h>
#include <linux/vmalloc.h>
#include <linux/version.h>
#include <linux/workqueue.h>
#include <linux/spinlock.h>
#include <linux/string.h>
/* Original swp_entry_t/swp_type/swp_offset API exists only for the pinned
 * kernel compile-only source-slot proof, never ordinary HWE modules. */
#if defined(SWAPZ_ROUND034_DM_SOURCE_SLOT_AUTHORITY_TEST)
#include <linux/swapops.h>
#endif
#include "engine.h"
#include "gc-cost.h"
#include "gc-recovery-policy.h"
#include "flush-qual.h"
#include "window-policy.h"
#include "lane-gap.h"
#include "preparation-slots.h"
#include "predictor.h"
#include "predictor-route.h"
#include "superblock.h"
#include "swapz-build-info.h"
#if defined(SWAPZ_ROUND090_SELECTED_DM_COMPOSITION_TEST)
#if !defined(SWAPZ_ROUND088_SELECTED_DM_CANDIDATE_TEST) || \
    !defined(SWAPZ_ROUND089_ORIGINAL_DM_CORE_TEST) || \
    !defined(CONFIG_SWAPZ_ORIGINAL_MM_CARRIER_TEST) || \
    !defined(SWAPZ_ORIGINAL_TICKET_TEST) || !defined(SWAPZ_SHARED_ORIGINAL_TEST)
#error "Round090 composition requires the frozen staged MM, DM, broker and storage APIs"
#endif
#include <linux/rculist.h>
#include <linux/swapz_mm_carrier.h>
#include <linux/swapops.h>
#include "zswap-original-storage.h"
#include "zswap-original-decoder-bridge.h"
extern bool dm_swapz_round091_accepted_clone_matches(struct dm_target *, struct bio *);
extern bool dm_swapz_round090_route_live(struct dm_target *, struct block_device *, sector_t);
#endif
#if defined(SWAPZ_ROUND094_TARGET_OWNER_TEST)
#if !defined(SWAPZ_ROUND090_SELECTED_DM_COMPOSITION_TEST)
#error "Round094 owner setup requires guarded selected DM composition"
#endif
/* Frozen R094 built-in owner ABI; provider implementation is independently
 * staged. No raw accessor, caller-selected session or extra broker instance.
 */
extern int swapz_mm_broker_owner_open(swapz_u32, swapz_u32, swapz_u64,
				     struct swapz_ticket_cap *);
extern int swapz_mm_broker_owner_begin_close(swapz_u64, swapz_u64);
extern int swapz_mm_broker_owner_finish_close(swapz_u64, swapz_u64);
#define SWAPZ_ROUND094_GENERATION_PAGES 16U
#define SWAPZ_ROUND094_BROKER_SLOTS 8U
#endif
#if defined(SWAPZ_ROUND097_GATED_TARGET_TEST)
/* The staging manifest must select and verify the actual R096 retry
 * postimages before defining the retry marker. It is not an activation bit.
 */
#if !defined(SWAPZ_ROUND094_TARGET_OWNER_TEST) || \
    !defined(SWAPZ_SHARED_STORAGE_DECODER_TEST) || \
    !defined(SWAPZ_ROUND096_OWNER_RETRY_TEST)
#error "R097 gated target requires actual shared storage and staged owner retry"
#endif
#include "zswap-original-storage-shared-decoder.h"
#endif
#if defined(SWAPZ_ROUND097_TARGET_OBSERVATION_TEST)
#if !defined(SWAPZ_ROUND097_GATED_TARGET_TEST)
#error "R097 observation requires the guarded gated target"
#endif
/* Frozen proposed built-in RCU wrapper ABI. No recorder ownership here. */
struct swapz_observation_record;
extern bool swapz_trial_observation_active(void);
extern u64 swapz_trial_observation_mint(void);
extern bool swapz_trial_observation_append(const struct swapz_observation_record *);
#endif

#if defined(SWAPZ_ROUND098_SCOPED_TARGET_TEST)
#if !defined(SWAPZ_ROUND097_GATED_TARGET_TEST) || !defined(CONFIG_64BIT)
#error "Scoped target needs verified gated owner and native 64-bit ABI"
#endif
/* Proposed frozen R098 MM query; never an observation-based authorization. */
extern bool swapz_mm_trial_scope_matches_route(struct block_device *, sector_t,
	u64, u32, u8, u32, const struct swapz_mm_route *);
#if defined(SWAPZ_ROUND097_TARGET_OBSERVATION_TEST)
#if !defined(SWAPZ_NATIVE_OBSERVATION_ADAPTER)
#error "Scoped observation requires the selected R097 carrier ABI"
#endif
#include "native-observation-adapter.h"
#include <crypto/sha2.h>
extern bool dm_swapz_trial_observation_origin(struct dm_target *, struct bio *, u64 *, u64 *);
#define SWAPZ_SCOPED_TARGET_OBSERVATION 1
#endif
#endif

#if defined(SWAPZ_ROUND102_CONTROLLER_TEST)
#if !defined(SWAPZ_SCOPED_TARGET_OBSERVATION) || !defined(SWAPZ_ROUND098_SCOPED_PRODUCER_TEST)
#error "Controller stop requires the exact staged scoped producer and target"
#endif
#include "native-observation-controller.h"
#include <linux/file.h>
#include <linux/fs.h>
#endif
#if defined(SWAPZ_ROUND104_INTEGRATION_TEST)
#if !defined(SWAPZ_ROUND102_CONTROLLER_TEST) || !defined(SWAPZ_ROUND103_EXTERNAL_JOIN_TEST)
#error "Integrated target requires retained controller and external join stage"
#endif
#include "native-observation-integration.h"
#include "native-observation-owner.h"
#endif

#if defined(SWAPZ_ROUND120_ORDINARY_FACTS_TEST) && defined(SWAPZ_ROUND121_ORDINARY_ORIGIN_TEST)
#if !defined(SWAPZ_ROUND104_INTEGRATION_TEST) || !defined(SWAPZ_SCOPED_TARGET_OBSERVATION)
#error "Ordinary facts require the exact staged scope and DM clone interfaces"
#endif
#include "native-ordinary-facts.h"
#include "native-ordinary-origin.h"
#endif
#if PAGE_SIZE != SWAPZ_BLOCK_BYTES
#error "swapz requires 4KiB PAGE_SIZE"
#endif
#define SWAPZ_SECTORS (SWAPZ_BLOCK_BYTES >> SECTOR_SHIFT)
#define SWAPZ_BATCH_BYTES (SWAPZ_MAX_RECORDS * SWAPZ_BLOCK_BYTES)
#include "swapz-version.h" /* generated from src/kernel/VERSION */

static char swapz_build_source_sha[] = SWAPZ_BUILD_SOURCE_SHA;
module_param_string(build_source_sha, swapz_build_source_sha,
		    sizeof(swapz_build_source_sha), 0444);
MODULE_PARM_DESC(build_source_sha,
		 "Committed source SHA embedded when this module was built");
static int swapz_build_source_clean = SWAPZ_BUILD_SOURCE_CLEAN;
module_param_named(build_source_clean, swapz_build_source_clean, int, 0444);
MODULE_PARM_DESC(build_source_clean,
		 "Whether tracked and untracked source inputs were clean at build time");
MODULE_INFO(swapz_build_source_sha, SWAPZ_BUILD_SOURCE_SHA);
MODULE_INFO(swapz_build_source_clean, SWAPZ_BUILD_SOURCE_CLEAN_STRING);
#define SWAPZ_WORK_QUANTUM_BIOS 64U
#define SWAPZ_WORK_CONSERVING_HAND_RECORDS 8U
/* Published ACK cohorts have an independent four-BIO handoff floor. */
#define SWAPZ_COMPLETION_HANDOFF_MIN_BIOS 4U
#define SWAPZ_MAX_RETAIN_MS 4U
/* Keep production/physical policy at 4ms. Owned null_blk lifecycle
 * qualification may use a longer explicit interval so a very slow userspace
 * status observer can prove an actually open retained window. */
#define SWAPZ_NULLBLK_TEST_MAX_RETAIN_MS 64U
#define SWAPZ_SINGLETON_DEADLINE_STREAK 2U
/*
 * Idle producer wakes need enough unclaimed distance to amortize a workqueue
 * handoff. The wave-starter sees the ordered FIFO head too, so it requires one
 * extra descriptor; after the ordered head is stolen inline, four true tails
 * remain the wake threshold. An already-active lower WRITE is a separate real
 * overlap signal and may wake preparation for any queued page.
 */
#define SWAPZ_PREPARATION_TAIL_WAKE_MIN 4U
#define SWAPZ_PREPARATION_STARTER_WAKE_MIN \
	(SWAPZ_PREPARATION_TAIL_WAKE_MIN + 1U)
#define SWAPZ_PREPARATION_TAIL_CLAIM_MIN 2U
#define SWAPZ_WRITE_PIPELINE_DEPTH 1U
#define SWAPZ_DELTA64_PREPARATION_WORKERS 1U
#define SWAPZ_SUBMITTER_PREPARATION_LANES_MAX 8U
#define SWAPZ_READ_COALESCE_MAX_BLOCKS (2U * SWAPZ_MAX_BLOCKS)

/*
 * Null_blk-only codec fault ownership. This is a qualification seam, not a
 * production policy control: nonzero values are rejected for physical backing.
 */
enum swapz_codec_fault_owner {
	SWAPZ_CODEC_FAULT_NONE = 0,
	SWAPZ_CODEC_FAULT_SUBMITTER = 1,
	SWAPZ_CODEC_FAULT_BACKGROUND = 2,
	SWAPZ_CODEC_FAULT_INLINE = 3,
};

/*
 * Null_blk-only constructor teardown qualification. Each nonzero stage fails
 * after a progressively later ownership milestone but before the target can
 * accept BIOs. Production leaves this at zero; physical backing rejects it.
 */
enum swapz_constructor_test_fail_stage {
	SWAPZ_CONSTRUCTOR_FAIL_AFTER_BACKING = 1,
	SWAPZ_CONSTRUCTOR_FAIL_AFTER_IO_CLIENT = 2,
	SWAPZ_CONSTRUCTOR_FAIL_AFTER_AUTHORITY = 3,
	SWAPZ_CONSTRUCTOR_FAIL_AFTER_CORE_SCRATCH = 4,
	SWAPZ_CONSTRUCTOR_FAIL_AFTER_READ_SLOTS = 5,
	SWAPZ_CONSTRUCTOR_FAIL_AFTER_WORKQUEUE = 6,
	SWAPZ_CONSTRUCTOR_FAIL_AFTER_PREPARATION_SCRATCH = 7,
	SWAPZ_CONSTRUCTOR_FAIL_AFTER_PREPARATION_WORKQUEUE = 8,
};

static unsigned int swapz_test_fail_constructor_stage;
module_param_named(test_fail_constructor_stage,
		   swapz_test_fail_constructor_stage, uint, 0444);
MODULE_PARM_DESC(test_fail_constructor_stage,
		 "Owned null_blk constructor cleanup qualification stage 0..8; default 0");

static atomic_t swapz_test_fail_constructor_hits = ATOMIC_INIT(0);

static int swapz_constructor_test_fail_hits_get(
	char *buffer, const struct kernel_param *parameter)
{
	(void)parameter;
	return scnprintf(buffer, PAGE_SIZE, "%d",
			 atomic_read(&swapz_test_fail_constructor_hits));
}

static const struct kernel_param_ops swapz_constructor_test_fail_hits_ops = {
	.get = swapz_constructor_test_fail_hits_get,
};
module_param_cb(test_fail_constructor_hits,
		&swapz_constructor_test_fail_hits_ops, NULL, 0444);
MODULE_PARM_DESC(test_fail_constructor_hits,
		 "Number of constructor qualification failures actually injected");

static bool swapz_constructor_test_should_fail(
	enum swapz_constructor_test_fail_stage stage)
{
	if (swapz_test_fail_constructor_stage != (unsigned int)stage)
		return false;
	atomic_inc(&swapz_test_fail_constructor_hits);
	return true;
}

/*
 * A separate bounded LZ4 producer may prepare future writes while synchronous
 * lower dm_io blocks the ordered commit worker or while a detached K=1 lower
 * WRITE is active. WRITE physical I/O and all mapping authority remain
 * single-thread owned; bounded READ helpers never publish or mutate authority.
 */
static bool swapz_async_prepare = true;
module_param_named(async_prepare, swapz_async_prepare, bool, 0444);
MODULE_PARM_DESC(async_prepare,
		 "Prepare bounded LZ4 writes concurrently with ordered lower I/O; "
		 "set async_prepare=0 for synchronous qualification");

static bool swapz_submitter_prepare = true;
module_param_named(submitter_prepare, swapz_submitter_prepare, bool, 0444);
MODULE_PARM_DESC(submitter_prepare,
		 "Prepare accepted ordinary WRITEs in submitting task context using "
		 "bounded preallocated scratch; requires async_prepare=1");

/*
 * Development-only null_blk selector. Production retains the qualified
 * eight-record work-conserving hand.
 */
static unsigned int swapz_work_conserving_hand_records =
	SWAPZ_WORK_CONSERVING_HAND_RECORDS;
module_param_named(work_conserving_hand_records,
		   swapz_work_conserving_hand_records, uint, 0444);
MODULE_PARM_DESC(work_conserving_hand_records,
		 "Owned retained-async null_blk A/B: hand threshold 8, 16 or 64; "
		 "default 8");

static bool swapz_allow_physical_backing;
module_param_named(allow_physical_backing, swapz_allow_physical_backing, bool, 0444);
MODULE_PARM_DESC(allow_physical_backing,
		 "Allow verified ordinary Linux swap backing; default off");

static bool swapz_physical_ram_metadata_qualified;
module_param_named(physical_ram_metadata_qualified,
		   swapz_physical_ram_metadata_qualified, bool, 0444);
MODULE_PARM_DESC(physical_ram_metadata_qualified,
		 "Exact-source loaded RAM-metadata qualification token; default off");

static bool swapz_physical_backing_arch_supported(void)
{
	/*
	 * Owner-approved x86_64/ARM64 partition support uses the same 4KiB
	 * payload-only layout. Architecture support is not qualification: the
	 * immutable loaded-RAM token, partition/header and ownership gates below
	 * remain mandatory. Big-endian kernels have not been qualified.
	 */
#if (defined(CONFIG_X86_64) || defined(CONFIG_ARM64)) && \
	!defined(CONFIG_CPU_BIG_ENDIAN)
	return true;
#else
	return false;
#endif
}

static bool swapz_delta64_rescue_enabled = true;
module_param_named(delta64_rescue, swapz_delta64_rescue_enabled, bool, 0444);
MODULE_PARM_DESC(delta64_rescue,
		 "Page-local delta64 rescue with predictor-first high-score path; default on (0 disables)");

/* 4 is the ID67-qualified second pass; ordinary first-pass LZ4 stays at 1. */
static unsigned int swapz_delta64_lz4_acceleration =
	SWAPZ_LZ4_DELTA64_ACCELERATION_DEFAULT;
module_param_named(delta64_lz4_acceleration, swapz_delta64_lz4_acceleration,
		   uint, 0444);
MODULE_PARM_DESC(delta64_lz4_acceleration,
		 "Second-pass LZ4 acceleration 1..4 used only by delta64 rescue; default 4");

static bool swapz_read_coalesce = true;
module_param_named(read_coalesce, swapz_read_coalesce, bool, 0444);
MODULE_PARM_DESC(read_coalesce,
		 "Enable zero-extra adjacent distinct-extent READ coalescing");

static bool swapz_invalidate_cache_on_write_admit;
module_param_named(invalidate_cache_on_write_admit,
		   swapz_invalidate_cache_on_write_admit, bool, 0444);
MODULE_PARM_DESC(invalidate_cache_on_write_admit,
		 "A/B only: restore pre-2e309ec read-cache invalidation at "
		 "ordinary WRITE admission; default off");


struct swapz_delta64_stats {
	u64 eligible;
	u64 classifier_pass;
	u64 attempts;
	u64 adopted;
	u64 direct_adopted;
	u64 first_lz4_skipped;
	u64 raw_rescues;
	u64 lz4_rescues;
	u64 pack_eligible;
	u64 pack_attempts;
	u64 pack_cliff_crossings;
	u64 pack_adopted;
	u64 score_0_7;
	u64 score_8_15;
	u64 score_16_23;
	u64 score_ge24;
	u64 payload_bytes_saved;
	u64 raw_payload_bytes_saved;
	u64 lz4_payload_bytes_saved;
	u64 transform_calls;
	u64 transform_wall_ns;
	u64 wall_ns;
} ____cacheline_aligned_in_smp;

struct swapz_prepared_page {
	atomic_t state;
	refcount_t refs;
	struct completion result_ready;
	int length;
	bool zero;
	bool payload_crc32c_valid;
	swapz_u8 encoding;
	swapz_u32 payload_crc32c;
	u64 lz4_wall_ns;
	u8 raw_bytes[SWAPZ_BLOCK_BYTES];
	u8 bytes[SWAPZ_BLOCK_BYTES];
} __aligned(64);

struct swapz_dm;

struct swapz_inflight_write {
	struct swapz_dm *ctx;
	struct swapz_io_run run;
	struct completion lower_done;
	struct bio *bios[SWAPZ_MAX_RECORDS];
	swapz_u8 raw[SWAPZ_MAX_RECORDS];
	swapz_u8 count;
	bool active;
	int lower_error;
	u64 lower_start_ns;
	u64 lower_end_ns;
	u64 commit_start_ns;
	/* ID178 profiling generation captured around lower_start_ns (t4). */
	u64 lane_epoch;
	u64 prepare_nonio_ns;
	/* ID175: staged and detached by the submitting task, not the worker. */
	bool submitter_dispatched;
};

struct swapz_preparation_lane {
	struct work_struct work;
	struct swapz_dm *ctx;
	u8 *predictor_page;
	u8 *delta64_candidate_page;
	void *lz4_workmem;
	struct swapz_delta64_stats delta64;
	u64 lz4_wall_ns;
	u64 lower_write_overlap_ns;
	u64 copy_wall_ns;
	u64 copy_bytes;
	u64 mapped_snapshot_pages;
	u64 copy_fallback_pages;
	u64 crc_wall_ns;
	u64 worker_wall_ns;
	u64 worker_cpu_ns;
	u64 prepared_during_lower_write;
	u64 prepared_pages;
	u64 lz4_attempts;
	u64 lz4_accepted_bytes;
	u64 lz4_size_bins[6];
	u64 late_results_discarded;
};

struct swapz_submitter_lane {
	u8 *predictor_page;
	u8 *delta64_candidate_page;
	void *lz4_workmem;
	struct swapz_delta64_stats delta64;
	u64 lz4_wall_ns;
	u64 copy_wall_ns;
	u64 copy_bytes;
	u64 mapped_snapshot_pages;
	u64 copy_fallback_pages;
	u64 crc_wall_ns;
	u64 wall_ns;
	u64 cpu_ns;
	u64 prepared_pages;
	u64 lz4_attempts;
	u64 lz4_accepted_bytes;
	u64 lz4_size_bins[6];
};

struct swapz_preparation_totals {
	struct swapz_delta64_stats delta64;
	u64 lz4_wall_ns;
	u64 lower_write_overlap_ns;
	u64 copy_wall_ns;
	u64 copy_bytes;
	u64 mapped_snapshot_pages;
	u64 copy_fallback_pages;
	u64 crc_wall_ns;
	u64 worker_wall_ns;
	u64 worker_cpu_ns;
	u64 prepared_during_lower_write;
	u64 prepared_pages;
	u64 lz4_attempts;
	u64 lz4_accepted_bytes;
	u64 lz4_size_bins[6];
	u64 late_results_discarded;
};

struct swapz_read_slot {
	struct swapz_dm *ctx;
	struct swapz_engine engine;
	struct bio *bios[SWAPZ_MAX_RECORDS];
	swapz_u32 logical_pages[SWAPZ_MAX_RECORDS];
	swapz_u8 bio_count;
	swapz_u32 start_block;
	swapz_u8 extent_blocks;
	bool raw;
	u8 *read_pages; /* one 4KiB output for each grouped BIO */
	u8 *read_compressed;
	u8 *predictor_page;
	struct completion lower_done;
	int error;
	int lower_error;
	swapz_u8 lower_first_block;
	swapz_u8 lower_blocks;
	bool lower_submitted;
	u64 lower_start_ns;
	u64 lower_end_ns;
	u64 lower_read_submitted_bytes;
	u64 lower_read_submitted_reqs;
	u64 physical_read_bytes;
	u64 physical_read_reqs;
	u64 lower_read_wall_ns;
	u64 read_engine_nonio_wall_ns;
	u64 decode_wall_ns;
};

/*
 * Owner-local ID178 ACK histogram collection. A pointer to this stack record
 * is attached only while its completed BIO is exclusively owned by one ACK
 * delivery loop; it is never consulted after bio_endio() frees that BIO.
 * One cohort timestamp avoids a hot per-BIO clock read on delivery.
 */
struct swapz_ack_dwell_batch {
	u64 delivered_ns;
	u64 count[2];
	u64 duration_ns[2];
	u64 bins[2][SWAPZ_LANE_DWELL_BINS];
};

/*
 * Round023 future compressed-zswap DM import seam. Ordinary REQ_SWAP and the
 * existing origin scalar identify an ALREADY-DECOMPRESSED original 4096-byte
 * page; they are never a compression-aware byte carrier. No independent
 * source slot-generation, cloned BIO ownership or mapping translation is
 * currently authenticated, so there is no live compressed import here.
 * The host-only admission model exercises durable lower -> RAM publication
 * -> exactly-once ACK -> 4096 READ, not the live ordered worker.
 */

/*
 * Round024: compiler-only, zero-call-site kernel ingress proof. The ordinary
 * 4096-byte REQ_SWAP BIO, RAW record and existing upper ACK paths do not call
 * this function. Only CI's explicit Kbuild macro emits the read verifier and
 * its real kernel LZ4/SHA/CRC dependencies into the module.
 *
 * This probe is NOT an authenticated producer bridge. Even if a synthetic
 * transaction passes the decoder, return EOPNOTSUPP and publish nothing.
 * The caller (there is none) would own all buffers and ordered state.
 */
#if defined(SWAPZ_ROUND024_DM_IMPORT_KBUILD_PROBE)
#include "zswap-import-admission.h"
static __used noinline int swapz_round024_dm_import_kbuild_probe(
		const struct swapz_zswap_admission_transaction *transaction,
		swapz_u64 current_logical_page, swapz_u64 current_generation,
		swapz_u64 current_gc_epoch, const swapz_u8 *lower_bytes,
		swapz_u32 actual_lower_bytes, int lower_error,
		swapz_u8 *scratch, swapz_u8 *upper_output)
{
	/* Always reject admission: no authenticated MM/BIO compressed carrier. */
	if (swapz_zswap_admission_try_live(NULL) != -EOPNOTSUPP)
		return -EPERM;
	/* Kbuild must type-check AND emit the real imported decode path. */
	(void)swapz_zswap_admission_read_4096(
		transaction, current_logical_page, current_generation,
		current_gc_epoch, lower_bytes, actual_lower_bytes, lower_error,
		scratch, upper_output, NULL);
	return -EOPNOTSUPP;
}
#endif /* SWAPZ_ROUND024_DM_IMPORT_KBUILD_PROBE */

enum swapz_write_origin {
	SWAPZ_WRITE_ORIGIN_ORDINARY_OR_UNKNOWN = 0,
	SWAPZ_WRITE_ORIGIN_ZSWAP_STORED_WRITEBACK,
};

/* Round052: test-only per-accepted-clone receipt; no independent DM lease. */
#if defined(SWAPZ_ROUND052_DM_INTERNAL_ONE_SHOT_TEST)
/* ROUND052_DM_INTERNAL_TICKET_DECL_START */
enum swapz_round052_internal_phase {
	SWAPZ_ROUND052_NOT_ACCEPTED,
	SWAPZ_ROUND052_ACCEPTED,
	SWAPZ_ROUND052_LOWER_DONE,
	SWAPZ_ROUND052_PUBLISHED,
	SWAPZ_ROUND052_COMPLETED,
	SWAPZ_ROUND052_ABORTED,
};

enum swapz_round052_internal_event {
	SWAPZ_ROUND052_ACCEPT,
	SWAPZ_ROUND052_LOWER_COMPLETE,
	SWAPZ_ROUND052_PUBLISH,
	SWAPZ_ROUND052_ACK,
	SWAPZ_ROUND052_ABORT,
};

struct swapz_round052_internal_ticket {
	const struct dm_target *target;
	const struct swapz_dm *context;
	const struct bio *upper_bio;
	sector_t target_relative_sector;
	swapz_u32 map_generation;
	swapz_u32 gc_epoch;
	swapz_u32 extent_start_block;
	swapz_u32 extent_blocks;
	enum swapz_round052_internal_phase phase;
	unsigned int lower_callbacks;
	unsigned int map_publications;
	unsigned int upper_ack_attempts;
	unsigned int terminal_releases;
	int terminal_error;
};
/* ROUND052_DM_INTERNAL_TICKET_DECL_END */
#endif /* SWAPZ_ROUND052_DM_INTERNAL_ONE_SHOT_TEST */

/* Round053 negative-only synthetic accepted ordinary BIO teardown receipt. */
#if defined(SWAPZ_ROUND053_DM_ACCEPTED_BIO_LIFECYCLE_TEST)
/* ROUND053_DM_ACCEPTED_LIFECYCLE_DECL_START */
enum swapz_round053_internal_phase {
	SWAPZ_ROUND053_NOT_ACCEPTED,
	SWAPZ_ROUND053_LOWER_PENDING,
	SWAPZ_ROUND053_DURABLE,
	SWAPZ_ROUND053_MAPPED,
	SWAPZ_ROUND053_COMPLETED,
	SWAPZ_ROUND053_ABORTED,
};

enum swapz_round053_internal_event {
	SWAPZ_ROUND053_ACCEPT,
	SWAPZ_ROUND053_LOWER_COMPLETE,
	SWAPZ_ROUND053_PUBLISH,
	SWAPZ_ROUND053_ACK,
	SWAPZ_ROUND053_ABORT,
};

/* Host-only scalar observations are not source-slot or DM-table references. */
struct swapz_round053_internal_observation {
	const struct dm_target *target;
	const struct swapz_dm *context;
	const struct bio *upper_bio;
	sector_t target_relative_sector;
	swapz_u32 map_generation;
	swapz_u32 gc_epoch;
	swapz_u32 extent_start_block;
	swapz_u32 extent_blocks;
	swapz_u32 synthetic_lease_token;
	swapz_u32 original_uncompressed_bytes;
	bool synthetic_live_lease;
	bool worker_owns_bio;
	bool dtr_started;
	bool external_stored;
};

struct swapz_round053_internal_receipt {
	const struct dm_target *target;
	const struct swapz_dm *context;
	const struct bio *upper_bio;
	sector_t target_relative_sector;
	swapz_u32 map_generation;
	swapz_u32 gc_epoch;
	swapz_u32 extent_start_block;
	swapz_u32 extent_blocks;
	swapz_u32 synthetic_lease_token;
	enum swapz_round053_internal_phase phase;
	unsigned int lower_callbacks;
	unsigned int map_publications;
	unsigned int upper_ack_attempts;
	unsigned int terminal_releases;
	int terminal_error;
};
/* ROUND053_DM_ACCEPTED_LIFECYCLE_DECL_END */
#endif /* SWAPZ_ROUND053_DM_ACCEPTED_BIO_LIFECYCLE_TEST */

/* ROUND058_DM_INGRESS_TYPES_START */
#if defined(SWAPZ_ROUND058_DM_INGRESS_LIFETIME_TEST)
/* This per-BIO read-only witness never owns a borrowed parent vector or DM table. */
struct swapz_round058_dm_observation {
	const struct dm_target *target;
	const struct swapz_dm *context;
	const struct bio *upper_bio;
	const struct block_device *device;
	/* Borrowed cloned bvec array identity only; never dereference after map. */
	const struct bio_vec *borrowed_clone_vectors;
	/* Rejection snapshots, never a held mapping or table/SRCU lease. */
	const void *authority_maps_at_admission;
	sector_t target_sectors_at_admission;
	sector_t target_relative_sector;
	bool shape_observed;
	bool terminal;
	/* A terminally invalidated observation cannot resurrect on reissue. */
	bool terminal_shape_preserved;
	bool endio_seen;
};
#endif /* SWAPZ_ROUND058_DM_INGRESS_LIFETIME_TEST */
/* ROUND058_DM_INGRESS_TYPES_END */

#if defined(SWAPZ_ROUND120_ORDINARY_FACTS_TEST) && defined(SWAPZ_ROUND121_ORDINARY_ORIGIN_TEST)
/* Value-only original lineage, borrowed through the actual clone lifetime.
 * Queue owner initializes, ordered owner notes a real map, endio clears once.
 * No extra BIO, mapper, table or broker references. */
struct swapz_ordinary_target_operation {
	struct swapz_ordinary_origin origin;
	u64 map_generation;
};
#endif
struct swapz_bio_ref {
#if defined(SWAPZ_ROUND120_ORDINARY_FACTS_TEST) && defined(SWAPZ_ROUND121_ORDINARY_ORIGIN_TEST)
	struct swapz_ordinary_target_operation ordinary_operation;
#endif
	struct list_head list;
	struct bio *bio;
	/* Producer access to the upper BIO ends when the stable RAW snapshot is
	 * published through preparation_snapshot_ready. */
	struct list_head preparation_list;
	struct completion preparation_snapshot_ready;
	struct swapz_prepared_page *prepared_page;
	bool preparation_inline;
	bool preparation_force_raw;
	/* Immutable admission snapshot; invalid after upper completion. */
	enum swapz_write_origin write_origin;
	/* Only the ordered owner sets this on successful foreground authority. */
	bool origin_commit_counted;
	/*
	 * Set while ->map owns submitter-side preparation. The ordered owner
	 * returns without touching this descriptor until the release store.
	 */
	atomic_t preparation_submitter_active;
	struct swapz_dm *preparation_ctx;
	/* Passive profiling: accepted WRITE -> first ordered-worker ownership. */
	u64 admitted_ns;
	/* ID178 independent admission/ownership marks. Do not alter ID114. */
	u64 lane_admitted_ns;
	u64 lane_owned_ns;
	u64 published_ns;
	bool published_deferred;
	struct swapz_ack_dwell_batch *ack_batch;
	int preparation_error;
#if defined(SWAPZ_ROUND090_SELECTED_DM_COMPOSITION_TEST)
	/* Optional independently retained candidate; the normal descriptor is
	 * accepted once, unclaimed. Only its ordered owner may mark it claimed.
	 * Terminal completion or refusal moves the ref to preallocated work.
	 */
	struct swapz_ticket_ref original_candidate;
	struct swapz_ticket_view original_view;
	u64 original_registration_epoch;
	bool original_claimed;
#if defined(SWAPZ_ROUND098_SCOPED_TARGET_TEST)
	u64 original_scope_identity;
#endif
#if defined(SWAPZ_SCOPED_TARGET_OBSERVATION)
	/* Run-local value lineage survives candidate refusal through clone endio. */
	u64 observation_operation, observation_original;
	u64 observation_clone, observation_descriptor, observation_extent;
	u8 observation_compressed_sha256[32];
#if defined(SWAPZ_ROUND104_INTEGRATION_TEST)
	bool observation_read_selected;
	bool observation_plain_write, observation_fallback;
	bool observation_claim_lower_failed;
#endif
#endif
#endif
#if defined(SWAPZ_ROUND063_ORIGINAL_DM_OWNER_TEST) && \
    defined(SWAPZ_ROUND056_PREERASE_SINGLE_OWNER_TEST) && \
    defined(SWAPZ_ROUND031_MM_BIO_SOURCE) && \
    defined(SWAPZ_ROUND025_SIDEBAND_CI_ONLY)
	/* Independently held original cloned-BIO STORED ref. Not source AUTH. */
	struct swapz_ci_owned_payload *round063_owned_original;
#endif
#if defined(SWAPZ_ROUND058_DM_INGRESS_LIFETIME_TEST)
	struct swapz_round058_dm_observation round058_observation;
#endif /* SWAPZ_ROUND058_DM_INGRESS_LIFETIME_TEST */
#if defined(SWAPZ_ROUND052_DM_INTERNAL_ONE_SHOT_TEST)
	struct swapz_round052_internal_ticket round052_ticket;
#endif /* SWAPZ_ROUND052_DM_INTERNAL_ONE_SHOT_TEST */
#if defined(SWAPZ_ROUND053_DM_ACCEPTED_BIO_LIFECYCLE_TEST)
	struct swapz_round053_internal_receipt round053_receipt;
#endif /* SWAPZ_ROUND053_DM_ACCEPTED_BIO_LIFECYCLE_TEST */
};

/* The worker attributes exactly one primary reason to each real window. */
enum swapz_window_close_reason {
	SWAPZ_CLOSE_UNKNOWN,
	SWAPZ_CLOSE_FULL,
	SWAPZ_CLOSE_DUPLICATE,
	SWAPZ_CLOSE_ZERO,
	SWAPZ_CLOSE_FUA,
	SWAPZ_CLOSE_RAW,
	SWAPZ_CLOSE_READ_CONFLICT,
	SWAPZ_CLOSE_READ_UNRELATED,
	SWAPZ_CLOSE_DISCARD,
	SWAPZ_CLOSE_PREFLUSH,
	SWAPZ_CLOSE_QUANTUM,
	SWAPZ_CLOSE_IDLE,
	SWAPZ_CLOSE_DEADLINE,
	SWAPZ_CLOSE_PACK_READY,
	SWAPZ_CLOSE_SHUTDOWN,
	SWAPZ_CLOSE_OTHER,
	SWAPZ_CLOSE_REASON_COUNT,
};

/* Diagnostic-only primary trigger for each PACK_READY close. */
enum swapz_pack_close_cause {
	SWAPZ_PACK_CLOSE_NONE,
	SWAPZ_PACK_CLOSE_TAIL_TARGET,
	SWAPZ_PACK_CLOSE_BURST_TARGET,
	SWAPZ_PACK_CLOSE_SERVICE_DRY,
};

enum swapz_burst_close_site {
	SWAPZ_BURST_CLOSE_NONE,
	SWAPZ_BURST_CLOSE_ADMISSION,
	SWAPZ_BURST_CLOSE_WORKER,
};

/*
 * Owned only by the serialized DM worker. Authority fields remain the
 * authenticated half of the token: a retry may resume only this exact
 * victim/destination rotation and may never adopt unrelated reserve state.
 */
struct swapz_gc_recovery {
	swapz_u32 victim;
	swapz_u32 destination;
	swapz_u32 forbidden_open;
	swapz_u32 next_segment_probe;
	/* Monotonic high-water: never reuse any block reserved by a failed GC. */
	swapz_u32 minimum_next_block;
	bool active;
};

#if defined(SWAPZ_ROUND088_SELECTED_DM_CANDIDATE_TEST)
/* Value-only registry metadata. The core caller must retain its independent
 * broker capability through ->map; this record neither pins a target outside
 * SRCU nor acquires a broker reference. No current caller can publish a route.
 */
struct swapz_round089_route {
	u64 broker_session;
	u64 table_epoch;
	u64 target_epoch;
	u64 registration_epoch;
};

/* Globally non-reused registration epochs for this module lifetime.
 * A broker session must independently be non-reused across module reload.
 */
static atomic64_t swapz_round089_route_sequence = ATOMIC64_INIT(0);
#endif

struct swapz_dm {
	struct dm_target *target;
	struct dm_dev *backing;
	struct dm_io_client *io_client;
	struct workqueue_struct *workqueue;
	struct delayed_work worker;
	/* Bounded read grouping/coalescing scratch. The ordered worker remains
	 * the sole read execution, authority and BIO-completion owner. */
	struct swapz_read_slot *read_slots;
	/* All active ID63 slots share one 64-page decode-output pool. */
	u8 *read_pages_store;
	u8 *read_coalesce_scratch; /* 2 * SWAPZ_MAX_EXTENT_BYTES */
	bool read_grouping_enabled;
	bool read_coalescing_enabled;
	/* Bounded independent lower-READ fan-out uses private slot scratch. */
	u64 parallel_read_pairs;
	u64 parallel_read_async_batches;
	u64 parallel_read_async_slots;
	u64 parallel_read_same_extent_pairs;
	/* ID63 passive evidence for the two distinct extents already selected
	 * in one Kread dispatch; no dispatch or cache policy depends on it. */
	u64 parallel_read_distinct_extent_pairs;
	u64 parallel_read_adjacent_extent_pairs;
	u64 parallel_read_adjacent_extent_blocks;
	/* Passive conservative evidence for extending ID63 beyond a pair. These
	 * count 3+ physically adjacent admitted extents whose complete extent
	 * span fits the existing eight-block/32KiB coalescing scratch. Exact
	 * missing ranges can only create additional opportunities. */
	u64 parallel_read_adjacent_chain_3plus;
	u64 parallel_read_adjacent_chain_extent_max;
	u64 parallel_read_adjacent_chain_blocks_max;
	/* ID63 active zero-extra-byte merges of the exact missing lower ranges. */
	u64 parallel_read_coalesced_pairs;
	u64 parallel_read_coalesced_reqs_saved;
	u64 parallel_read_coalesced_blocks;
	u64 parallel_read_coalesce_extra_blocks;
	/* Passive reason attribution for adjacent pairs that ID63 could not merge.
	 * The three expected reasons are mutually exclusive; skip_other is a
	 * defensive invariant bucket and must remain zero in qualification. */
	u64 parallel_read_coalesce_skip_cached;
	u64 parallel_read_coalesce_skip_noncontig_slot;
	u64 parallel_read_coalesce_skip_gap;
	u64 parallel_read_coalesce_skip_other;
	/* Bounded preparation lanes, separate from the ordered I/O worker.
	 * No producer ever changes maps, stages extents or completes BIOs. */
	bool async_prepare;
	/* Read-only per-target threshold; the default preserves the qualified hand. */
	swapz_u8 work_conserving_hand_records;
	bool delta64_rescue_enabled;
	bool invalidate_cache_on_write_admit;
	swapz_u8 delta64_lz4_acceleration;
	struct workqueue_struct *preparation_workqueue;
	struct swapz_preparation_lane *preparation_lanes;
	swapz_u8 preparation_worker_count;
	/*
	 * ID150 candidate: submitting tasks may prepare accepted ordinary WRITEs
	 * using this bounded scratch pool. They never publish mappings or issue
	 * lower I/O. Claim failure falls back to the established producer/owner.
	 */
	bool submitter_prepare;
	struct swapz_submitter_lane *submitter_lanes;
	swapz_u8 submitter_lane_count;
	u64 submitter_lane_full_mask;
	atomic64_t submitter_lane_free_mask;
	atomic_t submitter_preparation_active;
	atomic_t submitter_preparation_active_max;
	u64 submitter_preparation_claims;
	u64 submitter_preparation_lane_misses;
	u64 submitter_preparation_page_misses;
	u64 submitter_owner_deferrals;
	/*
	 * ID175 ordered-domain owner. The ordered work item holds this mutex for
	 * its whole pass; an idle-lane submitter may only mutex_trylock() it from
	 * ->map. Whoever holds it is the sole planner/publisher/lower-WRITE owner.
	 * Lock order: ordered_owner before queue_lock; never the reverse.
	 */
	struct mutex ordered_owner;
#if defined(SWAPZ_ROUND031_DM_LZ4_SIDECAR_TEST)
	/* CI-only; no default struct growth, live upper BIO remains unchanged. */
	bool round031_defer_hypothetical_ack;
#endif
	/* Set only by the ordered-domain owner while a submitter dispatch flushes. */
	bool submitter_dispatch_active;
	u64 submitter_dispatches;
	u64 submitter_dispatch_declines;
	struct list_head preparation_incoming;
	/* Exact unclaimed preparation descriptors, protected by queue_lock. */
	swapz_u32 preparation_queued;
	struct swapz_prepared_page *preparation_pages;
	atomic64_t preparation_free_mask;
	/* Each producer lane owns input/predictor/LZ4 scratch and diagnostics.
	 * The ordered worker remains the sole planner/publisher/ACK owner. */
	atomic_t lower_write_active;
	/* Diagnostic only: zero outside synchronous lower-WRITE dm_io(). Read
	 * atomically by dmsetup status without taking ordered_owner. */
	atomic64_t sync_lower_write_started_ns;
	atomic_t preparation_workers_active;
	atomic_t preparation_workers_active_max;
	/*
	 * One opposite-end preparation token earned by ordered inline WRITE work.
	 * For a retained window the token may outlive swapz_process() and bridge
	 * the inter-BIO admission gap until the producer consumes it or the
	 * worker closes the window. This preserves one-for-one pacing without
	 * exposing worker-owned batch_count to ->map.
	 */
	atomic_t preparation_tail_credit;
	u64 preparation_producer_head_claims;
	u64 preparation_producer_tail_claims;
	u64 preparation_ordered_inline;
	u64 preparation_ordered_handoffs;
	u64 preparation_ordered_waits;
	u64 preparation_ordered_wait_wall_ns;
	u64 preparation_ordered_raw;
	u64 preparation_wave_kicks;
	atomic_t preparation_ready_current;
	atomic_t preparation_ready_max;
	atomic_t preparation_slots_in_use;
	atomic_t preparation_slots_in_use_max;
	bool work_conserving_window;
	u64 work_conserving_hand_closes;
	u64 work_conserving_dry_closes;
	u64 work_conserving_raw_not_ready;
	u64 work_conserving_compressed_ready;
	u64 work_conserving_raw_ready;
	/* Accepted retained work that waits while no lower WRITE is active. */
	u64 accepted_work_lower_idle_events;
	u64 accepted_work_lower_idle_ns;
	u64 accepted_work_lower_idle_start_ns;
	u64 accepted_work_lower_idle_accounted_until_ns;
	atomic64_t accepted_work_lower_idle_wake_ns;
	u64 accepted_work_lower_idle_undersized_batch_ns;
	u64 accepted_work_lower_idle_worker_unscheduled_ns;
	u64 accepted_work_lower_idle_preparing_head_ns;
	u64 accepted_work_lower_idle_no_ready_work_ns;
	u64 accepted_work_lower_idle_post_lower_ns;
	/*
	 * ID178 chronology and gap partitions: solely ordered_owner owned,
	 * except profile_epoch may WRITE_ONCE(lane_prev_valid, false).
	 * The asynchronous callback only publishes inflight->lower_end_ns.
	 */
	atomic64_t lane_profile_epoch;
	u64 lane_prev_epoch;
	u64 lane_prev_done_ns;
	u64 lane_prev_owner_ns;
	u64 lane_prev_published_ns;
	bool lane_prev_valid;
	/* End of the latest non-run lower WRITE (GC, single-page RAW, other). */
	u64 lane_foreign_write_end_ns;
	/* A foreground window flush is driving the synchronous engine. */
	bool lane_sync_window;
	/* The engine sealed lane_sync_run_pages; the next lower WRITE is it. */
	bool lane_sync_run_pending;
	u64 lane_sync_epoch;
	/* t3: when sealing of the next synchronous run started. */
	u64 lane_sync_seal_ns;
	u64 lane_sync_done_ns;
	swapz_u8 lane_sync_published_pages;
	swapz_u8 lane_sync_run_pages;
	u64 lane_gap_pending_owner_read_ns;
	u64 lane_gap_pending_owner_reads;
	u64 lane_runs_submitted;
	u64 lane_gap_runs;
	u64 lane_gap_wall_ns;
	u64 lane_gap_completion_wake_ns;
	u64 lane_gap_publication_ns;
	u64 lane_gap_no_work_ns;
	u64 lane_gap_admitted_unowned_ns;
	u64 lane_gap_staged_held_ns;
	u64 lane_gap_seal_ns;
	u64 lane_gap_foreign_runs;
	u64 lane_gap_foreign_ns;
	u64 lane_gap_unpaired_runs;
	u64 lane_gap_invalid;
	u64 lane_gap_successor_admitted_by_completion[SWAPZ_LANE_SUCCESSOR_BINS];
	u64 lane_gap_successor_owned_by_completion[SWAPZ_LANE_SUCCESSOR_BINS];
	u64 lane_gap_owner_read_ns;
	u64 lane_gap_owner_reads;
	/* Completion may run on completion_work concurrently with the worker. */
	atomic64_t ack_dwell_deferred_count;
	atomic64_t ack_dwell_deferred_ns;
	atomic64_t ack_dwell_deferred_bins[SWAPZ_LANE_DWELL_BINS];
	atomic64_t ack_dwell_immediate_count;
	atomic64_t ack_dwell_immediate_ns;
	atomic64_t ack_dwell_immediate_bins[SWAPZ_LANE_DWELL_BINS];
	/* Ordered-worker-owned EWMA of successful lower-WRITE service time and
	 * the windows closed by the derived device-relative idle bound. */
	u64 lower_write_service_ewma_ns;
	u64 idle_bound_closes;
	/* Per-block lower-WRITE service and per-page ordered LZ4 EWMAs. */
	u64 lower_write_block_service_ewma_ns;
	u64 ordered_lz4_page_ewma_ns;
	/*
	 * Ordered-worker-owned successful upper WRITE completions of a finalized
	 * K=1 run, held only within one worker invocation so the next ready
	 * window reaches the lower device before those bio_endio() wakeups.
	 */
	struct bio_list deferred_upper_completions;
	bool defer_upper_completions;
	/* One published batch, owned exclusively by the unbound completion work. */
	struct work_struct completion_work;
	struct bio_list completion_bios;
	atomic_t completion_active;
	u64 completion_offloaded_batches;
	u64 deferred_upper_completion_bios;
	u64 deferred_upper_completion_wall_ns;
	/* Diagnostic queue-depth samples at synchronous lower-WRITE boundaries. */
	u64 prep_lower_write_samples;
	u64 prep_lower_write_start_queued;
	u64 prep_lower_write_start_nonempty;
	u64 prep_lower_write_end_queued;
	u64 prep_lower_write_end_nonempty;
	/* Callback only queues the serialized worker; it never owns BIOs. */
	struct hrtimer retention_timer;
	spinlock_t queue_lock;
#if defined(SWAPZ_ROUND088_SELECTED_DM_CANDIDATE_TEST)
	/* Protected by queue_lock; zero registration_epoch means revoked. */
	struct swapz_round089_route original_route;
#endif
#if defined(SWAPZ_ROUND090_SELECTED_DM_COMPOSITION_TEST)
	/* Registry node is visible only under RCU; drain removes and crosses
	 * a grace period before dropping the independent capability.
	 */
	struct list_head original_registry;
	bool original_listed;
	struct swapz_ticket_cap original_cap;
	struct swapz_ticket_cap original_retired_cap;
	struct work_struct original_cap_release_work;
	struct swapz_shared_storage *original_storage;
	/* Explicit setup must supply independently owned decoder and two
	 * disjoint full pages, kept alive through ordered drain. The R094
	 * additional guarded trial supplies them; legacy composition does not.
	 */
	struct swapz_original_decoder_bridge *original_decoder_bridge;
	u8 *original_decode_scratch;
	u8 *original_decode_verified;
	/* Optional single import release slot, NOT an ordinary BIO limit. */
	atomic_t original_release_busy;
	struct swapz_ticket_ref original_release_ref;
	struct work_struct original_release_work;
#if defined(SWAPZ_ROUND094_TARGET_OWNER_TEST)
	/* Process-context lifecycle work is joined by serialized resume/drain.
	 * Only the ordered owner reads maps; queue_lock protects this bounded
	 * snapshot of logical pages 1..16, not the primary map.
	 */
	struct work_struct original_setup_work;
	struct work_struct original_teardown_work;
	u64 original_owner_session, original_owner_epoch;
	u64 original_snapshot_epoch;
	u32 original_generations[SWAPZ_ROUND094_GENERATION_PAGES];
	bool original_trial;
	bool original_bridge_ready;
	bool original_storage_ready;
	bool original_owner_closing;
	/* Serialized lifecycle: only a completed ordinary target drain sets this. */
	bool original_target_drained;
#if defined(SWAPZ_ROUND097_GATED_TARGET_TEST)
	/* Only the serialized lifecycle owns this allocation. Its embedded
	 * storage is the sole reserve/commit/relocate authority.
	 */
	struct swapz_shared_storage_decoder *original_gated_storage;
	bool original_epoch_consumed;
	bool original_retry_transferred;
#endif
#if defined(SWAPZ_ROUND098_SCOPED_TARGET_TEST)
	/* queue_lock: one immutable local hint per fresh broker session. The
	 * controller retains bdev until scope revocation and route grace.
	 * Never dereference the borrowed identity outside the controller lifetime.
	 */
	struct swapz_mm_trial_scope original_scope;
	u64 original_scope_used_session;
#if defined(SWAPZ_ROUND102_CONTROLLER_TEST)
	/* queue_lock protects capture inhibition; lifecycle serializes stop.
	 * Observation identity remains retained until a genuine external join. */
	bool original_scope_capture_stopped;
	int original_scope_stop_error;
	/* Durable value identity and the independently retained opened mapper.
	 * Route invalidation never consumes this ownership. Lifecycle serializes
	 * install/stop; queue_lock publishes the retained identity with the route. */
	struct swapz_trial_retained_scope original_retained_scope;
	struct file *original_scope_file;
#if defined(SWAPZ_ROUND104_INTEGRATION_TEST)
	/* Exact successful MM revoke permits the cap/storage close, not free
	 * or reuse. Retained identity survives until actual old-owner witness. */
	bool original_scope_mm_revoked;
	/* Set only after exact external join and MM revoke for final retirement.
	 * Lifecycle serialized; an explicitly retired table cannot resume I/O.
	 */
	bool original_scope_final_retirement;
	/* Scalar geometry survives route invalidation for the terminal map census. */
	u32 original_scope_first_logical, original_scope_page_count;
	int original_scope_finish_error;
#endif
#endif
#endif
#if defined(SWAPZ_SCOPED_TARGET_OBSERVATION)
	/* ordered_owner only during synchronous claimed commit; no BIO after
	 * return. The release slot has independent value tokens, no pointer.
	 */
	struct swapz_bio_ref *observation_commit;
	u64 observation_release_operation, observation_release_descriptor;
#if defined(SWAPZ_ROUND104_INTEGRATION_TEST)
	/* ordered_owner only: run-local extent token from actual publication.
	 * Never manufacture one for an older/unobserved map or relocation. */
	struct {
		u64 extent, gc_epoch;
		u32 generation;
		u8 compressed_sha256[32];
	} observation_extent_by_page[SWAPZ_ROUND094_GENERATION_PAGES];
	/* Synchronous lower-read hook, ordered_owner only. No BIO pointer or
	 * borrowed storage record is retained across decoder return. */
	u64 observation_read_operation, observation_read_extent;
	u32 observation_read_block, observation_read_length;
	u8 observation_read_sha256[32];
	bool observation_read_seen;
#endif
#endif
	int original_setup_error;
	int original_teardown_error;
#endif
#endif
	struct list_head incoming;
	bool accepting;
	bool failed;
	int last_error;

	struct swapz_authority authority;
	/* One reusable RAW transaction for the ordered owner. The foreground
	 * RAW path invokes GC only before staging its own transaction, and GC
	 * relocation is synchronous under ordered_owner; these uses never
	 * overlap. Keep the expanded RAM descriptors off the kernel stack.
	 */
	struct swapz_tx raw_io_transaction;
	struct swapz_gc_recovery gc_recovery;
	struct swapz_engine engine;
	struct swapz_map *maps;
	swapz_u16 *live_records;
	swapz_u8 *extent_classes;
	swapz_u8 *extent_sequence_delta;
	swapz_u32 *segment_sequence_base;
	swapz_u32 physical_blocks;
	swapz_u32 data_start_block;
	/* Header-declared Linux swap geometry. segment_backing_pages exists only
	 * when one or more complete 1MiB segments are skipped for bad pages. */
	swapz_u32 backing_last_page;
	swapz_u32 backing_bad_pages;
	swapz_u32 backing_layout_blocks;
	swapz_u32 backing_skipped_segments;
	swapz_u32 *segment_backing_pages;
	bool physical_backing;
	u64 backing_device_bytes;
	swapz_u32 logical_pages;

	/* Serialized, entirely preallocated normal reclaim path. */
	struct swapz_pending_bio batch[SWAPZ_MAX_RECORDS];
	struct swapz_compressed_page planned[SWAPZ_MAX_RECORDS];
	swapz_u8 planned_to_batch[SWAPZ_MAX_RECORDS];
	swapz_u8 used[SWAPZ_MAX_RECORDS];
	/* Separate GC metadata and compressed record storage. Foreground upper
	 * BIO descriptors/data stay immutable throughout an emergency cleaning. */
	struct swapz_pending_bio gc_pending[SWAPZ_MAX_RECORDS];
	struct swapz_compressed_page gc_planned[SWAPZ_MAX_RECORDS];
	swapz_u8 gc_to_pending[SWAPZ_MAX_RECORDS];
	swapz_u8 gc_used[SWAPZ_MAX_RECORDS];
	swapz_u8 gc_count;
	u8 *gc_bytes_store;
	swapz_u32 *gc_scores;  /* authoritative live compressed payload bytes */
	swapz_u32 *gc_io_scores; /* conservative read+write cost per victim */
	swapz_u16 *gc_min_live_blocks; /* proven per-survivor block bound */
	swapz_u32 *gc_segment_evictions; /* successful committed victim rotations */
	swapz_u32 *segment_mapped_pages; /* exact current logical maps per segment */
	swapz_u32 *segment_program_counts; /* logical allocator opens, not NAND wear */
	swapz_u32 *segment_first_page; /* exact current logical membership */
	swapz_u32 *segment_last_page;
	swapz_u32 *page_prev_in_segment;
	swapz_u32 *page_next_in_segment;
	swapz_u8 *segment_trimmed; /* successful whole-segment DISCARD since write */
	swapz_u8 *segment_roles; /* 1=foreground, 0=free GC reserve */
	swapz_u32 segment_count;
	/* Cached constructor-time byte counts. These are payload capacities of
	 * preallocated RAM state, not allocator/vmalloc bookkeeping overhead. */
	u64 authority_metadata_ram_bytes;
	u64 read_payload_cache_ram_bytes;
	swapz_u8 gc_cost_policy; /* 0=record count; 1=payload bytes; 2=I/O */
	u64 gc_selected_io_cost;
	u64 gc_no_headroom_skips;
	u64 gc_selected_live_bytes;
	u64 gc_selected_live_records;
	/* ID61 foreground-GC scaling/latency evidence. These counters observe
	 * existing serialized GC only; they never participate in victim choice. */
	u64 gc_choose_wall_ns;
	u64 gc_choose_calls;
	u64 gc_choose_map_entries;
	u64 gc_choose_segment_entries;
	u64 gc_relocation_map_entries;
	u64 gc_victims;
	u64 gc_role_rotations;
	u64 gc_destination_advances; /* successful recovery-only reserve degradation */
	u64 gc_roll_forwards; /* successful full-destination recovery handoffs */
	swapz_u32 gc_reserve_segments_initial;
	swapz_u32 gc_reserve_segments_current;
	swapz_u32 last_gc_victim;
	swapz_u32 last_gc_destination;
	u64 gc_pages;
	u64 gc_read_bytes;
	u64 gc_write_bytes;
	u64 gc_read_reqs;
	u64 gc_write_reqs;
	/* ID29 advisory lower discard of already-dead whole 1MiB segments. */
	u64 segment_discards_eligible;
	u64 segment_discards_issued;
	u64 segment_discards_completed;
	u64 segment_discards_unsupported;
	u64 segment_discards_failed;
	u64 segment_discard_sectors;
	u64 segment_discard_wall_ns;
	u64 segment_discards_skipped_already_trimmed;
	swapz_u8 batch_count;
	swapz_u8 max_window;
	/*
	 * One immutable physical lower-WRITE owner reuses
	 * engine.bulk_scratch/bulk_txs. Only the ordered worker publishes
	 * authority and upper BIO completions.
	 */
	struct swapz_inflight_write inflight_write;
	swapz_u8 inflight_count;
	swapz_u8 pipeline_active_max;
	u64 pipeline_async_runs;
	u64 pipeline_completed_runs;
	u64 pipeline_collected_pages;
	u64 pipeline_read_bypass_skips;
	u64 pipeline_finalize_waits;
	u64 pipeline_finalize_wait_wall_ns;
	/* Time after an asynchronous lower WRITE callback until the ordered owner
	 * finishes publication/abort and releases the immutable run slot. */
	u64 pipeline_post_lower_wall_ns;
	/* ID38 passive evidence: a nonempty ready window reached flush while
	 * the sole immutable lower run was genuinely unfinished. */
	u64 k1_ready_wait_windows;
	u64 k1_ready_wait_records;
	u64 k1_ready_wait_wall_ns;
	u64 k1_ready_wait_max_records;
	u64 k1_ready_wait_pack_ready;
	u64 k1_ready_wait_full;
	u64 k1_ready_wait_deadline;
	u64 k1_ready_wait_fence;
	u64 k1_ready_wait_other;
	/* Sum of per-slot occupancy; depth=2 may exceed wall time by overlap. */
	u64 pipeline_active_wall_ns;
	/* Admission coalescing is optional and bounded by one timer expiry.
	 * No write is published/ACKed until its actual lower I/O completes. */
	/* Explicitly opt-in, disabled at zero. Worker-owned finite window
	 * retention only: never changes original physical publication gate. */
	swapz_u8 retain_ms;
	u64 retain_worker_passes;
	u64 retain_timer_arms;
	u64 retain_timer_arm_skips;
	/*
	 * Adaptive retained-singleton policy. Two consecutive one-page
	 * worker-empty deadline closes prove that this stream has supplied no
	 * companion work despite receiving the full retention opportunity.
	 * Fast-close remains active only until real accepted concurrency appears.
	 */
	swapz_u8 singleton_deadline_streak;
	bool singleton_fast_close;
	/*
	 * Diagnostic-only attribution of the hard 2ms retention deadline.
	 * These four mutually exclusive sites must sum to close_deadline.
	 */
	u64 deadline_before_bio;
	u64 deadline_after_read;
	u64 deadline_worker_with_local;
	u64 deadline_worker_empty;
	u64 retained_read_bypasses;
	/*
	 * Successful retained reads serviced during the current accepted worker
	 * burst. Intermediate packed/fence commits may carry this finite service
	 * evidence forward; a true idle or hard ordering boundary clears it.
	 */
	swapz_u8 retained_window_read_bypasses;
	/* A zero/duplicate/raw/read fence interrupted a still-active accepted
	 * burst. This can release only a tiny dry residue, never predict arrivals. */
	bool retained_wave_interrupted;
	/* Worker-owned active-burst discriminator. READ service keeps a mixed
	 * accepted wave distinct from sustained WRITE-only tails without timers. */
	bool retained_wave_read_seen;
	/*
	 * Set only by a successful independent READ serviced while an existing
	 * two/three-record post-PACK tail is staged; reset on every nonempty
	 * window flush. Earlier READs cannot authorize a staged-only tail.
	 * Written and consumed only by the ordered worker.
	 */
	bool retained_post_pack_read_boundary;
	u64 packed_early_commits;
	u64 single_pack_deferrals;
	/*
	 * Only finite accepted work can justify extending a ready pack:
	 * remaining worker-local BIOs or BIOs already present in incoming
	 * when the local snapshot reaches its tail. Future arrivals do not.
	 */
	bool worker_has_immediate_followup;
	/*
	 * Useful pack geometry remains open until the learned retained-burst
	 * width. retained_tail_target is a one-shot target backed only by
	 * already-admitted FIFO evidence: either the residual tail after a
	 * packed commit or the accepted width sampled while the current first
	 * pack is still open. It never predicts or waits for future arrivals.
	 */
	bool single_pack_deferred;
	bool accepted_burst_pack_ready;
	u64 accepted_burst_extensions;
	u64 accepted_burst_tail_flushes;
	u64 accepted_burst_read_caps;
	swapz_u8 retained_burst_target;
	swapz_u8 retained_tail_target;
	/* A one-record post-PACK sample is too timing-sensitive to authorize
	 * another PACK_READY close. Keep that singleton open until a companion
	 * joins or the ordinary first-record retention deadline expires. */
	bool retained_single_tail_deferred;
	/* Exact lifecycle attribution for every sampled singleton deferral. */
	u64 single_tail_deferrals;
	u64 single_tail_companions;
	u64 win1_deadline_deferred_tail;
	u64 win1_idle_deferred_tail;
	u64 single_tail_other_clears;
	/* ID52 passive timing/service state; no field changes closure policy. */
	u64 single_tail_deferred_start_ns;
	bool single_tail_lower_done_seen;
	bool single_tail_read_bypass_seen;
	u64 single_tail_companion_age_le250us;
	u64 single_tail_companion_age_251_500us;
	u64 single_tail_companion_age_501_1000us;
	u64 single_tail_companion_age_gt1000us;
	u64 single_tail_companion_age_1001_1250us;
	u64 single_tail_companion_age_1251_1500us;
	u64 single_tail_companion_age_1501_1750us;
	u64 single_tail_companion_age_gt1750us;
	u64 single_tail_deadline_age_le250us;
	u64 single_tail_deadline_age_251_500us;
	u64 single_tail_deadline_age_501_1000us;
	u64 single_tail_deadline_age_gt1000us;
	u64 single_tail_companion_after_lower_done;
	u64 single_tail_companion_after_read_bypass;
	u64 single_tail_companion_after_both;
	u64 single_tail_deadline_after_lower_done;
	u64 single_tail_deadline_after_read_bypass;
	u64 single_tail_deadline_after_both;
	swapz_u8 retained_chain_completed;
	bool pack_close_pending_tail_sample;
	u64 window_records_total;
	/* Worker-owned telemetry only; status is a diagnostic snapshot. */
	enum swapz_window_close_reason next_window_close;
	u64 window_close_reasons[SWAPZ_CLOSE_REASON_COUNT];
	/* Joint diagnostic: which primary closure actually produced win1. */
	u64 one_page_close_reasons[SWAPZ_CLOSE_REASON_COUNT];
	/* Mutually exclusive attribution for one-page PACK_READY closes. */
	u64 win1_pack_tail_target;
	u64 win1_pack_read_bypass;
	u64 win1_pack_wave_interrupted;
	/* Mutually exclusive primary attribution for every PACK_READY window. */
	enum swapz_pack_close_cause next_pack_close_cause;
	enum swapz_burst_close_site next_burst_close_site;
	swapz_u8 next_burst_close_target;
	u64 pack_close_tail_target;
	u64 pack_close_tail_target_le4;
	/* Passive exact attribution for small sampled-tail PACK_READY closes. */
	u64 pack_close_tail_target_2;
	u64 pack_close_tail_target_3;
	u64 pack_close_tail_target_4;
	u64 pack_close_burst_target;
	u64 pack_close_service_dry;
	/* ID55: passive attribution inside the learned burst-target bucket. */
	u64 pack_close_burst_admission;
	u64 pack_close_burst_worker;
	u64 pack_close_burst_target_le4;
	u64 pack_close_burst_target_5_8;
	u64 pack_close_burst_target_9_16;
	u64 pack_close_burst_target_17_64;
	u64 pack_close_burst_count_le4;
	u64 pack_close_burst_count_5_8;
	u64 pack_close_burst_count_9_16;
	u64 pack_close_burst_count_17_64;
	u64 pack_close_burst_overshoot;
	/* ID56: passive post-PACK_READY tail-sample timing evidence. */
	u64 pack_tail_samples;
	u64 pack_tail_zero_inflight;
	u64 pack_tail_zero_idle;
	u64 pack_tail_one_inflight;
	u64 pack_tail_one_idle;
	u64 pack_tail_many_inflight;
	u64 pack_tail_many_idle;
	u64 burst_target_grows;
	u64 burst_target_shrinks;
	/* Passive causal attribution for every actual learned-target shrink. */
	u64 burst_shrink_after_read_bypass;
	u64 burst_shrink_other;
	u64 burst_shrink_target_le8;
	u64 burst_shrink_target_9_32;
	u64 burst_shrink_target_gt32;
	u64 window_gc_pressure;
	/* First accepted record -> flush entry, excluding physical I/O. */
	u64 window_first_ns;
	u64 window_age_sum_ns;
	u64 window_age_max_ns;
	u64 window_age_le_100us;
	u64 window_age_101_1000us;
	u64 window_age_gt_1000us;
	u64 window_size_counts[SWAPZ_MAX_RECORDS + 1];
	u64 window_bins[6]; /* 1,2,3-4,5-8,9-16,17-64 */
	u8 *batch_bytes;       /* VMALLOC: 64 * 4KiB output slots */
	u8 *input_page;        /* VMALLOC: 4KiB copy from upper bio */
	u8 *predictor_page;    /* 4KiB delta64 transform/decode scratch */
	u8 *delta64_candidate_page; /* predictor-first candidate output */
	u8 *read_page;         /* VMALLOC: 4KiB decompressed upper bio */
	u8 *read_compressed;   /* VMALLOC: 4KiB compressed record buffer */
	void *lz4_workmem;
	u64 logical_write_bytes;
	/* Concurrent admission and successful foreground commit observations. */
	atomic64_t verified_zswap_origin_admitted;
	atomic64_t foreground_committed_verified_zswap_writeback;
	/* Count actual upper WRITE BIO completions, including injected failure.
	 * These are completion observations, not lower submitted bytes. */
	atomic64_t upper_write_completed_ok;
	atomic64_t upper_write_completed_err;
	/* DM clone->original completion boundary, never a media-write proxy. */
	atomic64_t endio_write_seen_ok;
	atomic64_t endio_write_seen_err;
	atomic64_t endio_write_forced_err;
	u64 logical_read_bytes;
	u64 physical_write_bytes;
	u64 physical_write_reqs;
	u64 physical_read_bytes;
	u64 physical_read_reqs;
	/* Submitted I/O, including failed/torn lower requests. These counters
	 * are NOT completed or proven-media bytes; never mix the two. */
	u64 lower_write_submitted_bytes;
	u64 lower_write_submitted_reqs;
	/* Null_blk-only, pre-submission lower WRITE fault injection. It tests
	 * upper error propagation, NOT partially completed device writes. */
	u32 write_fault_nth;
	u64 write_fault_calls;
	u64 write_fault_injected;
	/* Null_blk-only, pre-submission lower READ fault injection. Reads may
	 * execute on bounded helpers, so call/injection counters are atomic. */
	u32 read_fault_nth;
	atomic64_t read_fault_calls;
	atomic_t read_fault_injected;
	/* Null_blk-only synthetic codec errno. The selected owner injects once
	 * before compression and the normal target path must fail closed. */
	u32 codec_fault_owner;
	atomic64_t codec_fault_calls;
	atomic_t codec_fault_injected;
	u64 lower_read_submitted_bytes;
	u64 lower_read_submitted_reqs;
	struct swapz_flush_meter flush_meter;
	/* Ordered-owner only: FUA lower completion includes its cache flush
	 * before engine/RAW authority may publish the next generation. */
	bool prepublication_fua;
	u64 worker_requeues;
	u64 one_page_windows;
	u64 compressed_pages;
	u64 raw_pages;
	/* Successfully acknowledged all-zero logical writes needing no data I/O. */
	u64 zero_elided_pages;
	/*
	 * Attempt-side histogram, NOT acknowledged logical writes or media
	 * occupancy. Only user-supplied foreground 4KiB WRITE pages enter
	 * this histogram; GC copies, verification and synthetic readback do
	 * not. Samples can include later failed / aborted windows.
	 * Index 0..4: successful LZ4 <=256/1024/2048/3072/3568 bytes;
	 * index 5: LZ4 did not fit SWAPZ_MAX_COMPRESSED -> raw fallback.
	 */
	u64 lz4_attempts;
	/* Foreground attempt-side diagnostics, including speculative preparation
	 * later aborted before publication. Each worker owns its accumulator;
	 * only status sums them. Payload savings are not lower-device savings. */
	struct swapz_delta64_stats ordered_delta64;
	/* Cumulative monotonic wall-time diagnostics; includes warmup and
	 * oracle, NOT CPU cycles and NOT a measurement-interval delta. */
	u64 lz4_wall_ns;
	u64 decode_wall_ns;
	/*
	 * Explicit RAM-copy attribution. Producer and ordered write paths keep
	 * separate single-writer accumulators and are summed only for status.
	 * Bytes count successful explicit copies, not LZ4's own memory traffic.
	 */
	u64 ordered_write_copy_wall_ns;
	u64 ordered_write_copy_bytes;
	u64 ordered_direct_lz4_pages;
	u64 ordered_copy_fallback_pages;
	/* Upper BIO shape and memory-input observation counters (ID43). */
	u64 bio_segments_gt1;
	u32 bio_segments_max;
	u64 bio_nonzero_offset;
	u64 bio_compound_folio_pages;
	u64 read_copy_wall_ns;
	u64 read_copy_bytes;
	u64 window_sort_wall_ns;
	u64 window_commit_wall_ns;
	/* Engine commit wall time with synchronous lower-WRITE wait removed. */
	u64 window_commit_nonio_wall_ns;
	u64 engine_plan_wall_ns;
	u64 engine_pack_wall_ns;
	u64 engine_publish_wall_ns;
	u64 engine_publish_crc_wall_ns;
	/* Targeted-read engine wall time with synchronous lower-READ wait removed. */
	u64 read_engine_nonio_wall_ns;
	u64 gc_wall_ns;
	u64 lower_read_wall_ns;
	u64 lower_write_wall_ns;
	/*
	 * Callback residency wall time includes sleep and scheduler delay.
	 * Scheduler-accounted worker CPU samples intentionally exclude those
	 * intervals; direct sum_exec_runtime reads can conservatively miss the
	 * current unaccounted slice but never turn sleep into CPU time.
	 */
	u64 ordered_worker_wall_ns;
	u64 ordered_worker_cpu_ns;
	/*
	 * ID114 passive K=1 profiling. These counters never participate in
	 * scheduling or representation choice. Admission timing ends when the
	 * ordered worker first owns the WRITE descriptor. sync4 timing covers
	 * only a successful four-record synchronous window; the reissue gap is
	 * previous successful sync4 completion -> next successful sync4 start.
	 */
	u64 write_admit_worker_samples;
	u64 write_admit_worker_wall_ns;
	u64 sync4_windows;
	u64 sync4_wall_ns;
	u64 sync4_lower_write_ns;
	u64 sync4_nonio_ns;
	u64 sync4_reissue_samples;
	u64 sync4_reissue_gap_ns;
	u64 sync4_last_done_ns;
	/* Retained status-ABI field for the retired ID39 helper; remains zero. */
	u64 read_worker_cpu_ns;
	u64 ordered_crc_wall_ns;
	/* Completed synchronous lower WRITE callbacks by wall-wait duration;
	 * nested in lower_write_wall_ns, not hardware command latency. */
	u64 write_wait_le_1ms;
	u64 write_wait_1_to_4ms;
	u64 write_wait_gt_4ms;
	u64 lz4_accepted_bytes;
	u64 lz4_size_bins[6];
	u64 discard_pages;
	u64 windows;
	u64 reordered_records;
	u64 io_failures;
};

/*
 * The ordered commit owner observes a descriptor before upper completion.
 * All four foreground-authority success paths hold ordered_owner; the lower
 * callback only wakes that owner. Never count a repeated completion hook,
 * reissued/failed BIO, or GC copy as a second authenticated foreground WRITE.
 * This flag is reset at every accepted per-BIO descriptor initialization.
 */
/* ROUND058_DM_INGRESS_HELPERS_START */
#if defined(SWAPZ_ROUND058_DM_INGRESS_LIFETIME_TEST)
/*
 * Observe only while DM itself owns a live target and BIO. The shared bvec,
 * bdev and source swap entry are borrowed identities, NOT retained leases.
 * A complete shape never grants external compressed-import authorization.
 */
static __used noinline int swapz_round058_dm_ingress_refuse(
		const struct dm_target *target, const struct swapz_dm *ctx,
		const struct bio *upper_bio,
		struct swapz_round058_dm_observation *observation)
{
	sector_t relative_sector;
	struct bio_vec vector;

	if (!observation)
		return -EINVAL;
	/* Reset even when this per-BIO memory was used by a prior submission. */
	memset(observation, 0, sizeof(*observation));
	if (!target || !ctx || !upper_bio)
		return -EINVAL;
	if (!READ_ONCE(ctx->accepting) || smp_load_acquire(&ctx->failed))
		return -ESHUTDOWN;
	if (target->private != ctx || ctx->target != target ||
	    !ctx->maps || ctx->authority.maps != ctx->maps ||
	    target->len % SWAPZ_SECTORS ||
	    target->len / SWAPZ_SECTORS != ctx->logical_pages)
		return -ESTALE;
	if (bio_op(upper_bio) != REQ_OP_WRITE ||
	    !(upper_bio->bi_opf & REQ_SWAP) ||
	    upper_bio->bi_iter.bi_size != SWAPZ_BLOCK_BYTES ||
	    bio_sectors(upper_bio) != SWAPZ_SECTORS ||
	    !(upper_bio->bi_flags & (1U << BIO_CLONED)))
		return -EOPNOTSUPP;
	/* These are the DM target-relative sectors, NOT original swapfile or
	 * underlying backing-device sectors; protect the whole eight-sector page.
	 */
	relative_sector = upper_bio->bi_iter.bi_sector;
	if (relative_sector % SWAPZ_SECTORS ||
	    relative_sector >= target->len ||
	    SWAPZ_SECTORS > target->len - relative_sector)
		return -ERANGE;
	if (!upper_bio->bi_io_vec || !upper_bio->bi_bdev ||
	    upper_bio->bi_vcnt != 1U ||
	    upper_bio->bi_iter.bi_idx || upper_bio->bi_iter.bi_offset)
		return -EMSGSIZE;
	vector = bio_iter_iovec(upper_bio, upper_bio->bi_iter);
	if (!vector.bv_page || vector.bv_offset ||
	    vector.bv_len != SWAPZ_BLOCK_BYTES)
		return -EMSGSIZE;

	observation->target = target;
	observation->context = ctx;
	observation->upper_bio = upper_bio;
	observation->device = upper_bio->bi_bdev;
	observation->borrowed_clone_vectors = upper_bio->bi_io_vec;
	observation->authority_maps_at_admission = ctx->maps;
	observation->target_sectors_at_admission = target->len;
	observation->target_relative_sector = relative_sector;
	observation->shape_observed = true;
	/* A live clone shape is not a source-owner/DM SRCU/codec/durable lease. */
	return -EOPNOTSUPP;
}

/* The ordered owner calls this before bio_endio() invalidates per-BIO data. */
static __used noinline int swapz_round058_dm_terminal_refuse(
		const struct swapz_dm *ctx, const struct bio *upper_bio,
		struct swapz_round058_dm_observation *observation)
{
	if (!observation)
		return -EINVAL;
	if (observation->terminal)
		return -EALREADY;
	/* A failed/stale observation is also terminal, never resurrectable. */
	observation->terminal = true;
	if (!observation->shape_observed)
		return -EOPNOTSUPP;
	if (!ctx || !upper_bio || observation->context != ctx ||
	    observation->upper_bio != upper_bio ||
	    observation->target != ctx->target ||
	    ctx->target->private != ctx ||
	    ctx->target->len != observation->target_sectors_at_admission ||
	    ctx->target->len % SWAPZ_SECTORS ||
	    ctx->target->len / SWAPZ_SECTORS != ctx->logical_pages ||
	    ctx->maps != observation->authority_maps_at_admission ||
	    ctx->authority.maps != observation->authority_maps_at_admission ||
	    observation->borrowed_clone_vectors != upper_bio->bi_io_vec ||
	    observation->device != upper_bio->bi_bdev ||
	    observation->target_relative_sector != upper_bio->bi_iter.bi_sector ||
	    upper_bio->bi_iter.bi_size != SWAPZ_BLOCK_BYTES ||
	    bio_sectors(upper_bio) != SWAPZ_SECTORS ||
	    upper_bio->bi_vcnt != 1U ||
	    upper_bio->bi_iter.bi_idx || upper_bio->bi_iter.bi_offset ||
	    bio_op(upper_bio) != REQ_OP_WRITE ||
	    !(upper_bio->bi_opf & REQ_SWAP) ||
	    !(upper_bio->bi_flags & (1U << BIO_CLONED)))
		return -ESTALE;
	/* These matching scalar identities cannot prevent table ABA/reuse or
	 * provide a source/SRCU lease. They only reject visible table drift.
	 * ->postsuspend may close admission while accepted BIOs drain.
	 * Do not reject its completion solely because ctx->accepting is false.
	 */
	if (smp_load_acquire(&ctx->failed))
		return -ESHUTDOWN;
	observation->terminal_shape_preserved = true;
	return -EOPNOTSUPP;
}

/* The live DM ->end_io callback owns the same target BIO until it returns. */
static __used noinline int swapz_round058_dm_endio_refuse(
		const struct dm_target *target, const struct bio *upper_bio,
		struct swapz_round058_dm_observation *observation)
{
	if (!observation)
		return -EINVAL;
	if (observation->endio_seen)
		return -EALREADY;
	observation->endio_seen = true;
	if (!observation->shape_observed)
		return -EOPNOTSUPP;
	/* Terminal invalidation is monotonic even if BIO fields are restored. */
	if (!target || !upper_bio || !observation->terminal ||
	    !observation->terminal_shape_preserved ||
	    observation->target != target ||
	    observation->context != target->private ||
	    observation->context->target != target ||
	    target->len != observation->target_sectors_at_admission ||
	    target->len % SWAPZ_SECTORS ||
	    target->len / SWAPZ_SECTORS != observation->context->logical_pages ||
	    observation->context->maps != observation->authority_maps_at_admission ||
	    observation->context->authority.maps != observation->authority_maps_at_admission ||
	    observation->upper_bio != upper_bio ||
	    observation->device != upper_bio->bi_bdev ||
	    observation->borrowed_clone_vectors != upper_bio->bi_io_vec ||
	    observation->target_relative_sector != upper_bio->bi_iter.bi_sector ||
	    upper_bio->bi_iter.bi_size != SWAPZ_BLOCK_BYTES ||
	    bio_sectors(upper_bio) != SWAPZ_SECTORS ||
	    upper_bio->bi_vcnt != 1U ||
	    upper_bio->bi_iter.bi_idx || upper_bio->bi_iter.bi_offset ||
	    bio_op(upper_bio) != REQ_OP_WRITE ||
	    !(upper_bio->bi_opf & REQ_SWAP) ||
	    !(upper_bio->bi_flags & (1U << BIO_CLONED)))
		return -ESTALE;
	if (smp_load_acquire(&observation->context->failed))
		return -ESHUTDOWN;
	return -EOPNOTSUPP;
}
#endif /* SWAPZ_ROUND058_DM_INGRESS_LIFETIME_TEST */
/* ROUND058_DM_INGRESS_HELPERS_END */

static void swapz_count_verified_zswap_writeback_commit(struct swapz_dm *ctx,
							struct bio *bio)
{
	struct swapz_bio_ref *entry =
		dm_per_bio_data(bio, sizeof(*entry));

	if (entry->write_origin != SWAPZ_WRITE_ORIGIN_ZSWAP_STORED_WRITEBACK ||
	    entry->origin_commit_counted)
		return;
	entry->origin_commit_counted = true;
	atomic64_inc(&ctx->foreground_committed_verified_zswap_writeback);
}

/* Round025: compile-only source-authentic map/GC/ACK fence. The ordered
 * worker alone owns ctx->authority.maps; neither current map generation nor
 * a caller-presented GC epoch proves an independently sourced Linux
 * swap-slot allocation epoch or refcounted compressed BIO owner.
 */
#if defined(SWAPZ_ROUND024_DM_IMPORT_KBUILD_PROBE)
static __used noinline int swapz_round025_dm_authority_kbuild_probe(
		const struct swapz_dm *ctx, const struct bio *upper_bio,
		const struct swapz_zswap_admission_transaction *transaction,
		swapz_u64 observed_gc_epoch, int lower_error,
		swapz_u32 actual_lower_write_bytes)
{
	const struct swapz_map *current_map;
	swapz_u32 logical_page;

	if (!ctx || !upper_bio || !transaction ||
	    !ctx->authority.maps || !transaction->record.logical_page ||
	    transaction->record.logical_page >= ctx->authority.logical_pages)
		return -EOPNOTSUPP;
	logical_page = (swapz_u32)transaction->record.logical_page;
	current_map = &ctx->authority.maps[logical_page];
	if (!current_map->valid ||
	    current_map->generation != transaction->record.generation ||
	    observed_gc_epoch != transaction->record.gc_epoch)
		return -ESTALE;
	if (current_map->raw ||
	    current_map->payload_length != transaction->record.compressed_length ||
	    current_map->payload_crc32c != transaction->record.compressed_crc32c)
		return -EOPNOTSUPP;
	if (bio_op(upper_bio) != REQ_OP_WRITE ||
	    !(upper_bio->bi_opf & REQ_SWAP) ||
	    upper_bio->bi_iter.bi_size != SWAPZ_BLOCK_BYTES ||
	    transaction->phase != SWAPZ_ZSWAP_ADMISSION_DURABLE ||
	    transaction->upper_write_ack_count || transaction->teardown_started ||
	    lower_error || !transaction->physical_extent_bytes ||
	    actual_lower_write_bytes != transaction->physical_extent_bytes)
		return -EOPNOTSUPP;
	/* Even matching map fields do not authenticate the source BIO owner,
	 * lower durability or a GC epoch owned by DM. No map or ACK mutation.
	 */
	return -EOPNOTSUPP;
}
#endif /* SWAPZ_ROUND025_DM_AUTHORITY_KBUILD_PROBE */

#if defined(SWAPZ_ROUND024_DM_IMPORT_KBUILD_PROBE)
/* ROUND026_DM_SNAPSHOT_START */
/*
 * Round026: read-only, ordered-owner MAP witness; NOT compressed admission.
 * A snapshot is only valid while the caller serializes both capture and
 * revalidation with ctx->ordered_owner, and before that ctx is torn down.
 * A real DM generation, extent sequence and GC state cannot authenticate a
 * Linux swap-slot allocation epoch or cloned compressed BIO owner.
 */
struct swapz_round026_dm_read_snapshot {
	struct swapz_map mapping;
	swapz_u32 logical_page;
	swapz_u32 extent_sequence;
	swapz_u32 gc_destination;
	swapz_u32 gc_forbidden_victim;
	swapz_u8 gc_allocation;
	swapz_u8 recovery_active;
};

static __used noinline int swapz_round026_dm_capture_read_snapshot(
		const struct swapz_dm *ctx, swapz_u32 logical_page,
		struct swapz_round026_dm_read_snapshot *snapshot)
{
	struct swapz_round026_dm_read_snapshot captured = {};
	const struct swapz_map *current_map;
	swapz_u32 extent_bytes;
	int error;

	if (!snapshot)
		return -EINVAL;
	/* Failed captures never leak an earlier witness to a reused caller. */
	memset(snapshot, 0, sizeof(*snapshot));
	if (!ctx || !ctx->authority.maps ||
	    ctx->authority.maps != ctx->maps ||
	    logical_page >= ctx->authority.logical_pages ||
	    !ctx->authority.physical_blocks)
		return -EOPNOTSUPP;
	lockdep_assert_held(&ctx->ordered_owner);
	if (!ctx->accepting || smp_load_acquire(&ctx->failed))
		return -ESHUTDOWN;
	current_map = &ctx->authority.maps[logical_page];
	if (!current_map->valid)
		return -ENODATA;
	/* Today's original 4096-byte RAW is never a compressed sideband. */
	if (current_map->raw)
		return -EOPNOTSUPP;
	if (current_map->extent_blocks != 1U &&
	    current_map->extent_blocks != 2U &&
	    current_map->extent_blocks != 4U)
		return -EUCLEAN;
	if (current_map->start_block >= ctx->authority.physical_blocks ||
	    current_map->extent_blocks >
		    ctx->authority.physical_blocks - current_map->start_block ||
	    current_map->start_block % SWAPZ_SEGMENT_BLOCKS +
		    current_map->extent_blocks > SWAPZ_SEGMENT_BLOCKS)
		return -EUCLEAN;
	extent_bytes = (swapz_u32)current_map->extent_blocks *
		       SWAPZ_BLOCK_BYTES;
	if (!current_map->generation || !current_map->payload_length ||
	    current_map->payload_length > SWAPZ_MAX_COMPRESSED ||
	    current_map->payload_offset > extent_bytes ||
	    current_map->payload_length >
		    extent_bytes - current_map->payload_offset)
		return -EUCLEAN;
	error = swapz_extent_sequence_lookup(&ctx->authority,
					     current_map->start_block,
					     &captured.extent_sequence);
	if (error)
		return error;
	/* No GC epoch is minted by these fields. They are only a conservative
	 * local read/relocation fence, not externally transferable identity.
	 */
	captured.mapping = *current_map;
	captured.logical_page = logical_page;
	captured.gc_destination = ctx->authority.gc_destination;
	captured.gc_forbidden_victim = ctx->authority.gc_forbidden_victim;
	captured.gc_allocation = ctx->authority.gc_allocation;
	captured.recovery_active = ctx->gc_recovery.active;
	*snapshot = captured;
	return 0;
}

static __used noinline int swapz_round026_dm_revalidate_and_refuse(
		const struct swapz_dm *ctx,
		const struct swapz_round026_dm_read_snapshot *before_read,
		const struct bio *upper_read,
		const struct swapz_zswap_admission_transaction *transaction,
		int lower_error, swapz_u32 actual_lower_read_bytes)
{
	struct swapz_round026_dm_read_snapshot current_snapshot = {};
	int error;

	if (!before_read || !ctx || !upper_read || !transaction)
		return -EOPNOTSUPP;
	error = swapz_round026_dm_capture_read_snapshot(
			ctx, before_read->logical_page, &current_snapshot);
	if (error)
		return error == -ENODATA ? -ESTALE : error;
	/* A relocated extent may retain the SAME logical generation.
	 * Compare the whole volatile map descriptor and indexed extent
	 * sequence, not only caller-presented generation or GC epoch.
	 */
	if (before_read->mapping.start_block != current_snapshot.mapping.start_block ||
	    before_read->mapping.generation != current_snapshot.mapping.generation ||
	    before_read->mapping.raw != current_snapshot.mapping.raw ||
	    before_read->mapping.valid != current_snapshot.mapping.valid ||
	    before_read->mapping.extent_blocks != current_snapshot.mapping.extent_blocks ||
	    before_read->mapping.payload_offset != current_snapshot.mapping.payload_offset ||
	    before_read->mapping.payload_length != current_snapshot.mapping.payload_length ||
	    before_read->mapping.payload_crc32c != current_snapshot.mapping.payload_crc32c ||
	    before_read->mapping.record_index != current_snapshot.mapping.record_index ||
	    before_read->extent_sequence != current_snapshot.extent_sequence ||
	    before_read->gc_destination != current_snapshot.gc_destination ||
	    before_read->gc_forbidden_victim != current_snapshot.gc_forbidden_victim ||
	    before_read->gc_allocation != current_snapshot.gc_allocation ||
	    before_read->recovery_active != current_snapshot.recovery_active ||
	    transaction->record.logical_page != current_snapshot.logical_page ||
	    transaction->record.generation != current_snapshot.mapping.generation)
		return -ESTALE;
	if (bio_op(upper_read) != REQ_OP_READ ||
	    !(upper_read->bi_opf & REQ_SWAP) ||
	    upper_read->bi_iter.bi_size != SWAPZ_BLOCK_BYTES ||
	    transaction->phase != SWAPZ_ZSWAP_ADMISSION_ACKED ||
	    transaction->upper_write_ack_count != 1U ||
	    transaction->teardown_started)
		return -EOPNOTSUPP;
	if (lower_error ||
	    actual_lower_read_bytes !=
		    (swapz_u32)current_snapshot.mapping.extent_blocks * SWAPZ_BLOCK_BYTES)
		return -EIO;
	if (transaction->record.compressed_length !=
		    current_snapshot.mapping.payload_length ||
	    transaction->record.compressed_crc32c !=
		    current_snapshot.mapping.payload_crc32c)
		return -EBADMSG;
	/* Even a byte-for-byte stable DM snapshot, durable read and apparent
	 * ACK do not prove SOURCE allocator epoch, original SHA or owned BIO.
	 * Do not publish, decode to an upper BIO or return success.
	 */
	return -EOPNOTSUPP;
}
/* ROUND026_DM_SNAPSHOT_END */
#endif /* SWAPZ_ROUND026_DM_SNAPSHOT_KBUILD_PROBE */

static int swapz_maybe_inject_read_fault(struct swapz_dm *ctx)
{
	s64 call;

	if (unlikely(!ctx->read_fault_nth))
		return 0;
	call = atomic64_inc_return(&ctx->read_fault_calls);
	if (call != (s64)ctx->read_fault_nth)
		return 0;
	if (atomic_cmpxchg(&ctx->read_fault_injected, 0, 1))
		return 0;
	return -EIO;
}

static int swapz_maybe_inject_codec_fault(
	struct swapz_dm *ctx, enum swapz_codec_fault_owner owner)
{
	if (unlikely(ctx->codec_fault_owner != (u32)owner))
		return 0;
	atomic64_inc(&ctx->codec_fault_calls);
	if (atomic_cmpxchg(&ctx->codec_fault_injected, 0, 1))
		return 0;
	return -EIO;
}

static u64 swapz_worker_cpu_sample(void)
{
	return READ_ONCE(current->se.sum_exec_runtime);
}

static void swapz_account_worker_runtime(u64 *wall_counter, u64 wall_start_ns,
					 u64 *cpu_counter, u64 cpu_start_ns)
{
	u64 cpu_end_ns = swapz_worker_cpu_sample();

	*wall_counter += swapz_elapsed_ns(wall_start_ns, ktime_get_ns());
	*cpu_counter += swapz_elapsed_ns(cpu_start_ns, cpu_end_ns);
}

static void swapz_delta64_stats_add(struct swapz_delta64_stats *total,
				    const struct swapz_delta64_stats *part)
{
#define SWAPZ_ADD_DELTA64_FIELD(field) total->field += READ_ONCE(part->field)
	SWAPZ_ADD_DELTA64_FIELD(eligible);
	SWAPZ_ADD_DELTA64_FIELD(classifier_pass);
	SWAPZ_ADD_DELTA64_FIELD(attempts);
	SWAPZ_ADD_DELTA64_FIELD(adopted);
	SWAPZ_ADD_DELTA64_FIELD(direct_adopted);
	SWAPZ_ADD_DELTA64_FIELD(first_lz4_skipped);
	SWAPZ_ADD_DELTA64_FIELD(raw_rescues);
	SWAPZ_ADD_DELTA64_FIELD(lz4_rescues);
	SWAPZ_ADD_DELTA64_FIELD(pack_eligible);
	SWAPZ_ADD_DELTA64_FIELD(pack_attempts);
	SWAPZ_ADD_DELTA64_FIELD(pack_cliff_crossings);
	SWAPZ_ADD_DELTA64_FIELD(pack_adopted);
	SWAPZ_ADD_DELTA64_FIELD(score_0_7);
	SWAPZ_ADD_DELTA64_FIELD(score_8_15);
	SWAPZ_ADD_DELTA64_FIELD(score_16_23);
	SWAPZ_ADD_DELTA64_FIELD(score_ge24);
	SWAPZ_ADD_DELTA64_FIELD(payload_bytes_saved);
	SWAPZ_ADD_DELTA64_FIELD(raw_payload_bytes_saved);
	SWAPZ_ADD_DELTA64_FIELD(lz4_payload_bytes_saved);
	SWAPZ_ADD_DELTA64_FIELD(transform_calls);
	SWAPZ_ADD_DELTA64_FIELD(transform_wall_ns);
	SWAPZ_ADD_DELTA64_FIELD(wall_ns);
#undef SWAPZ_ADD_DELTA64_FIELD
}

static void swapz_preparation_totals_snapshot(
	const struct swapz_dm *ctx, struct swapz_preparation_totals *total)
{
	swapz_u8 index;

	memset(total, 0, sizeof(*total));
	if (!ctx->preparation_lanes)
		return;
	for (index = 0; index < ctx->preparation_worker_count; ++index) {
		const struct swapz_preparation_lane *lane =
			&ctx->preparation_lanes[index];

		swapz_delta64_stats_add(&total->delta64, &lane->delta64);
		total->lz4_wall_ns += READ_ONCE(lane->lz4_wall_ns);
		total->lower_write_overlap_ns += READ_ONCE(lane->lower_write_overlap_ns);
		total->copy_wall_ns += READ_ONCE(lane->copy_wall_ns);
		total->copy_bytes += READ_ONCE(lane->copy_bytes);
		total->mapped_snapshot_pages += READ_ONCE(lane->mapped_snapshot_pages);
		total->copy_fallback_pages += READ_ONCE(lane->copy_fallback_pages);
		total->crc_wall_ns += READ_ONCE(lane->crc_wall_ns);
		total->worker_wall_ns += READ_ONCE(lane->worker_wall_ns);
		total->worker_cpu_ns += READ_ONCE(lane->worker_cpu_ns);
		total->prepared_during_lower_write +=
			READ_ONCE(lane->prepared_during_lower_write);
		total->prepared_pages += READ_ONCE(lane->prepared_pages);
		total->lz4_attempts += READ_ONCE(lane->lz4_attempts);
		total->lz4_accepted_bytes += READ_ONCE(lane->lz4_accepted_bytes);
		total->lz4_size_bins[0] += READ_ONCE(lane->lz4_size_bins[0]);
		total->lz4_size_bins[1] += READ_ONCE(lane->lz4_size_bins[1]);
		total->lz4_size_bins[2] += READ_ONCE(lane->lz4_size_bins[2]);
		total->lz4_size_bins[3] += READ_ONCE(lane->lz4_size_bins[3]);
		total->lz4_size_bins[4] += READ_ONCE(lane->lz4_size_bins[4]);
		total->lz4_size_bins[5] += READ_ONCE(lane->lz4_size_bins[5]);
		total->late_results_discarded += READ_ONCE(lane->late_results_discarded);
	}
}

static void swapz_submitter_totals_snapshot(
	const struct swapz_dm *ctx, struct swapz_preparation_totals *total)
{
	swapz_u8 index;

	memset(total, 0, sizeof(*total));
	if (!ctx->submitter_lanes)
		return;
	for (index = 0; index < ctx->submitter_lane_count; ++index) {
		const struct swapz_submitter_lane *lane =
			&ctx->submitter_lanes[index];

		swapz_delta64_stats_add(&total->delta64, &lane->delta64);
		total->lz4_wall_ns += READ_ONCE(lane->lz4_wall_ns);
		total->copy_wall_ns += READ_ONCE(lane->copy_wall_ns);
		total->copy_bytes += READ_ONCE(lane->copy_bytes);
		total->mapped_snapshot_pages += READ_ONCE(lane->mapped_snapshot_pages);
		total->copy_fallback_pages += READ_ONCE(lane->copy_fallback_pages);
		total->crc_wall_ns += READ_ONCE(lane->crc_wall_ns);
		total->worker_wall_ns += READ_ONCE(lane->wall_ns);
		total->worker_cpu_ns += READ_ONCE(lane->cpu_ns);
		total->prepared_pages += READ_ONCE(lane->prepared_pages);
		total->lz4_attempts += READ_ONCE(lane->lz4_attempts);
		total->lz4_accepted_bytes += READ_ONCE(lane->lz4_accepted_bytes);
		total->lz4_size_bins[0] += READ_ONCE(lane->lz4_size_bins[0]);
		total->lz4_size_bins[1] += READ_ONCE(lane->lz4_size_bins[1]);
		total->lz4_size_bins[2] += READ_ONCE(lane->lz4_size_bins[2]);
		total->lz4_size_bins[3] += READ_ONCE(lane->lz4_size_bins[3]);
		total->lz4_size_bins[4] += READ_ONCE(lane->lz4_size_bins[4]);
		total->lz4_size_bins[5] += READ_ONCE(lane->lz4_size_bins[5]);
	}
}

static void swapz_prepared_put(struct swapz_dm *ctx,
			       struct swapz_prepared_page *prepared)
{
	size_t slot;

	if (!prepared || !refcount_dec_and_test(&prepared->refs))
		return;
	slot = (size_t)(prepared - ctx->preparation_pages);
	atomic_dec(&ctx->preparation_slots_in_use);
	atomic_set(&prepared->state, SWAPZ_PREPARATION_EMPTY);
	swapz_preparation_release_slot(&ctx->preparation_free_mask,
				       (unsigned int)slot);
}

/*
 * The ordered consumer drops one slot reference before bio_endio(). The
 * producer keeps the other until optional compression has stopped touching it.
 * Release before bio_endio(), which can invalidate dm_per_bio_data.
 * READY representations may release after copying into batch_bytes. A
 * speculative RAW_SELECTED representation retains the consumer reference until
 * result_ready so a late codec error cannot race past successful upper ACK.
 */
static void swapz_release_prepared(struct bio *bio)
{
	struct swapz_bio_ref *entry = dm_per_bio_data(bio, sizeof(*entry));
	struct swapz_dm *ctx = entry->preparation_ctx;
	struct swapz_prepared_page *prepared = READ_ONCE(entry->prepared_page);

	if (!prepared)
		return;
	WRITE_ONCE(entry->prepared_page, NULL);
	swapz_prepared_put(ctx, prepared);
}

/*
 * RAW selection may overlap optional compression with the already-selected
 * lower write, but successful upper completion must not outrun that producer.
 * The consumer reference keeps the slot alive across this wait. Call only from
 * sleepable ordered-owner paths before generic/preempt-disabled ACK delivery.
 */
static int swapz_wait_raw_selected_preparation(struct bio *bio)
{
	struct swapz_bio_ref *entry = dm_per_bio_data(bio, sizeof(*entry));
	struct swapz_prepared_page *prepared = READ_ONCE(entry->prepared_page);
	int error;

	if (!prepared ||
	    swapz_preparation_read_state(&prepared->state) !=
		    SWAPZ_PREPARATION_RAW_SELECTED)
		return 0;
	wait_for_completion(&prepared->result_ready);
	error = READ_ONCE(prepared->length);
	return error < 0 ? error : 0;
}


/*
 * ID178: only the ordered worker or an ID175 submitter holding ordered_owner
 * calls these chronology helpers. The callback sets lower_end_ns, never the
 * predecessor or any partition counter. There are no new waits or locks.
 */
/*
 * A lower WRITE that is not a K=1 window run (GC relocation, the single-page
 * RAW fallback) occupies the lane. Record when it ended: a gap whose
 * predecessor completed before that end is foreign as a whole. A timestamp,
 * unlike a flag, also covers a foreign WRITE issued after a predecessor's
 * lower completion but before its publication, while no predecessor is valid.
 */
static void swapz_lane_gap_note_foreign_write(struct swapz_dm *ctx,
					      u64 end_ns)
{
	ctx->lane_foreign_write_end_ns = end_ns;
}

static void swapz_lane_gap_publish(struct swapz_dm *ctx, u64 epoch,
				  u64 done_ns, u64 observed_ns, u64 published_ns,
				  bool success)
{
	/*
	 * The epoch is captured before t4. A concurrent profile_epoch may race
	 * this finalizer, but a run from the old epoch can never become a
	 * predecessor for the new one because both publication and t4 compare
	 * the atomic generation.
	 */
	{
		u64 current_epoch =
			(u64)atomic64_read(&ctx->lane_profile_epoch);

		/* A stale epoch is inert: never clear a newer predecessor. */
		if (!epoch || epoch != current_epoch)
			return;
		if (!success || !done_ns || !observed_ns || !published_ns) {
			WRITE_ONCE(ctx->lane_prev_valid, false);
			return;
		}
	}
	ctx->lane_prev_epoch = epoch;
	ctx->lane_prev_done_ns = done_ns;
	ctx->lane_prev_owner_ns = observed_ns;
	ctx->lane_prev_published_ns = published_ns;
	ctx->lane_gap_pending_owner_read_ns = 0;
	ctx->lane_gap_pending_owner_reads = 0;
	WRITE_ONCE(ctx->lane_prev_valid, true);
}

/* All BIOs of the current window remain pinned under ordered_owner. */
static void swapz_lane_gap_submit(struct swapz_dm *ctx, u64 epoch,
				  swapz_u8 first_page, swapz_u8 page_count,
				  u64 seal_ns, u64 submit_ns)
{
	struct swapz_lane_gap_parts parts;
	u64 admitted_ns = U64_MAX, owned_ns = U64_MAX, previous_done_ns;
	u64 current_epoch = (u64)atomic64_read(&ctx->lane_profile_epoch);
	unsigned int admitted_by_completion = 0, owned_by_completion = 0;
	unsigned int index;
	bool measured_gap = false;
	bool predecessor_valid = epoch && epoch == current_epoch &&
		READ_ONCE(ctx->lane_prev_valid) &&
		READ_ONCE(ctx->lane_prev_epoch) == epoch;

	ctx->lane_runs_submitted++;
	/*
	 * Every outcome below ends by invalidating the predecessor: whatever was
	 * published before this submission is older than this run, so it can
	 * never pair with a later run, even if this run itself is unpaired
	 * (unsampled generation) or invalid.
	 */
	if (!page_count || first_page > ctx->batch_count ||
	    page_count > ctx->batch_count - first_page ||
	    !seal_ns || !submit_ns) {
		ctx->lane_gap_invalid++;
		goto invalidate_predecessor;
	}
	if (!predecessor_valid) {
		/* Includes an unsampled (0) or superseded generation. */
		ctx->lane_gap_unpaired_runs++;
		goto invalidate_predecessor;
	}
	previous_done_ns = ctx->lane_prev_done_ns;
	for (index = 0; index < page_count; ++index) {
		swapz_u8 planned_index = first_page + index;
		struct swapz_bio_ref *entry = dm_per_bio_data(
			ctx->batch[ctx->planned_to_batch[planned_index]].bio,
			sizeof(*entry));

		if (entry->lane_admitted_ns &&
		    entry->lane_admitted_ns < admitted_ns)
			admitted_ns = entry->lane_admitted_ns;
		if (entry->lane_owned_ns && entry->lane_owned_ns < owned_ns)
			owned_ns = entry->lane_owned_ns;
		if (entry->lane_admitted_ns &&
		    entry->lane_admitted_ns <= previous_done_ns)
			admitted_by_completion++;
		if (entry->lane_owned_ns && entry->lane_admitted_ns &&
		    entry->lane_owned_ns <= previous_done_ns &&
		    entry->lane_admitted_ns <= previous_done_ns)
			owned_by_completion++;
	}
	ctx->lane_gap_successor_admitted_by_completion[
		swapz_lane_gap_successor_bin(admitted_by_completion)]++;
	ctx->lane_gap_successor_owned_by_completion[
		swapz_lane_gap_successor_bin(owned_by_completion)]++;
	if (ctx->lane_foreign_write_end_ns > previous_done_ns) {
		if (submit_ns >= previous_done_ns) {
			ctx->lane_gap_foreign_runs++;
			ctx->lane_gap_foreign_ns += submit_ns - previous_done_ns;
			measured_gap = true;
		} else {
			ctx->lane_gap_invalid++;
		}
	} else if (swapz_lane_gap_partition(
			   previous_done_ns, ctx->lane_prev_owner_ns,
			   ctx->lane_prev_published_ns,
			   admitted_ns == U64_MAX ? 0 : admitted_ns,
			   owned_ns == U64_MAX ? 0 : owned_ns,
			   seal_ns, submit_ns, &parts)) {
		ctx->lane_gap_runs++;
		ctx->lane_gap_wall_ns += submit_ns - previous_done_ns;
		ctx->lane_gap_completion_wake_ns += parts.completion_wake_ns;
		ctx->lane_gap_publication_ns += parts.publication_ns;
		ctx->lane_gap_no_work_ns += parts.no_work_ns;
		ctx->lane_gap_admitted_unowned_ns += parts.admitted_unowned_ns;
		ctx->lane_gap_staged_held_ns += parts.staged_held_ns;
		ctx->lane_gap_seal_ns += parts.seal_ns;
		measured_gap = true;
	} else {
		ctx->lane_gap_invalid++;
	}
	if (measured_gap) {
		ctx->lane_gap_owner_read_ns += ctx->lane_gap_pending_owner_read_ns;
		ctx->lane_gap_owner_reads += ctx->lane_gap_pending_owner_reads;
	}
invalidate_predecessor:
	/*
	 * In-flight data is not the next predecessor until publication. Since
	 * every submission clears the predecessor and only publication sets it,
	 * a valid predecessor proves that no run was submitted in between: the
	 * measured interval is an idle-lane gap of the K=1 pipeline.
	 */
	WRITE_ONCE(ctx->lane_prev_valid, false);
}

/* A READ annotation overlaps the parts; it must never become a seventh part. */
static void swapz_lane_gap_note_owner_read(struct swapz_dm *ctx,
					   u64 start_ns, u64 end_ns,
					   unsigned int reads)
{
	u64 epoch = (u64)atomic64_read(&ctx->lane_profile_epoch);

	if (!READ_ONCE(ctx->lane_prev_valid) ||
	    READ_ONCE(ctx->lane_prev_epoch) != epoch ||
	    end_ns <= ctx->lane_prev_published_ns || end_ns <= start_ns)
		return;
	if (start_ns < ctx->lane_prev_published_ns)
		start_ns = ctx->lane_prev_published_ns;
	ctx->lane_gap_pending_owner_read_ns += end_ns - start_ns;
	ctx->lane_gap_pending_owner_reads += reads;
}

/*
 * Engine observation hook: the synchronous engine has made one exact logical
 * run immutable and is about to submit it; the next lower WRITE is that run.
 * Only foreground window flushes (lane_sync_window) are K=1 runs. GC
 * compaction drives the same engine with no window open; its WRITEs are
 * foreign (see swapz_lower()), so the hook ignores them. t3 is not sampled
 * here: sealing started at the window flush or at the previous publication.
 */
static void swapz_lane_gap_sync_sealed(void *opaque, swapz_u8 sealed_pages)
{
	struct swapz_dm *ctx = opaque;

	if (!ctx->lane_sync_window)
		return;
	if (!sealed_pages || ctx->lane_sync_run_pending ||
	    ctx->lane_sync_published_pages > ctx->batch_count ||
	    sealed_pages > ctx->batch_count - ctx->lane_sync_published_pages) {
		ctx->lane_gap_invalid++;
		ctx->lane_sync_run_pending = false;
		ctx->lane_sync_run_pages = 0;
		return;
	}
	ctx->lane_sync_run_pages = sealed_pages;
	ctx->lane_sync_run_pending = true;
}

#if defined(SWAPZ_ROUND120_ORDINARY_FACTS_TEST) && defined(SWAPZ_ROUND121_ORDINARY_ORIGIN_TEST)
/* R121 ordinary facts never affect I/O or create an admission grant.
 * Queue lock protects the selected target scope; ordered_owner protects maps.
 * The core seam is non-sleeping and never returns a borrowed original BIO. */
static bool swapz_ordinary_target_scope_locked(const struct swapz_dm *ctx,
		const struct bio *bio)
{
	const struct swapz_mm_trial_scope *scope = &ctx->original_scope;
	const struct swapz_round089_route *route = &ctx->original_route;
	sector_t sector = bio->bi_iter.bi_sector;

	lockdep_assert_held(&ctx->queue_lock);
	return ctx->original_trial && ctx->accepting && !ctx->failed &&
	       !ctx->original_scope_capture_stopped && ctx->original_scope_file &&
	       scope->identity && scope->area_epoch && scope->target_epoch &&
	       scope->swap_type < MAX_SWAPFILES && scope->bdev &&
	       scope->bdev == bio->bi_bdev &&
	       scope->identity == ctx->original_retained_scope.identity &&
	       scope->session && scope->session == route->broker_session &&
	       scope->session == ctx->original_retained_scope.session &&
	       scope->table_epoch && scope->table_epoch == route->table_epoch &&
	       scope->table_epoch == ctx->original_retained_scope.epoch &&
	       scope->target_epoch == route->target_epoch &&
	       scope->target_epoch == ctx->original_retained_scope.target_epoch &&
	       route->registration_epoch &&
	       route->registration_epoch == ctx->original_retained_scope.registration_epoch &&
	       sector && !(sector % SWAPZ_SECTORS) &&
	       scope->first_sector && !(scope->first_sector % SWAPZ_SECTORS) &&
	       sector >= scope->first_sector &&
	       scope->sector_count >= SWAPZ_SECTORS &&
	       !(scope->sector_count % SWAPZ_SECTORS) &&
	       scope->sector_count <= 16U * SWAPZ_SECTORS &&
	       sector - scope->first_sector <= scope->sector_count - SWAPZ_SECTORS &&
	       sector / SWAPZ_SECTORS < ctx->logical_pages &&
	       bio_sectors(bio) == SWAPZ_SECTORS &&
	       bio->bi_iter.bi_size == SWAPZ_BLOCK_BYTES;
}

/* READ has no native REQ_SWAP requirement: only the core snapshot proves
 * genuine MM ownership. WRITE still requires the native swap flag. */
static bool swapz_ordinary_target_request(const struct bio *bio)
{
	return (bio_op(bio) == REQ_OP_READ ||
		(bio_op(bio) == REQ_OP_WRITE && (bio->bi_opf & REQ_SWAP))) &&
	       !(bio->bi_opf & (REQ_PREFLUSH | REQ_FUA | REQ_NOWAIT | REQ_POLLED | REQ_ATOMIC)) &&
	       !bio->bi_status;
}

static bool swapz_ordinary_target_origin_matches_locked(const struct swapz_dm *ctx,
		const struct bio *bio, const struct swapz_ordinary_origin *origin)
{
	const struct swapz_mm_trial_scope *scope = &ctx->original_scope;
	u32 kind = bio_op(bio) == REQ_OP_WRITE ? SWAPZ_ORD_ORIGIN_WRITE :
		SWAPZ_ORD_ORIGIN_READ;

	return swapz_ordinary_target_scope_locked(ctx, bio) &&
	       origin->operation && origin->operation_kind == kind &&
	       origin->scope_identity == scope->identity &&
	       origin->session == scope->session &&
	       origin->table_epoch == scope->table_epoch &&
	       origin->registration_epoch == ctx->original_route.registration_epoch &&
	       origin->area_epoch == scope->area_epoch &&
	       origin->target == scope->target_epoch &&
	       origin->swap_type == scope->swap_type &&
	       origin->slot == bio->bi_iter.bi_sector / SWAPZ_SECTORS;
}

/* The sole descriptor owner retires local state on refusal. */
static void swapz_ordinary_target_refuse(struct swapz_bio_ref *entry)
{
	if (entry->ordinary_operation.origin.operation) {
		swapz_ordinary_facts_invalidate();
		entry->ordinary_operation = (struct swapz_ordinary_target_operation){};
	}
}

static bool swapz_ordinary_target_current(struct swapz_dm *ctx,
		const struct swapz_bio_ref *entry)
{
	const struct swapz_ordinary_origin *saved = &entry->ordinary_operation.origin;
	struct swapz_ordinary_origin observed = {};
	struct bio *bio = entry->bio;
	unsigned long flags;
	bool matches;

	spin_lock_irqsave(&ctx->queue_lock, flags);
	matches = swapz_ordinary_target_request(bio) &&
		swapz_ordinary_target_origin_matches_locked(ctx, bio, saved) &&
		dm_swapz_ordinary_origin_snapshot(ctx->target, bio, &observed) &&
		swapz_ordinary_target_origin_matches_locked(ctx, bio, &observed) &&
		observed.operation == saved->operation;
	spin_unlock_irqrestore(&ctx->queue_lock, flags);
	return matches;
}

/* No shared/aggregate or invalid zero map qualifies in this bounded lane.
 * The actual ordered owner holds this mapping across service and copy. */
static u64 swapz_ordinary_target_map_generation(struct swapz_dm *ctx,
		swapz_u32 logical)
{
	const struct swapz_map *map;

	lockdep_assert_held(&ctx->ordered_owner);
	if (logical >= ctx->logical_pages)
		return 0;
	map = &ctx->maps[logical];
	if (!map->valid || !map->generation || (map->state & SWAPZ_MAP_ORIGINAL) ||
	    map->shared_extent || map->extent_blocks != 1 ||
	    map->start_block >= ctx->physical_blocks ||
	    !ctx->authority.live_records || ctx->authority.live_records[map->start_block] != 1 ||
	    !map->payload_length || map->payload_length > SWAPZ_BLOCK_BYTES ||
	    (map->raw && map->payload_length != SWAPZ_BLOCK_BYTES))
		return 0;
	return map->generation;
}

/* Actual authoritative WRITE publication, not a durable or original ACK.
 * Append first; transfer the identical generation only if append succeeded. */
static void swapz_ordinary_target_publish(struct swapz_dm *ctx,
		struct swapz_bio_ref *entry, swapz_u32 logical, bool singleton)
{
	struct swapz_ordinary_target_operation *operation = &entry->ordinary_operation;
	const struct swapz_ordinary_origin *origin = &operation->origin;
	struct swapz_ordinary_fact fact;
	u64 generation;

	if (!origin->operation)
		return;
	lockdep_assert_held(&ctx->ordered_owner);
	if (!swapz_ordinary_facts_active() || !singleton ||
	    origin->operation_kind != SWAPZ_ORD_ORIGIN_WRITE ||
	    operation->map_generation || logical != origin->slot ||
	    !swapz_ordinary_target_current(ctx, entry))
		goto refuse;
	generation = swapz_ordinary_target_map_generation(ctx, logical);
	if (!generation)
		goto refuse;
	fact = (struct swapz_ordinary_fact){
		.area_epoch = origin->area_epoch, .target = origin->target,
		.slot = origin->slot, .operation = origin->operation,
		.map_generation = generation, .swap_type = origin->swap_type,
		.stage = SWAPZ_ORD_FACT_MAP_PUBLISHED,
		.logical_bytes = SWAPZ_BLOCK_BYTES,
	};
	if (!swapz_ordinary_facts_append(&fact, NULL, 0) ||
	    !dm_swapz_ordinary_map_note(ctx->target, entry->bio, origin, generation))
		goto refuse;
	operation->map_generation = generation;
	return;
refuse:
	swapz_ordinary_target_refuse(entry);
}

/* Save the real READ generation under ordered ownership before service.
 * No pin/ref is added: the existing ordered owner excludes map mutation. */
static u64 swapz_ordinary_target_read_generation(struct swapz_dm *ctx,
		struct swapz_bio_ref *entry, swapz_u32 logical)
{
	const struct swapz_ordinary_target_operation *operation = &entry->ordinary_operation;

	if (!operation->origin.operation)
		return 0;
	lockdep_assert_held(&ctx->ordered_owner);
	if (operation->origin.operation_kind != SWAPZ_ORD_ORIGIN_READ ||
	    operation->map_generation || logical != operation->origin.slot)
		return 0;
	return swapz_ordinary_target_map_generation(ctx, logical);
}

/* Called only after the real final destination copy, with the same ordered
 * authority held. The original owner, not decode scratch, supplies READ bytes.
 * Coalesced/parallel paths without a proven note fail closed at endio. */
static void swapz_ordinary_target_read_note(struct swapz_dm *ctx,
		struct swapz_bio_ref *entry, swapz_u32 logical, u64 generation, int error
#ifdef SWAPZ_ROUND152_ORDINARY_LOWER_TEST
		, const struct swapz_r152_lower_receipt *receipt
#endif
		)
{
	struct swapz_ordinary_target_operation *operation = &entry->ordinary_operation;
	const struct swapz_ordinary_origin *origin = &operation->origin;

	if (!origin->operation)
		return;
	lockdep_assert_held(&ctx->ordered_owner);
	if (error || !generation || !swapz_ordinary_facts_active() ||
	    origin->operation_kind != SWAPZ_ORD_ORIGIN_READ ||
	    operation->map_generation || logical != origin->slot ||
	    generation != swapz_ordinary_target_map_generation(ctx, logical) ||
	    !swapz_ordinary_target_current(ctx, entry)
#ifdef SWAPZ_ROUND152_ORDINARY_LOWER_TEST
	    || !swapz_r152_lower_valid(receipt, origin, generation) ||
	    !dm_swapz_r152_read_note(ctx->target, entry->bio, origin, generation, receipt)
#else
	    || !dm_swapz_ordinary_map_note(ctx->target, entry->bio, origin, generation)
#endif
	    )
		goto refuse;
	operation->map_generation = generation;
	return;
refuse:
	swapz_ordinary_target_refuse(entry);
}

/* The clone callback only invalidates or clears local state. No original
 * completion event, fresh map lookup, extra reference or status mutation. */
static void swapz_ordinary_target_endio(struct swapz_bio_ref *entry,
		struct bio *bio, blk_status_t status)
{
	if (!entry->ordinary_operation.origin.operation)
		return;
	if (status || bio != entry->bio || !entry->ordinary_operation.map_generation ||
	    !swapz_ordinary_facts_active()) {
		swapz_ordinary_target_refuse(entry);
		return;
	}
	entry->ordinary_operation = (struct swapz_ordinary_target_operation){};
}
#endif
/*
 * Synchronous engine paths publish inside engine.c after their lower callback
 * returns. This observation hook is invoked at that exact publication boundary
 * so multi-run windows produce one predecessor per real lower WRITE.
 */
static void swapz_lane_gap_sync_published(void *opaque,
					  swapz_u8 published_pages)
{
	struct swapz_dm *ctx = opaque;
	u64 published_ns;
	swapz_u8 first, index;

	if (!ctx->lane_sync_window)
		return;
	published_ns = ktime_get_ns();
	first = ctx->lane_sync_published_pages;
	if (ctx->lane_sync_run_pending || !ctx->lane_sync_done_ns ||
	    !published_pages || published_pages != ctx->lane_sync_run_pages ||
	    first > ctx->batch_count ||
	    published_pages > ctx->batch_count - first) {
		ctx->lane_gap_invalid++;
		WRITE_ONCE(ctx->lane_prev_valid, false);
		ctx->lane_sync_run_pending = false;
		ctx->lane_sync_epoch = 0;
		ctx->lane_sync_done_ns = 0;
		ctx->lane_sync_run_pages = 0;
		return;
	}
	/* An unsampled generation (0, profile_epoch race) is inert there. */
	swapz_lane_gap_publish(ctx, ctx->lane_sync_epoch,
			       ctx->lane_sync_done_ns, ctx->lane_sync_done_ns,
			       published_ns, true);
	for (index = 0; index < published_pages; ++index) {
		struct bio *bio =
			ctx->batch[ctx->planned_to_batch[first + index]].bio;
		struct swapz_bio_ref *entry =
			dm_per_bio_data(bio, sizeof(*entry));

		entry->published_ns = published_ns;
		entry->published_deferred = false;
#if defined(SWAPZ_ROUND120_ORDINARY_FACTS_TEST) && defined(SWAPZ_ROUND121_ORDINARY_ORIGIN_TEST)
		swapz_ordinary_target_publish(ctx, entry,
			ctx->batch[ctx->planned_to_batch[first + index]].logical,
			ctx->batch_count == 1 && published_pages == 1);
#endif
	}
	ctx->lane_sync_published_pages = first + published_pages;
	/* The engine starts sealing the window's next run right away. */
	ctx->lane_sync_seal_ns = published_ns;
	ctx->lane_sync_epoch = 0;
	ctx->lane_sync_done_ns = 0;
	ctx->lane_sync_run_pages = 0;
}

/* Open one synchronous window observation; t3 of its first run is seal_ns. */
static void swapz_lane_gap_sync_window_begin(struct swapz_dm *ctx,
					     swapz_u8 committed, u64 seal_ns)
{
	ctx->lane_sync_window = true;
	ctx->lane_sync_run_pending = false;
	ctx->lane_sync_epoch = 0;
	ctx->lane_sync_seal_ns = seal_ns;
	ctx->lane_sync_done_ns = 0;
	ctx->lane_sync_published_pages = committed;
	ctx->lane_sync_run_pages = 0;
}

/*
 * Close the observation. A run sealed but never submitted, or submitted but
 * never published, can never become a predecessor. Without an engine error
 * that state means a missing observer, so it is also an accounting anomaly.
 */
static void swapz_lane_gap_sync_window_end(struct swapz_dm *ctx, int error)
{
	if (ctx->lane_sync_run_pending || ctx->lane_sync_done_ns) {
		if (!error)
			ctx->lane_gap_invalid++;
		WRITE_ONCE(ctx->lane_prev_valid, false);
	}
	ctx->lane_sync_window = false;
	ctx->lane_sync_run_pending = false;
	ctx->lane_sync_epoch = 0;
	ctx->lane_sync_seal_ns = 0;
	ctx->lane_sync_done_ns = 0;
	ctx->lane_sync_run_pages = 0;
}

/* Completion work can run independently: every update is atomic64_t. */
static void swapz_lane_gap_ack(struct swapz_dm *ctx,
			       const struct swapz_bio_ref *entry)
{
	atomic64_t *count, *duration, *histogram;
	u64 now_ns = entry->ack_batch ?
		entry->ack_batch->delivered_ns : ktime_get_ns();
	unsigned int bin;

	if (!entry->published_ns || !now_ns || now_ns < entry->published_ns)
		return;
	if (entry->published_deferred) {
		count = &ctx->ack_dwell_deferred_count;
		duration = &ctx->ack_dwell_deferred_ns;
		histogram = ctx->ack_dwell_deferred_bins;
	} else {
		count = &ctx->ack_dwell_immediate_count;
		duration = &ctx->ack_dwell_immediate_ns;
		histogram = ctx->ack_dwell_immediate_bins;
	}
	bin = swapz_lane_gap_dwell_bin(now_ns - entry->published_ns);
	if (entry->ack_batch) {
		/* No other thread may touch this BIO or the delivery stack slot. */
		unsigned int mode = entry->published_deferred ? 1U : 0U;

		entry->ack_batch->count[mode]++;
		entry->ack_batch->duration_ns[mode] += now_ns - entry->published_ns;
		entry->ack_batch->bins[mode][bin]++;
		return;
	}
	atomic64_inc(count);
	atomic64_add(now_ns - entry->published_ns, duration);
	atomic64_inc(&histogram[bin]);
}

/* Publish each completed cohort once after its shared delivery timestamp. */
static void swapz_lane_gap_ack_flush(struct swapz_dm *ctx,
				    const struct swapz_ack_dwell_batch *batch)
{
	unsigned int mode, bin;

	for (mode = 0; mode < 2U; ++mode) {
		atomic64_t *count = mode ? &ctx->ack_dwell_deferred_count :
			&ctx->ack_dwell_immediate_count;
		atomic64_t *duration = mode ? &ctx->ack_dwell_deferred_ns :
			&ctx->ack_dwell_immediate_ns;
		atomic64_t *histogram = mode ? ctx->ack_dwell_deferred_bins :
			ctx->ack_dwell_immediate_bins;

		if (!batch->count[mode])
			continue;
		atomic64_add(batch->count[mode], count);
		atomic64_add(batch->duration_ns[mode], duration);
		for (bin = 0; bin < SWAPZ_LANE_DWELL_BINS; ++bin)
			if (batch->bins[mode][bin])
				atomic64_add(batch->bins[mode][bin], &histogram[bin]);
	}
}

#if defined(SWAPZ_ROUND064_ORIGINAL_SLOT_TARGET_TEST) && \
    defined(SWAPZ_ROUND063_ORIGINAL_DM_OWNER_TEST) && \
    defined(SWAPZ_ROUND056_PREERASE_SINGLE_OWNER_TEST) && \
    defined(SWAPZ_ROUND032_BIO_COPY_VIEW_CI_ONLY) && \
    defined(SWAPZ_ROUND031_MM_BIO_SOURCE) && \
    defined(SWAPZ_ROUND028_SLOT_EPOCH_SOURCE) && \
    defined(SWAPZ_ROUND025_SIDEBAND_CI_ONLY) && defined(CONFIG_SWAP)
/* ROUND064_CURRENT_TARGET_OWNER_BEGIN */
static struct swapz_ci_owned_payload *
swapz_round064_current_owner_get(struct dm_target *ti, struct swapz_dm *ctx,
				struct bio *bio)
{
	struct mapped_device *md;
	struct swapz_ci_owned_payload *owner;
	sector_t sector = bio->bi_iter.bi_sector;

	/* Real DM ->map is inside core's live-table read-side scope. Restrict
	 * to the whole mapper and a zero-based target; do not infer a prior
	 * table generation or hold an SRCU index past this call.
	 */
	if (ctx->target != ti || !ti->table || ti->begin ||
	    ti->len < SWAPZ_SECTORS || sector > ti->len - SWAPZ_SECTORS ||
	    sector % SWAPZ_SECTORS || bio_sectors(bio) != SWAPZ_SECTORS ||
	    sector / SWAPZ_SECTORS >= ctx->logical_pages)
		return NULL;
	md = dm_table_get_md(ti->table);
	if (!md || !bio->bi_bdev || dm_disk(md)->part0 != bio->bi_bdev)
		return NULL;
	owner = swapz_round063_original_dm_owner_get(bio);
	if (!owner)
		return NULL;
	/* MM cluster/area checks precede queue_lock. Failed candidate has no
	 * extra ref; original folio and ordinary WRITE are unchanged.
	 */
	if (!swapz_round064_original_route_matches(owner, bio)) {
		swapz_round063_original_dm_owner_put(owner);
		return NULL;
	}
#if defined(SWAPZ_ROUND065_ORIGINAL_DM_TABLE_TEST)
	/* Native first table selection must match this genuine current clone.
	 * Refused candidates fall back to the original decompressed write. */
/* ROUND065_PRODUCT_TABLE_GATE_BEGIN */
	if (!swapz_round065_dm_owner_matches(ti, bio, owner)) {
		swapz_round063_original_dm_owner_put(owner);
		/* No table candidate is transferred to the incoming descriptor. */
		return NULL;
	}
/* ROUND065_PRODUCT_TABLE_GATE_END */
#endif
	return owner;
}

static void swapz_round064_current_owner_put(struct swapz_bio_ref *entry)
{
	struct swapz_ci_owned_payload *owner = entry->round063_owned_original;

	/* Caller owns descriptor, outside queue_lock, before ordinary endio. */
	entry->round063_owned_original = NULL;
	swapz_round063_original_dm_owner_put(owner);
}
/* ROUND064_CURRENT_TARGET_OWNER_END */
#endif /* Round064 staged original slot/target candidate only */

#if defined(SWAPZ_SCOPED_TARGET_OBSERVATION)
/* ROUND098_OBSERVATION_BEGIN */
/* The selected recorder accepts only event-specific zeroed values. */
static u32 swapz_scope_status(int error)
{
	return error < 0 && error >= -255 ? (u32)-error : error ? (u32)EIO : 0U;
}

static bool swapz_scope_observation_live(const struct swapz_bio_ref *entry)
{
	return entry->observation_operation && swapz_trial_observation_active();
}

static void swapz_scope_observe_invalid(void)
{
#if defined(SWAPZ_ROUND104_INTEGRATION_TEST)
	/* One evidence loss, never a duplicate valid wire event. */
	swapz_trial_byte_invalidate();
#endif
	if (swapz_trial_observation_active())
		(void)swapz_trial_observation_append(NULL);
}

/* Synchronous byte ownership transfer only. The record and any mapped BIO
 * bytes remain caller-owned through return; the bridge must copy them.
 * One append, exact release-published ordinal, never infer from count. */
static void swapz_scope_observe_event(const struct swapz_observation_record *record,
		const void *bytes, size_t length)
{
#if defined(SWAPZ_ROUND104_INTEGRATION_TEST)
	u64 sequence = swapz_trial_observation_append_sequence(record);

	if (!sequence || !swapz_trial_byte_event(record, sequence, bytes, length))
		swapz_scope_observe_invalid();
#else
	(void)bytes;
	(void)length;
	(void)swapz_trial_observation_append(record);
#endif
}

static bool swapz_scope_observation_bind(struct swapz_bio_ref *entry,
		const struct swapz_observation_record *producer,
		const struct swapz_ticket_key *key)
{
	if (!producer->operation || !producer->original ||
	    producer->logical != key->logical_page ||
	    producer->slot != key->slot_offset ||
	    producer->area_epoch != key->area_epoch ||
	    producer->store != key->store_sequence ||
	    producer->swap_type != key->swap_type ||
	    producer->generation != key->dm_generation ||
	    producer->compressed_length != key->length ||
	    producer->decoded_length != key->decoded_length ||
	    producer->codec != key->codec || producer->tag != key->representation ||
	    producer->version != key->version || producer->dictionary != key->dictionary ||
	    memcmp(producer->page_sha256, key->sha256, sizeof(key->sha256)))
		return false;
	entry->observation_clone = swapz_trial_observation_mint();
	entry->observation_descriptor = swapz_trial_observation_mint();
	if (!entry->observation_clone || !entry->observation_descriptor)
		return false;
	entry->observation_operation = producer->operation;
	entry->observation_original = producer->original;
	memcpy(entry->observation_compressed_sha256, producer->compressed_sha256,
	       sizeof(entry->observation_compressed_sha256));
	return true;
}

static void swapz_scope_observe_accept(const struct swapz_bio_ref *entry)
{
	const struct swapz_ticket_key *key = &entry->original_view.key;

	if (swapz_scope_observation_live(entry)) {
		const struct swapz_observation_record record = {
			.event = SWAPZ_OBS_ACCEPT, .operation = entry->observation_operation,
			.operation_kind = SWAPZ_OBS_TYPED_WRITE, .flags = 1,
			.original = entry->observation_original, .clone = entry->observation_clone,
			.descriptor = entry->observation_descriptor,
			.logical = (u32)key->logical_page, .slot = key->slot_offset,
			.area_epoch = key->area_epoch, .store = key->store_sequence,
			.swap_type = key->swap_type, .generation = (u32)key->dm_generation,
		};

		swapz_scope_observe_event(&record, NULL, 0);
	}
}

static void swapz_scope_observe_simple(const struct swapz_bio_ref *entry,
		u32 event, u32 flags, int error)
{
	if (swapz_scope_observation_live(entry)) {
		const struct swapz_observation_record record = {
			.event = event, .operation = entry->observation_operation,
			.flags = flags, .status = swapz_scope_status(error),
		};

		swapz_scope_observe_event(&record, NULL, 0);
	}
}

static void swapz_scope_observe_credit(const struct swapz_bio_ref *entry,
		u32 event, u32 credit)
{
	if (swapz_scope_observation_live(entry)) {
		struct swapz_observation_record record = {
			.event = event, .operation = entry->observation_operation,
			.credit = credit,
		};

		if (event == SWAPZ_OBS_RESERVE)
			record.extent = entry->observation_extent;
		else if (event == SWAPZ_OBS_CLAIM)
			record.descriptor = entry->observation_descriptor;
		else if (event == SWAPZ_OBS_CANCEL)
			record.flags = 1; /* exact never-issued tail cancelled */
		swapz_scope_observe_event(&record, NULL, 0);
	}
}

static void swapz_scope_observe_clone(struct swapz_bio_ref *entry, int error)
{
	if (swapz_scope_observation_live(entry)) {
		const struct swapz_observation_record record = {
			.event = SWAPZ_OBS_CLONE_ENDIO, .operation = entry->observation_operation,
			.clone = entry->observation_clone, .descriptor = entry->observation_descriptor,
			.status = swapz_scope_status(error),
		};

		swapz_scope_observe_event(&record, NULL, 0);
	}
	entry->observation_operation = 0; /* exactly one clone terminal event */
}

static void swapz_scope_observe_release(u64 operation, u64 descriptor, int error)
{
	if (operation && swapz_trial_observation_active()) {
		const struct swapz_observation_record record = {
			.event = SWAPZ_OBS_CANDIDATE_RELEASE, .operation = operation,
			.descriptor = descriptor, .status = swapz_scope_status(error),
		};

		swapz_scope_observe_event(&record, NULL, 0);
	}
}
/* ROUND098_OBSERVATION_END */
#endif
#if defined(SWAPZ_ROUND090_SELECTED_DM_COMPOSITION_TEST)
/* Broker put may not nest under the ordered-owner mutex or queue_lock.
 * The separate fixed release slot is reserved before optional retention
 * at map and remains charged until this worker completes the put.
 * No BIO pointer survives.
 */
static void swapz_round090_release_work(struct work_struct *work)
{
	struct swapz_dm *ctx = container_of(work, struct swapz_dm,
					 original_release_work);

#if defined(SWAPZ_SCOPED_TARGET_OBSERVATION)
	int error = swapz_ticket_put(&ctx->original_release_ref);

	swapz_scope_observe_release(ctx->observation_release_operation,
		ctx->observation_release_descriptor, error);
	ctx->observation_release_operation = 0;
	ctx->observation_release_descriptor = 0;
	if (WARN_ON_ONCE(error))
		return; /* do not recycle an unretired lease */
#else
	if (WARN_ON_ONCE(swapz_ticket_put(&ctx->original_release_ref)))
		return; /* do not recycle an unretired lease */
#endif
	atomic_set_release(&ctx->original_release_busy, 0);
}

static void swapz_round091_release_candidate(struct swapz_dm *ctx,
					     struct swapz_bio_ref *entry)
{
	if (!entry->original_candidate.broker)
		return;
	/* Sole ordered/terminal owner, exclusive reserved release slot. */
	ctx->original_release_ref = entry->original_candidate;
#if defined(SWAPZ_SCOPED_TARGET_OBSERVATION)
	ctx->observation_release_operation = entry->observation_operation;
	ctx->observation_release_descriptor = entry->observation_descriptor;
#endif
	entry->original_candidate = (struct swapz_ticket_ref){};
	entry->original_view = (struct swapz_ticket_view){};
	entry->original_registration_epoch = 0;
	entry->original_claimed = false;
	WARN_ON_ONCE(!queue_work(system_unbound_wq, &ctx->original_release_work));
}
#endif

static void swapz_complete(struct bio *bio, int error)
{
	struct swapz_bio_ref *entry = dm_per_bio_data(bio, sizeof(*entry));
	struct swapz_dm *ctx = entry ? entry->preparation_ctx : NULL;
	struct swapz_prepared_page *prepared = entry ?
		READ_ONCE(entry->prepared_page) : NULL;

#if defined(SWAPZ_ROUND058_DM_INGRESS_LIFETIME_TEST)
	/* Retire before bio_endio can release or recycle dm_per_bio_data. */
	(void)swapz_round058_dm_terminal_refuse(ctx, bio,
						     &entry->round058_observation);
#endif /* SWAPZ_ROUND058_DM_INGRESS_LIFETIME_TEST */
	/* Any BIO still owned when the target becomes terminally failed must
	 * never receive a fresh success, even if its caller missed the error.
	 * Preserve the preexisting BIO error (if any) rather than clearing it. */
	if (!error && ctx && smp_load_acquire(&ctx->failed)) {
		error = READ_ONCE(ctx->last_error);
		if (!error)
			error = -EIO;
	}
	if (error && ctx && prepared) {
		int retired = swapz_preparation_retire(&prepared->state);

		/* A READY page that failed before normal consumption still owns
		 * one prep_ready_current charge. Retire it exactly once here. A
		 * CANCELLED producer drops its own charge if it publishes later. */
		if (retired == SWAPZ_PREPARATION_READY_COMPRESSED ||
		    retired == SWAPZ_PREPARATION_READY_RAW)
			atomic_dec(&ctx->preparation_ready_current);
	}
	swapz_release_prepared(bio);
#if defined(SWAPZ_ROUND090_SELECTED_DM_COMPOSITION_TEST)
	swapz_round091_release_candidate(ctx, entry);
#endif
#if defined(SWAPZ_ROUND063_ORIGINAL_DM_OWNER_TEST) && \
    defined(SWAPZ_ROUND056_PREERASE_SINGLE_OWNER_TEST) && \
    defined(SWAPZ_ROUND031_MM_BIO_SOURCE) && \
    defined(SWAPZ_ROUND025_SIDEBAND_CI_ONLY)
	/* Release before real upper bio_endio retires dm_per_bio_data. */
#if defined(SWAPZ_ROUND064_ORIGINAL_SLOT_TARGET_TEST) && \
    defined(SWAPZ_ROUND063_ORIGINAL_DM_OWNER_TEST) && \
    defined(SWAPZ_ROUND056_PREERASE_SINGLE_OWNER_TEST) && \
    defined(SWAPZ_ROUND032_BIO_COPY_VIEW_CI_ONLY) && \
    defined(SWAPZ_ROUND031_MM_BIO_SOURCE) && \
    defined(SWAPZ_ROUND028_SLOT_EPOCH_SOURCE) && \
    defined(SWAPZ_ROUND025_SIDEBAND_CI_ONLY) && defined(CONFIG_SWAP)
/* ROUND064_COMPLETE_PUT_BEGIN */
	swapz_round064_current_owner_put(entry);
/* ROUND064_COMPLETE_PUT_END */
#else
	swapz_round063_original_dm_owner_put(entry->round063_owned_original);
	entry->round063_owned_original = NULL;
#endif
#endif
	if (error)
		bio->bi_status = errno_to_blk_status(error);
	if (ctx && bio_op(bio) == REQ_OP_WRITE && bio_sectors(bio)) {
		if (bio->bi_status)
			atomic64_inc(&ctx->upper_write_completed_err);
		else {
			atomic64_inc(&ctx->upper_write_completed_ok);
			/* Published WRITE dwell ends before bio_endio(). */
			swapz_lane_gap_ack(ctx, entry);
		}
	}
	bio_endio(bio);
}

/*
 * A finalized run's mappings are already published, so its successful upper
 * BIOs may be acknowledged a few microseconds later. Release the preparation
 * slot now (the BIO, and so dm_per_bio_data, stays owned until delivery) and
 * let swapz_complete() re-check terminal failure at delivery time.
 */
static void swapz_defer_upper_completion(struct swapz_dm *ctx, struct bio *bio)
{
	swapz_release_prepared(bio);
	bio_list_add(&ctx->deferred_upper_completions, bio);
	ctx->deferred_upper_completion_bios++;
}

/*
 * Only terminal completion moves here: authority publication and prepared-slot
 * release already happened on the ordered owner. No mapping or scratch access.
 */
static void swapz_completion_work(struct work_struct *work)
{
	struct swapz_dm *ctx = container_of(work, struct swapz_dm, completion_work);
	struct swapz_ack_dwell_batch acknowledgements = {};
	struct bio *bio;

	preempt_disable();
	acknowledgements.delivered_ns = ktime_get_ns();
	while ((bio = bio_list_pop(&ctx->completion_bios))) {
		struct swapz_bio_ref *entry = dm_per_bio_data(bio, sizeof(*entry));

		entry->ack_batch = &acknowledgements;
		swapz_complete(bio, 0);
	}
	swapz_lane_gap_ack_flush(ctx, &acknowledgements);
	/* No slot/list access after release. The same work item may be requeued
	 * during its return; one workqueue never runs that item concurrently. */
	atomic_set_release(&ctx->completion_active, 0);
	preempt_enable();
}

static bool swapz_inflight_lower_pending(struct swapz_dm *ctx);

static bool swapz_try_completion_handoff(struct swapz_dm *ctx)
{
	unsigned int count;
	unsigned long flags;
	bool handed = false;

	if (!ctx->defer_upper_completions || !ctx->preparation_workqueue ||
	    !swapz_inflight_lower_pending(ctx))
		return false;
	count = bio_list_size(&ctx->deferred_upper_completions);
	if (count < SWAPZ_COMPLETION_HANDOFF_MIN_BIOS || count > SWAPZ_MAX_RECORDS)
		return false;

	/* Close admission and publish work under the same lifetime gate: drain
	 * must see this queued item before it can mark the queue draining. */
	spin_lock_irqsave(&ctx->queue_lock, flags);
	if (ctx->accepting && !READ_ONCE(ctx->failed) &&
	    swapz_inflight_lower_pending(ctx) &&
	    !atomic_cmpxchg(&ctx->completion_active, 0, 1)) {
		ctx->completion_bios = ctx->deferred_upper_completions;
		bio_list_init(&ctx->deferred_upper_completions);
		ctx->completion_offloaded_batches++;
		queue_work(ctx->preparation_workqueue, &ctx->completion_work);
		handed = true;
	}
	spin_unlock_irqrestore(&ctx->queue_lock, flags);
	return handed;
}

/*
 * Acknowledge already-published successful upper BIOs. The list belongs to
 * the calling ordered work item; swapz_complete() re-checks terminal failure.
 */
static void swapz_deliver_bio_list(struct swapz_dm *ctx, struct bio_list *bios)
{
	struct swapz_ack_dwell_batch acknowledgements = {};
	struct bio *bio;
	u64 start_ns;

	if (bio_list_empty(bios))
		return;
	start_ns = ktime_get_ns();
	acknowledgements.delivered_ns = start_ns;
	/*
	 * bio_endio() is IRQ-safe. Without this, each woken writer sharing the
	 * worker's CPU preempts it mid-batch, turning one wakeup loop into a
	 * context switch per BIO; the writers run once the batch is delivered.
	 */
	preempt_disable();
	while ((bio = bio_list_pop(bios))) {
		struct swapz_bio_ref *entry = dm_per_bio_data(bio, sizeof(*entry));

		entry->ack_batch = &acknowledgements;
		swapz_complete(bio, 0);
	}
	swapz_lane_gap_ack_flush(ctx, &acknowledgements);
	preempt_enable();
	ctx->deferred_upper_completion_wall_ns +=
		swapz_elapsed_ns(start_ns, ktime_get_ns());
}

static void swapz_deliver_upper_completions(struct swapz_dm *ctx)
{
	if (bio_list_empty(&ctx->deferred_upper_completions))
		return;
	if (swapz_try_completion_handoff(ctx))
		return;
	swapz_deliver_bio_list(ctx, &ctx->deferred_upper_completions);
}

/*
 * Device Mapper invokes this on the target clone immediately before it
 * translates the clone status to the original submitting BIO.  The worker's
 * completion counter alone proves only what swapz_complete() attempted:
 * a later DM boundary must never turn a terminally failed target into a
 * successful WRITE.  Preserve an existing status from the worker verbatim.
 */
static int swapz_end_io(struct dm_target *ti, struct bio *bio,
			blk_status_t *error)
{
	struct swapz_dm *ctx = ti->private;

#if defined(SWAPZ_ROUND058_DM_INGRESS_LIFETIME_TEST)
	/* Callback owns per-BIO storage even if reissue altered the opcode or
	 * the iterator: never skip the negative-only lifetime observation. */
	{
		struct swapz_bio_ref *entry = dm_per_bio_data(bio, sizeof(*entry));

		(void)swapz_round058_dm_endio_refuse(ti, bio,
						   &entry->round058_observation);
	}
#endif /* SWAPZ_ROUND058_DM_INGRESS_LIFETIME_TEST */
	if (bio_op(bio) != REQ_OP_WRITE || !bio_sectors(bio)) {
#if defined(SWAPZ_SCOPED_TARGET_OBSERVATION)
		goto observation_endio;
#else
		return DM_ENDIO_DONE;
#endif
	}
	if (*error)
		atomic64_inc(&ctx->endio_write_seen_err);
	else
		atomic64_inc(&ctx->endio_write_seen_ok);
	if (!*error && smp_load_acquire(&ctx->failed)) {
		int failure = READ_ONCE(ctx->last_error);

		*error = errno_to_blk_status(failure ? failure : -EIO);
		atomic64_inc(&ctx->endio_write_forced_err);
	}
#if defined(SWAPZ_SCOPED_TARGET_OBSERVATION)
observation_endio:
	/* The final clone status for all accepted operations, not original
	 * MM or core BIO completion. The original owner emits its own ACK. */
	swapz_scope_observe_clone(dm_per_bio_data(bio, sizeof(struct swapz_bio_ref)),
		blk_status_to_errno(*error));
#endif
#if defined(SWAPZ_ROUND120_ORDINARY_FACTS_TEST) && defined(SWAPZ_ROUND121_ORDINARY_ORIGIN_TEST)
	swapz_ordinary_target_endio(
		dm_per_bio_data(bio, sizeof(struct swapz_bio_ref)), bio, *error);
#endif
	return DM_ENDIO_DONE;
}

static const char *swapz_failure_category(int error)
{
	switch (error) {
	case -EOPNOTSUPP:
		return "unsupported";
	case -EIO:
		return "lower-io";
	case -EBADMSG:
	case -EUCLEAN:
	case -ESTALE:
	case -EOVERFLOW:
	case -ERANGE:
		return "integrity";
	case -ENOMEM:
	case -ENOSPC:
		return "resource";
	default:
		return "internal";
	}
}

#if defined(SWAPZ_ROUND088_SELECTED_DM_CANDIDATE_TEST)
/* No broker calls, callbacks or puts under queue_lock. Only local route
 * metadata is invalidated; independent carrier refs outlive target teardown.
 */
static void swapz_round089_revoke_route_locked(struct swapz_dm *ctx)
{
	lockdep_assert_held(&ctx->queue_lock);
	ctx->original_route = (struct swapz_round089_route){};
#if defined(SWAPZ_ROUND098_SCOPED_TARGET_TEST)
	#if defined(SWAPZ_ROUND104_INTEGRATION_TEST)
	/* Until retained terminal selection is connected, route invalidation
	 * must poison an incomplete trace rather than hide outstanding events. */
	if (ctx->original_retained_scope.identity && (ctx->failed || ctx->accepting))
		swapz_scope_observe_invalid();
#endif
	ctx->original_scope = (struct swapz_mm_trial_scope){};
#if defined(SWAPZ_ROUND102_CONTROLLER_TEST)
	if (ctx->original_retained_scope.identity)
		ctx->original_scope_capture_stopped = true;
#endif
	/* Do not reset used_session: the same route cannot be readmitted. */
#endif
}
#endif

static void swapz_fail_at(struct swapz_dm *ctx, int error,
			  const char *operation, const char *category,
			  const char *stage)
{
	unsigned long flags;
	int terminal_error;
	bool first_failure = false;

	/*
	 * Authority capacity exhaustion is filtered by the generic wrapper and
	 * WRITE admission path before reaching this gate. An errno that reaches
	 * swapz_fail_at() is terminal, including device-originated -ENOSPC.
	 */
	terminal_error = error < 0 ? error : -EIO;
	/*
	 * The preparation worker can fail concurrently with the ordered owner.
	 * queue_lock elects exactly one terminal error and prevents a second
	 * failure from rewriting it or double-charging the failure counter.
	 * Publish the error before the flag observed at BIO completion/end_io.
	 */
	spin_lock_irqsave(&ctx->queue_lock, flags);
	if (!ctx->failed) {
		WRITE_ONCE(ctx->last_error, terminal_error);
		ctx->io_failures++;
		smp_store_release(&ctx->failed, true);
#if defined(SWAPZ_ROUND088_SELECTED_DM_CANDIDATE_TEST)
		swapz_round089_revoke_route_locked(ctx);
#endif
#if defined(SWAPZ_ROUND094_TARGET_OWNER_TEST)
		ctx->original_snapshot_epoch = 0;
#endif
		first_failure = true;
	}
	spin_unlock_irqrestore(&ctx->queue_lock, flags);
	if (first_failure)
		DMERR("terminal failure op=%s category=%s stage=%s errno=%d; rejecting subsequent I/O",
		      operation, category, stage, terminal_error);
}

/* Keep unclassified worker failures fail-closed, without logging success. */
static void swapz_fail(struct swapz_dm *ctx, int error)
{
	/* Authority capacity exhaustion is a per-WRITE result, not target death. */
	if (error == -ENOSPC)
		return;
	swapz_fail_at(ctx, error, "target", swapz_failure_category(error),
		      "ordered-worker");
}

/*
 * Device Mapper gained a separate unsupported-operation completion bitmap.
 * Some distribution kernels backport that API independently of
 * LINUX_VERSION_CODE, so Kbuild feature-probes dm-io.h and selects the exact
 * signature. Keep all call sites behind this wrapper and fail closed if a
 * synchronous request reports unsupported service.
 */
static int swapz_dm_io(struct dm_io_request *req,
		       struct dm_io_region *region,
		       unsigned long *sync_error_bits)
{
#ifdef SWAPZ_DM_IO_HAS_UNSUPPORTED_BITS
	unsigned long unsupported_bits = 0;
	unsigned long *sync_unsupported_bits =
		req->notify.fn ? NULL : &unsupported_bits;
	int error = dm_io(req, 1, region, sync_error_bits,
			  sync_unsupported_bits, IOPRIO_DEFAULT);

	if (!error && unsupported_bits)
		return -EOPNOTSUPP;
	return error;
#else
	return dm_io(req, 1, region, sync_error_bits, IOPRIO_DEFAULT);
#endif
}

#ifdef SWAPZ_DM_IO_HAS_UNSUPPORTED_BITS
#define SWAPZ_DM_IO_NOTIFY_PARAMETERS(error_name, context_name) \
	unsigned long error_name, unsigned long unsupported, void *context_name
#define SWAPZ_DM_IO_MERGE_UNSUPPORTED(error_name) \
	do { (error_name) |= unsupported; } while (0)
#else
#define SWAPZ_DM_IO_NOTIFY_PARAMETERS(error_name, context_name) \
	unsigned long error_name, void *context_name
#define SWAPZ_DM_IO_MERGE_UNSUPPORTED(error_name) do { } while (0)
#endif

static int swapz_configure_linux_swap_layout(
	struct swapz_dm *ctx, const u8 *block,
	const struct swapz_linux_swap_layout *layout)
{
	unsigned long *bad_segments = NULL;
	swapz_u32 raw_segments;
	swapz_u32 clean_segments;
	swapz_u32 contaminated_segments = 0;
	swapz_u32 clean_index = 0;
	swapz_u32 raw_segment;
	swapz_u32 bad_index;
	swapz_u32 first_contaminated_bad_index;
	int error = 0;

	if (!ctx || !block || !layout)
		return -EINVAL;
	raw_segments = layout->last_page / SWAPZ_SEGMENT_BLOCKS;
	/* Reject undersized ordinary swap before allocating any sparse bitmap.
	 * Production requires at least three complete clean 1MiB segments.
	 */
	if (raw_segments < 3U)
		return -EINVAL;

	/*
	 * Keep the ordinary contiguous case allocation-free. A Linux bad page in
	 * the incomplete tail cannot contaminate a complete 1MiB swapz segment, so
	 * first prove whether a sparse translation is needed at all.
	 */
	first_contaminated_bad_index = layout->bad_pages;
	for (bad_index = 0; bad_index < layout->bad_pages; ++bad_index) {
		const swapz_u32 bad_page =
			swapz_linux_swap_bad_page(block, layout, bad_index);

		if (!bad_page)
			return -EUCLEAN;
		raw_segment = (bad_page - 1U) / SWAPZ_SEGMENT_BLOCKS;
		if (raw_segment < raw_segments) {
			first_contaminated_bad_index = bad_index;
			break;
		}
	}
	if (first_contaminated_bad_index == layout->bad_pages) {
		ctx->backing_last_page = layout->last_page;
		ctx->backing_bad_pages = layout->bad_pages;
		ctx->backing_skipped_segments = 0;
		ctx->backing_layout_blocks =
			raw_segments * SWAPZ_SEGMENT_BLOCKS;
		return 0;
	}

	/*
	 * Mark each contaminated raw segment once, then build the clean translation
	 * in one linear pass. This avoids the older duplicate scan of the bad-page
	 * list while preserving O(1) lower-I/O address translation after ctor.
	 */
	bad_segments = bitmap_zalloc(raw_segments, GFP_KERNEL);
	if (!bad_segments)
		return -ENOMEM;
	/*
	 * Entries before first_contaminated_bad_index were already validated and
	 * proven to lie only in the incomplete tail, so do not decode them twice.
	 */
	for (bad_index = first_contaminated_bad_index;
	     bad_index < layout->bad_pages; ++bad_index) {
		const swapz_u32 bad_page =
			swapz_linux_swap_bad_page(block, layout, bad_index);

		if (!bad_page) {
			error = -EUCLEAN;
			goto out;
		}
		raw_segment = (bad_page - 1U) / SWAPZ_SEGMENT_BLOCKS;
		if (raw_segment < raw_segments &&
		    !test_and_set_bit(raw_segment, bad_segments))
			contaminated_segments++;
	}
	if (!contaminated_segments || contaminated_segments >= raw_segments) {
		error = -EINVAL;
		goto out;
	}
	clean_segments = raw_segments - contaminated_segments;
	/* Reject the unusable sparse layout before allocating its translation
	 * map. The bitmap is still freed on this admission failure.
	 */
	if (clean_segments < 3U) {
		error = -EINVAL;
		goto out;
	}

	ctx->segment_backing_pages = kvcalloc(
		clean_segments, sizeof(*ctx->segment_backing_pages), GFP_KERNEL);
	if (!ctx->segment_backing_pages) {
		error = -ENOMEM;
		goto out;
	}
	for (raw_segment = 0; raw_segment < raw_segments; ++raw_segment) {
		if (test_bit(raw_segment, bad_segments))
			continue;
		if (clean_index >= clean_segments) {
			error = -EUCLEAN;
			goto out;
		}
		ctx->segment_backing_pages[clean_index++] =
			1U + raw_segment * SWAPZ_SEGMENT_BLOCKS;
	}
	if (clean_index != clean_segments) {
		error = -EUCLEAN;
		goto out;
	}

	ctx->backing_last_page = layout->last_page;
	ctx->backing_bad_pages = layout->bad_pages;
	ctx->backing_skipped_segments = contaminated_segments;
	ctx->backing_layout_blocks = clean_segments * SWAPZ_SEGMENT_BLOCKS;
out:
	bitmap_free(bad_segments);
	return error;
}

static int swapz_validate_linux_swap_header(struct swapz_dm *ctx,
					   u64 device_bytes,
					   bool *swap_magic_present)
{
	static const u8 linux_swap_magic[] = "SWAPSPACE2";
	struct dm_io_region region;
	struct dm_io_request req = {
		.bi_opf = REQ_OP_READ | REQ_SYNC,
		.mem = {
			.type = DM_IO_KMEM,
			.offset = 0,
		},
		.notify = {
			.fn = NULL,
			.context = NULL,
		},
		.client = ctx->io_client,
	};
	struct swapz_linux_swap_layout layout;
	unsigned long error_bits = 0;
	u8 *block;
	int error;

	if (swap_magic_present)
		*swap_magic_present = false;
	block = kzalloc(SWAPZ_SUPERBLOCK_BYTES, GFP_KERNEL);
	if (!block)
		return -ENOMEM;
	req.mem.ptr.addr = block;
	region.bdev = ctx->backing->bdev;
	region.sector = 0;
	region.count = SWAPZ_SUPERBLOCK_BYTES >> SECTOR_SHIFT;
	error = swapz_dm_io(&req, &region, &error_bits);
	if (!error && error_bits)
		error = -EIO;
	if (!error && swap_magic_present)
		*swap_magic_present =
			!memcmp(block + SWAPZ_SUPERBLOCK_BYTES -
				 sizeof(linux_swap_magic) + 1U,
				linux_swap_magic, sizeof(linux_swap_magic) - 1U);
	/*
	 * Every header-backed device, including the owned null_blk lifecycle
	 * rehearsal, uses the same ordinary Linux swap contract. SWZ001 is not
	 * an authorization format and is never accepted by the data path.
	 */
	if (!error &&
	    !swapz_linux_swap_header_parse(block, device_bytes, &layout))
		error = -EPERM;
	if (!error)
		error = swapz_configure_linux_swap_layout(ctx, block, &layout);
	kfree(block);
	return error;
}

static void swapz_invalidate_read_caches(struct swapz_dm *ctx)
{
	swapz_u8 slot;

	swapz_engine_invalidate_read_cache(&ctx->engine);
	if (!ctx->read_slots)
		return;
	for (slot = 0; slot < SWAPZ_PARALLEL_READ_SLOTS; ++slot)
		swapz_engine_invalidate_read_cache(&ctx->read_slots[slot].engine);
}

static void swapz_invalidate_read_caches_range(struct swapz_dm *ctx,
					       swapz_u32 block,
					       swapz_u16 blocks)
{
	swapz_u8 slot;

	if (ctx->invalidate_cache_on_write_admit ||
	    ctx->engine.verify_after_write) {
		swapz_invalidate_read_caches(ctx);
		return;
	}
	swapz_engine_invalidate_read_range(&ctx->engine, block, blocks);
	if (!ctx->read_slots)
		return;
	for (slot = 0; slot < SWAPZ_PARALLEL_READ_SLOTS; ++slot)
		swapz_engine_invalidate_read_range(
			&ctx->read_slots[slot].engine, block, blocks);
}

static void swapz_queue_preparation_workers(struct swapz_dm *ctx)
{
	swapz_u8 lane;

	if (!ctx->preparation_workqueue || !ctx->preparation_lanes)
		return;
	for (lane = 0; lane < ctx->preparation_worker_count; ++lane)
		queue_work(ctx->preparation_workqueue,
			   &ctx->preparation_lanes[lane].work);
}

static bool swapz_has_inflight(const struct swapz_dm *ctx)
{
	return READ_ONCE(ctx->inflight_count) != 0U;
}

static struct swapz_inflight_write *swapz_inflight_head_slot(struct swapz_dm *ctx)
{
	if (!swapz_has_inflight(ctx))
		return NULL;
	return &ctx->inflight_write;
}

static struct swapz_inflight_write *swapz_inflight_tail_slot(struct swapz_dm *ctx)
{
	if (ctx->inflight_count >= SWAPZ_WRITE_PIPELINE_DEPTH)
		return NULL;
	return &ctx->inflight_write;
}

static bool swapz_inflight_lower_pending(struct swapz_dm *ctx)
{
	return READ_ONCE(ctx->inflight_write.active) &&
		!completion_done(&ctx->inflight_write.lower_done);
}

static bool swapz_inflight_uses_segment(struct swapz_dm *ctx, swapz_u32 segment)
{
	return READ_ONCE(ctx->inflight_write.active) &&
		ctx->inflight_write.run.start_block / SWAPZ_SEGMENT_BLOCKS == segment;
}

static bool swapz_inflight_run_touches_logical(struct swapz_dm *ctx,
					       swapz_u32 logical)
{
	struct swapz_inflight_write *inflight = &ctx->inflight_write;
	struct swapz_io_run *run = &inflight->run;
	swapz_u8 extent, record, pending = 0;

	if (!swapz_has_inflight(ctx))
		return false;
	if (ctx->inflight_count != SWAPZ_WRITE_PIPELINE_DEPTH ||
	    !READ_ONCE(inflight->active) || !run->txs ||
	    !run->extent_count || run->extent_count > SWAPZ_MAX_RECORDS ||
	    ctx->authority.batch_pending != run->extent_count)
		return true;
	pending = run->extent_count;
	for (extent = 0; extent < pending; ++extent) {
		const struct swapz_tx *tx = &run->txs[extent];

		if (!tx->count || tx->count > SWAPZ_MAX_RECORDS)
			return true;
		for (record = 0; record < tx->count; ++record)
			if (tx->records[record].logical_page == logical)
				return true;
	}
	return false;
}

static void swapz_async_lower_write_done(
	SWAPZ_DM_IO_NOTIFY_PARAMETERS(error, context))
{
	struct swapz_inflight_write *inflight = context;
	struct swapz_dm *ctx = inflight->ctx;
	unsigned long flags;
	int lower_error;
#ifdef SWAPZ_DM_IO_HAS_UNSUPPORTED_BITS
	bool unsupported_only = !error && unsupported;
#endif

	/*
	 * Preserve the probed callback ABI while keeping unsupported service
	 * distinct from a real lower I/O error. The merge remains the shared
	 * lifetime-probe shape; unsupported_only preserves the lost category.
	 */
	SWAPZ_DM_IO_MERGE_UNSUPPORTED(error);
	lower_error = error ? -EIO : 0;
#ifdef SWAPZ_DM_IO_HAS_UNSUPPORTED_BITS
	if (unsupported_only)
		lower_error = -EOPNOTSUPP;
#endif
	WRITE_ONCE(inflight->lower_error, lower_error);
	WRITE_ONCE(inflight->lower_end_ns, ktime_get_ns());
#ifdef __KERNEL__
	/*
	 * Elect the lower error before lower_done becomes visible. Otherwise a
	 * concurrent preparation failure can obscure the actual callback errno.
	 * The callback still owns the lower-I/O lifetime until complete().
	 */
	if (lower_error)
		swapz_fail_at(ctx, lower_error, "write",
			      swapz_failure_category(lower_error),
			      "async-completion");
#endif
	spin_lock_irqsave(&ctx->queue_lock, flags);
	ctx->prep_lower_write_end_queued += ctx->preparation_queued;
	if (ctx->preparation_queued)
		ctx->prep_lower_write_end_nonempty++;
	atomic_dec(&ctx->lower_write_active);
	/* Publishing lower_done can let the owner finalize the last upper BIO
	 * and teardown cross its queue_lock gate. Publish the notification under
	 * that same lock, with no target access after unlock. */
	complete(&inflight->lower_done);
	mod_delayed_work(ctx->workqueue, &ctx->worker, 0);
	spin_unlock_irqrestore(&ctx->queue_lock, flags);
}

static void swapz_mark_segments_dirty(struct swapz_dm *ctx,
				      swapz_u32 block, swapz_u16 blocks)
{
	swapz_u32 segment, last_segment;

	if (!ctx->segment_trimmed || !blocks)
		return;
	segment = block / SWAPZ_SEGMENT_BLOCKS;
	last_segment = (block + blocks - 1U) / SWAPZ_SEGMENT_BLOCKS;
	for (; segment <= last_segment; ++segment)
		if (READ_ONCE(ctx->segment_trimmed[segment]))
			WRITE_ONCE(ctx->segment_trimmed[segment], 0);
}

static void swapz_account_accepted_lower_idle_segment(
	struct swapz_dm *ctx, u64 now_ns, u64 *counter)
{
	u64 start_ns = READ_ONCE(ctx->accepted_work_lower_idle_start_ns);
	u64 accounted_ns = ctx->accepted_work_lower_idle_accounted_until_ns;
	u64 elapsed_ns;

	if (!start_ns || accounted_ns < start_ns || now_ns < accounted_ns)
		return;
	elapsed_ns = swapz_elapsed_ns(accounted_ns, now_ns);
	*counter += elapsed_ns;
	ctx->accepted_work_lower_idle_ns += elapsed_ns;
	ctx->accepted_work_lower_idle_accounted_until_ns = now_ns;
}

static void swapz_account_accepted_lower_idle_worker_entry(
	struct swapz_dm *ctx, u64 now_ns)
{
	u64 start_ns = READ_ONCE(ctx->accepted_work_lower_idle_start_ns);
	u64 accounted_ns = ctx->accepted_work_lower_idle_accounted_until_ns;
	u64 wake_ns;

	if (!start_ns || accounted_ns < start_ns || now_ns < accounted_ns)
		return;
	wake_ns = (u64)atomic64_xchg(&ctx->accepted_work_lower_idle_wake_ns, 0);
	if (wake_ns >= accounted_ns && wake_ns <= now_ns) {
		ctx->accepted_work_lower_idle_undersized_batch_ns +=
			swapz_elapsed_ns(accounted_ns, wake_ns);
		ctx->accepted_work_lower_idle_worker_unscheduled_ns +=
			swapz_elapsed_ns(wake_ns, now_ns);
	} else {
		ctx->accepted_work_lower_idle_undersized_batch_ns +=
			swapz_elapsed_ns(accounted_ns, now_ns);
	}
	ctx->accepted_work_lower_idle_ns +=
		swapz_elapsed_ns(accounted_ns, now_ns);
	ctx->accepted_work_lower_idle_accounted_until_ns = now_ns;
}

static void swapz_note_accepted_lower_idle_wake(struct swapz_dm *ctx)
{
	u64 start_ns = READ_ONCE(ctx->accepted_work_lower_idle_start_ns);

	if (!start_ns || !READ_ONCE(ctx->accepting) ||
	    atomic_read(&ctx->lower_write_active))
		return;
	atomic64_cmpxchg(&ctx->accepted_work_lower_idle_wake_ns, 0,
			 (s64)ktime_get_ns());
}

static void swapz_end_accepted_lower_idle(struct swapz_dm *ctx, u64 now_ns)
{
	if (!READ_ONCE(ctx->accepted_work_lower_idle_start_ns))
		return;
	swapz_account_accepted_lower_idle_segment(
		ctx, now_ns, &ctx->accepted_work_lower_idle_no_ready_work_ns);
	WRITE_ONCE(ctx->accepted_work_lower_idle_start_ns, 0);
	ctx->accepted_work_lower_idle_accounted_until_ns = 0;
	atomic64_set(&ctx->accepted_work_lower_idle_wake_ns, 0);
}

/*
 * Lower data I/O is intentionally segment-contained. Besides preserving the
 * allocator/GC ownership boundary, this invariant lets physical SWAPSPACE2
 * backing skip a whole contaminated 1MiB segment without ever splitting an
 * extent or a submitted lower request across a discontinuity.
 */
static inline bool swapz_backing_range_valid(const struct swapz_dm *ctx,
					      swapz_u32 data_block,
					      swapz_u16 blocks)
{
	swapz_u32 last_block;

	if (!ctx || !blocks || data_block >= ctx->physical_blocks ||
	    blocks > ctx->physical_blocks - data_block)
		return false;
	last_block = data_block + blocks - 1U;
	return data_block / SWAPZ_SEGMENT_BLOCKS ==
	       last_block / SWAPZ_SEGMENT_BLOCKS;
}

/* Bounds and one-segment containment are validated before this pure address
 * conversion. Ordinary contiguous backing adds the immutable SWAPSPACE2
 * header page. A bad-page layout instead maps the compact swapz segment to
 * its clean raw Linux-swap segment; the mapping is immutable after ctor.
 */
static inline sector_t swapz_backing_data_sector(const struct swapz_dm *ctx,
						  swapz_u32 data_block)
{
	if (ctx->segment_backing_pages) {
		swapz_u32 segment = data_block / SWAPZ_SEGMENT_BLOCKS;
		swapz_u32 offset = data_block % SWAPZ_SEGMENT_BLOCKS;

		return ((sector_t)ctx->segment_backing_pages[segment] + offset) *
		       SWAPZ_SECTORS;
	}
	return ((sector_t)ctx->data_start_block + data_block) * SWAPZ_SECTORS;
}

static int swapz_submit_inflight_write(struct swapz_dm *ctx,
				       struct swapz_inflight_write *inflight)
{
	struct dm_io_region region;
	struct dm_io_request req = {
		.bi_opf = REQ_OP_WRITE | REQ_SWAP,
		.mem = {
			.type = DM_IO_VMA,
			.offset = 0,
			.ptr.vma = NULL,
		},
		.notify = {
			.fn = swapz_async_lower_write_done,
			.context = inflight,
		},
		.client = ctx->io_client,
	};
	unsigned long flags;
	int error;

	if (!inflight || inflight != swapz_inflight_tail_slot(ctx) ||
	    inflight->active ||
	    !swapz_backing_range_valid(ctx, inflight->run.start_block,
				       inflight->run.blocks)) {
		swapz_fail_at(ctx, -EINVAL, "write", "internal",
			      "async-submit-validate");
		return -EINVAL;
	}
	/* The lower image is owned only by a validated inflight slot. */
	req.mem.ptr.vma = inflight->run.bytes;
	if (ctx->write_fault_nth &&
	    ++ctx->write_fault_calls == ctx->write_fault_nth) {
		ctx->write_fault_injected++;
		swapz_fail_at(ctx, -EIO, "write", "lower-io",
			      "async-submit-injected");
		return -EIO;
	}
	swapz_mark_segments_dirty(ctx, inflight->run.start_block,
				 inflight->run.blocks);
	swapz_invalidate_read_caches_range(ctx, inflight->run.start_block,
					   inflight->run.blocks);
	ctx->lower_write_submitted_bytes +=
		(u64)inflight->run.blocks * SWAPZ_BLOCK_BYTES;
	ctx->lower_write_submitted_reqs++;
	ctx->engine.submitted_blocks += inflight->run.blocks;
	region.bdev = ctx->backing->bdev;
	region.sector = swapz_backing_data_sector(ctx, inflight->run.start_block);
	region.count = (sector_t)inflight->run.blocks * SWAPZ_SECTORS;
	reinit_completion(&inflight->lower_done);
	inflight->lower_error = 0;
	/*
	 * Bracket t4 with the atomic generation. If profile_epoch lands across
	 * the timestamp, classify this run as unpaired instead of guessing.
	 */
	inflight->lane_epoch = (u64)atomic64_read(&ctx->lane_profile_epoch);
	inflight->lower_start_ns = ktime_get_ns();
	if (inflight->lane_epoch !=
	    (u64)atomic64_read(&ctx->lane_profile_epoch))
		inflight->lane_epoch = 0;
	swapz_end_accepted_lower_idle(ctx, inflight->lower_start_ns);
	inflight->lower_end_ns = 0;
	WRITE_ONCE(inflight->active, true);
	ctx->inflight_count++;
	spin_lock_irqsave(&ctx->queue_lock, flags);
	atomic_inc(&ctx->lower_write_active);
	ctx->prep_lower_write_samples++;
	ctx->prep_lower_write_start_queued += ctx->preparation_queued;
	if (ctx->preparation_queued)
		ctx->prep_lower_write_start_nonempty++;
	if (ctx->async_prepare && ctx->preparation_queued)
		swapz_queue_preparation_workers(ctx);
	spin_unlock_irqrestore(&ctx->queue_lock, flags);
	error = swapz_dm_io(&req, &region, NULL);
	if (error) {
		spin_lock_irqsave(&ctx->queue_lock, flags);
		ctx->prep_lower_write_end_queued += ctx->preparation_queued;
		if (ctx->preparation_queued)
			ctx->prep_lower_write_end_nonempty++;
		atomic_dec(&ctx->lower_write_active);
		spin_unlock_irqrestore(&ctx->queue_lock, flags);
		inflight->lower_end_ns = ktime_get_ns();
		inflight->lower_error = error;
		WRITE_ONCE(inflight->active, false);
		ctx->inflight_count--;
		swapz_fail_at(ctx, error, "write",
			      swapz_failure_category(error), "async-submit");
		return error;
	}
	ctx->pipeline_active_max =
		max_t(swapz_u8, ctx->pipeline_active_max, ctx->inflight_count);
	ctx->pipeline_async_runs++;
	/*
	 * ID178 accounting runs only for a submitted run and after the lower
	 * WRITE left, so it adds nothing before submission. The callback never
	 * touches the window, so its BIOs stay readable under ordered_owner.
	 * t3 is the seal start: plan, stage, pack and CRC belong to "seal".
	 */
	swapz_lane_gap_submit(ctx, inflight->lane_epoch, 0, inflight->count,
			      inflight->commit_start_ns, inflight->lower_start_ns);
	return 0;
}

static int swapz_finalize_inflight_write(struct swapz_dm *ctx, bool wait)
{
	struct swapz_inflight_write *inflight = swapz_inflight_head_slot(ctx);
	struct swapz_ack_dwell_batch acknowledgements = {};
	u64 lane_observed_ns;
	u64 publish_before, publish_crc_before, complete_start, complete_elapsed;
	u64 lower_end, lower_elapsed, commit_elapsed, finalize_end;
	swapz_u8 committed = 0, index;
	int lower_error, error;
	bool defer, defer_for_successor, submitter_dispatched;

	if (!inflight)
		return 0;
	if (!READ_ONCE(inflight->active))
		return -EUCLEAN;
	if (!completion_done(&inflight->lower_done)) {
		if (!wait)
			return 0;
		/* Never hold acknowledged writers across a lower-device wait. */
		swapz_deliver_upper_completions(ctx);
		ctx->pipeline_finalize_waits++;
		{
			u64 wait_start_ns = ktime_get_ns();

			wait_for_completion(&inflight->lower_done);
			ctx->pipeline_finalize_wait_wall_ns +=
				swapz_elapsed_ns(wait_start_ns, ktime_get_ns());
		}
	}
	lane_observed_ns = ktime_get_ns();
	lower_end = READ_ONCE(inflight->lower_end_ns);
	lower_error = READ_ONCE(inflight->lower_error);
	lower_elapsed = swapz_elapsed_ns(inflight->lower_start_ns, lower_end);
	/*
	 * Completion owns the only path that can release the immutable run.
	 * A corrupt/missing callback timestamp is therefore a run failure, not
	 * an early-return condition: abort through the ordinary completion path
	 * so authority reservations and every upper BIO are released exactly once.
	 */
	if (!lower_end || lower_end < inflight->lower_start_ns) {
		if (!lower_error)
			lower_error = -EUCLEAN;
		lower_elapsed = 0;
	}
	ctx->lower_write_wall_ns += lower_elapsed;
	if (!lower_error) {
		ctx->lower_write_service_ewma_ns =
			swapz_window_ewma_update(
				ctx->lower_write_service_ewma_ns, lower_elapsed);
		ctx->lower_write_block_service_ewma_ns =
			swapz_window_ewma_update(
				ctx->lower_write_block_service_ewma_ns,
				div_u64(lower_elapsed, inflight->run.blocks));
		ctx->physical_write_bytes +=
			(u64)inflight->run.blocks * SWAPZ_BLOCK_BYTES;
		ctx->physical_write_reqs++;
		if (lower_elapsed <= 1000000ULL)
			ctx->write_wait_le_1ms++;
		else if (lower_elapsed <= 4000000ULL)
			ctx->write_wait_1_to_4ms++;
		else
			ctx->write_wait_gt_4ms++;
	}
	error = lower_error;
	if (!error && smp_load_acquire(&ctx->failed)) {
		int failure = READ_ONCE(ctx->last_error);

		error = failure ? failure : -EIO;
	}
	publish_before = ctx->engine.publish_wall_ns;
	publish_crc_before = ctx->authority.publish_crc_wall_ns;
	complete_start = ktime_get_ns();
	{
		int complete_error = swapz_engine_complete_batched_run(
			&ctx->engine, &inflight->run,
			error ? 0 : inflight->run.blocks, error, &committed);

		/* Keep the callback's lower errno when cleanup also fails. */
		if (complete_error && !error)
			error = complete_error;
	}
	finalize_end = ktime_get_ns();
	complete_elapsed = swapz_elapsed_ns(complete_start, finalize_end);
	ctx->engine_publish_wall_ns +=
		ctx->engine.publish_wall_ns - publish_before;
	if (ctx->authority.publish_crc_wall_ns >= publish_crc_before)
		ctx->engine_publish_crc_wall_ns +=
			ctx->authority.publish_crc_wall_ns - publish_crc_before;
	commit_elapsed = swapz_elapsed_ns(inflight->commit_start_ns,
					 finalize_end);
	ctx->window_commit_wall_ns += commit_elapsed;
	ctx->window_commit_nonio_wall_ns +=
		inflight->prepare_nonio_ns + complete_elapsed;
	ctx->pipeline_active_wall_ns +=
		swapz_elapsed_ns(inflight->lower_start_ns, finalize_end);
	if (lower_end && lower_end >= inflight->lower_start_ns &&
	    lower_end <= finalize_end) {
		u64 post_lower_ns = swapz_elapsed_ns(lower_end, finalize_end);

		ctx->pipeline_post_lower_wall_ns += post_lower_ns;
		if (ctx->batch_count || READ_ONCE(ctx->preparation_queued))
			ctx->accepted_work_lower_idle_post_lower_ns += post_lower_ns;
	}

#if defined(SWAPZ_ROUND120_ORDINARY_FACTS_TEST) && defined(SWAPZ_ROUND121_ORDINARY_ORIGIN_TEST)
	if (!error && committed == inflight->count) {
		for (index = 0; index < inflight->count; ++index) {
			struct bio *bio = inflight->bios[index];
			struct swapz_bio_ref *entry = dm_per_bio_data(bio, sizeof(*entry));

			swapz_ordinary_target_publish(ctx, entry,
				(swapz_u32)(bio->bi_iter.bi_sector / SWAPZ_SECTORS),
				inflight->count == 1 && inflight->run.page_count == 1 &&
				inflight->run.extent_count == 1 && inflight->run.blocks == 1);
		}
	}
#endif
	/*
	 * RAW_SELECTED may have reached lower I/O while its speculative codec
	 * still ran. Preserve that overlap, but do not publish a successful run
	 * to upper completion until every selected-RAW producer has terminated.
	 */
	if (!error && committed == inflight->count) {
		for (index = 0; index < inflight->count; ++index) {
			error = swapz_wait_raw_selected_preparation(
				inflight->bios[index]);
			if (error) {
				swapz_fail(ctx, error);
				break;
			}
		}
	}
	/*
	 * A different preparation producer can elect terminal failure while
	 * authority replay or the selected-RAW result wait is in progress.
	 * Keep the published prefix intact, but do not report a successful run
	 * (or hand it to the success ACK path) after observing that failure.
	 * swapz_complete() still rechecks the gate at actual BIO delivery.
	 */
	if (!error && smp_load_acquire(&ctx->failed)) {
		int failure = READ_ONCE(ctx->last_error);

		error = failure ? failure : -EIO;
	}
	/* No successor may treat this run as complete before publication. */
	swapz_lane_gap_publish(ctx, inflight->lane_epoch, lower_end,
			       lane_observed_ns, finalize_end,
			       !error && committed == inflight->count);
	WRITE_ONCE(inflight->active, false);
	ctx->inflight_count--;
	submitter_dispatched = inflight->submitter_dispatched;
	inflight->submitter_dispatched = false;
	if (ctx->retained_single_tail_deferred)
		ctx->single_tail_lower_done_seen = true;
	if (error || committed != inflight->count) {
		error = error ? error : -EIO;
		swapz_fail_at(ctx, error, "write",
			      swapz_failure_category(error),
			      lower_error && error == lower_error ?
				"async-completion" : "authority-finish");
		for (index = 0; index < inflight->count; ++index)
			swapz_complete(inflight->bios[index], error);
		inflight->count = 0;
		return error;
	}
	/*
	 * Defer acknowledgements only when staged or queued work could reach
	 * the idle lane first; with neither (QD1) wake the writers now. The
	 * unlocked FIFO peek is a hint: either answer is correct.
	 */
	/* ID175 runs ACK after swapz_worker() frees the ordered domain. */
	defer_for_successor =
		ctx->batch_count || !list_empty(&ctx->incoming);
	defer = ctx->defer_upper_completions &&
		(defer_for_successor || submitter_dispatched);
	if (!defer)
		acknowledgements.delivered_ns = ktime_get_ns();
	for (index = 0; index < inflight->count; ++index) {
		struct swapz_bio_ref *entry =
			dm_per_bio_data(inflight->bios[index], sizeof(*entry));

		entry->published_ns = finalize_end;
		entry->published_deferred = defer;
		ctx->logical_write_bytes += SWAPZ_BLOCK_BYTES;
		if (inflight->raw[index])
			ctx->raw_pages++;
		else
			ctx->compressed_pages++;
		swapz_count_verified_zswap_writeback_commit(ctx,
							inflight->bios[index]);
		if (defer)
			swapz_defer_upper_completion(ctx,
						     inflight->bios[index]);
		else {
			entry->ack_batch = &acknowledgements;
			swapz_complete(inflight->bios[index], 0);
		}
	}
	if (!defer)
		swapz_lane_gap_ack_flush(ctx, &acknowledgements);
	ctx->pipeline_completed_runs++;
	inflight->count = 0;
	return 0;
}

static int swapz_finalize_all_inflight(struct swapz_dm *ctx, bool wait)
{
	int first_error = 0;

	while (swapz_has_inflight(ctx)) {
		struct swapz_inflight_write *head = swapz_inflight_head_slot(ctx);
		int error;

		if (!wait && (!head || !completion_done(&head->lower_done)))
			break;
		error = swapz_finalize_inflight_write(ctx, wait);
		if (error && !first_error)
			first_error = error;
		if (!wait && error)
			break;
	}
	return first_error;
}

/*
 * This adapter reports completed blocks only after SYNCHRONOUS dm_io returns
 * successfully with an empty error bitmap.  No assumed partial completions.
 * On an error, the entire reserved extent is quarantined by the swapz authority.
 * Scratch is vmalloc-backed: DM_IO_VMA, never DM_IO_KMEM.
 */
/* Keep the synchronous dm_io frame separate from RAW/GC callers. Inlining
 * the lower adapter can merge independent I/O frames and exceed the kernel's
 * 1024-byte per-function stack warning threshold. Completion ownership and
 * physical addressing remain unchanged.
 */
#ifdef SWAPZ_ROUND152_ORDINARY_LOWER_TEST
static noinline int swapz_lower_observed(struct swapz_dm *ctx, enum req_op op,
			      swapz_u32 block, swapz_u16 blocks, u8 *bytes,
			      struct swapz_r152_lower_receipt *receipt)
#else
static noinline int swapz_lower(struct swapz_dm *ctx, enum req_op op,
			      swapz_u32 block, swapz_u16 blocks, u8 *bytes)
#endif
{
	struct dm_io_region region;
	struct dm_io_request req = {
		.bi_opf = op | REQ_SWAP | (op == REQ_OP_READ ? REQ_SYNC : 0),
		.mem = {
			.type = DM_IO_VMA,
			.offset = 0,
			.ptr.vma = bytes,
		},
		.notify = { .fn = NULL, .context = NULL },
		.client = ctx->io_client,
	};
	unsigned long bitmap = 0;
	u64 section_start, section_end, elapsed_ns;
	u64 lane_epoch = 0, lane_epoch_before = 0, lane_seal_ns = 0;
	bool lane_run = false;
	int error;

	if (!swapz_backing_range_valid(ctx, block, blocks)) {
		swapz_fail_at(ctx, -ERANGE,
			      op == REQ_OP_READ ? "read" : "write",
			      swapz_failure_category(-ERANGE),
			      "sync-lower-range");
		return -ERANGE;
	}
	region.bdev = ctx->backing->bdev;
	region.sector = swapz_backing_data_sector(ctx, block);
	region.count = (sector_t)blocks * SWAPZ_SECTORS;
	/* Inject at the common physical WRITE boundary, including foreground
	 * mixed runs, serialized controls and GC relocation. Never count this
	 * synthetic rejection as submitted/completed lower-device I/O. */
	if (op == REQ_OP_WRITE && ctx->write_fault_nth &&
	    ++ctx->write_fault_calls == ctx->write_fault_nth) {
		ctx->write_fault_injected++;
		/* This is a pre-submission EIO. An active authenticated GC token
		 * owns the reservation and can safely retry after quarantine. */
		if (!swapz_gc_recovery_retryable_lower_write_error(
			    ctx->gc_recovery.active, true, true))
			swapz_fail_at(ctx, -EIO, "write", "lower-io",
				      "sync-lower-injected");
		return -EIO;
	}
	if (op == REQ_OP_READ) {
		error = swapz_maybe_inject_read_fault(ctx);
		if (error) {
			swapz_fail_at(ctx, error, "read",
				      swapz_failure_category(error),
				      "sync-lower-injected");
			return error;
		}
	}
	/* A submitted write may dirty media even if completion later fails. */
	if (op == REQ_OP_WRITE)
		swapz_mark_segments_dirty(ctx, block, blocks);
	/* Cover direct RAW writes and GC relocation as well as engine writes.
	 * The synchronous lower worker exclusively owns read_scratch. */
	if (op == REQ_OP_WRITE)
		swapz_invalidate_read_caches_range(ctx, block, blocks);
	if (op == REQ_OP_READ) {
		ctx->lower_read_submitted_bytes +=
			(u64)blocks * SWAPZ_BLOCK_BYTES;
		ctx->lower_read_submitted_reqs++;
	} else {
		ctx->lower_write_submitted_bytes +=
			(u64)blocks * SWAPZ_BLOCK_BYTES;
		ctx->lower_write_submitted_reqs++;
	}
	if (op == REQ_OP_WRITE && ctx->lane_sync_window &&
	    ctx->lane_sync_run_pending) {
		/* Exactly the run the engine just sealed; consume it once. */
		lane_run = true;
		ctx->lane_sync_run_pending = false;
		lane_seal_ns = ctx->lane_sync_seal_ns;
		lane_epoch_before = (u64)atomic64_read(&ctx->lane_profile_epoch);
	}
	section_start = ktime_get_ns();
	if (lane_run) {
		lane_epoch = (u64)atomic64_read(&ctx->lane_profile_epoch);
		if (lane_epoch != lane_epoch_before)
			lane_epoch = 0;
	}
	if (op == REQ_OP_WRITE)
		swapz_end_accepted_lower_idle(ctx, section_start);
	/* The producer observes only this atomic diagnostic; lower I/O
	 * completion and mapping publication remain owned by this caller.
	 * If an inline-steal head left preparation work queued, a real lower
	 * WRITE is the overlap opportunity that should wake the producer. */
	if (op == REQ_OP_WRITE) {
		unsigned long irq_flags;

		/* Publish the beginning of the potentially blocking dm_io()
		 * before issuing it; completion-only wall counters cannot expose
		 * a WRITE that is still waiting on a slow lower device. */
		atomic64_set(&ctx->sync_lower_write_started_ns, section_start);
		spin_lock_irqsave(&ctx->queue_lock, irq_flags);
		atomic_set(&ctx->lower_write_active, 1);
		ctx->prep_lower_write_samples++;
		ctx->prep_lower_write_start_queued += ctx->preparation_queued;
		if (ctx->preparation_queued)
			ctx->prep_lower_write_start_nonempty++;
		if (ctx->async_prepare && ctx->preparation_queued)
			swapz_queue_preparation_workers(ctx);
		spin_unlock_irqrestore(&ctx->queue_lock, irq_flags);
	}

#ifdef SWAPZ_ROUND152_ORDINARY_LOWER_TEST
	if (receipt) {
		unsigned long unsupported = 0;

		error = dm_swapz_r152_read(&req, &region, &bitmap, &unsupported,
			IOPRIO_DEFAULT, receipt);
		if (!error && unsupported)
			error = -EOPNOTSUPP;
	} else
#endif
	error = swapz_dm_io(&req, &region, &bitmap);
	if (op == REQ_OP_WRITE) {
		unsigned long irq_flags;

		atomic64_set(&ctx->sync_lower_write_started_ns, 0);
		spin_lock_irqsave(&ctx->queue_lock, irq_flags);
		ctx->prep_lower_write_end_queued += ctx->preparation_queued;
		if (ctx->preparation_queued)
			ctx->prep_lower_write_end_nonempty++;
		atomic_set(&ctx->lower_write_active, 0);
		spin_unlock_irqrestore(&ctx->queue_lock, irq_flags);
	}
	section_end = ktime_get_ns();
	/*
	 * ID178 accounting after the synchronous WRITE returns, so it never
	 * delays submission. A sealed run becomes t0 for its own publication;
	 * any other lower WRITE makes overlapping gaps foreign.
	 */
	if (lane_run) {
		ctx->lane_sync_epoch = lane_epoch;
		ctx->lane_sync_done_ns = section_end;
		swapz_lane_gap_submit(ctx, lane_epoch,
				      ctx->lane_sync_published_pages,
				      ctx->lane_sync_run_pages,
				      lane_seal_ns ? lane_seal_ns : section_start,
				      section_start);
	} else if (op == REQ_OP_WRITE) {
		swapz_lane_gap_note_foreign_write(ctx, section_end);
	}
	elapsed_ns = swapz_elapsed_ns(section_start, section_end);
	if (op == REQ_OP_READ)
		ctx->lower_read_wall_ns += elapsed_ns;
	else
		ctx->lower_write_wall_ns += elapsed_ns;
	if (error || bitmap) {
		int lower_error = error ? error : -EIO;

		/* Record lower service errors before an abort can mask them. A
		 * synchronous GC destination WRITE -EIO leaves an authenticated,
		 * resumable token; the reservation is quarantined and the next
		 * foreground attempt resumes it. Every other lower error remains
		 * terminal, including reads and writes outside GC recovery. */
		if (!swapz_gc_recovery_retryable_lower_write_error(
			    ctx->gc_recovery.active, op == REQ_OP_WRITE,
			    lower_error == -EIO))
			swapz_fail_at(ctx, lower_error,
				      op == REQ_OP_READ ? "read" : "write",
				      swapz_failure_category(lower_error),
				      "sync-lower-completion");
		return lower_error;
	}
	/* Count SUCCESSFUL dm_io callbacks, not attempted or error-injected
	 * requests. Each accepted lower write is in exactly one wait bin. */
	if (op == REQ_OP_WRITE) {
		ctx->lower_write_service_ewma_ns =
			swapz_window_ewma_update(
				ctx->lower_write_service_ewma_ns, elapsed_ns);
		ctx->lower_write_block_service_ewma_ns =
			swapz_window_ewma_update(
				ctx->lower_write_block_service_ewma_ns,
				div_u64(elapsed_ns, blocks));
		if (elapsed_ns <= 1000000ULL)
			ctx->write_wait_le_1ms++;
		else if (elapsed_ns <= 4000000ULL)
			ctx->write_wait_1_to_4ms++;
		else
			ctx->write_wait_gt_4ms++;
	}
	if (op == REQ_OP_READ) {
		ctx->physical_read_bytes += (u64)blocks * SWAPZ_BLOCK_BYTES;
		ctx->physical_read_reqs++;
	} else {
		ctx->physical_write_bytes += (u64)blocks * SWAPZ_BLOCK_BYTES;
		ctx->physical_write_reqs++;
	}
	return 0;
}


#ifdef SWAPZ_ROUND152_ORDINARY_LOWER_TEST
static inline int swapz_lower(struct swapz_dm *ctx, enum req_op op,
			      swapz_u32 block, swapz_u16 blocks, u8 *bytes)
{
	return swapz_lower_observed(ctx, op, block, blocks, bytes, NULL);
}
#endif

/*
 * Linux does not accept REQ_OP_FLUSH as an upper bio opcode; a valid
 * empty upper flush is a zero-sector REQ_OP_WRITE|REQ_PREFLUSH.
 * blkdev_issue_flush() submits that protocol itself and may complete
 * without an actual hardware command if the lower queue has no volatile
 * write-back cache. Every actual invocation is accounted separately from
 * physical read/write traffic. A controlled, *pre-submission* failure is
 * supported only for owned null_blk alpha qualification.
 */
static int swapz_kernel_lower_flush(void *opaque)
{
	struct swapz_dm *ctx = opaque;

	return blkdev_issue_flush(ctx->backing->bdev);
}

static int swapz_issue_flush(void *opaque)
{
	struct swapz_dm *ctx = opaque;
	int error = swapz_flush_accounted(&ctx->flush_meter,
				      swapz_kernel_lower_flush, ctx);

	if (error) {
		swapz_fail_at(ctx, error, "flush",
			      swapz_failure_category(error),
			      "durability-fence");
		/* The detailed election above wins; this cannot log or rewrite it. */
		swapz_fail(ctx, error);
	}
	return error;
}

static int swapz_lower_write(void *opaque, swapz_u32 block, swapz_u8 blocks,
			   const swapz_u8 *bytes, swapz_u8 *completed)
{
	struct swapz_dm *ctx = opaque;
	int error;
#if defined(SWAPZ_ROUND104_INTEGRATION_TEST)
	/* Only the synchronous standalone RAW path installs this borrowed
	 * descriptor around its actual FUA lower call. No asynchronous use.
	 */
	struct swapz_bio_ref *entry = ctx->observation_commit;
	u64 lower = 0;
	bool wrote = false;
#endif

	*completed = 0;
#if defined(SWAPZ_ROUND104_INTEGRATION_TEST)
	if (entry && swapz_scope_observation_live(entry)) {
		if (blocks == 1U && ctx->prepublication_fua &&
		    entry->observation_extent && !entry->original_claimed) {
			struct swapz_observation_record record = {
				.event = SWAPZ_OBS_LOWER_SUBMIT,
				.operation = entry->observation_operation,
				.extent = entry->observation_extent, .flags = 2,
				.requested = SWAPZ_BLOCK_BYTES,
				.compressed_length = SWAPZ_BLOCK_BYTES,
			};

			lower = swapz_trial_observation_mint();
			record.lower = lower;
			sha256(bytes, SWAPZ_BLOCK_BYTES, entry->observation_compressed_sha256);
			memcpy(record.compressed_sha256, entry->observation_compressed_sha256, 32);
			if (lower)
				swapz_scope_observe_event(&record, NULL, 0);
			else
				swapz_scope_observe_invalid();
		} else {
			swapz_scope_observe_invalid();
		}
	}
#endif
	error = swapz_lower(ctx, REQ_OP_WRITE, block, blocks, (u8 *)bytes);
#if defined(SWAPZ_ROUND104_INTEGRATION_TEST)
	if (lower) {
		struct swapz_observation_record record = {
			.event = SWAPZ_OBS_LOWER_COMPLETE,
			.operation = entry->observation_operation, .lower = lower,
			.completed = error ? 0U : SWAPZ_BLOCK_BYTES,
			.status = swapz_scope_status(error),
		};

		wrote = !error;
		if (wrote)
			memcpy(record.observed_sha256, entry->observation_compressed_sha256, 32);
		swapz_scope_observe_event(&record, NULL, 0);
	}
#endif
	/* The ordered caller retains this reservation until this FUA succeeds.
	 * A failed flush is a failed lower WRITE result for publication. */
	error = swapz_write_flush_before_publish(error, ctx->prepublication_fua,
						 swapz_issue_flush, ctx);
#if defined(SWAPZ_ROUND104_INTEGRATION_TEST)
	if (lower && wrote && ctx->prepublication_fua) {
		const struct swapz_observation_record record = {
			.event = SWAPZ_OBS_FLUSH, .operation = entry->observation_operation,
			.extent = entry->observation_extent, .status = swapz_scope_status(error),
		};

		swapz_scope_observe_event(&record, NULL, 0);
	}
#endif
	if (!error)
		*completed = blocks;
	return error;
}

/*
 * A single synchronous dm_io submission covers many adjacent, individually
 * valid payload-only swapz extents. The portable engine does NOT publish their logical
 * maps until this WHOLE lower submission has completed successfully.
 * dm_io request count is NOT guaranteed to equal block-queue request
 * count after bio splitting/merging; independent null_blk stat is needed.
 */
static int swapz_lower_write_run(void *opaque, swapz_u32 block,
			      swapz_u16 blocks, const swapz_u8 *bytes,
			      swapz_u16 *completed)
{
	struct swapz_dm *ctx = opaque;
	int error;

	*completed = 0;
	if (!blocks || blocks > SWAPZ_BULK_BLOCKS)
		return -ERANGE;
	error = swapz_lower(ctx, REQ_OP_WRITE, block, blocks, (u8 *)bytes);
	error = swapz_write_flush_before_publish(error, ctx->prepublication_fua,
						 swapz_issue_flush, ctx);
	if (!error)
		*completed = blocks;
	return error;
}

static int swapz_lower_read(void *opaque, swapz_u32 block, swapz_u8 blocks,
			  swapz_u8 *destination)
{
	return swapz_lower(opaque, REQ_OP_READ, block, blocks, destination);
}

#if defined(SWAPZ_ROUND090_SELECTED_DM_COMPOSITION_TEST)
/* Frozen shared-storage callback shapes. Real synchronous lower completion,
 * DATA-relative range checks, and a separate definitive flush. The setup
 * owner must provide vmalloc-backed storage (DM_IO_VMA) and genuine
 * independent decoder callbacks; R094 attaches only in its extra guard.
 */
static __maybe_unused int swapz_round090_storage_write(void *opaque,
		swapz_u32 block, const swapz_u8 *bytes, swapz_u32 length,
		swapz_u32 *completed)
{
	int error;
#if defined(SWAPZ_SCOPED_TARGET_OBSERVATION)
	struct swapz_dm *ctx = opaque;
	struct swapz_bio_ref *entry = ctx->observation_commit;
	u64 lower_token = 0;
	u8 submitted_sha256[32];
#endif

	*completed = 0;
	if (length != SWAPZ_BLOCK_BYTES)
		return -EINVAL;
#if defined(SWAPZ_SCOPED_TARGET_OBSERVATION)
	if (entry && swapz_scope_observation_live(entry)) {
		const struct swapz_ticket_key *key = &entry->original_view.key;
		struct swapz_observation_record record = {
			.event = SWAPZ_OBS_LOWER_SUBMIT, .operation = entry->observation_operation,
			.extent = entry->observation_extent, .flags = 2,
			.requested = length, .compressed_length = key->length,
		};

		/* Hash the actual immutable lower payload once, only while recording,
		 * outside queue_lock. This is submission evidence, not media readback. */
		if (key->length && key->length <= length) {
			sha256(bytes, key->length, submitted_sha256);
			lower_token = swapz_trial_observation_mint();
			record.lower = lower_token;
			memcpy(record.compressed_sha256, submitted_sha256, 32);
		}
		if (!lower_token)
			swapz_scope_observe_invalid();
		else
			swapz_scope_observe_event(&record, NULL, 0);
	}
#endif
	error = swapz_lower(opaque, REQ_OP_WRITE, block, 1, (u8 *)bytes);
	if (!error)
		*completed = length;
#if defined(SWAPZ_SCOPED_TARGET_OBSERVATION)
	if (lower_token && swapz_scope_observation_live(entry)) {
		struct swapz_observation_record record = {
			.event = SWAPZ_OBS_LOWER_COMPLETE, .operation = entry->observation_operation,
			.lower = lower_token, .completed = *completed, .status = swapz_scope_status(error),
		};

		/* Synchronous lower adapter completed this exact submitted buffer;
		 * independent decoded-byte verification remains a separate event. */
		if (!error)
			memcpy(record.observed_sha256, submitted_sha256, 32);
#if defined(SWAPZ_ROUND104_INTEGRATION_TEST)
		else
			entry->observation_claim_lower_failed = true;
#endif
		swapz_scope_observe_event(&record, NULL, 0);
	}
#endif
	return error;
}

static __maybe_unused int swapz_round090_storage_read(void *opaque,
		swapz_u32 block, swapz_u8 *bytes, swapz_u32 length,
		swapz_u32 *completed)
{
	int error;
#if defined(SWAPZ_ROUND104_INTEGRATION_TEST)
	struct swapz_dm *ctx = opaque;
	u64 lower = 0;
#endif

	*completed = 0;
	if (length != SWAPZ_BLOCK_BYTES)
		return -EINVAL;
#if defined(SWAPZ_ROUND104_INTEGRATION_TEST)
	if (ctx->observation_read_operation) {
		if (ctx->observation_read_seen || block != ctx->observation_read_block ||
		    !ctx->observation_read_length || ctx->observation_read_length > length) {
			swapz_scope_observe_invalid();
		} else {
			struct swapz_observation_record record = {
				.event = SWAPZ_OBS_LOWER_SUBMIT,
				.operation = ctx->observation_read_operation,
				.extent = ctx->observation_read_extent, .flags = 1,
				.requested = length, .compressed_length = ctx->observation_read_length,
			};

			ctx->observation_read_seen = true;
			lower = swapz_trial_observation_mint();
			record.lower = lower;
			memcpy(record.compressed_sha256, ctx->observation_read_sha256, 32);
			if (lower)
				swapz_scope_observe_event(&record, NULL, 0);
			else
				swapz_scope_observe_invalid();
		}
	}
#endif
	error = swapz_lower_read(opaque, block, 1, bytes);
	if (!error)
		*completed = length;
#if defined(SWAPZ_ROUND104_INTEGRATION_TEST)
	if (lower) {
		struct swapz_observation_record record = {
			.event = SWAPZ_OBS_LOWER_COMPLETE,
			.operation = ctx->observation_read_operation, .lower = lower,
			.completed = *completed, .status = swapz_scope_status(error),
		};

		if (!error)
			sha256(bytes, ctx->observation_read_length, record.observed_sha256);
		swapz_scope_observe_event(&record, NULL, 0);
	}
#endif
	return error;
}

static __maybe_unused int swapz_round090_storage_flush(void *opaque)
{
	int error = swapz_issue_flush(opaque);
#if defined(SWAPZ_SCOPED_TARGET_OBSERVATION)
	const struct swapz_dm *ctx = opaque;
	struct swapz_bio_ref *entry = ctx->observation_commit;

	if (entry && swapz_scope_observation_live(entry)) {
		const struct swapz_observation_record record = {
			.event = SWAPZ_OBS_FLUSH, .operation = entry->observation_operation,
			.extent = entry->observation_extent, .status = swapz_scope_status(error),
		};

#if defined(SWAPZ_ROUND104_INTEGRATION_TEST)
		if (error)
			entry->observation_claim_lower_failed = true;
#endif
		swapz_scope_observe_event(&record, NULL, 0);
	}
#endif
	return error;
}
#endif

#if defined(SWAPZ_ROUND028_DM_OWNED_READBACK_TEST) && \
    defined(SWAPZ_ROUND024_DM_IMPORT_KBUILD_PROBE)
/*
 * Round028 CI-ONLY owned payload lower-image staging. This is real DM-source
 * byte preparation for the existing payload-only 4/8/16KiB lower machinery,
 * not an authenticated MM-to-DM transport or a new RAW_4096 encoding.
 * The source buffer must be an immutable copy owned by the caller until this
 * synchronous copy returns. A successful copy never publishes a map or ACK.
 *
 * In the real lower-I/O path only the ordered owner may use these buffers.
 * Keep this function compilable and executable in source-extracted host tests.
 */
/* ROUND028_DM_OWNED_STAGE_START */
static __used noinline int swapz_round028_dm_stage_owned_payload(
		const struct swapz_zswap_admission_transaction *transaction,
		const swapz_u8 *owned_compressed_bytes, swapz_u32 source_capacity,
		swapz_u8 *lower_image, swapz_u32 lower_image_capacity)
{
	const struct swapz_zswap_import_record *record;
	swapz_u32 extent_bytes;
	swapz_u32 payload_offset;

	if (!transaction || !owned_compressed_bytes || !lower_image)
		return -EINVAL;
	record = &transaction->record;
	if (transaction->phase != SWAPZ_ZSWAP_ADMISSION_PREPARED ||
	    transaction->teardown_started ||
	    transaction->owned_compressed_bytes != owned_compressed_bytes ||
	    !record->immutable_owned_copy ||
	    record->representation != SWAPZ_ZSWAP_IMPORT_REPRESENTATION ||
	    record->codec != SWAPZ_ZSWAP_IMPORT_LZ4_CODEC ||
	    record->version != SWAPZ_ZSWAP_IMPORT_VERSION ||
	    record->dictionary_id || !record->stored_eviction)
		return -EOPNOTSUPP;
	extent_bytes = transaction->physical_extent_bytes;
	payload_offset = transaction->compressed_payload_offset;
	if ((extent_bytes != SWAPZ_BLOCK_BYTES &&
	     extent_bytes != 2U * SWAPZ_BLOCK_BYTES &&
	     extent_bytes != 4U * SWAPZ_BLOCK_BYTES) ||
	    !record->compressed_length ||
	    record->compressed_length > SWAPZ_MAX_COMPRESSED ||
	    record->decoded_length != SWAPZ_BLOCK_BYTES ||
	    payload_offset > extent_bytes ||
	    record->compressed_length > extent_bytes - payload_offset ||
	    source_capacity < record->compressed_length ||
	    lower_image_capacity < extent_bytes)
		return -EMSGSIZE;
	if (swapz_zswap_import_ranges_overlap(owned_compressed_bytes,
			record->compressed_length, lower_image, extent_bytes))
		return -EINVAL;
	if (swapz_crc32c_bytes(owned_compressed_bytes,
			record->compressed_length) != record->compressed_crc32c)
		return -EBADMSG;
	/* No serialized codec/gen/CRC header is ever written to lower media. */
	memset(lower_image, 0, extent_bytes);
	memcpy(lower_image + payload_offset, owned_compressed_bytes,
	       record->compressed_length);
	return 0;
}
/* ROUND028_DM_OWNED_STAGE_END */

/*
 * Round028 CI-only ordered-owner readback feasibility using the actual
 * authoritative map, extent-sequence index and synchronous lower adapter.
 * Caller owns the three disjoint buffers and holds ordered_owner across the
 * complete synchronous lower read and verification. This is NOT connected
 * to the real upper READ or ACK paths. It cannot authenticate a fabricated
 * transaction, and compiling this routine does not permit live admission.
 */
static __used noinline int swapz_round028_dm_owned_lower_readback(
		struct swapz_dm *ctx,
		const struct swapz_zswap_admission_transaction *transaction,
		swapz_u32 logical_page, swapz_u8 *lower_image,
		swapz_u32 lower_capacity, swapz_u8 *decode_scratch,
		swapz_u8 *decoded_page)
{
	struct swapz_round026_dm_read_snapshot before = {};
	struct swapz_round026_dm_read_snapshot after = {};
	swapz_u32 extent_bytes;
	int error;

	if (!ctx || !transaction || !lower_image || !decode_scratch ||
	    !decoded_page)
		return -EINVAL;
	lockdep_assert_held(&ctx->ordered_owner);
	/* No actual source-issued BIO carrier exists; keep live ingress closed. */
	if (swapz_zswap_admission_try_live(NULL) != -EOPNOTSUPP)
		return -EPERM;
	if (transaction->phase != SWAPZ_ZSWAP_ADMISSION_ACKED ||
	    transaction->teardown_started ||
	    transaction->upper_write_ack_count != 1U)
		return -EOPNOTSUPP;
	error = swapz_round026_dm_capture_read_snapshot(ctx, logical_page, &before);
	if (error)
		return error;
	extent_bytes = (swapz_u32)before.mapping.extent_blocks * SWAPZ_BLOCK_BYTES;
	if (lower_capacity < extent_bytes ||
	    transaction->physical_extent_bytes != extent_bytes ||
	    transaction->record.logical_page != logical_page ||
	    transaction->record.generation != before.mapping.generation ||
	    transaction->record.compressed_length != before.mapping.payload_length ||
	    transaction->record.compressed_crc32c != before.mapping.payload_crc32c ||
	    transaction->compressed_payload_offset != before.mapping.payload_offset ||
	    before.mapping.payload_offset > extent_bytes ||
	    before.mapping.payload_length > extent_bytes - before.mapping.payload_offset)
		return -ESTALE;
	if (swapz_zswap_import_ranges_overlap(lower_image, extent_bytes,
			decode_scratch, SWAPZ_BLOCK_BYTES) ||
	    swapz_zswap_import_ranges_overlap(lower_image, extent_bytes,
			decoded_page, SWAPZ_BLOCK_BYTES) ||
	    swapz_zswap_import_ranges_overlap(decode_scratch, SWAPZ_BLOCK_BYTES,
			decoded_page, SWAPZ_BLOCK_BYTES))
		return -EINVAL;
	/* Existing post-header range guard is enforced by swapz_lower(). */
	error = swapz_lower_read(ctx, before.mapping.start_block,
				 (swapz_u8)before.mapping.extent_blocks, lower_image);
	if (error)
		return -EIO;
	error = swapz_round026_dm_capture_read_snapshot(ctx, logical_page, &after);
	if (error)
		return -ESTALE;
	/* A GC relocation may keep the logical generation unchanged. */
	if (before.mapping.start_block != after.mapping.start_block ||
	    before.mapping.generation != after.mapping.generation ||
	    before.mapping.extent_blocks != after.mapping.extent_blocks ||
	    before.mapping.payload_offset != after.mapping.payload_offset ||
	    before.mapping.payload_length != after.mapping.payload_length ||
	    before.mapping.payload_crc32c != after.mapping.payload_crc32c ||
	    before.mapping.record_index != after.mapping.record_index ||
	    before.mapping.valid != after.mapping.valid ||
	    before.mapping.raw != after.mapping.raw ||
	    before.extent_sequence != after.extent_sequence ||
	    before.gc_destination != after.gc_destination ||
	    before.gc_forbidden_victim != after.gc_forbidden_victim ||
	    before.gc_allocation != after.gc_allocation ||
	    before.recovery_active != after.recovery_active ||
	    transaction->teardown_started)
		return -ESTALE;
	/* CRC32C, LZ4 exact 4096 and independent STORE SHA all precede copy. */
	return swapz_zswap_admission_read_4096(transaction, logical_page,
			before.mapping.generation, transaction->record.gc_epoch,
			lower_image + before.mapping.payload_offset,
		extent_bytes, 0, decode_scratch, decoded_page, NULL);
}
#endif /* SWAPZ_ROUND028_DM_OWNED_READBACK_TEST */

/*
 * Round030: CI-only exact production lower-write -> authoritative volatile
 * mapping -> hypothetical ACK transaction. The REAL upstream MM-sourced BIO
 * carrier is not authenticated: NO normal swapz_map()/upper BIO callsite.
 * The caller holds ordered_owner throughout; no worker/GC competes for the
 * single staged authority transaction. Source buffers and descriptor are
 * caller-owned and synchronous. Only post-header swapz_lower() I/O is used.
 *
 * It is intentionally an isolated opt-in proof, NOT live compression support.
 */
#if defined(SWAPZ_ROUND030_DM_COMPRESSED_COMMIT_TEST) && \
    defined(SWAPZ_ROUND028_DM_OWNED_READBACK_TEST) && \
    defined(SWAPZ_ROUND024_DM_IMPORT_KBUILD_PROBE)
/* ROUND030_DM_COMMIT_EXACT_START */
struct swapz_round030_dm_volatile_descriptor {
	struct swapz_zswap_import_record record;
	struct swapz_map mapping;
	swapz_u64 source_swap_slot;
	swapz_u32 extent_sequence;
	swapz_u8 published;
	swapz_u8 hypothetical_ack_count;
};

static __used noinline int swapz_round030_dm_commit_owned_lz4(
		struct swapz_dm *ctx,
		struct swapz_zswap_admission_transaction *transaction,
		swapz_u64 source_swap_slot,
		const swapz_u8 *owned_compressed_bytes, swapz_u32 source_capacity,
		swapz_u8 *lower_image, swapz_u32 lower_capacity,
		struct swapz_round030_dm_volatile_descriptor *descriptor,
		bool requested_fua)
{
	struct swapz_tx *staged;
	struct swapz_map previous;
	const struct swapz_map *committed;
	swapz_u32 logical_page, physical_bytes, extent_sequence = 0;
	swapz_u32 before_gc_destination, before_gc_victim;
	swapz_u8 before_gc_allocation;
	swapz_u8 extent_blocks, completed = 0;
	bool previous_fua;
	int error, finish_error;

	if (!ctx || !transaction || !descriptor || !lower_image ||
	    !owned_compressed_bytes || !source_swap_slot)
		return -EINVAL;
	lockdep_assert_held(&ctx->ordered_owner);
	/* No actual trusted Linux sideband exists; preserve the live refusal. */
	if (swapz_zswap_admission_try_live(NULL) != -EOPNOTSUPP)
		return -EPERM;
	if (descriptor->published || descriptor->hypothetical_ack_count ||
	    !ctx->accepting || smp_load_acquire(&ctx->failed) ||
	    ctx->authority.maps != ctx->maps || !ctx->authority.maps ||
	    transaction->phase != SWAPZ_ZSWAP_ADMISSION_PREPARED ||
	    transaction->teardown_started)
		return -ESTALE;
	if (!transaction->record.logical_page ||
	    transaction->record.logical_page >= ctx->authority.logical_pages ||
	    transaction->record.logical_page > ~(swapz_u32)0 ||
	    !transaction->record.store_generation ||
	    !transaction->record.stored_entry_identity ||
	    !transaction->record.gc_epoch ||
	    transaction->record.representation !=
		    SWAPZ_ZSWAP_IMPORT_REPRESENTATION ||
	    transaction->record.codec != SWAPZ_ZSWAP_IMPORT_LZ4_CODEC ||
	    transaction->record.version != SWAPZ_ZSWAP_IMPORT_VERSION ||
	    transaction->record.dictionary_id ||
	    !transaction->record.immutable_owned_copy ||
	    !transaction->record.stored_eviction)
		return -EOPNOTSUPP;
	logical_page = (swapz_u32)transaction->record.logical_page;
	physical_bytes = transaction->physical_extent_bytes;
	if ((physical_bytes != SWAPZ_BLOCK_BYTES &&
	     physical_bytes != 2U * SWAPZ_BLOCK_BYTES &&
	     physical_bytes != 4U * SWAPZ_BLOCK_BYTES) ||
	    transaction->record.compressed_length == 0 ||
	    transaction->record.compressed_length > SWAPZ_MAX_COMPRESSED ||
	    transaction->record.decoded_length != SWAPZ_BLOCK_BYTES ||
	    physical_bytes > lower_capacity ||
	    source_capacity < transaction->record.compressed_length ||
	    transaction->compressed_payload_offset >= physical_bytes ||
	    transaction->record.compressed_length >
		    physical_bytes - transaction->compressed_payload_offset ||
	    transaction->owned_compressed_bytes != owned_compressed_bytes)
		return -EMSGSIZE;
	extent_blocks = (swapz_u8)(physical_bytes / SWAPZ_BLOCK_BYTES);
	if (ctx->gc_recovery.active || ctx->authority.gc_allocation ||
	    ctx->authority.batch_pending || !swapz_open_segment_fits(
		    &ctx->authority, extent_blocks))
		return -ENOSPC;
	previous = ctx->authority.maps[logical_page];
	if (previous.generation == ~(swapz_u32)0 ||
	    transaction->record.generation != (swapz_u64)previous.generation + 1U)
		return -ESTALE;
	before_gc_destination = ctx->authority.gc_destination;
	before_gc_victim = ctx->authority.gc_forbidden_victim;
	before_gc_allocation = ctx->authority.gc_allocation;

	/* This real stage reserves a COW extent and protects the old map. */
	staged = &ctx->raw_io_transaction;
	error = swapz_stage(&ctx->authority, &logical_page, 1U,
			    extent_blocks, staged);
	if (error)
		return error;
	if (staged->count != 1U || staged->extent_blocks != extent_blocks ||
	    staged->records[0].generation != transaction->record.generation ||
	    memcmp(&previous, &ctx->authority.maps[logical_page],
		   sizeof(previous)) ||
	    ctx->authority.gc_destination != before_gc_destination ||
	    ctx->authority.gc_forbidden_victim != before_gc_victim ||
	    ctx->authority.gc_allocation != before_gc_allocation) {
		error = -ESTALE;
		goto abort_staged;
	}
	/* The source snapshot cannot be borrowed from zsmalloc: this exact
	 * copy is bounded, CRC32C-checked and zero pads unused lower bytes.
	 */
	error = swapz_round028_dm_stage_owned_payload(
		transaction, owned_compressed_bytes, source_capacity,
		lower_image, lower_capacity);
	if (error)
		goto abort_staged;
	error = swapz_bind_compressed_record(
		&ctx->authority, staged, 0U,
		(swapz_u16)transaction->compressed_payload_offset,
		(swapz_u16)transaction->record.compressed_length,
		transaction->record.compressed_crc32c, SWAPZ_ENCODING_LZ4);
	if (!error)
		error = swapz_mark_compressed_data_only(&ctx->authority, staged);
	if (error)
		goto abort_staged;

	/* Genuine synchronous lower-I/O completion includes any requested
	 * prepublication FUA flush; no upper ACK/volatile map exists yet.
	 */
	previous_fua = ctx->prepublication_fua;
	ctx->prepublication_fua = requested_fua;
	error = swapz_lower_write(ctx, staged->start_block, extent_blocks,
				  lower_image, &completed);
	ctx->prepublication_fua = previous_fua;
	if (!error && completed != extent_blocks)
		error = -EIO;
	if (!error)
		error = swapz_zswap_admission_lower_write_done(
			transaction, 0, physical_bytes);
	/* A partial/uncertain lower write is quarantined by the real
	 * swapz_finish() authority. Never recycle this area ourselves.
	 */
	finish_error = swapz_finish(&ctx->authority, staged, lower_image,
				   physical_bytes, completed, error);
	error = swapz_preserve_first_error(error, finish_error);
	if (error) {
		swapz_zswap_admission_invalidate(transaction);
		return error;
	}
	committed = &ctx->authority.maps[logical_page];
	if (!committed->valid || committed->raw ||
	    committed->start_block != staged->start_block ||
	    committed->extent_blocks != extent_blocks ||
	    committed->generation != transaction->record.generation ||
	    committed->payload_offset != transaction->compressed_payload_offset ||
	    committed->payload_length != transaction->record.compressed_length ||
	    committed->payload_crc32c != transaction->record.compressed_crc32c ||
	    ctx->authority.gc_destination != before_gc_destination ||
	    ctx->authority.gc_forbidden_victim != before_gc_victim ||
	    ctx->authority.gc_allocation != before_gc_allocation ||
	    ctx->gc_recovery.active ||
	    swapz_extent_sequence_lookup(&ctx->authority,
					 committed->start_block,
					 &extent_sequence) ||
	    !extent_sequence) {
		/* An unexpected post-publication mismatch is terminal, never
		 * a success or an opportunity to retry with old geometry.
		 */
		swapz_zswap_admission_invalidate(transaction);
		swapz_fail(ctx, -EUCLEAN);
		return -EUCLEAN;
	}
	error = swapz_zswap_admission_publish_ram_mapping(
		transaction, logical_page, committed->generation,
		transaction->record.gc_epoch);
#if defined(SWAPZ_ROUND031_DM_LZ4_SIDECAR_TEST)
	/* Guarded wrapper publishes its per-page owner before the mock ACK.
	 * The existing Round030 standalone caller still ACKs exactly once.
	 */
	if (!error && !ctx->round031_defer_hypothetical_ack)
#else
	if (!error)
#endif
		error = swapz_zswap_admission_upper_write_ack(transaction);
	if (error) {
		swapz_zswap_admission_invalidate(transaction);
		swapz_fail(ctx, -EUCLEAN);
		return error;
	}
	/* Distinct volatile descriptor: never mark this as ordinary RAW,
	 * and no actual bio_endio()/swapz_finish_bio() is invoked.
	 */
	descriptor->record = transaction->record;
	descriptor->mapping = *committed;
	descriptor->source_swap_slot = source_swap_slot;
	descriptor->extent_sequence = extent_sequence;
#if defined(SWAPZ_ROUND031_DM_LZ4_SIDECAR_TEST)
	if (ctx->round031_defer_hypothetical_ack)
		descriptor->hypothetical_ack_count = 0U;
	else
		descriptor->hypothetical_ack_count = 1U;
#else
	descriptor->hypothetical_ack_count = 1U;
#endif
	descriptor->published = 1U;
	return 0;

abort_staged:
	finish_error = swapz_abort(&ctx->authority, staged);
	swapz_zswap_admission_invalidate(transaction);
	return swapz_preserve_first_error(error, finish_error);
}

static __used noinline int swapz_round030_dm_read_owned_lz4(
		struct swapz_dm *ctx,
		const struct swapz_round030_dm_volatile_descriptor *descriptor,
		const struct swapz_zswap_admission_transaction *transaction,
		swapz_u8 *lower_image, swapz_u32 lower_capacity,
		swapz_u8 *decode_scratch, swapz_u8 *decoded_page)
{
	const struct swapz_map *current_mapping;
	swapz_u32 sequence;
	int error;

	if (!ctx || !descriptor || !transaction || !lower_image ||
	    !decode_scratch || !decoded_page)
		return -EINVAL;
	lockdep_assert_held(&ctx->ordered_owner);
	if (!descriptor->published ||
	    descriptor->hypothetical_ack_count != 1U ||
	    transaction->phase != SWAPZ_ZSWAP_ADMISSION_ACKED ||
	    transaction->upper_write_ack_count != 1U ||
	    transaction->teardown_started ||
	    !descriptor->source_swap_slot ||
	    descriptor->record.logical_page >= ctx->authority.logical_pages ||
	    descriptor->record.logical_page == 0 ||
	    memcmp(&descriptor->record, &transaction->record,
		   sizeof(descriptor->record)) ||
	    !ctx->authority.maps ||
	    ctx->authority.maps != ctx->maps ||
	    ctx->gc_recovery.active || ctx->authority.gc_allocation)
		return -ESTALE;
	current_mapping = &ctx->authority.maps[descriptor->record.logical_page];
	if (!current_mapping->valid || current_mapping->raw ||
	    memcmp(current_mapping, &descriptor->mapping,
		   sizeof(*current_mapping)))
		return -ESTALE;
	error = swapz_extent_sequence_lookup(&ctx->authority,
					     current_mapping->start_block, &sequence);
	if (error || sequence != descriptor->extent_sequence)
		return -ESTALE;
	/* The Round028 function performs a genuine checked lower READ, a
	 * second authoritative map/GC snapshot, CRC32C, exact LZ4 4096 and
	 * independent original STORE SHA before writing decoded_page.
	 */
	return swapz_round028_dm_owned_lower_readback(
		ctx, transaction, (swapz_u32)descriptor->record.logical_page,
		lower_image, lower_capacity, decode_scratch, decoded_page);
}
/* ROUND030_DM_COMMIT_EXACT_END */
#endif /* SWAPZ_ROUND030_DM_COMPRESSED_COMMIT_TEST */


/*
 * Round031: bounded per-logical-page source-LZ4 RAM-only ownership. The
 * disabled-by-default descriptor array is owned by the ordered_owner caller,
 * not by the production DM target or compressed RAM pressure controller.
 * The existing 20-byte swapz_map, all live BIOs, and SWAPSPACE2 media format
 * remain unchanged. This test-only source does not authenticate a producer.
 */
#if defined(SWAPZ_ROUND031_DM_LZ4_SIDECAR_TEST) && \
    defined(SWAPZ_ROUND030_DM_COMPRESSED_COMMIT_TEST) && \
    defined(SWAPZ_ROUND028_DM_OWNED_READBACK_TEST) && \
    defined(SWAPZ_ROUND024_DM_IMPORT_KBUILD_PROBE)
/* ROUND031_DM_SIDECAR_EXACT_START */
#define SWAPZ_ROUND031_SOURCE_LZ4_TAG 0x5a315a4cU
#define SWAPZ_ROUND031_SIDECAR_MAX_BYTES (16U * 1024U * 1024U)

struct swapz_round031_dm_sidecar_slot {
	struct swapz_round030_dm_volatile_descriptor descriptor;
	swapz_u64 owner_token;
	swapz_u32 representation_tag;
	swapz_u32 readers; /* ordered_owner protects the synchronous lower READ */
};

struct swapz_round031_dm_sidecar {
	struct swapz_round031_dm_sidecar_slot *slots;
	swapz_u32 capacity;
	size_t allocated_bytes;
	swapz_u64 next_owner_token;
	bool closed;
};

/* An old owner token cannot retire a newer map after ABA/reuse. */
static __used noinline int swapz_round031_dm_forget_owner(
		struct swapz_dm *ctx, struct swapz_round031_dm_sidecar *sidecar,
		swapz_u32 logical_page, swapz_u64 expected_owner_token)
{
	struct swapz_round031_dm_sidecar_slot *slot;

	if (!ctx || !sidecar)
		return -EINVAL;
	lockdep_assert_held(&ctx->ordered_owner);
	if (!sidecar->slots || logical_page >= sidecar->capacity)
		return -ESTALE;
	slot = &sidecar->slots[logical_page];
	if (!slot->owner_token)
		return 0;
	if (!expected_owner_token ||
	    slot->owner_token != expected_owner_token)
		return -ESTALE;
	if (slot->readers)
		return -EBUSY;
	/* Wipe SHA, source epoch, stored identity and mapping before reuse. */
	memzero_explicit(slot, sizeof(*slot));
	return 0;
}

static __used noinline int swapz_round031_dm_sidecar_init(
		struct swapz_dm *ctx, struct swapz_round031_dm_sidecar *sidecar)
{
	size_t allocation_bytes;
	swapz_u32 logical_pages;

	if (!ctx || !sidecar)
		return -EINVAL;
	lockdep_assert_held(&ctx->ordered_owner);
	if (sidecar->slots || sidecar->closed ||
	    !ctx->authority.maps || ctx->authority.maps != ctx->maps)
		return -ESTALE;
	logical_pages = ctx->authority.logical_pages;
	if (!logical_pages ||
	    check_mul_overflow((size_t)logical_pages,
			       sizeof(*sidecar->slots), &allocation_bytes) ||
	    allocation_bytes > SWAPZ_ROUND031_SIDECAR_MAX_BYTES)
		return -EOVERFLOW;
	sidecar->slots = kvcalloc(logical_pages, sizeof(*sidecar->slots),
				 GFP_KERNEL);
	if (!sidecar->slots)
		return -ENOMEM;
	sidecar->allocated_bytes = allocation_bytes;
	sidecar->capacity = logical_pages;
	return 0;
}

/*
 * Called only with ordered_owner, after the Round030 real lower WRITE/FUA
 * and real COW authority map publication. The Round030 helper defers only
 * its TEST hypothetical ACK; it does not suppress any actual upper IO.
 */
static __used noinline int swapz_round031_dm_commit_with_sidecar(
		struct swapz_dm *ctx, struct swapz_round031_dm_sidecar *sidecar,
		struct swapz_zswap_admission_transaction *transaction,
		swapz_u64 source_swap_slot, const swapz_u8 *owned_bytes,
		swapz_u32 source_capacity, swapz_u8 *owned_lower_image,
		swapz_u32 lower_capacity, bool requested_fua,
		swapz_u64 *new_owner_token)
{
	struct swapz_round031_dm_sidecar_slot *slot;
	struct swapz_round030_dm_volatile_descriptor prepared = {};
	const struct swapz_map *committed;
	swapz_u32 logical_page, sequence;
	swapz_u64 next_token;
	int error;

	if (!ctx || !sidecar || !transaction || !new_owner_token)
		return -EINVAL;
	lockdep_assert_held(&ctx->ordered_owner);
	*new_owner_token = 0;
	if (sidecar->closed || !sidecar->slots || !sidecar->capacity ||
	    sidecar->capacity != ctx->authority.logical_pages ||
	    !ctx->authority.maps || ctx->authority.maps != ctx->maps ||
	    !transaction->record.logical_page ||
	    transaction->record.logical_page >= sidecar->capacity ||
	    !transaction->record.store_generation ||
	    !transaction->record.stored_entry_identity ||
	    !transaction->record.gc_epoch ||
	    !source_swap_slot ||
	    transaction->phase != SWAPZ_ZSWAP_ADMISSION_PREPARED)
		return -ESTALE;
	logical_page = (swapz_u32)transaction->record.logical_page;
	slot = &sidecar->slots[logical_page];
	if (slot->readers ||
	    (slot->owner_token &&
	     (slot->descriptor.record.generation >=
	      transaction->record.generation)))
		return -ESTALE;
	if (sidecar->next_owner_token == ~(swapz_u64)0)
		return -EOVERFLOW;
	next_token = sidecar->next_owner_token + 1U;

	/* Non-reentrant single ordered owner. No ACK before sidecar commit. */
	if (ctx->round031_defer_hypothetical_ack)
		return -EBUSY;
	ctx->round031_defer_hypothetical_ack = true;
	error = swapz_round030_dm_commit_owned_lz4(
		ctx, transaction, source_swap_slot, owned_bytes, source_capacity,
		owned_lower_image, lower_capacity, &prepared, requested_fua);
	ctx->round031_defer_hypothetical_ack = false;
	if (error)
		return error;
	if (!prepared.published || prepared.hypothetical_ack_count ||
	    transaction->phase != SWAPZ_ZSWAP_ADMISSION_MAPPED ||
	    !ctx->authority.maps || ctx->authority.maps != ctx->maps ||
	    ctx->gc_recovery.active || ctx->authority.gc_allocation) {
		error = -EUCLEAN;
		goto fail_after_map;
	}
	committed = &ctx->authority.maps[logical_page];
	error = swapz_extent_sequence_lookup(&ctx->authority,
					     committed->start_block, &sequence);
	if (error || !sequence || sequence != prepared.extent_sequence ||
	    !committed->valid || committed->raw ||
	    memcmp(committed, &prepared.mapping, sizeof(*committed))) {
		error = -ESTALE;
		goto fail_after_map;
	}
	/* Stale old reader/token is retired only AFTER durable COW success;
	 * rejected lower I/O leaves the previous slot untouched.
	 */
	memzero_explicit(slot, sizeof(*slot));
	slot->descriptor = prepared;
	slot->representation_tag = SWAPZ_ROUND031_SOURCE_LZ4_TAG;
	slot->owner_token = next_token;
	sidecar->next_owner_token = next_token;
	error = swapz_zswap_admission_upper_write_ack(transaction);
	if (error) {
		memzero_explicit(slot, sizeof(*slot));
		goto fail_after_map;
	}
	slot->descriptor.hypothetical_ack_count = 1U;
	*new_owner_token = next_token;
	return 0;

fail_after_map:
	/* The map is already published. Never report a later success. */
	swapz_zswap_admission_invalidate(transaction);
	swapz_fail(ctx, -EUCLEAN);
	return error;
}

/*
 * Event transitions are token-specific. The real owner must invoke them
 * upon its guarded lifecycle event; no normal production callback is hooked.
 * No GC relocation can inherit source identity solely from matching length.
 */
static __used noinline int swapz_round031_dm_forget_on_overwrite(
		struct swapz_dm *ctx, struct swapz_round031_dm_sidecar *sidecar,
		swapz_u32 logical_page, swapz_u64 expected_owner_token)
{
	return swapz_round031_dm_forget_owner(
		ctx, sidecar, logical_page, expected_owner_token);
}

static __used noinline int swapz_round031_dm_forget_on_discard(
		struct swapz_dm *ctx, struct swapz_round031_dm_sidecar *sidecar,
		swapz_u32 logical_page, swapz_u64 expected_owner_token)
{
	return swapz_round031_dm_forget_owner(
		ctx, sidecar, logical_page, expected_owner_token);
}

static __used noinline int swapz_round031_dm_forget_on_abort(
		struct swapz_dm *ctx, struct swapz_round031_dm_sidecar *sidecar,
		swapz_u32 logical_page, swapz_u64 expected_owner_token)
{
	return swapz_round031_dm_forget_owner(
		ctx, sidecar, logical_page, expected_owner_token);
}

static __used noinline int swapz_round031_dm_forget_on_gc_relocation(
		struct swapz_dm *ctx, struct swapz_round031_dm_sidecar *sidecar,
		swapz_u32 logical_page, swapz_u64 expected_owner_token)
{
	return swapz_round031_dm_forget_owner(
		ctx, sidecar, logical_page, expected_owner_token);
}

/* Detect changes in the actual authoritative map/extent sequence on each
 * guarded READ, even if a GC/overwrite notification was missed.
 */
static __used noinline int swapz_round031_dm_read_with_sidecar(
		struct swapz_dm *ctx, struct swapz_round031_dm_sidecar *sidecar,
		const struct swapz_zswap_admission_transaction *transaction,
		swapz_u32 logical_page, swapz_u64 expected_owner_token,
		swapz_u8 *owned_lower_image, swapz_u32 lower_capacity,
		swapz_u8 *decode_scratch, swapz_u8 *verified_page,
		swapz_u8 *decoded_page)
{
	struct swapz_round031_dm_sidecar_slot *slot;
	const struct swapz_map *mapped;
	swapz_u32 sequence;
	int error;

	if (!ctx || !sidecar || !transaction || !owned_lower_image ||
	    !decode_scratch || !verified_page || !decoded_page)
		return -EINVAL;
	lockdep_assert_held(&ctx->ordered_owner);
	if (sidecar->closed || !sidecar->slots ||
	    logical_page >= sidecar->capacity || !expected_owner_token ||
	    !ctx->authority.maps || ctx->authority.maps != ctx->maps)
		return -ESTALE;
	slot = &sidecar->slots[logical_page];
	if (slot->owner_token != expected_owner_token ||
	    slot->representation_tag != SWAPZ_ROUND031_SOURCE_LZ4_TAG ||
	    !slot->descriptor.published ||
	    slot->descriptor.hypothetical_ack_count != 1U ||
	    !slot->descriptor.source_swap_slot ||
	    slot->descriptor.record.logical_page != logical_page ||
	    slot->descriptor.record.codec != SWAPZ_ZSWAP_IMPORT_LZ4_CODEC ||
	    slot->descriptor.record.representation !=
		    SWAPZ_ZSWAP_IMPORT_REPRESENTATION ||
	    slot->descriptor.record.version != SWAPZ_ZSWAP_IMPORT_VERSION ||
	    slot->descriptor.record.dictionary_id ||
	    slot->descriptor.record.compressed_length == 0 ||
	    slot->descriptor.record.compressed_length > SWAPZ_MAX_COMPRESSED ||
	    slot->descriptor.record.decoded_length != SWAPZ_BLOCK_BYTES ||
	    !slot->descriptor.record.stored_entry_identity ||
	    !slot->descriptor.record.store_generation ||
	    !slot->descriptor.record.gc_epoch ||
	    memcmp(&transaction->record, &slot->descriptor.record,
		   sizeof(transaction->record)) ||
	    transaction->phase != SWAPZ_ZSWAP_ADMISSION_ACKED ||
	    ctx->gc_recovery.active || ctx->authority.gc_allocation)
		return -ESTALE;
	mapped = &ctx->authority.maps[logical_page];
	if (!mapped->valid || mapped->raw ||
	    memcmp(mapped, &slot->descriptor.mapping, sizeof(*mapped)))
		return -ESTALE;
	error = swapz_extent_sequence_lookup(&ctx->authority,
					     mapped->start_block, &sequence);
	if (error || sequence != slot->descriptor.extent_sequence)
		return -ESTALE;
	/* Never write the upper page before the post-I/O map/owner fence. */
	if (swapz_zswap_import_ranges_overlap(verified_page, SWAPZ_BLOCK_BYTES,
			decoded_page, SWAPZ_BLOCK_BYTES) ||
	    swapz_zswap_import_ranges_overlap(verified_page, SWAPZ_BLOCK_BYTES,
			decode_scratch, SWAPZ_BLOCK_BYTES) ||
	    swapz_zswap_import_ranges_overlap(verified_page, SWAPZ_BLOCK_BYTES,
			owned_lower_image, lower_capacity))
		return -EINVAL;
	if (slot->readers == ~(swapz_u32)0)
		return -EOVERFLOW;
	slot->readers++;
	error = swapz_round030_dm_read_owned_lz4(
		ctx, &slot->descriptor, transaction, owned_lower_image,
		lower_capacity, decode_scratch, verified_page);
	slot->readers--;
	if (slot->owner_token != expected_owner_token ||
	    !ctx->authority.maps ||
	    memcmp(&slot->descriptor.mapping,
		   &ctx->authority.maps[logical_page],
		   sizeof(slot->descriptor.mapping)))
		return -ESTALE;
	if (!error)
		memcpy(decoded_page, verified_page, SWAPZ_BLOCK_BYTES);
	return error;
}

static __used noinline int swapz_round031_dm_forget_on_swapoff_or_teardown(
		struct swapz_dm *ctx, struct swapz_round031_dm_sidecar *sidecar)
{
	swapz_u32 index;

	if (!ctx || !sidecar)
		return -EINVAL;
	lockdep_assert_held(&ctx->ordered_owner);
	if (sidecar->closed)
		return 0;
	if (!sidecar->slots) {
		sidecar->closed = true;
		return 0;
	}
	for (index = 0; index < sidecar->capacity; ++index)
		if (sidecar->slots[index].readers)
			return -EBUSY;
	/* Null the only table owner BEFORE releasing or reusing its memory. */
	memzero_explicit(sidecar->slots, sidecar->allocated_bytes);
	kvfree(sidecar->slots);
	sidecar->slots = NULL;
	sidecar->capacity = 0;
	sidecar->allocated_bytes = 0;
	sidecar->closed = true;
	return 0;
}
/* ROUND031_DM_SIDECAR_EXACT_END */
#endif /* SWAPZ_ROUND031_DM_LZ4_SIDECAR_TEST */


/*
 * Round032 CI-only read-only, value-only original BIO candidate validation.
 * This mirrors the frozen Linux producer v1 field contract independently;
 * the ordinary HWE module never imports an unpublished original BIO symbol.
 *
 * Even a matching copy from a mock caller has NO trusted original MM swap
 * type/offset+allocator epoch proof. No live ->map, lower WRITE or upper ACK
 * invokes these helpers. The final real ingress deliberately returns
 * -EOPNOTSUPP until a matching original-kernel provider is authenticated.
 */
#if defined(SWAPZ_ROUND032_DM_LZ4_VIEW_VALIDATE_TEST) && \
    defined(SWAPZ_ROUND031_DM_LZ4_SIDECAR_TEST) && \
    defined(SWAPZ_ROUND030_DM_COMPRESSED_COMMIT_TEST) && \
    defined(SWAPZ_ROUND028_DM_OWNED_READBACK_TEST) && \
    defined(SWAPZ_ROUND024_DM_IMPORT_KBUILD_PROBE)
/* ROUND032_DM_OWNED_VIEW_EXACT_START */
struct swapz_round032_dm_owned_view_v1 {
	swapz_u64 source_swap_entry; /* COMPLETE original swp_entry_t.val */
	swapz_u64 source_slot_epoch; /* MM allocator-owned incarnation */
	swapz_u64 stored_entry_identity; /* Exact original zswap STORE identity */
	swapz_u32 compressed_crc32c;
	swapz_u16 compressed_length;
	swapz_u16 decoded_length;
	swapz_u8 representation_version;
	swapz_u8 codec;
	swapz_u8 original_sha256[32];
};

/*
 * Mechanical verification only, NOT original MM source authentication.
 * Caller holds the source BIO, its separate owned compressed buffer and
 * ordered_owner until this synchronous call returns. The independent RAM
 * sidecar is read under the same ordered_owner: no mutation/GC races or
 * borrowed zpool pointers, no copying to a lower/upper output on failure.
 */
static __used noinline int swapz_round032_dm_verify_untrusted_view_v1(
		struct swapz_dm *ctx, const struct bio *source_bio,
		const struct swapz_round032_dm_owned_view_v1 *source_view,
		const swapz_u8 *independently_owned_lz4,
		swapz_u32 owned_capacity,
		const struct swapz_round031_dm_sidecar *sidecar,
		swapz_u64 expected_owner_token)
{
	const struct swapz_round031_dm_sidecar_slot *source_slot;
	const struct swapz_map *current_mapping;
	struct bio_vec source_vector;
	sector_t original_sector, mapped_page;
	swapz_u32 current_extent_sequence;
	unsigned int digest_index;
	swapz_u8 digest_present = 0;
	int error;

	if (!ctx || !source_bio || !source_view || !independently_owned_lz4 ||
	    !sidecar || !expected_owner_token)
		return -EINVAL;
	lockdep_assert_held(&ctx->ordered_owner);
	if (!ctx->accepting || smp_load_acquire(&ctx->failed) ||
	    sidecar->closed || !sidecar->slots || !ctx->target ||
	    !ctx->authority.maps || ctx->authority.maps != ctx->maps ||
	    !ctx->logical_pages ||
	    ctx->logical_pages != ctx->authority.logical_pages ||
	    sidecar->capacity != ctx->authority.logical_pages ||
	    ctx->gc_recovery.active || ctx->authority.gc_allocation ||
	    ctx->authority.batch_pending || ctx->authority.in_flight)
		return -ESTALE;

	/* This exact 4096-byte, unmerged original upper swap WRITE remains
	 * ORIGINAL plaintext; a scalar origin is necessary but insufficient.
	 */
	if (bio_op(source_bio) != REQ_OP_WRITE ||
	    !(source_bio->bi_opf & REQ_SWAP) ||
	    (source_bio->bi_opf & REQ_PREFLUSH) ||
	    source_bio->bi_iter.bi_size != SWAPZ_BLOCK_BYTES ||
	    bio_sectors(source_bio) != SWAPZ_SECTORS ||
	    !source_bio->bi_bdev || !source_bio->bi_io_vec ||
	    source_bio->bi_vcnt != 1U || source_bio->bi_iter.bi_idx)
		return -EOPNOTSUPP;
#ifdef BIO_HAS_ZSWAP_STORED_WRITEBACK_ORIGIN
	if (!bio_is_zswap_stored_writeback(source_bio))
		return -EOPNOTSUPP;
#else
	/* The stock HWE build does not carry the original pinned scalar. */
	return -EOPNOTSUPP;
#endif
	source_vector = bio_iter_iovec(source_bio, source_bio->bi_iter);
	if (!source_vector.bv_page || source_vector.bv_offset ||
	    source_vector.bv_len != SWAPZ_BLOCK_BYTES)
		return -EOPNOTSUPP;
	original_sector = source_bio->bi_iter.bi_sector;
	if (original_sector % SWAPZ_SECTORS ||
	    original_sector >= ctx->target->len ||
	    SWAPZ_SECTORS > ctx->target->len - original_sector)
		return -ERANGE;
	mapped_page = original_sector / SWAPZ_SECTORS;
	if (!mapped_page || mapped_page >= ctx->logical_pages ||
	    mapped_page >= sidecar->capacity)
		return -ERANGE;

	/* Full packed swp_entry_t.val is NOT the DM-relative mapped_page;
	 * no guessed bit shifts, type encoding, or virtual swap-offset match.
	 */
	if (!source_view->source_swap_entry ||
	    !source_view->source_slot_epoch ||
	    !source_view->stored_entry_identity)
		return -ESTALE;
	if (source_view->representation_version != 1U ||
	    source_view->codec != SWAPZ_ZSWAP_IMPORT_LZ4_CODEC)
		return -EOPNOTSUPP;
	if (!source_view->compressed_length ||
	    source_view->compressed_length > SWAPZ_MAX_COMPRESSED ||
	    source_view->decoded_length != SWAPZ_BLOCK_BYTES ||
	    owned_capacity < source_view->compressed_length ||
	    owned_capacity > SWAPZ_MAX_COMPRESSED)
		return -EMSGSIZE;
	if (swapz_zswap_import_ranges_overlap(
		    independently_owned_lz4, source_view->compressed_length,
		    source_view, sizeof(*source_view)) ||
	    swapz_zswap_import_ranges_overlap(
		    independently_owned_lz4, source_view->compressed_length,
		    source_bio, sizeof(*source_bio)))
		return -EINVAL;
	for (digest_index = 0; digest_index < sizeof(source_view->original_sha256);
	     ++digest_index)
		digest_present |= source_view->original_sha256[digest_index];
	if (!digest_present)
		return -ENODATA;
	if (swapz_crc32c_bytes(independently_owned_lz4,
			      source_view->compressed_length) !=
	    source_view->compressed_crc32c)
		return -EBADMSG;

	source_slot = &sidecar->slots[mapped_page];
	if (source_slot->owner_token != expected_owner_token ||
	    source_slot->representation_tag != SWAPZ_ROUND031_SOURCE_LZ4_TAG ||
	    source_slot->readers ||
	    !source_slot->descriptor.published ||
	    source_slot->descriptor.hypothetical_ack_count != 1U ||
	    source_slot->descriptor.record.logical_page != mapped_page ||
	    source_slot->descriptor.record.codec != SWAPZ_ZSWAP_IMPORT_LZ4_CODEC ||
	    source_slot->descriptor.record.representation !=
		    SWAPZ_ZSWAP_IMPORT_REPRESENTATION ||
	    source_slot->descriptor.record.version != SWAPZ_ZSWAP_IMPORT_VERSION ||
	    source_slot->descriptor.record.dictionary_id ||
	    !source_slot->descriptor.record.stored_eviction ||
	    !source_slot->descriptor.record.immutable_owned_copy ||
	    !source_slot->descriptor.record.gc_epoch ||
	    source_slot->descriptor.source_swap_slot !=
		    source_view->source_swap_entry ||
	    source_slot->descriptor.record.store_generation !=
		    source_view->source_slot_epoch ||
	    source_slot->descriptor.record.stored_entry_identity !=
		    source_view->stored_entry_identity ||
	    source_slot->descriptor.record.compressed_length !=
		    source_view->compressed_length ||
	    source_slot->descriptor.record.compressed_crc32c !=
		    source_view->compressed_crc32c ||
	    source_slot->descriptor.record.decoded_length !=
		    source_view->decoded_length ||
	    memcmp(source_slot->descriptor.record.original_sha256,
		   source_view->original_sha256,
		   sizeof(source_view->original_sha256)))
		return -ESTALE;

	current_mapping = &ctx->authority.maps[mapped_page];
	if (!current_mapping->valid || current_mapping->raw ||
	    current_mapping->generation !=
		    source_slot->descriptor.record.generation ||
	    current_mapping->payload_length != source_view->compressed_length ||
	    current_mapping->payload_crc32c != source_view->compressed_crc32c ||
	    memcmp(current_mapping, &source_slot->descriptor.mapping,
		   sizeof(*current_mapping)))
		return -ESTALE;
	error = swapz_extent_sequence_lookup(&ctx->authority,
					     current_mapping->start_block,
					     &current_extent_sequence);
	if (error || !current_extent_sequence ||
	    current_extent_sequence != source_slot->descriptor.extent_sequence)
		return -ESTALE;
	return 0; /* UNTRUSTED mechanical check; never authorize actual I/O. */
}

/*
 * Copy the test candidate into independently owned RAM only after ALL
 * mechanical guards, and recheck copied CRC32C. The caller supplies a
 * separate scratch buffer: no destination byte changes on ANY rejection.
 * Returning zero here proves only deterministic value-copy mechanics.
 */
static __used noinline int swapz_round032_dm_copy_untrusted_for_test(
		struct swapz_dm *ctx, const struct bio *source_bio,
		const struct swapz_round032_dm_owned_view_v1 *source_view,
		const swapz_u8 *independently_owned_lz4,
		swapz_u32 owned_capacity,
		const struct swapz_round031_dm_sidecar *sidecar,
		swapz_u64 expected_owner_token,
		swapz_u8 *verification_scratch, swapz_u32 scratch_capacity,
		swapz_u8 *candidate_destination, swapz_u32 destination_capacity)
{
	swapz_u32 source_length;
	int error;

	if (!source_view || !verification_scratch || !candidate_destination)
		return -EINVAL;
	source_length = source_view->compressed_length;
	if (!source_length || source_length > SWAPZ_MAX_COMPRESSED ||
	    scratch_capacity < source_length ||
	    destination_capacity < source_length)
		return -EMSGSIZE;
	if (swapz_zswap_import_ranges_overlap(
		    verification_scratch, source_length,
		    candidate_destination, source_length) ||
	    swapz_zswap_import_ranges_overlap(
		    verification_scratch, source_length,
		    independently_owned_lz4, source_length) ||
	    swapz_zswap_import_ranges_overlap(
		    candidate_destination, source_length,
		    independently_owned_lz4, source_length) ||
	    swapz_zswap_import_ranges_overlap(
		    verification_scratch, source_length,
		    source_view, sizeof(*source_view)) ||
	    swapz_zswap_import_ranges_overlap(
		    candidate_destination, source_length,
		    source_view, sizeof(*source_view)))
		return -EINVAL;
	error = swapz_round032_dm_verify_untrusted_view_v1(
		ctx, source_bio, source_view, independently_owned_lz4,
		owned_capacity, sidecar, expected_owner_token);
	if (error)
		return error;
	memcpy(verification_scratch, independently_owned_lz4, source_length);
	if (swapz_crc32c_bytes(verification_scratch, source_length) !=
	    source_view->compressed_crc32c ||
	    memcmp(verification_scratch, independently_owned_lz4, source_length))
		return -EBADMSG;
	/* Revalidate independently after copying; old token/GC must not win. */
	error = swapz_round032_dm_verify_untrusted_view_v1(
		ctx, source_bio, source_view, independently_owned_lz4,
		owned_capacity, sidecar, expected_owner_token);
	if (error)
		return error;
	memcpy(candidate_destination, verification_scratch, source_length);
	return 0;
}

/*
 * Live source ingress: no available original-kernel swp_type/swp_offset
 * verifier that binds the FULL source swap entry to this precise BIO and
 * current allocator epoch, and no original BIO GPL accessor is linked in
 * ordinary HWE dm-swapz.ko. An untrusted view cannot upgrade this verdict.
 * This function never copies payload, stages lower I/O, maps or ACKs.
 */
static __used noinline int swapz_round032_dm_try_accept_owned_view_v1(
		struct swapz_dm *ctx, const struct bio *source_bio,
		const struct swapz_round032_dm_owned_view_v1 *source_view,
		const swapz_u8 *independently_owned_lz4,
		swapz_u32 owned_capacity,
		const struct swapz_round031_dm_sidecar *sidecar,
		swapz_u64 expected_owner_token)
{
	int error = swapz_round032_dm_verify_untrusted_view_v1(
		ctx, source_bio, source_view, independently_owned_lz4,
		owned_capacity, sidecar, expected_owner_token);

	if (error)
		return error;
	return -EOPNOTSUPP;
}
/* ROUND032_DM_OWNED_VIEW_EXACT_END */
#endif /* SWAPZ_ROUND032_DM_LZ4_VIEW_VALIDATE_TEST */


/*
 * Round033 genuine pinned-original-kernel GPL BIO provider IMPORT, compile
 * and modpost ONLY. The original Linux header and symbol MUST come from the
 * exact same composed original kernel KDIR/Module.symvers, never HWE or a
 * synthetic provider. The separate guards prevent ordinary target modules
 * and normal ->map/ordered-owner paths from referencing this export.
 *
 * Original page_io.c's swap_iocb has one prepopulated bvec, bi_vcnt == 0,
 * and an uncompressed 4096-byte WRITE. The original BIO provider alone
 * validates its private owner and seals a caller-owned snapshot. Do not run
 * the Round032 synthetic one-bvec/bi_vcnt == 1 shape validator as a source
 * authenticity gate; no original MM swap-type/offset vs DM slot bridge exists.
 */
#if defined(SWAPZ_ROUND033_DM_ORIGINAL_BIO_GPL_LINK_TEST) && \
    defined(SWAPZ_ROUND032_DM_LZ4_VIEW_VALIDATE_TEST) && \
    defined(SWAPZ_ROUND031_DM_LZ4_SIDECAR_TEST) && \
    defined(SWAPZ_ROUND030_DM_COMPRESSED_COMMIT_TEST) && \
    defined(SWAPZ_ROUND028_DM_OWNED_READBACK_TEST) && \
    defined(SWAPZ_ROUND024_DM_IMPORT_KBUILD_PROBE) && \
    defined(SWAPZ_ROUND032_BIO_COPY_VIEW_CI_ONLY) && \
    defined(SWAPZ_ROUND031_MM_BIO_SOURCE) && \
    defined(SWAPZ_ROUND030_EVICTION_SNAPSHOT_SOURCE) && \
    defined(SWAPZ_ROUND028_SLOT_EPOCH_SOURCE) && \
    defined(SWAPZ_ROUND025_SIDEBAND_CI_ONLY)
/* ROUND033_DM_ORIGINAL_GPL_IMPORT_EXACT_START */
/*
 * Caller holds source_bio LIVE across the complete synchronous provider
 * call; the provider takes a temporary ref on the sealed BIO-owned payload.
 * Caller additionally owns two disjoint, writable RAM arrays; private
 * scratch must have exactly SWAPZ_MAX_COMPRESSED bytes (3568). No stored
 * pointer escapes; outputs are caller-owned VALUE + copy, unchanged on error.
 * This routine is unreferenced by production BIO processing.
 */
static __used noinline int swapz_round033_dm_copy_original_bio_v1_for_link(
		const struct bio *source_bio,
		struct swapz_round032_dm_owned_view_v1 *owned_view,
		swapz_u8 *owned_destination, size_t destination_capacity,
		swapz_u8 *private_scratch, size_t scratch_capacity)
{
	struct swapz_ci_lz4_owned_view_v1 original_view = {};
	unsigned int digest_offset;
	swapz_u8 digest_present = 0;
	swapz_u32 copied_length; /* original v1 u16; checked before CRC */
	int error;

	/* Compile-time proof against the ACTUAL generated original bio.h.
	 * Metadata is copied fieldwise: padding is never compared, persisted
	 * or interpreted as an on-disk format or pointer.
	 */
	BUILD_BUG_ON(sizeof(struct swapz_ci_lz4_owned_view_v1) !=
		     sizeof(struct swapz_round032_dm_owned_view_v1));
	BUILD_BUG_ON(offsetof(struct swapz_ci_lz4_owned_view_v1,
			      source_swap_entry) !=
		     offsetof(struct swapz_round032_dm_owned_view_v1,
			      source_swap_entry));
	BUILD_BUG_ON(offsetof(struct swapz_ci_lz4_owned_view_v1,
			      source_slot_epoch) !=
		     offsetof(struct swapz_round032_dm_owned_view_v1,
			      source_slot_epoch));
	BUILD_BUG_ON(offsetof(struct swapz_ci_lz4_owned_view_v1,
			      stored_entry_identity) !=
		     offsetof(struct swapz_round032_dm_owned_view_v1,
			      stored_entry_identity));
	BUILD_BUG_ON(offsetof(struct swapz_ci_lz4_owned_view_v1,
			      compressed_crc32c) !=
		     offsetof(struct swapz_round032_dm_owned_view_v1,
			      compressed_crc32c));
	BUILD_BUG_ON(offsetof(struct swapz_ci_lz4_owned_view_v1,
			      compressed_length) !=
		     offsetof(struct swapz_round032_dm_owned_view_v1,
			      compressed_length));
	BUILD_BUG_ON(offsetof(struct swapz_ci_lz4_owned_view_v1,
			      decoded_length) !=
		     offsetof(struct swapz_round032_dm_owned_view_v1,
			      decoded_length));
	BUILD_BUG_ON(offsetof(struct swapz_ci_lz4_owned_view_v1,
			      representation_version) !=
		     offsetof(struct swapz_round032_dm_owned_view_v1,
			      representation_version));
	BUILD_BUG_ON(offsetof(struct swapz_ci_lz4_owned_view_v1,
			      codec) !=
		     offsetof(struct swapz_round032_dm_owned_view_v1, codec));
	BUILD_BUG_ON(offsetof(struct swapz_ci_lz4_owned_view_v1,
			      original_sha256) !=
		     offsetof(struct swapz_round032_dm_owned_view_v1,
			      original_sha256));

	if (!source_bio || !owned_view || !owned_destination ||
	    !private_scratch)
		return -EINVAL;
	if (scratch_capacity != SWAPZ_MAX_COMPRESSED ||
	    destination_capacity < SWAPZ_MAX_COMPRESSED)
		return -EMSGSIZE;
	/* Both VALUE output and private copy must be independent of the
	 * source BIO and of each other. No output can alias a source owner.
	 */
	if (swapz_zswap_import_ranges_overlap(
		    owned_destination, SWAPZ_MAX_COMPRESSED,
		    private_scratch, SWAPZ_MAX_COMPRESSED) ||
	    swapz_zswap_import_ranges_overlap(
		    owned_view, sizeof(*owned_view),
		    private_scratch, SWAPZ_MAX_COMPRESSED) ||
	    swapz_zswap_import_ranges_overlap(
		    owned_view, sizeof(*owned_view),
		    owned_destination, SWAPZ_MAX_COMPRESSED) ||
	    swapz_zswap_import_ranges_overlap(
		    source_bio, sizeof(*source_bio),
		    private_scratch, SWAPZ_MAX_COMPRESSED) ||
	    swapz_zswap_import_ranges_overlap(
		    source_bio, sizeof(*source_bio),
		    owned_destination, SWAPZ_MAX_COMPRESSED) ||
	    swapz_zswap_import_ranges_overlap(
		    source_bio, sizeof(*source_bio),
		    owned_view, sizeof(*owned_view)))
		return -EINVAL;

	/* This is the REAL original pinned BIO header GPL symbol. The
	 * synchronous provider holds the sealed separate source owner and
	 * places only a private bounded byte copy in caller's scratch.
	 * A symbol-only mock/shim is NOT accepted by the workflow modpost.
	 */
	error = swapz_ci_bio_snapshot_lz4_v1(source_bio, &original_view,
					   private_scratch,
					   SWAPZ_MAX_COMPRESSED);
	if (error)
		goto clear_scratch;
	if (!original_view.source_swap_entry ||
	    !original_view.source_slot_epoch ||
	    !original_view.stored_entry_identity) {
		error = -ESTALE;
		goto clear_scratch;
	}
	if (original_view.representation_version != 1U ||
	    original_view.codec != SWAPZ_ZSWAP_IMPORT_LZ4_CODEC) {
		error = -EOPNOTSUPP;
		goto clear_scratch;
	}
	copied_length = original_view.compressed_length;
	if (!copied_length || copied_length > SWAPZ_MAX_COMPRESSED ||
	    original_view.decoded_length != SWAPZ_BLOCK_BYTES) {
		error = -EMSGSIZE;
		goto clear_scratch;
	}
	for (digest_offset = 0;
	     digest_offset < sizeof(original_view.original_sha256);
	     ++digest_offset)
		digest_present |= original_view.original_sha256[digest_offset];
	if (!digest_present) {
		error = -ENODATA;
		goto clear_scratch;
	}
	if (swapz_crc32c_bytes(private_scratch, copied_length) !=
	    original_view.compressed_crc32c) {
		error = -EBADMSG;
		goto clear_scratch;
	}

	/* No additional failing operation after the FIRST result write.
	 * No BIO-owned pointer is borrowed after provider returns.
	 */
	memcpy(owned_destination, private_scratch, copied_length);
	owned_view->source_swap_entry = original_view.source_swap_entry;
	owned_view->source_slot_epoch = original_view.source_slot_epoch;
	owned_view->stored_entry_identity = original_view.stored_entry_identity;
	owned_view->compressed_crc32c = original_view.compressed_crc32c;
	owned_view->compressed_length = original_view.compressed_length;
	owned_view->decoded_length = original_view.decoded_length;
	owned_view->representation_version = original_view.representation_version;
	owned_view->codec = original_view.codec;
	memcpy(owned_view->original_sha256, original_view.original_sha256,
	       sizeof(owned_view->original_sha256));
	error = 0;

clear_scratch:
	/* Scrub private temporary copied compressed bytes even on rejection.
	 * The independent caller-owned success output is not erased.
	 */
	memzero_explicit(private_scratch, SWAPZ_MAX_COMPRESSED);
	return error;
}

/* A linked original export is source/API proof, not a live MM source-slot
 * type+epoch bridge into current DM authority. No lower I/O or ACK.
 */
static __used noinline int swapz_round033_dm_try_live_original_bio_v1(
		const struct bio *source_bio)
{
	(void)source_bio;
	return -EOPNOTSUPP;
}
/* ROUND033_DM_ORIGINAL_GPL_IMPORT_EXACT_END */
#endif /* SWAPZ_ROUND033_DM_ORIGINAL_BIO_GPL_LINK_TEST */


/*
 * Round034 CI-only source slot and DM map PRE-FLIGHT, compiled against one
 * genuine original pinned kernel. A swp_entry_t contains a packed MM type
 * and offset; neither equals this DM target's logical page/sector.
 *
 * No original GPL-exported API safely pins swp_type -> current swap_info,
 * mapped block device, non-linear swapfile extent and allocator epoch for
 * this caller. A passed *mechanical* snapshot is NOT source authenticated,
 * even when the prior volatile sidecar and current DM authority agree.
 * Production never calls these routines from ->map, lower IO, GC or ACK.
 */
#if defined(SWAPZ_ROUND034_DM_SOURCE_SLOT_AUTHORITY_TEST) && \
    defined(SWAPZ_ROUND033_DM_ORIGINAL_BIO_GPL_LINK_TEST) && \
    defined(SWAPZ_ROUND032_DM_LZ4_VIEW_VALIDATE_TEST) && \
    defined(SWAPZ_ROUND031_DM_LZ4_SIDECAR_TEST) && \
    defined(SWAPZ_ROUND030_DM_COMPRESSED_COMMIT_TEST) && \
    defined(SWAPZ_ROUND028_DM_OWNED_READBACK_TEST) && \
    defined(SWAPZ_ROUND024_DM_IMPORT_KBUILD_PROBE) && \
    defined(SWAPZ_ROUND032_BIO_COPY_VIEW_CI_ONLY) && \
    defined(SWAPZ_ROUND031_MM_BIO_SOURCE) && \
    defined(SWAPZ_ROUND030_EVICTION_SNAPSHOT_SOURCE) && \
    defined(SWAPZ_ROUND028_SLOT_EPOCH_SOURCE) && \
    defined(SWAPZ_ROUND025_SIDEBAND_CI_ONLY)
/* ROUND034_DM_SOURCE_SLOT_AUTHORITY_EXACT_START */
enum swapz_round034_source_authority_state {
	SWAPZ_ROUND034_SOURCE_UNVERIFIED = 0,
	SWAPZ_ROUND034_SOURCE_COPY_MECHANICALLY_VALID = 1,
	SWAPZ_ROUND034_SOURCE_MAPPED_AUTHENTICATED = 2,
};

struct swapz_round034_dm_source_observation {
	swapz_u64 source_swap_entry; /* Full real original swp_entry_t.val */
	swapz_u64 source_slot_epoch; /* Copied MM value, NOT current-proof */
	swapz_u64 stored_entry_identity;
	swapz_u64 current_owner_token; /* Volatile test-only owner token */
	swapz_u32 logical_page; /* Candidate DM-relative page, NOT swp_offset */
	swapz_u32 map_generation;
	swapz_u32 extent_sequence;
	unsigned int source_swap_type; /* Real original swp_type() */
	pgoff_t source_swap_offset; /* Real original swp_offset() */
	enum swapz_round034_source_authority_state state;
};

/*
 * Observe current DM volatile state under ordered_owner. The caller pins
 * the original 4096 BIO for the whole synchronous two-snapshot operation.
 * A source device is necessary; it is not a proven original swap_area nor
 * is its numeric sector a proof of a non-linear original swapfile mapping.
 * This method never changes state or confers source authenticity.
 */
static __used noinline int swapz_round034_dm_snapshot_candidate(
		struct swapz_dm *ctx, const struct bio *source_bio,
		const struct swapz_round031_dm_sidecar *sidecar,
		swapz_u64 owner_token,
		struct swapz_round034_dm_source_observation *observation,
		struct swapz_map *observed_map)
{
	const struct swapz_round031_dm_sidecar_slot *slot;
	const struct swapz_map *map;
	struct bio_vec source_vector;
	sector_t source_sector, candidate_page;
	swapz_u32 current_sequence = 0;
	int error;

	if (!ctx || !source_bio || !sidecar || !observation ||
	    !observed_map || !owner_token)
		return -EINVAL;
	lockdep_assert_held(&ctx->ordered_owner);
	if (!ctx->accepting || smp_load_acquire(&ctx->failed) ||
	    !ctx->target || !ctx->authority.maps ||
	    ctx->authority.maps != ctx->maps ||
	    ctx->logical_pages != ctx->authority.logical_pages ||
	    !ctx->logical_pages || !sidecar->slots || sidecar->closed ||
	    sidecar->capacity != ctx->logical_pages ||
	    ctx->gc_recovery.active || ctx->authority.gc_allocation ||
	    ctx->authority.batch_pending || ctx->authority.batch_replaying ||
	    ctx->authority.in_flight)
		return -ESTALE;

	/* ORIGINAL page_io.c initializes one prepopulated bvec with
	 * bi_vcnt == 0; Round032 synthetic bi_vcnt == 1 cannot be reused.
	 */
	if (bio_op(source_bio) != REQ_OP_WRITE ||
	    !(source_bio->bi_opf & REQ_SWAP) ||
	    (source_bio->bi_opf & REQ_PREFLUSH) ||
	    source_bio->bi_swap_origin !=
		SWAP_BIO_ORIGIN_ZSWAP_STORED_WRITEBACK ||
	    source_bio->bi_iter.bi_size != SWAPZ_BLOCK_BYTES ||
	    bio_sectors(source_bio) != SWAPZ_SECTORS ||
	    source_bio->bi_iter.bi_idx ||
	    source_bio->bi_iter.bi_offset || source_bio->bi_vcnt ||
	    !source_bio->bi_bdev || !source_bio->bi_io_vec)
		return -EOPNOTSUPP;
	source_vector = bio_iter_iovec(source_bio, source_bio->bi_iter);
	if (!source_vector.bv_page || source_vector.bv_offset ||
	    source_vector.bv_len != SWAPZ_BLOCK_BYTES)
		return -EOPNOTSUPP;
	source_sector = source_bio->bi_iter.bi_sector;
	if (source_sector % SWAPZ_SECTORS ||
	    source_sector >= ctx->target->len ||
	    SWAPZ_SECTORS > ctx->target->len - source_sector)
		return -ERANGE;
	candidate_page = source_sector / SWAPZ_SECTORS;
	/* Block zero contains the existing physical SWAPSPACE2 signature
	 * and UUID. No preflight can authorize it as a data extent.
	 */
	if (!candidate_page || candidate_page >= ctx->logical_pages ||
	    candidate_page >= sidecar->capacity)
		return -ERANGE;

	slot = &sidecar->slots[candidate_page];
	if (slot->owner_token != owner_token || slot->readers ||
	    slot->representation_tag != SWAPZ_ROUND031_SOURCE_LZ4_TAG ||
	    !slot->descriptor.published ||
	    slot->descriptor.hypothetical_ack_count != 1U ||
	    !slot->descriptor.record.immutable_owned_copy ||
	    !slot->descriptor.record.stored_eviction ||
	    slot->descriptor.record.dictionary_id ||
	    !slot->descriptor.record.gc_epoch ||
	    slot->descriptor.record.logical_page != candidate_page)
		return -ESTALE;
	map = &ctx->authority.maps[candidate_page];
	if (!map->valid || map->raw ||
	    memcmp(map, &slot->descriptor.mapping, sizeof(*map)) ||
	    map->generation != slot->descriptor.record.generation ||
	    map->payload_length != slot->descriptor.record.compressed_length ||
	    map->payload_crc32c != slot->descriptor.record.compressed_crc32c)
		return -ESTALE;
	error = swapz_extent_sequence_lookup(&ctx->authority,
					     map->start_block, &current_sequence);
	if (error || !current_sequence ||
	    current_sequence != slot->descriptor.extent_sequence)
		return -ESTALE;

	observation->logical_page = (swapz_u32)candidate_page;
	observation->current_owner_token = owner_token;
	observation->map_generation = map->generation;
	observation->extent_sequence = current_sequence;
	observation->state = SWAPZ_ROUND034_SOURCE_UNVERIFIED;
	*observed_map = *map;
	return 0;
}

/*
 * This host-testable entrypoint **only** proves mechanical consistency
 * with the already-published TEST sidecar. The sidecar cannot authorize an
 * ORIGINAL MM source; do not pretend a previous hypothetical 1x ACK
 * publication is authority for a new future source WRITE.
 *
 * Caller owns all three disjoint max-3568 arrays in a sleep-safe test
 * context; no 3568B temporary on the kernel's small ordered worker stack.
 * All result outputs stay unchanged on error. Only the private provider
 * candidate and scratch are erased. The original BIO is pinned by caller.
 * ordered_owner is held throughout before and after GPL provider copy.
 */
static __used noinline int swapz_round034_dm_source_mechanical_preflight(
		struct swapz_dm *ctx, const struct bio *source_bio,
		const struct swapz_round031_dm_sidecar *sidecar,
		swapz_u64 expected_owner_token,
		struct swapz_round032_dm_owned_view_v1 *result_view,
		swapz_u8 *result_bytes, size_t result_capacity,
		struct swapz_round034_dm_source_observation *result_observation,
		swapz_u8 *provider_copy, size_t provider_copy_capacity,
		swapz_u8 *provider_scratch, size_t provider_scratch_capacity)
{
	struct swapz_round032_dm_owned_view_v1 copied_view = {};
	struct swapz_round034_dm_source_observation before = {};
	struct swapz_round034_dm_source_observation after = {};
	struct swapz_map before_map = {};
	struct swapz_map after_map = {};
	swp_entry_t original_entry;
	swp_entry_t roundtrip_entry;
	const struct swapz_round031_dm_sidecar_slot *slot;
	pgoff_t source_offset;
	unsigned int source_type;
	swapz_u32 copied_length;
	int error;

	if (!ctx || !source_bio || !sidecar || !result_view ||
	    !result_bytes || !result_observation || !provider_copy ||
	    !provider_scratch)
		return -EINVAL;
	if (result_capacity < SWAPZ_MAX_COMPRESSED ||
	    provider_copy_capacity != SWAPZ_MAX_COMPRESSED ||
	    provider_scratch_capacity != SWAPZ_MAX_COMPRESSED)
		return -EMSGSIZE;
	/* Sidecar is bounded to 16MiB by its allocator. Validate its
	 * width before using the existing uint32 overlap API. */
	if (sidecar->allocated_bytes > (size_t)~(swapz_u32)0)
		return -EOVERFLOW;
	if (swapz_zswap_import_ranges_overlap(
		    result_bytes, SWAPZ_MAX_COMPRESSED,
		    provider_copy, SWAPZ_MAX_COMPRESSED) ||
	    swapz_zswap_import_ranges_overlap(
		    result_bytes, SWAPZ_MAX_COMPRESSED,
		    provider_scratch, SWAPZ_MAX_COMPRESSED) ||
	    swapz_zswap_import_ranges_overlap(
		    provider_copy, SWAPZ_MAX_COMPRESSED,
		    provider_scratch, SWAPZ_MAX_COMPRESSED) ||
	    swapz_zswap_import_ranges_overlap(
		    result_view, sizeof(*result_view),
		    result_bytes, SWAPZ_MAX_COMPRESSED) ||
	    swapz_zswap_import_ranges_overlap(
		    result_view, sizeof(*result_view),
		    provider_copy, SWAPZ_MAX_COMPRESSED) ||
	    swapz_zswap_import_ranges_overlap(
		    result_view, sizeof(*result_view),
		    provider_scratch, SWAPZ_MAX_COMPRESSED) ||
	    swapz_zswap_import_ranges_overlap(
		    result_observation, sizeof(*result_observation),
		    result_bytes, SWAPZ_MAX_COMPRESSED) ||
	    swapz_zswap_import_ranges_overlap(
		    result_observation, sizeof(*result_observation),
		    provider_copy, SWAPZ_MAX_COMPRESSED) ||
	    swapz_zswap_import_ranges_overlap(
		    result_observation, sizeof(*result_observation),
		    provider_scratch, SWAPZ_MAX_COMPRESSED) ||
	    swapz_zswap_import_ranges_overlap(
		    result_view, sizeof(*result_view),
		    result_observation, sizeof(*result_observation)) ||
	    swapz_zswap_import_ranges_overlap(
		    result_bytes, SWAPZ_MAX_COMPRESSED,
		    source_bio, sizeof(*source_bio)) ||
	    swapz_zswap_import_ranges_overlap(
		    result_view, sizeof(*result_view),
		    source_bio, sizeof(*source_bio)) ||
	    swapz_zswap_import_ranges_overlap(
		    result_observation, sizeof(*result_observation),
		    source_bio, sizeof(*source_bio)) ||
	    swapz_zswap_import_ranges_overlap(
		    result_bytes, SWAPZ_MAX_COMPRESSED,
		    sidecar->slots, (swapz_u32)sidecar->allocated_bytes))
		return -EINVAL;

	/* Exactly the original Linux public API accepts only its current BIO
	 * with valid owned source and independently performs source checks.
	 */
	error = swapz_round034_dm_snapshot_candidate(ctx, source_bio, sidecar,
				expected_owner_token, &before, &before_map);
	if (error)
		goto clear_private;
	error = swapz_round033_dm_copy_original_bio_v1_for_link(
		source_bio, &copied_view, provider_copy,
		provider_copy_capacity, provider_scratch,
		provider_scratch_capacity);
	if (error)
		goto clear_private;
	BUILD_BUG_ON(sizeof(original_entry.val) !=
		     sizeof(copied_view.source_swap_entry));
	original_entry.val = copied_view.source_swap_entry;
	source_type = swp_type(original_entry);
	source_offset = swp_offset(original_entry);
	roundtrip_entry = swp_entry(source_type, source_offset);
	if (source_type >= MAX_SWAPFILES || !source_offset ||
	    roundtrip_entry.val != original_entry.val) {
		error = -EOPNOTSUPP;
		goto clear_private;
	}
	/* DO NOT compare source_offset to candidate target logical_page:
	 * original swapfile extents may be NONLINEAR, and no exported
	 * get_swap_device() lifetime/epoch authority exists for this module.
	 */
	slot = &sidecar->slots[before.logical_page];
	if (slot->descriptor.source_swap_slot != copied_view.source_swap_entry ||
	    slot->descriptor.record.store_generation !=
		copied_view.source_slot_epoch ||
	    slot->descriptor.record.stored_entry_identity !=
		copied_view.stored_entry_identity ||
	    slot->descriptor.record.compressed_length !=
		copied_view.compressed_length ||
	    slot->descriptor.record.compressed_crc32c !=
		copied_view.compressed_crc32c ||
	    memcmp(slot->descriptor.record.original_sha256,
		   copied_view.original_sha256,
		   sizeof(copied_view.original_sha256))) {
		error = -ESTALE;
		goto clear_private;
	}
	error = swapz_round034_dm_snapshot_candidate(ctx, source_bio, sidecar,
				expected_owner_token, &after, &after_map);
	if (error)
		goto clear_private;
	if (before.logical_page != after.logical_page ||
	    before.current_owner_token != after.current_owner_token ||
	    before.map_generation != after.map_generation ||
	    before.extent_sequence != after.extent_sequence ||
	    memcmp(&before_map, &after_map, sizeof(before_map))) {
		error = -ESTALE;
		goto clear_private;
	}
	copied_length = copied_view.compressed_length;
	if (swapz_crc32c_bytes(provider_copy, copied_length) !=
	    copied_view.compressed_crc32c) {
		error = -EBADMSG;
		goto clear_private;
	}

	before.source_swap_entry = copied_view.source_swap_entry;
	before.source_slot_epoch = copied_view.source_slot_epoch;
	before.stored_entry_identity = copied_view.stored_entry_identity;
	before.source_swap_type = source_type;
	before.source_swap_offset = source_offset;
	before.state = SWAPZ_ROUND034_SOURCE_COPY_MECHANICALLY_VALID;
	/* No failure points after FIRST externally-visible result byte.
	 * This is an UNTRUSTED test value, never production admission.
	 */
	memcpy(result_bytes, provider_copy, copied_length);
	*result_view = copied_view;
	*result_observation = before;
	error = 0;
clear_private:
	memzero_explicit(provider_copy, SWAPZ_MAX_COMPRESSED);
	memzero_explicit(provider_scratch, SWAPZ_MAX_COMPRESSED);
	return error;
}

/*
 * Source MAPPED_AUTHENTICATED can only be set by real original current
 * swap_info bdev/device-offset lookup AND actual allocator incarnation
 * pinned until map publication. The original kernel exposes swp_type()
 * and swp_offset() decoders but does NOT export that authenticated
 * association to external dm-swapz.ko. We therefore never set that state.
 * The separate caller-owned scratch is the ONLY successful mechanical
 * candidate; it is scrubbed before a fail-closed authorization return.
 * Final result_view/result_bytes are untouched on ALL errors.
 */
static __used noinline int swapz_round034_dm_try_authenticate_source_slot(
		struct swapz_dm *ctx, const struct bio *source_bio,
		const struct swapz_round031_dm_sidecar *sidecar,
		swapz_u64 expected_owner_token,
		struct swapz_round032_dm_owned_view_v1 *final_view,
		swapz_u8 *final_bytes, size_t final_capacity,
		swapz_u8 *mechanical_candidate, size_t candidate_capacity,
		swapz_u8 *provider_copy, size_t provider_copy_capacity,
		swapz_u8 *provider_scratch, size_t provider_scratch_capacity)
{
	struct swapz_round032_dm_owned_view_v1 mechanical_view = {};
	struct swapz_round034_dm_source_observation observation = {};
	int error;

	if (!final_view || !final_bytes || !mechanical_candidate)
		return -EINVAL;
	if (final_capacity < SWAPZ_MAX_COMPRESSED ||
	    candidate_capacity != SWAPZ_MAX_COMPRESSED)
		return -EMSGSIZE;
	if (swapz_zswap_import_ranges_overlap(
		    final_bytes, SWAPZ_MAX_COMPRESSED,
		    mechanical_candidate, SWAPZ_MAX_COMPRESSED) ||
	    swapz_zswap_import_ranges_overlap(
		    final_view, sizeof(*final_view),
		    mechanical_candidate, SWAPZ_MAX_COMPRESSED) ||
	    swapz_zswap_import_ranges_overlap(
		    final_view, sizeof(*final_view),
		    final_bytes, SWAPZ_MAX_COMPRESSED) ||
	    swapz_zswap_import_ranges_overlap(
		    final_bytes, SWAPZ_MAX_COMPRESSED,
		    provider_copy, SWAPZ_MAX_COMPRESSED) ||
	    swapz_zswap_import_ranges_overlap(
		    final_bytes, SWAPZ_MAX_COMPRESSED,
		    provider_scratch, SWAPZ_MAX_COMPRESSED) ||
	    swapz_zswap_import_ranges_overlap(
		    final_view, sizeof(*final_view),
		    provider_copy, SWAPZ_MAX_COMPRESSED) ||
	    swapz_zswap_import_ranges_overlap(
		    final_view, sizeof(*final_view),
		    provider_scratch, SWAPZ_MAX_COMPRESSED))
		return -EINVAL;

	error = swapz_round034_dm_source_mechanical_preflight(
		ctx, source_bio, sidecar, expected_owner_token,
		&mechanical_view, mechanical_candidate, candidate_capacity,
		&observation, provider_copy, provider_copy_capacity,
		provider_scratch, provider_scratch_capacity);
	memzero_explicit(mechanical_candidate, SWAPZ_MAX_COMPRESSED);
	if (error)
		return error;
	/* Original swp_type and swp_offset are DECODED, not authenticated
	 * as the right swap area, sector extent and current slot epoch.
	 */
	return -EOPNOTSUPP;
}
/* ROUND034_DM_SOURCE_SLOT_AUTHORITY_EXACT_END */
#endif /* SWAPZ_ROUND034_DM_SOURCE_SLOT_AUTHORITY_TEST */


/*
 * Round035 CI-ONLY source-owned LZ4 -> existing payload-only lower staging,
 * ordered COW map/sidecar, lower READ and full 4096 STORE SHA round-trip.
 * The caller pins the original BIO and holds ordered_owner for this entire
 * synchronous test. Eight disjoint caller-owned buffers avoid stack-sized
 * payloads; no pointer survives their caller-controlled lifetime.
 *
 * The original MM active swap-area/bdev/sector/allocator-epoch bridge is NOT
 * exported to this module. The original source slot is decoded mechanically,
 * never authenticated. No ordinary ->map, device or upper bio_endio callsite.
 * The Round031 ACK is strictly hypothetical, not an actual durable ACK.
 */
#if defined(SWAPZ_ROUND035_DM_LZ4_LOWER_ROUNDTRIP_TEST) && \
    defined(SWAPZ_ROUND034_DM_SOURCE_SLOT_AUTHORITY_TEST) && \
    defined(SWAPZ_ROUND033_DM_ORIGINAL_BIO_GPL_LINK_TEST) && \
    defined(SWAPZ_ROUND032_DM_LZ4_VIEW_VALIDATE_TEST) && \
    defined(SWAPZ_ROUND031_DM_LZ4_SIDECAR_TEST) && \
    defined(SWAPZ_ROUND030_DM_COMPRESSED_COMMIT_TEST) && \
    defined(SWAPZ_ROUND028_DM_OWNED_READBACK_TEST) && \
    defined(SWAPZ_ROUND024_DM_IMPORT_KBUILD_PROBE) && \
    defined(SWAPZ_ROUND032_BIO_COPY_VIEW_CI_ONLY) && \
    defined(SWAPZ_ROUND031_MM_BIO_SOURCE) && \
    defined(SWAPZ_ROUND030_EVICTION_SNAPSHOT_SOURCE) && \
    defined(SWAPZ_ROUND028_SLOT_EPOCH_SOURCE) && \
    defined(SWAPZ_ROUND025_SIDEBAND_CI_ONLY)
/* ROUND035_DM_OWNED_LOWER_EXACT_START */
static __used noinline int swapz_round035_dm_owned_lz4_lower_roundtrip(
		struct swapz_dm *ctx, const struct bio *source_bio,
		struct swapz_round031_dm_sidecar *sidecar,
		struct swapz_zswap_admission_transaction *transaction,
		swapz_u64 expected_source_swap_entry,
		swapz_u8 *owned_source, swapz_u8 *provider_scratch,
		swapz_u8 *lower_stage, swapz_u8 *lower_readback,
		swapz_u8 *decode_scratch, swapz_u8 *verified_page,
		swapz_u8 *candidate_page, swapz_u8 *upper_output,
		swapz_u32 lower_capacity, swapz_u64 *result_owner_token)
{
	struct swapz_round032_dm_owned_view_v1 view = {};
	struct bio_vec source_vector;
	swp_entry_t source_entry, roundtrip_entry;
	const void *buffers[8] = {
		owned_source, provider_scratch, lower_stage, lower_readback,
		decode_scratch, verified_page, candidate_page, upper_output
	};
	const swapz_u32 sizes[8] = {
		SWAPZ_MAX_COMPRESSED, SWAPZ_MAX_COMPRESSED,
		lower_capacity, lower_capacity, SWAPZ_BLOCK_BYTES,
		SWAPZ_BLOCK_BYTES, SWAPZ_BLOCK_BYTES, SWAPZ_BLOCK_BYTES
	};
	sector_t source_sector;
	swapz_u64 owner_token = 0;
	swapz_u32 index, payload_end;
	unsigned int first, second, original_type;
	pgoff_t original_offset;
	bool staged = false;
	int error = -EINVAL;

	if (!ctx || !ctx->target || !source_bio || !sidecar ||
	    !transaction || !expected_source_swap_entry ||
	    !result_owner_token)
		return -EINVAL;
	for (first = 0; first < 8U; ++first) {
		if (!buffers[first])
			return -EINVAL;
		for (second = first + 1U; second < 8U; ++second)
			if (swapz_zswap_import_ranges_overlap(
				    buffers[first], sizes[first],
				    buffers[second], sizes[second]))
				return -EINVAL;
	}
	if (transaction->physical_extent_bytes != lower_capacity ||
	    (lower_capacity != SWAPZ_BLOCK_BYTES &&
	     lower_capacity != 2U * SWAPZ_BLOCK_BYTES &&
	     lower_capacity != 4U * SWAPZ_BLOCK_BYTES))
		return -EMSGSIZE;
	if (sidecar->slots &&
	    (sidecar->allocated_bytes > (size_t)~(swapz_u32)0 ||
	     swapz_zswap_import_ranges_overlap(
		     upper_output, SWAPZ_BLOCK_BYTES, sidecar->slots,
		     (swapz_u32)sidecar->allocated_bytes)))
		return -EINVAL;
	lockdep_assert_held(&ctx->ordered_owner);
	if (swapz_zswap_admission_try_live(NULL) != -EOPNOTSUPP)
		return -EPERM;
	if (!ctx->accepting || smp_load_acquire(&ctx->failed) ||
	    !ctx->maps || ctx->authority.maps != ctx->maps ||
	    ctx->gc_recovery.active || ctx->authority.gc_allocation ||
	    ctx->authority.batch_pending || ctx->authority.batch_replaying ||
	    ctx->authority.in_flight || sidecar->closed || !sidecar->slots ||
	    sidecar->capacity != ctx->authority.logical_pages ||
	    transaction->phase != SWAPZ_ZSWAP_ADMISSION_PREPARED ||
	    transaction->teardown_started || transaction->upper_write_ack_count ||
	    transaction->owned_compressed_bytes != owned_source ||
	    transaction->payload_capacity < SWAPZ_MAX_COMPRESSED) {
		error = -ESTALE;
		goto clear_private;
	}
	/* Original page_io.c uses one prepopulated vector and bi_vcnt==0.
	 * Source BIO provenance is still insufficient to authenticate MM.
	 */
	if (bio_op(source_bio) != REQ_OP_WRITE ||
	    !(source_bio->bi_opf & REQ_SWAP) ||
	    (source_bio->bi_opf & REQ_PREFLUSH) ||
	    source_bio->bi_swap_origin !=
		    SWAP_BIO_ORIGIN_ZSWAP_STORED_WRITEBACK ||
	    source_bio->bi_iter.bi_size != SWAPZ_BLOCK_BYTES ||
	    bio_sectors(source_bio) != SWAPZ_SECTORS ||
	    source_bio->bi_iter.bi_idx || source_bio->bi_iter.bi_offset ||
	    source_bio->bi_vcnt || !source_bio->bi_io_vec ||
	    !source_bio->bi_bdev) {
		error = -EOPNOTSUPP;
		goto clear_private;
	}
	source_vector = bio_iter_iovec(source_bio, source_bio->bi_iter);
	if (!source_vector.bv_page || source_vector.bv_offset ||
	    source_vector.bv_len != SWAPZ_BLOCK_BYTES) {
		error = -EOPNOTSUPP;
		goto clear_private;
	}
	source_sector = source_bio->bi_iter.bi_sector;
	if (source_sector % SWAPZ_SECTORS ||
	    source_sector >= ctx->target->len ||
	    SWAPZ_SECTORS > ctx->target->len - source_sector ||
	    source_sector / SWAPZ_SECTORS == 0 ||
	    source_sector / SWAPZ_SECTORS >= ctx->authority.logical_pages ||
	    source_sector / SWAPZ_SECTORS !=
		    transaction->record.logical_page) {
		error = -ERANGE;
		goto clear_private;
	}
	BUILD_BUG_ON(sizeof(source_entry.val) != sizeof(view.source_swap_entry));
	source_entry.val = expected_source_swap_entry;
	original_type = swp_type(source_entry);
	original_offset = swp_offset(source_entry);
	roundtrip_entry = swp_entry(original_type, original_offset);
	if (original_type >= MAX_SWAPFILES || !original_offset ||
	    roundtrip_entry.val != source_entry.val) {
		error = -EOPNOTSUPP;
		goto clear_private;
	}
	/* Never infer the DM-relative page from original swp_offset(). */
	error = swapz_round033_dm_copy_original_bio_v1_for_link(
		source_bio, &view, owned_source, SWAPZ_MAX_COMPRESSED,
		provider_scratch, SWAPZ_MAX_COMPRESSED);
	if (error)
		goto clear_private;
	if (view.source_swap_entry != expected_source_swap_entry ||
	    view.source_slot_epoch != transaction->record.store_generation ||
	    view.stored_entry_identity !=
		    transaction->record.stored_entry_identity ||
	    view.compressed_crc32c != transaction->record.compressed_crc32c ||
	    view.compressed_length != transaction->record.compressed_length ||
	    view.decoded_length != SWAPZ_BLOCK_BYTES ||
	    view.representation_version != SWAPZ_ZSWAP_IMPORT_VERSION ||
	    view.codec != SWAPZ_ZSWAP_IMPORT_LZ4_CODEC ||
	    memcmp(view.original_sha256,
		   transaction->record.original_sha256, sizeof(view.original_sha256))) {
		error = -ESTALE;
		goto clear_private;
	}
	/* Genuine existing production C stages byte-only 4/8/16KiB extents.
	 * The test's lower adapter binds only a bounded fake post-header image.
	 */
	error = swapz_round031_dm_commit_with_sidecar(
		ctx, sidecar, transaction, view.source_swap_entry,
		owned_source, SWAPZ_MAX_COMPRESSED, lower_stage, lower_capacity,
		true, &owner_token);
	if (error)
		goto clear_private;
	staged = true;
	if (!owner_token || transaction->upper_write_ack_count != 1U ||
	    transaction->phase != SWAPZ_ZSWAP_ADMISSION_ACKED ||
	    !sidecar->slots[transaction->record.logical_page].owner_token) {
		error = -ESTALE;
		goto invalidate;
	}
	error = swapz_round031_dm_read_with_sidecar(
		ctx, sidecar, transaction,
		(swapz_u32)transaction->record.logical_page, owner_token,
		lower_readback, lower_capacity, decode_scratch, verified_page,
		candidate_page);
	if (error)
		goto invalidate;
	/* CRC32C and the independent STORE SHA were checked inside actual
	 * Round028/031 production READ before candidate_page became readable.
	 * Padding MUST be deterministic even if payload SHA still passes.
	 */
	payload_end = transaction->compressed_payload_offset +
		      transaction->record.compressed_length;
	if (payload_end > lower_capacity ||
	    memcmp(lower_stage, lower_readback, lower_capacity)) {
		error = -EBADMSG;
		goto invalidate;
	}
	for (index = 0; index < lower_capacity; ++index) {
		if (index >= transaction->compressed_payload_offset &&
		    index < payload_end)
			continue;
		if (lower_stage[index] || lower_readback[index]) {
			error = -EBADMSG;
			goto invalidate;
		}
	}
	if (sidecar->closed || ctx->gc_recovery.active ||
	    ctx->authority.gc_allocation ||
	    sidecar->slots[transaction->record.logical_page].owner_token !=
		    owner_token) {
		error = -ESTALE;
		goto invalidate;
	}
	/* FIRST externally visible success: no fallible operations remain. */
	memcpy(upper_output, candidate_page, SWAPZ_BLOCK_BYTES);
	*result_owner_token = owner_token;
	error = 0;
	goto clear_private;

invalidate:
	/* Physical media is NEVER rolled back/recycled here; this only
	 * retires a CI-only volatile owner after failed post-stage proof.
	 */
	if (staged) {
		(void)swapz_round031_dm_forget_on_abort(
			ctx, sidecar, (swapz_u32)transaction->record.logical_page,
			owner_token);
		swapz_zswap_admission_invalidate(transaction);
	}
clear_private:
	/* On success too: only independent verified upper bytes survive.
	 * Never retain a pointer to caller's previously-stored compressed data.
	 */
	memzero_explicit(owned_source, SWAPZ_MAX_COMPRESSED);
	memzero_explicit(provider_scratch, SWAPZ_MAX_COMPRESSED);
	memzero_explicit(lower_stage, lower_capacity);
	memzero_explicit(lower_readback, lower_capacity);
	memzero_explicit(decode_scratch, SWAPZ_BLOCK_BYTES);
	memzero_explicit(verified_page, SWAPZ_BLOCK_BYTES);
	memzero_explicit(candidate_page, SWAPZ_BLOCK_BYTES);
	return error;
}
/* ROUND035_DM_OWNED_LOWER_EXACT_END */
#endif /* SWAPZ_ROUND035_DM_LZ4_LOWER_ROUNDTRIP_TEST */




/*
 * Round036 SOURCE-ONLY two-phase mock completion/ACK ledger. Each operation
 * holds ordered_owner, but the in-flight interval holds NO mutex: a separate
 * fake callback must reenter with a stable caller-owned ledger slot and a
 * never-reused cookie. No pointer to an original BIO or zswap pool survives
 * prepare. The caller must quiesce callbacks before freeing this ledger or
 * any of its private buffers; callbacks use the slot/cookie, never a freed
 * transaction pointer. Extents must be pinned by an eventual real allocator,
 * which is NOT implemented here. No real lower I/O, map mutation or bio_endio.
 *
 * The public original MM area/bdev/current slot allocator incarnation is
 * still unproven. Mock success is NOT SOURCE_MAPPED_AUTHENTICATED and is not
 * a production durable-write/upper-ACK witness; ordinary swapz_map and RAW
 * still consume the original uncompressed full 4096-byte page.
 */
#if defined(SWAPZ_ROUND036_DM_TRANSACTION_PHASE_TEST) && \
    defined(SWAPZ_ROUND035_DM_LZ4_LOWER_ROUNDTRIP_TEST) && \
    defined(SWAPZ_ROUND034_DM_SOURCE_SLOT_AUTHORITY_TEST) && \
    defined(SWAPZ_ROUND033_DM_ORIGINAL_BIO_GPL_LINK_TEST) && \
    defined(SWAPZ_ROUND032_DM_LZ4_VIEW_VALIDATE_TEST) && \
    defined(SWAPZ_ROUND031_DM_LZ4_SIDECAR_TEST) && \
    defined(SWAPZ_ROUND030_DM_COMPRESSED_COMMIT_TEST) && \
    defined(SWAPZ_ROUND028_DM_OWNED_READBACK_TEST) && \
    defined(SWAPZ_ROUND024_DM_IMPORT_KBUILD_PROBE) && \
    defined(SWAPZ_ROUND032_BIO_COPY_VIEW_CI_ONLY) && \
    defined(SWAPZ_ROUND031_MM_BIO_SOURCE) && \
    defined(SWAPZ_ROUND030_EVICTION_SNAPSHOT_SOURCE) && \
    defined(SWAPZ_ROUND028_SLOT_EPOCH_SOURCE) && \
    defined(SWAPZ_ROUND025_SIDEBAND_CI_ONLY)
/* ROUND036_DM_TRANSACTION_PHASE_EXACT_START */
#define SWAPZ_ROUND036_SOURCE_MAPPED_AUTHENTICATED 0U

enum swapz_round036_dm_mock_phase {
	SWAPZ_ROUND036_EMPTY = 0,
	SWAPZ_ROUND036_PREPARED,
	SWAPZ_ROUND036_FAKE_WRITE_IN_FLIGHT,
	SWAPZ_ROUND036_FAKE_READ_VERIFIED,
	SWAPZ_ROUND036_SIMULATED_PUBLISHED,
	SWAPZ_ROUND036_ABORTED
};

/* All pointers are private, disjoint, caller-owned and lifetime-pinned. */
struct swapz_round036_dm_mock_ledger {
	enum swapz_round036_dm_mock_phase phase;
	struct swapz_round032_dm_owned_view_v1 source;
	struct swapz_map previous_map;
	swapz_u64 callback_cookie;
	swapz_u64 previous_sidecar_owner;
	swapz_u64 dm_generation;
	swapz_u64 gc_epoch;
	swapz_u32 logical_page;
	swapz_u32 fake_start_block;
	swapz_u32 fake_extent_sequence;
	swapz_u32 previous_gc_destination;
	swapz_u32 previous_gc_victim;
	swapz_u32 extent_bytes;
	swapz_u32 payload_offset;
	swapz_u8 hypothetical_ack_count;
	swapz_u8 *private_compressed;
	swapz_u8 *private_stage;
	swapz_u8 *private_verified;
};

struct swapz_round036_dm_mock_publication {
	swapz_u64 source_swap_entry;
	swapz_u64 source_epoch;
	swapz_u64 stored_identity;
	swapz_u64 owner_cookie;
	swapz_u64 dm_generation;
	swapz_u32 fake_start_block;
	swapz_u32 fake_extent_sequence;
	swapz_u8 hypothetical_ack_count;
};

static __used noinline void swapz_round036_dm_mock_retire(
		struct swapz_round036_dm_mock_ledger *ledger)
{
	if (!ledger)
		return;
	/* Caller holds ordered_owner and retains these buffers until all
	 * fake callbacks have quiesced. Retire is idempotent for late replay.
	 */
	if (ledger->private_compressed)
		memzero_explicit(ledger->private_compressed, SWAPZ_MAX_COMPRESSED);
	if (ledger->private_stage)
		memzero_explicit(ledger->private_stage, ledger->extent_bytes);
	if (ledger->private_verified)
		memzero_explicit(ledger->private_verified, SWAPZ_BLOCK_BYTES);
	memzero_explicit(&ledger->source, sizeof(ledger->source));
	memzero_explicit(&ledger->previous_map, sizeof(ledger->previous_map));
	ledger->private_compressed = NULL;
	ledger->private_stage = NULL;
	ledger->private_verified = NULL;
	ledger->extent_bytes = 0;
	ledger->phase = SWAPZ_ROUND036_ABORTED;
}

static __used noinline int swapz_round036_dm_mock_prepare(
		struct swapz_dm *ctx, const struct bio *source_bio,
		const struct swapz_round031_dm_sidecar *sidecar,
		const struct swapz_zswap_admission_transaction *transaction,
		swapz_u64 expected_source_swap_entry,
		swapz_u64 expected_previous_sidecar_owner,
		swapz_u64 callback_cookie, swapz_u32 fake_start_block,
		swapz_u32 fake_extent_sequence,
		struct swapz_round036_dm_mock_ledger *ledger,
		swapz_u8 *private_compressed, swapz_u8 *provider_scratch,
		swapz_u8 *private_stage, swapz_u8 *private_verified)
{
	struct swapz_round032_dm_owned_view_v1 view = {};
	swp_entry_t source_entry;
	const struct swapz_map *prior;
	const struct swapz_round031_dm_sidecar_slot *prior_slot;
	swapz_u32 logical_page, capacity, compressed_length;
	sector_t source_sector;
	int error = -ESTALE;

	if (!ctx || !source_bio || !sidecar || !transaction || !ledger ||
	    !private_compressed || !provider_scratch || !private_stage ||
	    !private_verified || !expected_source_swap_entry ||
	    !callback_cookie || !fake_extent_sequence)
		return -EINVAL;
	lockdep_assert_held(&ctx->ordered_owner);
	if ((ledger->phase != SWAPZ_ROUND036_EMPTY &&
	     ledger->phase != SWAPZ_ROUND036_ABORTED) ||
	    ledger->callback_cookie == callback_cookie)
		return -ESTALE;
	if (swapz_zswap_import_ranges_overlap(
		    private_compressed, SWAPZ_MAX_COMPRESSED,
		    provider_scratch, SWAPZ_MAX_COMPRESSED) ||
	    swapz_zswap_import_ranges_overlap(
		    private_compressed, SWAPZ_MAX_COMPRESSED,
		    private_stage, transaction->physical_extent_bytes) ||
	    swapz_zswap_import_ranges_overlap(
		    private_stage, transaction->physical_extent_bytes,
		    private_verified, SWAPZ_BLOCK_BYTES) ||
	    swapz_zswap_import_ranges_overlap(
		    private_compressed, SWAPZ_MAX_COMPRESSED,
		    private_verified, SWAPZ_BLOCK_BYTES) ||
	    swapz_zswap_import_ranges_overlap(
		    provider_scratch, SWAPZ_MAX_COMPRESSED,
		    private_stage, transaction->physical_extent_bytes) ||
	    swapz_zswap_import_ranges_overlap(
		    provider_scratch, SWAPZ_MAX_COMPRESSED,
		    private_verified, SWAPZ_BLOCK_BYTES))
		return -EINVAL;
	capacity = transaction->physical_extent_bytes;
	logical_page = (swapz_u32)transaction->record.logical_page;
	if ((capacity != SWAPZ_BLOCK_BYTES &&
	     capacity != 2U * SWAPZ_BLOCK_BYTES &&
	     capacity != 4U * SWAPZ_BLOCK_BYTES) ||
	    transaction->record.logical_page != logical_page ||
	    !logical_page || !ctx->target ||
	    !ctx->authority.maps || ctx->authority.maps != ctx->maps ||
	    logical_page >= ctx->authority.logical_pages ||
	    !sidecar->slots || sidecar->closed ||
	    sidecar->capacity != ctx->authority.logical_pages ||
	    !ctx->accepting || smp_load_acquire(&ctx->failed) ||
	    ctx->gc_recovery.active || ctx->authority.gc_allocation ||
	    ctx->authority.batch_pending || ctx->authority.batch_replaying ||
	    ctx->authority.in_flight ||
	    transaction->phase != SWAPZ_ZSWAP_ADMISSION_PREPARED ||
	    transaction->teardown_started || transaction->upper_write_ack_count ||
	    transaction->owned_compressed_bytes != private_compressed ||
	    transaction->payload_capacity < SWAPZ_MAX_COMPRESSED ||
	    !transaction->record.generation || !transaction->record.gc_epoch ||
	    !transaction->record.store_generation ||
	    !transaction->record.stored_entry_identity ||
	    fake_start_block < 1U ||
	    fake_start_block >= ctx->authority.physical_blocks ||
	    capacity / SWAPZ_BLOCK_BYTES >
		    ctx->authority.physical_blocks - fake_start_block ||
	    swapz_zswap_admission_try_live(NULL) != -EOPNOTSUPP)
		goto clear_scratch;
	if (bio_op(source_bio) != REQ_OP_WRITE ||
	    !(source_bio->bi_opf & REQ_SWAP) ||
	    (source_bio->bi_opf & REQ_PREFLUSH) ||
	    source_bio->bi_swap_origin !=
		    SWAP_BIO_ORIGIN_ZSWAP_STORED_WRITEBACK ||
	    source_bio->bi_iter.bi_size != SWAPZ_BLOCK_BYTES ||
	    source_bio->bi_iter.bi_idx || source_bio->bi_iter.bi_offset ||
	    source_bio->bi_vcnt || !source_bio->bi_io_vec ||
	    !source_bio->bi_bdev ||
	    !bio_iter_iovec(source_bio, source_bio->bi_iter).bv_page ||
	    bio_iter_iovec(source_bio, source_bio->bi_iter).bv_offset ||
	    bio_iter_iovec(source_bio, source_bio->bi_iter).bv_len !=
		    SWAPZ_BLOCK_BYTES)
		goto clear_scratch;
	source_sector = source_bio->bi_iter.bi_sector;
	if (source_sector % SWAPZ_SECTORS ||
	    source_sector >= ctx->target->len ||
	    SWAPZ_SECTORS > ctx->target->len - source_sector ||
	    source_sector / SWAPZ_SECTORS != logical_page)
		goto clear_scratch;
	source_entry.val = expected_source_swap_entry;
	if (swp_type(source_entry) >= MAX_SWAPFILES ||
	    !swp_offset(source_entry) ||
	    swp_entry(swp_type(source_entry), swp_offset(source_entry)).val !=
		    source_entry.val)
		goto clear_scratch;
	prior = &ctx->authority.maps[logical_page];
	prior_slot = &sidecar->slots[logical_page];
	if (prior_slot->readers ||
	    prior_slot->owner_token != expected_previous_sidecar_owner ||
	    prior->generation == ~(swapz_u32)0 ||
	    transaction->record.generation != prior->generation + 1U)
		goto clear_scratch;
	error = swapz_round033_dm_copy_original_bio_v1_for_link(
		source_bio, &view, private_compressed, SWAPZ_MAX_COMPRESSED,
		provider_scratch, SWAPZ_MAX_COMPRESSED);
	if (error)
		goto clear_scratch;
	compressed_length = transaction->record.compressed_length;
	if (view.source_swap_entry != expected_source_swap_entry ||
	    view.source_slot_epoch != transaction->record.store_generation ||
	    view.stored_entry_identity !=
		    transaction->record.stored_entry_identity ||
	    view.compressed_length != compressed_length ||
	    view.compressed_crc32c != transaction->record.compressed_crc32c ||
	    view.decoded_length != SWAPZ_BLOCK_BYTES ||
	    view.representation_version != SWAPZ_ZSWAP_IMPORT_VERSION ||
	    view.codec != SWAPZ_ZSWAP_IMPORT_LZ4_CODEC ||
	    memcmp(view.original_sha256, transaction->record.original_sha256,
		   sizeof(view.original_sha256))) {
		error = -ESTALE;
		goto clear_scratch;
	}
	error = swapz_round028_dm_stage_owned_payload(
		transaction, private_compressed, SWAPZ_MAX_COMPRESSED,
		private_stage, capacity);
	if (error)
		goto clear_scratch;
	/* No externally visible result or sidecar/map mutation until every
	 * source check and real source C payload staging operation succeeds.
	 */
	ledger->source = view;
	ledger->previous_map = *prior;
	ledger->callback_cookie = callback_cookie;
	ledger->previous_sidecar_owner = expected_previous_sidecar_owner;
	ledger->dm_generation = transaction->record.generation;
	ledger->gc_epoch = transaction->record.gc_epoch;
	ledger->logical_page = logical_page;
	ledger->fake_start_block = fake_start_block;
	ledger->fake_extent_sequence = fake_extent_sequence;
	ledger->previous_gc_destination = ctx->authority.gc_destination;
	ledger->previous_gc_victim = ctx->authority.gc_forbidden_victim;
	ledger->extent_bytes = capacity;
	ledger->payload_offset = transaction->compressed_payload_offset;
	ledger->hypothetical_ack_count = 0;
	ledger->private_compressed = private_compressed;
	ledger->private_stage = private_stage;
	ledger->private_verified = private_verified;
	ledger->phase = SWAPZ_ROUND036_PREPARED;
	memzero_explicit(provider_scratch, SWAPZ_MAX_COMPRESSED);
	return 0;

clear_scratch:
	memzero_explicit(private_compressed, SWAPZ_MAX_COMPRESSED);
	memzero_explicit(provider_scratch, SWAPZ_MAX_COMPRESSED);
	return error;
}

/* Nonblocking fake submit: the caller releases ordered_owner before a
 * hypothetical async wait. The callback receives an incarnation cookie.
 */
static __used noinline int swapz_round036_dm_mock_submit(
		struct swapz_dm *ctx,
		struct swapz_round036_dm_mock_ledger *ledger,
		swapz_u64 callback_cookie)
{
	if (!ctx || !ledger)
		return -EINVAL;
	lockdep_assert_held(&ctx->ordered_owner);
	if (ledger->phase != SWAPZ_ROUND036_PREPARED ||
	    ledger->callback_cookie != callback_cookie)
		return -ESTALE;
	ledger->phase = SWAPZ_ROUND036_FAKE_WRITE_IN_FLIGHT;
	return 0;
}

/* Fake callback supplies a privately copied post-header lower READ image,
 * not a real durable I/O completion. No map/ACK is called from this callback.
 */
static __used noinline int swapz_round036_dm_mock_complete(
		struct swapz_dm *ctx,
		struct swapz_round036_dm_mock_ledger *ledger,
		swapz_u64 callback_cookie, int fake_lower_error,
		swapz_u32 fake_written_bytes,
		const swapz_u8 *fake_lower_readback,
		swapz_u32 readback_capacity, swapz_u8 *decode_scratch)
{
	swapz_u8 calculated_sha256[32];
	swapz_u32 index, payload_end;
	int decoded_length;
	int error = -EIO;

	if (!ctx || !ledger || !fake_lower_readback || !decode_scratch)
		return -EINVAL;
	lockdep_assert_held(&ctx->ordered_owner);
	if (ledger->callback_cookie != callback_cookie ||
	    ledger->phase != SWAPZ_ROUND036_FAKE_WRITE_IN_FLIGHT ||
	    ledger->hypothetical_ack_count)
		return -ESTALE;
	if (fake_lower_error || fake_written_bytes != ledger->extent_bytes ||
	    readback_capacity < ledger->extent_bytes)
		goto reject;
	if (swapz_zswap_import_ranges_overlap(
		    fake_lower_readback, ledger->extent_bytes,
		    decode_scratch, SWAPZ_BLOCK_BYTES) ||
	    swapz_zswap_import_ranges_overlap(
		    fake_lower_readback, ledger->extent_bytes,
		    ledger->private_verified, SWAPZ_BLOCK_BYTES) ||
	    swapz_zswap_import_ranges_overlap(
		    decode_scratch, SWAPZ_BLOCK_BYTES,
		    ledger->private_verified, SWAPZ_BLOCK_BYTES)) {
		error = -EINVAL;
		goto reject;
	}
	if (memcmp(fake_lower_readback, ledger->private_stage,
		   ledger->extent_bytes)) {
		error = -EBADMSG;
		goto reject;
	}
	payload_end = ledger->payload_offset + ledger->source.compressed_length;
	if (payload_end > ledger->extent_bytes) {
		error = -EMSGSIZE;
		goto reject;
	}
	for (index = 0; index < ledger->extent_bytes; ++index)
		if ((index < ledger->payload_offset || index >= payload_end) &&
		    fake_lower_readback[index]) {
			error = -EBADMSG;
			goto reject;
		}
	if (swapz_crc32c_bytes(
		    fake_lower_readback + ledger->payload_offset,
		    ledger->source.compressed_length) !=
	    ledger->source.compressed_crc32c) {
		error = -EBADMSG;
		goto reject;
	}
	decoded_length = LZ4_decompress_safe(
		(const char *)fake_lower_readback + ledger->payload_offset,
		(char *)decode_scratch, (int)ledger->source.compressed_length,
		(int)SWAPZ_BLOCK_BYTES);
	if (decoded_length != (int)SWAPZ_BLOCK_BYTES ||
	    swapz_zswap_import_sha256(decode_scratch, calculated_sha256) ||
	    memcmp(calculated_sha256, ledger->source.original_sha256,
		   sizeof(calculated_sha256))) {
		error = -EBADMSG;
		goto reject;
	}
	memcpy(ledger->private_verified, decode_scratch, SWAPZ_BLOCK_BYTES);
	ledger->phase = SWAPZ_ROUND036_FAKE_READ_VERIFIED;
	memzero_explicit(calculated_sha256, sizeof(calculated_sha256));
	memzero_explicit(decode_scratch, SWAPZ_BLOCK_BYTES);
	return 0;

reject:
	memzero_explicit(calculated_sha256, sizeof(calculated_sha256));
	memzero_explicit(decode_scratch, SWAPZ_BLOCK_BYTES);
	swapz_round036_dm_mock_retire(ledger);
	return error;
}

/* All "current original source" fields here are MOCK witness inputs, not
 * authenticated ORIGINAL MM slot/bdev/epoch. The original DM maps and
 * sidecar are READ ONLY; publication and ACK occur only in private values.
 */
static __used noinline int swapz_round036_dm_mock_publish_once(
		struct swapz_dm *ctx,
		const struct swapz_round031_dm_sidecar *sidecar,
		struct swapz_zswap_admission_transaction *transaction,
		struct swapz_round036_dm_mock_ledger *ledger,
		swapz_u64 callback_cookie, swapz_u32 current_fake_extent_sequence,
		const struct swapz_round032_dm_owned_view_v1 *mock_current_source,
		struct swapz_round036_dm_mock_publication *publication,
		swapz_u8 *upper_output)
{
	struct swapz_zswap_admission_transaction simulated;
	struct swapz_round036_dm_mock_publication accepted = {};
	swapz_u8 verified_sha256[32];
	const struct swapz_round031_dm_sidecar_slot *slot;
	swapz_u32 logical_page;
	int error;

	if (!ctx || !sidecar || !transaction || !ledger ||
	    !mock_current_source || !publication || !upper_output)
		return -EINVAL;
	lockdep_assert_held(&ctx->ordered_owner);
	if (ledger->phase != SWAPZ_ROUND036_FAKE_READ_VERIFIED ||
	    ledger->callback_cookie != callback_cookie ||
	    !ledger->private_verified || !ledger->private_compressed ||
	    !ledger->private_stage || ledger->hypothetical_ack_count)
		return -ESTALE;
	logical_page = ledger->logical_page;
	if (!ctx->accepting || smp_load_acquire(&ctx->failed) ||
	    !ctx->authority.maps || ctx->authority.maps != ctx->maps ||
	    ctx->gc_recovery.active || ctx->authority.gc_allocation ||
	    ctx->authority.batch_pending || ctx->authority.batch_replaying ||
	    ctx->authority.in_flight || sidecar->closed || !sidecar->slots ||
	    sidecar->capacity != ctx->authority.logical_pages ||
	    logical_page >= sidecar->capacity ||
	    ctx->authority.gc_destination != ledger->previous_gc_destination ||
	    ctx->authority.gc_forbidden_victim != ledger->previous_gc_victim ||
	    current_fake_extent_sequence != ledger->fake_extent_sequence ||
	    memcmp(&ctx->authority.maps[logical_page],
		   &ledger->previous_map, sizeof(ledger->previous_map)) ||
	    transaction->phase != SWAPZ_ZSWAP_ADMISSION_PREPARED ||
	    transaction->teardown_started || transaction->upper_write_ack_count ||
	    transaction->record.logical_page != logical_page ||
	    transaction->record.generation != ledger->dm_generation ||
	    transaction->record.gc_epoch != ledger->gc_epoch ||
	    transaction->record.store_generation != ledger->source.source_slot_epoch ||
	    transaction->record.stored_entry_identity !=
		    ledger->source.stored_entry_identity ||
	    transaction->record.compressed_crc32c !=
		    ledger->source.compressed_crc32c ||
	    transaction->record.compressed_length !=
		    ledger->source.compressed_length ||
	    transaction->physical_extent_bytes != ledger->extent_bytes ||
	    transaction->compressed_payload_offset != ledger->payload_offset ||
	    transaction->owned_compressed_bytes != ledger->private_compressed ||
	    mock_current_source->source_swap_entry !=
		    ledger->source.source_swap_entry ||
	    mock_current_source->source_slot_epoch !=
		    ledger->source.source_slot_epoch ||
	    mock_current_source->stored_entry_identity !=
		    ledger->source.stored_entry_identity ||
	    mock_current_source->compressed_crc32c !=
		    ledger->source.compressed_crc32c ||
	    mock_current_source->compressed_length !=
		    ledger->source.compressed_length ||
	    mock_current_source->codec != SWAPZ_ZSWAP_IMPORT_LZ4_CODEC ||
	    mock_current_source->representation_version !=
		    SWAPZ_ZSWAP_IMPORT_VERSION ||
	    mock_current_source->decoded_length != SWAPZ_BLOCK_BYTES ||
	    memcmp(mock_current_source->original_sha256,
		   ledger->source.original_sha256, 32U) ||
	    swapz_zswap_admission_try_live(NULL) != -EOPNOTSUPP)
		goto stale;
	slot = &sidecar->slots[logical_page];
	if (slot->readers ||
	    slot->owner_token != ledger->previous_sidecar_owner)
		goto stale;
	error = swapz_zswap_import_sha256(ledger->private_verified,
					 verified_sha256);
	if (error || memcmp(verified_sha256, ledger->source.original_sha256,
			   sizeof(verified_sha256))) {
		error = -EBADMSG;
		goto reject;
	}
	/* Operate on a LOCAL copy: even a later simulated transition error
	 * cannot modify the original transaction, sidecar, map or upper bytes.
	 */
	simulated = *transaction;
	error = swapz_zswap_admission_lower_write_done(
		&simulated, 0, ledger->extent_bytes);
	if (error)
		goto reject;
	error = swapz_zswap_admission_publish_ram_mapping(
		&simulated, logical_page, ledger->dm_generation, ledger->gc_epoch);
	if (error)
		goto reject;
	error = swapz_zswap_admission_upper_write_ack(&simulated);
	if (error || simulated.upper_write_ack_count != 1U) {
		error = -ESTALE;
		goto reject;
	}
	accepted.source_swap_entry = ledger->source.source_swap_entry;
	accepted.source_epoch = ledger->source.source_slot_epoch;
	accepted.stored_identity = ledger->source.stored_entry_identity;
	accepted.owner_cookie = ledger->callback_cookie;
	accepted.dm_generation = ledger->dm_generation;
	accepted.fake_start_block = ledger->fake_start_block;
	accepted.fake_extent_sequence = ledger->fake_extent_sequence;
	accepted.hypothetical_ack_count = 1U;
	/* No fallible work after the first simulated publication. */
	simulated.owned_compressed_bytes = NULL;
	simulated.payload_capacity = 0;
	*transaction = simulated;
	*publication = accepted;
	memcpy(upper_output, ledger->private_verified, SWAPZ_BLOCK_BYTES);
	ledger->hypothetical_ack_count = 1U;
	swapz_round036_dm_mock_retire(ledger);
	ledger->phase = SWAPZ_ROUND036_SIMULATED_PUBLISHED;
	memzero_explicit(verified_sha256, sizeof(verified_sha256));
	return 0;

stale:
	error = -ESTALE;
reject:
	memzero_explicit(verified_sha256, sizeof(verified_sha256));
	swapz_round036_dm_mock_retire(ledger);
	return error;
}
/* ROUND036_DM_TRANSACTION_PHASE_EXACT_END */

#if defined(SWAPZ_ROUND037_DM_ASYNC_LOWER_LIFETIME_TEST)
/* ROUND037_DM_ASYNC_LOWER_EXACT_START */
#define SWAPZ_ROUND037_SOURCE_MAPPED_AUTHENTICATED 0U

enum swapz_round037_dm_async_phase {
	SWAPZ_ROUND037_EMPTY = 0,
	SWAPZ_ROUND037_PREPARING,
	SWAPZ_ROUND037_PREPARED,
	SWAPZ_ROUND037_FAKE_WRITE_IN_FLIGHT,
	SWAPZ_ROUND037_LOWER_COMPLETION_OK,
	SWAPZ_ROUND037_LOWER_COMPLETION_ERROR,
	SWAPZ_ROUND037_REVALIDATING,
	SWAPZ_ROUND037_REVALIDATED,
	SWAPZ_ROUND037_MOCK_MAP_PUBLISHED,
	SWAPZ_ROUND037_MOCK_ACKED,
	SWAPZ_ROUND037_CANCELLED,
	SWAPZ_ROUND037_EXPIRED
};

/*
 * CI-ONLY mailbox, allocated and owned by the caller outside the target.
 * Its allocation MUST outlive the last callback reference; no callback
 * references a source BIO, zpool object, dm_target or swapz_dm. The single
 * outstanding fake callback carries only (mailbox, incarnation ticket).
 *
 * Lock order: ordered_owner -> callback_lock, NEVER the reverse. The callback
 * takes ONLY callback_lock, including after ctx teardown. No lock is held
 * across fake lower I/O. The ordered owner serializes prepare, cancellation,
 * map/GC/sidecar revalidation and hypothetical publication. The callback
 * lock fences cancellation, receipt and reuse; it is NOT source-MM authority.
 * This is intentionally not a production workqueue/bio completion hook.
 */
struct swapz_round037_dm_async_mailbox {
	spinlock_t callback_lock;
	enum swapz_round037_dm_async_phase phase;
	swapz_u64 incarnation_ticket;
	swapz_u64 cancellation_epoch;
	swapz_u32 callback_references;
	bool initialized;
	struct swapz_round036_dm_mock_ledger ledger;
	struct swapz_zswap_admission_transaction private_transaction;
	swapz_u8 owned_compressed[SWAPZ_MAX_COMPRESSED];
	swapz_u8 provider_scratch[SWAPZ_MAX_COMPRESSED];
	swapz_u8 staged_extent[4U * SWAPZ_BLOCK_BYTES];
	swapz_u8 fake_lower_image[4U * SWAPZ_BLOCK_BYTES];
	swapz_u8 decoded_original[SWAPZ_BLOCK_BYTES];
	swapz_u8 decode_scratch[SWAPZ_BLOCK_BYTES];
};

static __used noinline void swapz_round037_dm_async_initialize(
		struct swapz_round037_dm_async_mailbox *mailbox)
{
	if (!mailbox)
		return;
	memset(mailbox, 0, sizeof(*mailbox));
	spin_lock_init(&mailbox->callback_lock);
	mailbox->initialized = true;
}

/* Called only with ordered_owner. Caller retains the mailbox allocation. */
static __used noinline void swapz_round037_dm_async_scrub(
		struct swapz_round037_dm_async_mailbox *mailbox)
{
	swapz_round036_dm_mock_retire(&mailbox->ledger);
	memzero_explicit(mailbox->owned_compressed,
			 sizeof(mailbox->owned_compressed));
	memzero_explicit(mailbox->provider_scratch,
			 sizeof(mailbox->provider_scratch));
	memzero_explicit(mailbox->staged_extent,
			 sizeof(mailbox->staged_extent));
	memzero_explicit(mailbox->fake_lower_image,
			 sizeof(mailbox->fake_lower_image));
	memzero_explicit(mailbox->decoded_original,
			 sizeof(mailbox->decoded_original));
	memzero_explicit(mailbox->decode_scratch,
			 sizeof(mailbox->decode_scratch));
	memzero_explicit(&mailbox->private_transaction,
			 sizeof(mailbox->private_transaction));
}

/*
 * All original source pointers are consumed here under ordered_owner; only
 * owned copied bytes, immutable scalar witnesses and a private transaction
 * cross the handoff. The caller transaction is NEVER modified.
 */
static __used noinline int swapz_round037_dm_async_prepare(
		struct swapz_dm *ctx, const struct bio *source_bio,
		const struct swapz_round031_dm_sidecar *sidecar,
		const struct swapz_zswap_admission_transaction *transaction,
		swapz_u64 expected_source_swap_entry,
		swapz_u64 expected_previous_sidecar_owner,
		swapz_u64 incarnation_ticket, swapz_u32 fake_start_block,
		swapz_u32 fake_extent_sequence,
		struct swapz_round037_dm_async_mailbox *mailbox)
{
	unsigned long flags;
	int error;

	if (!ctx || !source_bio || !sidecar || !transaction || !mailbox ||
	    !mailbox->initialized || !incarnation_ticket)
		return -EINVAL;
	lockdep_assert_held(&ctx->ordered_owner);
	spin_lock_irqsave(&mailbox->callback_lock, flags);
	if (mailbox->callback_references ||
	    incarnation_ticket <= mailbox->incarnation_ticket ||
	    (mailbox->phase != SWAPZ_ROUND037_EMPTY &&
	     mailbox->phase != SWAPZ_ROUND037_CANCELLED &&
	     mailbox->phase != SWAPZ_ROUND037_EXPIRED &&
	     mailbox->phase != SWAPZ_ROUND037_MOCK_ACKED)) {
		spin_unlock_irqrestore(&mailbox->callback_lock, flags);
		return -EBUSY;
	}
	mailbox->phase = SWAPZ_ROUND037_PREPARING;
	mailbox->incarnation_ticket = incarnation_ticket;
	spin_unlock_irqrestore(&mailbox->callback_lock, flags);
	swapz_round037_dm_async_scrub(mailbox);
	mailbox->private_transaction = *transaction;
	mailbox->private_transaction.owned_compressed_bytes =
		mailbox->owned_compressed;
	mailbox->private_transaction.payload_capacity = SWAPZ_MAX_COMPRESSED;
	error = swapz_round036_dm_mock_prepare(
		ctx, source_bio, sidecar, &mailbox->private_transaction,
		expected_source_swap_entry, expected_previous_sidecar_owner,
		incarnation_ticket, fake_start_block, fake_extent_sequence,
		&mailbox->ledger, mailbox->owned_compressed,
		mailbox->provider_scratch, mailbox->staged_extent,
		mailbox->decoded_original);
	if (error)
		swapz_round037_dm_async_scrub(mailbox);
	spin_lock_irqsave(&mailbox->callback_lock, flags);
	mailbox->phase = error ? SWAPZ_ROUND037_EXPIRED :
				 SWAPZ_ROUND037_PREPARED;
	spin_unlock_irqrestore(&mailbox->callback_lock, flags);
	return error;
}

/* The preparer drops ordered_owner after this transition, before the
 * independently scheduled fake lower WRITE callback is invoked.
 */
static __used noinline int swapz_round037_dm_async_submit(
		struct swapz_dm *ctx,
		struct swapz_round037_dm_async_mailbox *mailbox,
		swapz_u64 incarnation_ticket)
{
	unsigned long flags;
	int error;

	if (!ctx || !mailbox || !mailbox->initialized)
		return -EINVAL;
	lockdep_assert_held(&ctx->ordered_owner);
	spin_lock_irqsave(&mailbox->callback_lock, flags);
	if (mailbox->phase != SWAPZ_ROUND037_PREPARED ||
	    mailbox->incarnation_ticket != incarnation_ticket ||
	    mailbox->callback_references) {
		spin_unlock_irqrestore(&mailbox->callback_lock, flags);
		return -ESTALE;
	}
	error = swapz_round036_dm_mock_submit(
		ctx, &mailbox->ledger, incarnation_ticket);
	if (!error) {
		mailbox->callback_references = 1U;
		mailbox->phase = SWAPZ_ROUND037_FAKE_WRITE_IN_FLIGHT;
	}
	spin_unlock_irqrestore(&mailbox->callback_lock, flags);
	return error;
}

/*
 * Fake asynchronous completion: NO ctx, source BIO, sidecar, map or upper BIO
 * argument and NO target dereference. Single bounded copy from a test-only
 * fake lower image; a split/short/error callback cannot be accepted as a
 * complete 4/8/16KiB extent. The mailbox persists until the callback drops
 * its one owned reference, including after cancellation or target teardown.
 */
static __used noinline int swapz_round037_dm_async_fake_callback(
		struct swapz_round037_dm_async_mailbox *mailbox,
		swapz_u64 incarnation_ticket, int lower_error,
		swapz_u32 completed_bytes, const swapz_u8 *fake_lower_image,
		swapz_u32 image_capacity)
{
	unsigned long flags;
	swapz_u32 extent_bytes;
	int error = 0;

	if (!mailbox || !mailbox->initialized)
		return -EINVAL;
	spin_lock_irqsave(&mailbox->callback_lock, flags);
	if (mailbox->incarnation_ticket != incarnation_ticket ||
	    !mailbox->callback_references) {
		error = -ESTALE;
		goto unlock;
	}
	mailbox->callback_references = 0U;
	if (mailbox->phase == SWAPZ_ROUND037_CANCELLED) {
		mailbox->phase = SWAPZ_ROUND037_EXPIRED;
		error = -ESTALE;
		goto unlock;
	}
	if (mailbox->phase != SWAPZ_ROUND037_FAKE_WRITE_IN_FLIGHT) {
		error = -ESTALE;
		goto unlock;
	}
	extent_bytes = mailbox->ledger.extent_bytes;
	if (lower_error || !fake_lower_image ||
	    completed_bytes != extent_bytes || image_capacity < extent_bytes) {
		mailbox->phase = SWAPZ_ROUND037_LOWER_COMPLETION_ERROR;
		error = -EIO; /* positive fake lower status must also fail closed */
		goto unlock;
	}
	memcpy(mailbox->fake_lower_image, fake_lower_image, extent_bytes);
	mailbox->phase = SWAPZ_ROUND037_LOWER_COMPLETION_OK;
unlock:
	spin_unlock_irqrestore(&mailbox->callback_lock, flags);
	return error;
}

/*
 * Called under ordered_owner, after callback delivery. Round036's EXACT real
 * DM C validates post-header padding, CRC32C, dictionary-free LZ4 4096,
 * STORE SHA and revalidates map/GC/sidecar/source witnesses. It publishes and
 * ACKs ONLY a private transaction and caller-provided mock values.
 */
static __used noinline int swapz_round037_dm_async_finish(
		struct swapz_dm *ctx,
		const struct swapz_round031_dm_sidecar *sidecar,
		swapz_u64 incarnation_ticket,
		swapz_u32 current_fake_extent_sequence,
		const struct swapz_round032_dm_owned_view_v1 *mock_current_source,
		struct swapz_round036_dm_mock_publication *mock_publication,
		swapz_u8 *upper_output,
		struct swapz_round037_dm_async_mailbox *mailbox)
{
	unsigned long flags;
	int error;

	if (!ctx || !sidecar || !mock_current_source || !mock_publication ||
	    !upper_output || !mailbox || !mailbox->initialized)
		return -EINVAL;
	lockdep_assert_held(&ctx->ordered_owner);
	spin_lock_irqsave(&mailbox->callback_lock, flags);
	if (mailbox->incarnation_ticket != incarnation_ticket ||
	    mailbox->callback_references ||
	    (mailbox->phase != SWAPZ_ROUND037_LOWER_COMPLETION_OK &&
	     mailbox->phase != SWAPZ_ROUND037_LOWER_COMPLETION_ERROR)) {
		spin_unlock_irqrestore(&mailbox->callback_lock, flags);
		return -ESTALE;
	}
	if (mailbox->phase == SWAPZ_ROUND037_LOWER_COMPLETION_ERROR) {
		mailbox->phase = SWAPZ_ROUND037_EXPIRED;
		spin_unlock_irqrestore(&mailbox->callback_lock, flags);
		swapz_round037_dm_async_scrub(mailbox);
		return -EIO;
	}
	mailbox->phase = SWAPZ_ROUND037_REVALIDATING;
	spin_unlock_irqrestore(&mailbox->callback_lock, flags);
	error = swapz_round036_dm_mock_complete(
		ctx, &mailbox->ledger, incarnation_ticket, 0,
		mailbox->ledger.extent_bytes, mailbox->fake_lower_image,
		mailbox->ledger.extent_bytes, mailbox->decode_scratch);
	if (!error) {
		spin_lock_irqsave(&mailbox->callback_lock, flags);
		mailbox->phase = SWAPZ_ROUND037_REVALIDATED;
		spin_unlock_irqrestore(&mailbox->callback_lock, flags);
		error = swapz_round036_dm_mock_publish_once(
			ctx, sidecar, &mailbox->private_transaction,
			&mailbox->ledger, incarnation_ticket,
			current_fake_extent_sequence, mock_current_source,
			mock_publication, upper_output);
	}
	/* ordered_owner prevents teardown/cancel between the revalidation
	 * and the inseparable private mock publication/hypothetical ACK.
	 */
	spin_lock_irqsave(&mailbox->callback_lock, flags);
	if (!error)
		mailbox->phase = SWAPZ_ROUND037_MOCK_MAP_PUBLISHED;
	mailbox->phase = error ? SWAPZ_ROUND037_EXPIRED :
				 SWAPZ_ROUND037_MOCK_ACKED;
	spin_unlock_irqrestore(&mailbox->callback_lock, flags);
	swapz_round037_dm_async_scrub(mailbox);
	return error;
}

/* Cancellation must run while ctx is STILL alive and ordered_owner held.
 * After it returns, a callback may run without ANY ctx pointer. Cancellation
 * retains the outstanding reference/ticket as a tombstone until that callback
 * drains; rearm cannot reuse the mailbox while the reference exists.
 */
static __used noinline int swapz_round037_dm_async_cancel(
		struct swapz_dm *ctx,
		struct swapz_round037_dm_async_mailbox *mailbox,
		swapz_u64 incarnation_ticket)
{
	unsigned long flags;

	if (!ctx || !mailbox || !mailbox->initialized)
		return -EINVAL;
	lockdep_assert_held(&ctx->ordered_owner);
	spin_lock_irqsave(&mailbox->callback_lock, flags);
	if (mailbox->incarnation_ticket != incarnation_ticket ||
	    mailbox->phase == SWAPZ_ROUND037_MOCK_ACKED ||
	    mailbox->phase == SWAPZ_ROUND037_EXPIRED ||
	    mailbox->phase == SWAPZ_ROUND037_CANCELLED ||
	    mailbox->phase == SWAPZ_ROUND037_EMPTY) {
		spin_unlock_irqrestore(&mailbox->callback_lock, flags);
		return -ESTALE;
	}
	mailbox->cancellation_epoch++;
	mailbox->phase = SWAPZ_ROUND037_CANCELLED;
	spin_unlock_irqrestore(&mailbox->callback_lock, flags);
	swapz_round037_dm_async_scrub(mailbox);
	return 0;
}
/* ROUND037_DM_ASYNC_LOWER_EXACT_END */

#if defined(SWAPZ_ROUND038_DM_ASYNC_READ_GC_TEST)
/* ROUND038_DM_ASYNC_READ_GC_EXACT_START */
#define SWAPZ_ROUND038_SOURCE_MAPPED_AUTHENTICATED 0U

enum swapz_round038_dm_read_phase {
	SWAPZ_ROUND038_READ_EMPTY = 0,
	SWAPZ_ROUND038_READ_PREPARED,
	SWAPZ_ROUND038_FAKE_LOWER_READ_IN_FLIGHT,
	SWAPZ_ROUND038_FAKE_READ_OK,
	SWAPZ_ROUND038_FAKE_READ_ERROR,
	SWAPZ_ROUND038_GC_OWNER_REVALIDATING,
	SWAPZ_ROUND038_GC_OWNER_REVALIDATED,
	SWAPZ_ROUND038_ORIGINAL_4096_HASH_VERIFIED,
	SWAPZ_ROUND038_MOCK_READ_BUFFER_PUBLISHED,
	SWAPZ_ROUND038_READ_CANCELLED,
	SWAPZ_ROUND038_READ_EXPIRED
};

/*
 * All witnesses are copied while the actual DM ordered_owner is held.
 * target_identity is an integer-only identity; it is NEVER dereferenced.
 * Original source identity includes the ENTIRE swp_entry_t.val, STORE ID,
 * allocator incarnation and independently supplied STORE plaintext SHA.
 * This is a MOCK write-publication record, not original MM authority.
 */
struct swapz_round038_dm_read_record {
	struct swapz_round032_dm_owned_view_v1 source;
	struct swapz_map prior_map;
	swapz_u64 write_ticket;
	swapz_u64 dm_generation;
	swapz_u64 gc_epoch;
	swapz_u64 previous_sidecar_owner;
	unsigned long target_identity;
	sector_t target_length;
	swapz_u32 logical_page;
	swapz_u32 fake_start_block;
	swapz_u32 fake_extent_sequence;
	swapz_u32 previous_gc_destination;
	swapz_u32 previous_gc_victim;
	swapz_u32 extent_bytes;
	swapz_u32 payload_offset;
};

/*
 * Only the caller may free this mailbox, AFTER its sole fake callback ref
 * has drained. ordered_owner -> callback_lock, never the reverse.
 * Prepare, submit, finish and cancel require ordered_owner; callback takes
 * ONLY callback_lock, never a ctx, target, BIO, zpool, map or sidecar ptr.
 * No lock is held across the separately scheduled fake I/O (the callback
 * only copies bounded fake lower bytes under callback_lock) or LZ4/SHA.
 * Cancellation scrubs buffers, but preserves the outstanding ref tombstone.
 */
struct swapz_round038_dm_read_mailbox {
	spinlock_t callback_lock;
	enum swapz_round038_dm_read_phase phase;
	swapz_u64 ticket;
	swapz_u64 cancellation_epoch;
	swapz_u32 callback_references;
	bool initialized;
	struct swapz_round038_dm_read_record record;
	swapz_u8 fake_lower_image[4U * SWAPZ_BLOCK_BYTES];
	swapz_u8 decoded_original[SWAPZ_BLOCK_BYTES];
	swapz_u8 verified_original[SWAPZ_BLOCK_BYTES];
};

static __used noinline void swapz_round038_dm_read_initialize(
		struct swapz_round038_dm_read_mailbox *mailbox)
{
	if (!mailbox)
		return;
	memset(mailbox, 0, sizeof(*mailbox));
	spin_lock_init(&mailbox->callback_lock);
	mailbox->initialized = true;
}

/* Caller owns ordered_owner and mailbox; callbacks have drained or see a
 * cancellation tombstone before this private-data scrub.
 */
static __used noinline void swapz_round038_dm_read_scrub(
		struct swapz_round038_dm_read_mailbox *mailbox)
{
	memzero_explicit(mailbox->fake_lower_image,
			 sizeof(mailbox->fake_lower_image));
	memzero_explicit(mailbox->decoded_original,
			 sizeof(mailbox->decoded_original));
	memzero_explicit(mailbox->verified_original,
			 sizeof(mailbox->verified_original));
	memzero_explicit(&mailbox->record, sizeof(mailbox->record));
}

/*
 * Capture original v1 bytes and the Round036 owner/GC/extent/target witness
 * from the ALREADY PREPARED real product source write fixture, before its
 * private ledger retires on a hypothetical ACK. No borrowed pointers escape.
 */
static __used noinline int swapz_round038_dm_read_snapshot_write(
		struct swapz_dm *ctx,
		const struct swapz_round036_dm_mock_ledger *write_ledger,
		struct swapz_round038_dm_read_record *destination)
{
	struct swapz_round038_dm_read_record snapshot = {};

	if (!ctx || !write_ledger || !destination)
		return -EINVAL;
	lockdep_assert_held(&ctx->ordered_owner);
	if (!ctx->target || !ctx->authority.maps ||
	    write_ledger->phase != SWAPZ_ROUND036_PREPARED ||
	    !write_ledger->private_stage ||
	    !write_ledger->source.source_swap_entry ||
	    !write_ledger->source.source_slot_epoch ||
	    !write_ledger->source.stored_entry_identity)
		return -ESTALE;
	snapshot.source = write_ledger->source;
	snapshot.prior_map = write_ledger->previous_map;
	snapshot.write_ticket = write_ledger->callback_cookie;
	snapshot.dm_generation = write_ledger->dm_generation;
	snapshot.gc_epoch = write_ledger->gc_epoch;
	snapshot.previous_sidecar_owner =
		write_ledger->previous_sidecar_owner;
	snapshot.target_identity = (unsigned long)ctx->target;
	snapshot.target_length = ctx->target->len;
	snapshot.logical_page = write_ledger->logical_page;
	snapshot.fake_start_block = write_ledger->fake_start_block;
	snapshot.fake_extent_sequence = write_ledger->fake_extent_sequence;
	snapshot.previous_gc_destination =
		write_ledger->previous_gc_destination;
	snapshot.previous_gc_victim =
		write_ledger->previous_gc_victim;
	snapshot.extent_bytes = write_ledger->extent_bytes;
	snapshot.payload_offset = write_ledger->payload_offset;
	*destination = snapshot;
	return 0;
}

/*
 * Recheck actual (currently owned) DM maps and mock original-MM witnesses
 * at PREPARE, SUBMIT, and twice at FINISH. The previous map can be empty:
 * Round037 published ONLY a mock private map, never the real current map.
 * Any GC relocation/reuse requires new provenance and a NEW read operation.
 */
static __used noinline int swapz_round038_dm_read_revalidate(
		struct swapz_dm *ctx,
		const struct swapz_round031_dm_sidecar *sidecar,
		const struct swapz_round036_dm_mock_publication *publication,
		const struct swapz_round032_dm_owned_view_v1 *current_source,
		const struct swapz_round038_dm_read_record *record,
		swapz_u32 current_extent_sequence)
{
	const struct swapz_round031_dm_sidecar_slot *slot;
	swapz_u32 logical_page;

	if (!ctx || !sidecar || !publication || !current_source || !record)
		return -EINVAL;
	lockdep_assert_held(&ctx->ordered_owner);
	logical_page = record->logical_page;
	if (!ctx->accepting || smp_load_acquire(&ctx->failed) ||
	    !ctx->target ||
	    (unsigned long)ctx->target != record->target_identity ||
	    ctx->target->len != record->target_length ||
	    !ctx->authority.maps || ctx->authority.maps != ctx->maps ||
	    logical_page == 0U ||
	    logical_page >= ctx->authority.logical_pages ||
	    !sidecar->slots || sidecar->closed ||
	    sidecar->capacity != ctx->authority.logical_pages ||
	    ctx->gc_recovery.active || ctx->authority.gc_allocation ||
	    ctx->authority.batch_pending || ctx->authority.batch_replaying ||
	    ctx->authority.in_flight ||
	    ctx->authority.gc_destination !=
		    record->previous_gc_destination ||
	    ctx->authority.gc_forbidden_victim !=
		    record->previous_gc_victim ||
	    memcmp(&ctx->authority.maps[logical_page], &record->prior_map,
		   sizeof(record->prior_map)) ||
	    record->fake_start_block < 1U ||
	    record->fake_start_block >= ctx->authority.physical_blocks ||
	    (record->extent_bytes != SWAPZ_BLOCK_BYTES &&
	     record->extent_bytes != 2U * SWAPZ_BLOCK_BYTES &&
	     record->extent_bytes != 4U * SWAPZ_BLOCK_BYTES) ||
	    record->extent_bytes / SWAPZ_BLOCK_BYTES >
		    ctx->authority.physical_blocks - record->fake_start_block ||
	    record->source.compressed_length == 0U ||
	    record->source.compressed_length > SWAPZ_MAX_COMPRESSED ||
	    record->source.decoded_length != SWAPZ_BLOCK_BYTES ||
	    record->source.representation_version !=
		    SWAPZ_ZSWAP_IMPORT_VERSION ||
	    record->source.codec != SWAPZ_ZSWAP_IMPORT_LZ4_CODEC ||
	    record->payload_offset > record->extent_bytes ||
	    record->source.compressed_length >
		    record->extent_bytes - record->payload_offset ||
	    !record->write_ticket || !record->dm_generation ||
	    !record->gc_epoch || !record->source.source_swap_entry ||
	    !record->source.source_slot_epoch ||
	    !record->source.stored_entry_identity ||
	    current_extent_sequence != record->fake_extent_sequence ||
	    publication->owner_cookie != record->write_ticket ||
	    publication->source_swap_entry !=
		    record->source.source_swap_entry ||
	    publication->source_epoch != record->source.source_slot_epoch ||
	    publication->stored_identity !=
		    record->source.stored_entry_identity ||
	    publication->dm_generation != record->dm_generation ||
	    publication->fake_start_block != record->fake_start_block ||
	    publication->fake_extent_sequence !=
		    record->fake_extent_sequence ||
	    publication->hypothetical_ack_count != 1U ||
	    current_source->source_swap_entry !=
		    record->source.source_swap_entry ||
	    current_source->source_slot_epoch !=
		    record->source.source_slot_epoch ||
	    current_source->stored_entry_identity !=
		    record->source.stored_entry_identity ||
	    current_source->compressed_crc32c !=
		    record->source.compressed_crc32c ||
	    current_source->compressed_length !=
		    record->source.compressed_length ||
	    current_source->decoded_length != SWAPZ_BLOCK_BYTES ||
	    current_source->representation_version !=
		    SWAPZ_ZSWAP_IMPORT_VERSION ||
	    current_source->codec != SWAPZ_ZSWAP_IMPORT_LZ4_CODEC ||
	    memcmp(current_source->original_sha256,
		   record->source.original_sha256,
		   sizeof(record->source.original_sha256)) ||
	    swapz_zswap_admission_try_live(NULL) != -EOPNOTSUPP)
		return -ESTALE;
	slot = &sidecar->slots[logical_page];
	if (slot->readers ||
	    slot->owner_token != record->previous_sidecar_owner)
		return -ESTALE;
	return 0;
}

static __used noinline int swapz_round038_dm_read_prepare(
		struct swapz_dm *ctx,
		const struct swapz_round031_dm_sidecar *sidecar,
		const struct swapz_round036_dm_mock_publication *publication,
		const struct swapz_round032_dm_owned_view_v1 *current_source,
		const struct swapz_round038_dm_read_record *record,
		swapz_u32 current_extent_sequence, swapz_u64 ticket,
		struct swapz_round038_dm_read_mailbox *mailbox)
{
	unsigned long flags;
	int error;

	if (!mailbox || !mailbox->initialized || !record || !ticket)
		return -EINVAL;
	if (!ctx)
		return -EINVAL;
	lockdep_assert_held(&ctx->ordered_owner);
	spin_lock_irqsave(&mailbox->callback_lock, flags);
	if (mailbox->callback_references || ticket <= mailbox->ticket ||
	    (mailbox->phase != SWAPZ_ROUND038_READ_EMPTY &&
	     mailbox->phase != SWAPZ_ROUND038_READ_CANCELLED &&
	     mailbox->phase != SWAPZ_ROUND038_READ_EXPIRED &&
	     mailbox->phase != SWAPZ_ROUND038_MOCK_READ_BUFFER_PUBLISHED)) {
		spin_unlock_irqrestore(&mailbox->callback_lock, flags);
		return -EBUSY;
	}
	mailbox->ticket = ticket;
	mailbox->phase = SWAPZ_ROUND038_READ_PREPARED;
	spin_unlock_irqrestore(&mailbox->callback_lock, flags);
	swapz_round038_dm_read_scrub(mailbox);
	error = swapz_round038_dm_read_revalidate(
		ctx, sidecar, publication, current_source, record,
		current_extent_sequence);
	if (!error)
		mailbox->record = *record;
	spin_lock_irqsave(&mailbox->callback_lock, flags);
	if (error)
		mailbox->phase = SWAPZ_ROUND038_READ_EXPIRED;
	spin_unlock_irqrestore(&mailbox->callback_lock, flags);
	return error;
}

static __used noinline int swapz_round038_dm_read_submit(
		struct swapz_dm *ctx,
		const struct swapz_round031_dm_sidecar *sidecar,
		const struct swapz_round036_dm_mock_publication *publication,
		const struct swapz_round032_dm_owned_view_v1 *current_source,
		swapz_u32 current_extent_sequence, swapz_u64 ticket,
		struct swapz_round038_dm_read_mailbox *mailbox)
{
	unsigned long flags;
	int error;

	if (!ctx || !mailbox || !mailbox->initialized)
		return -EINVAL;
	lockdep_assert_held(&ctx->ordered_owner);
	spin_lock_irqsave(&mailbox->callback_lock, flags);
	if (mailbox->phase != SWAPZ_ROUND038_READ_PREPARED ||
	    mailbox->ticket != ticket || mailbox->callback_references) {
		spin_unlock_irqrestore(&mailbox->callback_lock, flags);
		return -ESTALE;
	}
	error = swapz_round038_dm_read_revalidate(
		ctx, sidecar, publication, current_source, &mailbox->record,
		current_extent_sequence);
	if (!error) {
		mailbox->callback_references = 1U;
		mailbox->phase = SWAPZ_ROUND038_FAKE_LOWER_READ_IN_FLIGHT;
	}
	spin_unlock_irqrestore(&mailbox->callback_lock, flags);
	return error;
}

/*
 * Independently scheduled MOCK lower READ callback, NO ctx or other
 * revocable source pointer. Fake input image is owned by the test driver
 * through the call; read_image is an independent deep copy. A positive
 * lower error, a short/split read or an undersized image always fails.
 */
static __used noinline int swapz_round038_dm_read_fake_callback(
		struct swapz_round038_dm_read_mailbox *mailbox,
		swapz_u64 ticket, int lower_error, swapz_u32 completed_bytes,
		const swapz_u8 *fake_lower_image, swapz_u32 image_capacity)
{
	unsigned long flags;
	swapz_u32 extent_bytes;
	int error = 0;

	if (!mailbox || !mailbox->initialized)
		return -EINVAL;
	spin_lock_irqsave(&mailbox->callback_lock, flags);
	if (mailbox->ticket != ticket || !mailbox->callback_references) {
		error = -ESTALE;
		goto unlock;
	}
	mailbox->callback_references = 0U;
	if (mailbox->phase == SWAPZ_ROUND038_READ_CANCELLED) {
		mailbox->phase = SWAPZ_ROUND038_READ_EXPIRED;
		error = -ESTALE;
		goto unlock;
	}
	if (mailbox->phase != SWAPZ_ROUND038_FAKE_LOWER_READ_IN_FLIGHT) {
		error = -ESTALE;
		goto unlock;
	}
	extent_bytes = mailbox->record.extent_bytes;
	if (lower_error || !fake_lower_image ||
	    completed_bytes != extent_bytes || image_capacity < extent_bytes) {
		mailbox->phase = SWAPZ_ROUND038_FAKE_READ_ERROR;
		error = -EIO;
		goto unlock;
	}
	memcpy(mailbox->fake_lower_image, fake_lower_image, extent_bytes);
	mailbox->phase = SWAPZ_ROUND038_FAKE_READ_OK;
unlock:
	spin_unlock_irqrestore(&mailbox->callback_lock, flags);
	return error;
}

/* Private readback validation operates on EXACT actual production C helpers.
 * No caller output is touched, including on a partial decoder result.
 */
static __used noinline int swapz_round038_dm_read_verify_private(
		struct swapz_round038_dm_read_mailbox *mailbox)
{
	const struct swapz_round038_dm_read_record *record = &mailbox->record;
	swapz_u8 calculated_sha256[32] = {};
	swapz_u32 index, payload_end;
	int decoded_length;
	int error = -EBADMSG;

	if (mailbox->phase != SWAPZ_ROUND038_GC_OWNER_REVALIDATED)
		return -ESTALE;
	if (record->payload_offset > record->extent_bytes ||
	    record->source.compressed_length == 0U ||
	    record->source.compressed_length > SWAPZ_MAX_COMPRESSED ||
	    record->source.compressed_length >
		    record->extent_bytes - record->payload_offset)
		goto reject;
	payload_end = record->payload_offset + record->source.compressed_length;
	for (index = 0U; index < record->extent_bytes; ++index)
		if ((index < record->payload_offset || index >= payload_end) &&
		    mailbox->fake_lower_image[index])
			goto reject;
	if (swapz_crc32c_bytes(
		    mailbox->fake_lower_image + record->payload_offset,
		    record->source.compressed_length) !=
	    record->source.compressed_crc32c)
		goto reject;
	decoded_length = LZ4_decompress_safe(
		(const char *)mailbox->fake_lower_image + record->payload_offset,
		(char *)mailbox->decoded_original,
		(int)record->source.compressed_length, (int)SWAPZ_BLOCK_BYTES);
	if (decoded_length != (int)SWAPZ_BLOCK_BYTES ||
	    swapz_zswap_import_sha256(mailbox->decoded_original,
				     calculated_sha256) ||
	    memcmp(calculated_sha256, record->source.original_sha256,
		   sizeof(calculated_sha256)))
		goto reject;
	memcpy(mailbox->verified_original, mailbox->decoded_original,
	       SWAPZ_BLOCK_BYTES);
	error = 0;
reject:
	memzero_explicit(calculated_sha256, sizeof(calculated_sha256));
	memzero_explicit(mailbox->decoded_original, sizeof(mailbox->decoded_original));
	return error;
}

/*
 * ordered_owner fences every map/GC/source/sidecar mutation between the
 * second revalidation and the single mock 4096-byte destination copy.
 * A stale owner or corrupted lower byte NEVER changes caller's output.
 */
static __used noinline int swapz_round038_dm_read_finish(
		struct swapz_dm *ctx,
		const struct swapz_round031_dm_sidecar *sidecar,
		const struct swapz_round036_dm_mock_publication *publication,
		const struct swapz_round032_dm_owned_view_v1 *current_source,
		swapz_u32 current_extent_sequence, swapz_u64 ticket,
		swapz_u8 *mock_upper_read_destination,
		struct swapz_round038_dm_read_mailbox *mailbox)
{
	unsigned long flags;
	int error;

	if (!ctx || !mock_upper_read_destination || !mailbox ||
	    !mailbox->initialized)
		return -EINVAL;
	lockdep_assert_held(&ctx->ordered_owner);
	spin_lock_irqsave(&mailbox->callback_lock, flags);
	if (mailbox->ticket != ticket || mailbox->callback_references ||
	    (mailbox->phase != SWAPZ_ROUND038_FAKE_READ_OK &&
	     mailbox->phase != SWAPZ_ROUND038_FAKE_READ_ERROR)) {
		spin_unlock_irqrestore(&mailbox->callback_lock, flags);
		return -ESTALE;
	}
	if (mailbox->phase == SWAPZ_ROUND038_FAKE_READ_ERROR) {
		mailbox->phase = SWAPZ_ROUND038_READ_EXPIRED;
		spin_unlock_irqrestore(&mailbox->callback_lock, flags);
		swapz_round038_dm_read_scrub(mailbox);
		return -EIO;
	}
	mailbox->phase = SWAPZ_ROUND038_GC_OWNER_REVALIDATING;
	spin_unlock_irqrestore(&mailbox->callback_lock, flags);
	error = swapz_round038_dm_read_revalidate(
		ctx, sidecar, publication, current_source, &mailbox->record,
		current_extent_sequence);
	if (!error) {
		mailbox->phase = SWAPZ_ROUND038_GC_OWNER_REVALIDATED;
		error = swapz_round038_dm_read_verify_private(mailbox);
	}
	if (!error) {
		mailbox->phase = SWAPZ_ROUND038_ORIGINAL_4096_HASH_VERIFIED;
		error = swapz_round038_dm_read_revalidate(
			ctx, sidecar, publication, current_source,
			&mailbox->record, current_extent_sequence);
	}
	if (!error) {
		/* The only publication is to a caller-supplied mock buffer. */
		memcpy(mock_upper_read_destination, mailbox->verified_original,
		       SWAPZ_BLOCK_BYTES);
		mailbox->phase = SWAPZ_ROUND038_MOCK_READ_BUFFER_PUBLISHED;
	} else {
		mailbox->phase = SWAPZ_ROUND038_READ_EXPIRED;
	}
	swapz_round038_dm_read_scrub(mailbox);
	return error;
}

/*
 * Caller cancels under ordered_owner while ctx is still alive, then can
 * destroy ctx independently; the callback only sees the mailbox tombstone.
 * Never free the mailbox until the outstanding callback ref drains.
 */
static __used noinline int swapz_round038_dm_read_cancel(
		struct swapz_dm *ctx, swapz_u64 ticket,
		struct swapz_round038_dm_read_mailbox *mailbox)
{
	unsigned long flags;

	if (!ctx || !mailbox || !mailbox->initialized)
		return -EINVAL;
	lockdep_assert_held(&ctx->ordered_owner);
	spin_lock_irqsave(&mailbox->callback_lock, flags);
	if (mailbox->ticket != ticket ||
	    mailbox->phase == SWAPZ_ROUND038_MOCK_READ_BUFFER_PUBLISHED ||
	    mailbox->phase == SWAPZ_ROUND038_READ_EXPIRED ||
	    mailbox->phase == SWAPZ_ROUND038_READ_CANCELLED ||
	    mailbox->phase == SWAPZ_ROUND038_READ_EMPTY) {
		spin_unlock_irqrestore(&mailbox->callback_lock, flags);
		return -ESTALE;
	}
	mailbox->cancellation_epoch++;
	mailbox->phase = SWAPZ_ROUND038_READ_CANCELLED;
	spin_unlock_irqrestore(&mailbox->callback_lock, flags);
	swapz_round038_dm_read_scrub(mailbox);
	return 0;
}
/* ROUND038_DM_ASYNC_READ_GC_EXACT_END */
#endif /* SWAPZ_ROUND038_DM_ASYNC_READ_GC_TEST */

/*
 * Round039: CI-ONLY, bounded synthetic cross-transaction continuity.
 * The old Round037 fake WRITE has already made exactly one private ACK.
 * This witness retains the original copied STORE identity/SHA and a MOCK
 * current extent. No original MM lease, live map, GC or BIO is modified.
 * Ordered_owner serializes caller operations; the independently scheduled
 * fake GC completion takes ONLY gc_callback_lock. Mailbox and lower images
 * belong to the host, and must outlive the final fake callback reference.
 */
#if defined(SWAPZ_ROUND039_DM_FAKE_CHAIN_WRITE_GC_READ_TEST) && \
    defined(SWAPZ_ROUND038_DM_ASYNC_READ_GC_TEST) && \
    defined(SWAPZ_ROUND037_DM_ASYNC_LOWER_LIFETIME_TEST) && \
    defined(SWAPZ_ROUND036_DM_TRANSACTION_PHASE_TEST) && \
    defined(SWAPZ_ROUND035_DM_LZ4_LOWER_ROUNDTRIP_TEST) && \
    defined(SWAPZ_ROUND034_DM_SOURCE_SLOT_AUTHORITY_TEST) && \
    defined(SWAPZ_ROUND033_DM_ORIGINAL_BIO_GPL_LINK_TEST) && \
    defined(SWAPZ_ROUND032_DM_LZ4_VIEW_VALIDATE_TEST) && \
    defined(SWAPZ_ROUND031_DM_LZ4_SIDECAR_TEST) && \
    defined(SWAPZ_ROUND030_DM_COMPRESSED_COMMIT_TEST) && \
    defined(SWAPZ_ROUND028_DM_OWNED_READBACK_TEST) && \
    defined(SWAPZ_ROUND024_DM_IMPORT_KBUILD_PROBE) && \
    defined(SWAPZ_ROUND032_BIO_COPY_VIEW_CI_ONLY) && \
    defined(SWAPZ_ROUND031_MM_BIO_SOURCE) && \
    defined(SWAPZ_ROUND030_EVICTION_SNAPSHOT_SOURCE) && \
    defined(SWAPZ_ROUND028_SLOT_EPOCH_SOURCE) && \
    defined(SWAPZ_ROUND025_SIDEBAND_CI_ONLY)
/* ROUND039_DM_CHAIN_EXACT_START */
#define SWAPZ_ROUND039_SOURCE_MAPPED_AUTHENTICATED 0U

enum swapz_round039_dm_chain_phase {
	SWAPZ_ROUND039_CHAIN_EMPTY = 0,
	SWAPZ_ROUND039_CHAIN_WRITTEN,
	SWAPZ_ROUND039_CHAIN_GC_IN_FLIGHT,
	SWAPZ_ROUND039_CHAIN_GC_CALLBACK_OK,
	SWAPZ_ROUND039_CHAIN_GC_CALLBACK_ERROR,
	SWAPZ_ROUND039_CHAIN_GC_PUBLISHED,
	SWAPZ_ROUND039_CHAIN_READ_PUBLISHED,
	SWAPZ_ROUND039_CHAIN_ABORTED
};

struct swapz_round039_dm_chain {
	spinlock_t gc_callback_lock;
	enum swapz_round039_dm_chain_phase phase;
	struct swapz_round038_dm_read_record current_record;
	struct swapz_round036_dm_mock_publication current_publication;
	struct swapz_round038_dm_read_mailbox gc_verifier;
	swapz_u64 gc_generation;
	swapz_u64 last_gc_ticket;
	swapz_u64 pending_gc_ticket;
	swapz_u32 pending_start_block;
	swapz_u32 pending_extent_sequence;
	swapz_u32 callback_references;
	swapz_u8 hypothetical_write_acks;
	swapz_u8 mock_read_publications;
	bool initialized;
	swapz_u8 staged_relocation[4U * SWAPZ_BLOCK_BYTES];
};

static __used noinline void swapz_round039_dm_chain_initialize(
		struct swapz_round039_dm_chain *chain)
{
	if (!chain)
		return;
	memset(chain, 0, sizeof(*chain));
	spin_lock_init(&chain->gc_callback_lock);
	swapz_round038_dm_read_initialize(&chain->gc_verifier);
	chain->initialized = true;
}

static __used noinline void swapz_round039_dm_chain_scrub_relocation(
		struct swapz_round039_dm_chain *chain)
{
	memzero_explicit(chain->staged_relocation,
			 sizeof(chain->staged_relocation));
	swapz_round038_dm_read_scrub(&chain->gc_verifier);
}

static __used noinline int swapz_round039_dm_chain_revalidate(
		struct swapz_dm *ctx,
		const struct swapz_round031_dm_sidecar *sidecar,
		const struct swapz_round032_dm_owned_view_v1 *current_source,
		const struct swapz_round039_dm_chain *chain)
{
	if (!chain || !chain->initialized ||
	    chain->hypothetical_write_acks != 1U ||
	    chain->current_publication.hypothetical_ack_count != 1U ||
	    chain->current_record.fake_start_block !=
		    chain->current_publication.fake_start_block ||
	    chain->current_record.fake_extent_sequence !=
		    chain->current_publication.fake_extent_sequence ||
	    !chain->gc_generation)
		return -ESTALE;
	/* Reuse the ACTUAL Round038 current DM owner/GC/source checks. */
	return swapz_round038_dm_read_revalidate(
		ctx, sidecar, &chain->current_publication, current_source,
		&chain->current_record,
		chain->current_record.fake_extent_sequence);
}

/*
 * Called after a separately scheduled Round037 fake write and its one
 * hypothetical ACK, with the Round038 pre-ACK original source snapshot.
 * This source copy is NOT an authentic original allocation/DM-map lease.
 */
static __used noinline int swapz_round039_dm_chain_accept_write(
		struct swapz_dm *ctx,
		const struct swapz_round031_dm_sidecar *sidecar,
		const struct swapz_round032_dm_owned_view_v1 *current_source,
		const struct swapz_round038_dm_read_record *write_record,
		const struct swapz_round036_dm_mock_publication *publication,
		struct swapz_round039_dm_chain *chain)
{
	int error;

	if (!ctx || !chain || !chain->initialized ||
	    !write_record || !publication)
		return -EINVAL;
	lockdep_assert_held(&ctx->ordered_owner);
	if (chain->phase != SWAPZ_ROUND039_CHAIN_EMPTY ||
	    publication->hypothetical_ack_count != 1U ||
	    swapz_zswap_admission_try_live(NULL) != -EOPNOTSUPP)
		return -ESTALE;
	error = swapz_round038_dm_read_revalidate(
		ctx, sidecar, publication, current_source, write_record,
		write_record->fake_extent_sequence);
	if (error)
		return error;
	chain->current_record = *write_record;
	chain->current_publication = *publication;
	chain->hypothetical_write_acks = 1U;
	chain->gc_generation = 1U;
	chain->phase = SWAPZ_ROUND039_CHAIN_WRITTEN;
	return 0;
}

/*
 * GC PREPARE only deep-copies a verified old fake post-header extent.
 * No mock map update occurs until independently scheduled completion and
 * a second original-source/target/owner check. The GC verifier is the REAL
 * Round038 dictionary-free LZ4 CRC32C + full original STORE SHA C function.
 */
static __used noinline int swapz_round039_dm_chain_gc_prepare(
		struct swapz_dm *ctx,
		const struct swapz_round031_dm_sidecar *sidecar,
		const struct swapz_round032_dm_owned_view_v1 *current_source,
		struct swapz_round039_dm_chain *chain,
		swapz_u64 gc_ticket, swapz_u32 new_start_block,
		swapz_u32 new_extent_sequence,
		const swapz_u8 *old_lower_extent, swapz_u32 old_capacity)
{
	struct swapz_round038_dm_read_mailbox *verifier;
	const struct swapz_round038_dm_read_record *record;
	swapz_u32 blocks;
	int error;

	if (!ctx || !chain || !chain->initialized || !old_lower_extent)
		return -EINVAL;
	lockdep_assert_held(&ctx->ordered_owner);
	if (chain->phase != SWAPZ_ROUND039_CHAIN_WRITTEN &&
	    chain->phase != SWAPZ_ROUND039_CHAIN_GC_PUBLISHED)
		return -ESTALE;
	if (chain->callback_references || !gc_ticket ||
	    gc_ticket <= chain->last_gc_ticket ||
	    chain->gc_generation == ~(swapz_u64)0)
		return -EBUSY;
	error = swapz_round039_dm_chain_revalidate(
		ctx, sidecar, current_source, chain);
	if (error)
		return error;
	record = &chain->current_record;
	blocks = record->extent_bytes / SWAPZ_BLOCK_BYTES;
	if (old_capacity != record->extent_bytes ||
	    record->extent_bytes > sizeof(chain->staged_relocation) ||
	    new_start_block < 1U || new_start_block ==
		    record->fake_start_block ||
	    new_start_block >= ctx->authority.physical_blocks ||
	    blocks > ctx->authority.physical_blocks - new_start_block ||
	    new_extent_sequence <= record->fake_extent_sequence)
		return -ESTALE;
	/* Explicitly deny overlapping old/new fake postheader extents. */
	if (new_start_block < record->fake_start_block + blocks &&
	    record->fake_start_block < new_start_block + blocks)
		return -ESTALE;
	verifier = &chain->gc_verifier;
	verifier->record = *record;
	memcpy(verifier->fake_lower_image, old_lower_extent,
	       record->extent_bytes);
	verifier->phase = SWAPZ_ROUND038_GC_OWNER_REVALIDATED;
	error = swapz_round038_dm_read_verify_private(verifier);
	if (error) {
		swapz_round039_dm_chain_scrub_relocation(chain);
		return error;
	}
	memcpy(chain->staged_relocation, verifier->fake_lower_image,
	       record->extent_bytes);
	/* The staged data were SHA-checked above. Never recopy from a
	 * concurrently mutable fake lower pointer after verification.
	 */
	swapz_round038_dm_read_scrub(verifier);
	chain->last_gc_ticket = gc_ticket;
	chain->pending_gc_ticket = gc_ticket;
	chain->pending_start_block = new_start_block;
	chain->pending_extent_sequence = new_extent_sequence;
	chain->callback_references = 1U;
	chain->phase = SWAPZ_ROUND039_CHAIN_GC_IN_FLIGHT;
	return 0;
}

/* Independently called completion owns ONLY chain mailbox + private stage.
 * A second/stale completion, positive status, short readback or modified
 * compact bytes must fail without ever publishing a newer map.
 */
static __used noinline int swapz_round039_dm_chain_gc_fake_callback(
		struct swapz_round039_dm_chain *chain,
		swapz_u64 gc_ticket, int lower_error,
		swapz_u32 completed_bytes, const swapz_u8 *readback,
		swapz_u32 readback_capacity)
{
	unsigned long flags;
	swapz_u32 expected;
	int error;

	if (!chain || !chain->initialized)
		return -EINVAL;
	spin_lock_irqsave(&chain->gc_callback_lock, flags);
	if (chain->pending_gc_ticket != gc_ticket ||
	    !chain->callback_references) {
		error = -ESTALE;
		goto unlock;
	}
	chain->callback_references = 0U;
	if (chain->phase == SWAPZ_ROUND039_CHAIN_ABORTED) {
		error = -ESTALE;
		goto unlock;
	}
	if (chain->phase != SWAPZ_ROUND039_CHAIN_GC_IN_FLIGHT) {
		error = -ESTALE;
		goto unlock;
	}
	expected = chain->current_record.extent_bytes;
	if (lower_error || !readback ||
	    completed_bytes != expected || readback_capacity < expected ||
	    memcmp(chain->staged_relocation, readback, expected)) {
		chain->phase = SWAPZ_ROUND039_CHAIN_GC_CALLBACK_ERROR;
		error = -EIO;
		goto unlock;
	}
	chain->phase = SWAPZ_ROUND039_CHAIN_GC_CALLBACK_OK;
	error = 0;
unlock:
	spin_unlock_irqrestore(&chain->gc_callback_lock, flags);
	return error;
}

/* Only MOCK owner/generation/extent state is advanced, never ctx->maps. */
static __used noinline int swapz_round039_dm_chain_gc_finish(
		struct swapz_dm *ctx,
		const struct swapz_round031_dm_sidecar *sidecar,
		const struct swapz_round032_dm_owned_view_v1 *current_source,
		struct swapz_round039_dm_chain *chain,
		swapz_u64 gc_ticket)
{
	unsigned long flags;
	int error;

	if (!ctx || !chain || !chain->initialized)
		return -EINVAL;
	lockdep_assert_held(&ctx->ordered_owner);
	spin_lock_irqsave(&chain->gc_callback_lock, flags);
	if (chain->pending_gc_ticket != gc_ticket ||
	    chain->callback_references ||
	    (chain->phase != SWAPZ_ROUND039_CHAIN_GC_CALLBACK_OK &&
	     chain->phase != SWAPZ_ROUND039_CHAIN_GC_CALLBACK_ERROR)) {
		spin_unlock_irqrestore(&chain->gc_callback_lock, flags);
		return -ESTALE;
	}
	if (chain->phase == SWAPZ_ROUND039_CHAIN_GC_CALLBACK_ERROR) {
		chain->phase = SWAPZ_ROUND039_CHAIN_ABORTED;
		spin_unlock_irqrestore(&chain->gc_callback_lock, flags);
		swapz_round039_dm_chain_scrub_relocation(chain);
		return -EIO;
	}
	spin_unlock_irqrestore(&chain->gc_callback_lock, flags);
	error = swapz_round039_dm_chain_revalidate(
		ctx, sidecar, current_source, chain);
	if (error) {
		chain->phase = SWAPZ_ROUND039_CHAIN_ABORTED;
		swapz_round039_dm_chain_scrub_relocation(chain);
		return error;
	}
	chain->current_record.fake_start_block = chain->pending_start_block;
	chain->current_record.fake_extent_sequence =
		chain->pending_extent_sequence;
	chain->current_publication.fake_start_block =
		chain->pending_start_block;
	chain->current_publication.fake_extent_sequence =
		chain->pending_extent_sequence;
	chain->gc_generation++;
	chain->phase = SWAPZ_ROUND039_CHAIN_GC_PUBLISHED;
	swapz_round039_dm_chain_scrub_relocation(chain);
	return 0;
}

static __used noinline int swapz_round039_dm_chain_read_prepare(
		struct swapz_dm *ctx,
		const struct swapz_round031_dm_sidecar *sidecar,
		const struct swapz_round032_dm_owned_view_v1 *current_source,
		const struct swapz_round039_dm_chain *chain,
		swapz_u64 gc_generation, swapz_u64 read_ticket,
		struct swapz_round038_dm_read_mailbox *read_mailbox)
{
	int error;

	if (!ctx || !chain || !read_mailbox)
		return -EINVAL;
	lockdep_assert_held(&ctx->ordered_owner);
	if (chain->phase != SWAPZ_ROUND039_CHAIN_GC_PUBLISHED ||
	    gc_generation != chain->gc_generation ||
	    chain->mock_read_publications || chain->callback_references)
		return -ESTALE;
	error = swapz_round039_dm_chain_revalidate(
		ctx, sidecar, current_source, chain);
	if (error)
		return error;
	return swapz_round038_dm_read_prepare(
		ctx, sidecar, &chain->current_publication, current_source,
		&chain->current_record, chain->current_record.fake_extent_sequence,
		read_ticket, read_mailbox);
}

static __used noinline int swapz_round039_dm_chain_read_finish(
		struct swapz_dm *ctx,
		const struct swapz_round031_dm_sidecar *sidecar,
		const struct swapz_round032_dm_owned_view_v1 *current_source,
		struct swapz_round039_dm_chain *chain,
		swapz_u64 expected_gc_generation, swapz_u64 read_ticket,
		swapz_u8 *mock_upper_output,
		struct swapz_round038_dm_read_mailbox *read_mailbox)
{
	int error;

	if (!ctx || !chain || !read_mailbox || !mock_upper_output)
		return -EINVAL;
	lockdep_assert_held(&ctx->ordered_owner);
	if (chain->phase != SWAPZ_ROUND039_CHAIN_GC_PUBLISHED ||
	    expected_gc_generation != chain->gc_generation ||
	    chain->mock_read_publications || chain->callback_references ||
	    read_mailbox->record.fake_start_block !=
		    chain->current_record.fake_start_block ||
	    read_mailbox->record.fake_extent_sequence !=
		    chain->current_record.fake_extent_sequence)
		return -ESTALE;
	error = swapz_round039_dm_chain_revalidate(
		ctx, sidecar, current_source, chain);
	if (error)
		return error;
	error = swapz_round038_dm_read_finish(
		ctx, sidecar, &chain->current_publication, current_source,
		chain->current_record.fake_extent_sequence, read_ticket,
		mock_upper_output, read_mailbox);
	if (!error) {
		chain->mock_read_publications = 1U;
		chain->phase = SWAPZ_ROUND039_CHAIN_READ_PUBLISHED;
	}
	return error;
}

static __used noinline int swapz_round039_dm_chain_cancel_gc(
		struct swapz_dm *ctx, struct swapz_round039_dm_chain *chain)
{
	unsigned long flags;

	if (!ctx || !chain || !chain->initialized)
		return -EINVAL;
	lockdep_assert_held(&ctx->ordered_owner);
	spin_lock_irqsave(&chain->gc_callback_lock, flags);
	if (chain->phase == SWAPZ_ROUND039_CHAIN_ABORTED ||
	    chain->phase == SWAPZ_ROUND039_CHAIN_EMPTY ||
	    chain->phase == SWAPZ_ROUND039_CHAIN_READ_PUBLISHED) {
		spin_unlock_irqrestore(&chain->gc_callback_lock, flags);
		return -ESTALE;
	}
	chain->phase = SWAPZ_ROUND039_CHAIN_ABORTED;
	spin_unlock_irqrestore(&chain->gc_callback_lock, flags);
	/* Callback tombstone keeps its reference until the host drains it. */
	swapz_round039_dm_chain_scrub_relocation(chain);
	return 0;
}
/* ROUND039_DM_CHAIN_EXACT_END */

/*
 * Round040 CI-only two-incarnation gate. The synthetic logical slot is
 * unchanged, but its original allocator epoch and STORE object differ.
 * All transitions below require ctx->ordered_owner. Independently scheduled
 * old write/GC/read callbacks retain ONLY their prior private mailboxes.
 * This witness never publishes a real DM map or completes an upper BIO.
 */
#if defined(SWAPZ_ROUND040_DM_SAME_SLOT_REISSUE_CONCURRENCY_TEST) && \
    defined(SWAPZ_ROUND039_DM_FAKE_CHAIN_WRITE_GC_READ_TEST) && \
    defined(SWAPZ_ROUND038_DM_ASYNC_READ_GC_TEST) && \
    defined(SWAPZ_ROUND037_DM_ASYNC_LOWER_LIFETIME_TEST) && \
    defined(SWAPZ_ROUND036_DM_TRANSACTION_PHASE_TEST) && \
    defined(SWAPZ_ROUND035_DM_LZ4_LOWER_ROUNDTRIP_TEST) && \
    defined(SWAPZ_ROUND034_DM_SOURCE_SLOT_AUTHORITY_TEST) && \
    defined(SWAPZ_ROUND033_DM_ORIGINAL_BIO_GPL_LINK_TEST) && \
    defined(SWAPZ_ROUND032_DM_LZ4_VIEW_VALIDATE_TEST) && \
    defined(SWAPZ_ROUND031_DM_LZ4_SIDECAR_TEST) && \
    defined(SWAPZ_ROUND030_DM_COMPRESSED_COMMIT_TEST) && \
    defined(SWAPZ_ROUND028_DM_OWNED_READBACK_TEST) && \
    defined(SWAPZ_ROUND024_DM_IMPORT_KBUILD_PROBE) && \
    defined(SWAPZ_ROUND032_BIO_COPY_VIEW_CI_ONLY) && \
    defined(SWAPZ_ROUND031_MM_BIO_SOURCE) && \
    defined(SWAPZ_ROUND030_EVICTION_SNAPSHOT_SOURCE) && \
    defined(SWAPZ_ROUND028_SLOT_EPOCH_SOURCE) && \
    defined(SWAPZ_ROUND025_SIDEBAND_CI_ONLY)
/* ROUND040_DM_REISSUE_EXACT_START */
#define SWAPZ_ROUND040_SOURCE_MAPPED_AUTHENTICATED 0U
#define SWAPZ_ROUND040_CANDIDATES 2U

struct swapz_round040_dm_reissue_witness {
	struct swapz_round038_dm_read_record record[SWAPZ_ROUND040_CANDIDATES];
	struct swapz_round032_dm_owned_view_v1 source[SWAPZ_ROUND040_CANDIDATES];
	struct swapz_round036_dm_mock_publication publication[
		SWAPZ_ROUND040_CANDIDATES];
	swapz_u64 ticket[SWAPZ_ROUND040_CANDIDATES];
	swapz_u64 original_area_cookie;
	swapz_u64 issue_generation;
	swapz_u8 hypothetical_ack_count[SWAPZ_ROUND040_CANDIDATES];
	swapz_u8 active_candidate;
	bool armed[SWAPZ_ROUND040_CANDIDATES];
	bool closed;
};

static __used noinline bool swapz_round040_dm_same_source(
		const struct swapz_round032_dm_owned_view_v1 *left,
		const struct swapz_round032_dm_owned_view_v1 *right)
{
	return left && right &&
	       left->source_swap_entry == right->source_swap_entry &&
	       left->source_slot_epoch == right->source_slot_epoch &&
	       left->stored_entry_identity == right->stored_entry_identity &&
	       left->compressed_crc32c == right->compressed_crc32c &&
	       left->compressed_length == right->compressed_length &&
	       left->decoded_length == right->decoded_length &&
	       left->representation_version == right->representation_version &&
	       left->codec == right->codec &&
	       !memcmp(left->original_sha256, right->original_sha256,
		       sizeof(left->original_sha256));
}

static __used noinline void swapz_round040_dm_reissue_initialize(
		struct swapz_round040_dm_reissue_witness *witness)
{
	if (!witness)
		return;
	memset(witness, 0, sizeof(*witness));
	witness->active_candidate = SWAPZ_ROUND040_CANDIDATES;
}

/* The caller supplies a MOCK immutable original swap-area identity.
 * swp_entry_t.val is decoded as type+offset, NEVER as a DM sector.
 * A later different bdev/area token must be rejected, not aliased.
 */
static __used noinline int swapz_round040_dm_reissue_arm(
		struct swapz_dm *ctx,
		struct swapz_round040_dm_reissue_witness *witness,
		swapz_u8 candidate,
		const struct swapz_round038_dm_read_record *record,
		const struct swapz_round032_dm_owned_view_v1 *source,
		swapz_u64 original_area_cookie, swapz_u64 ticket)
{
	swp_entry_t original_slot;

	if (!ctx || !witness || !record || !source || !ctx->target ||
	    !original_area_cookie || !ticket ||
	    candidate >= SWAPZ_ROUND040_CANDIDATES)
		return -EINVAL;
	lockdep_assert_held(&ctx->ordered_owner);
	original_slot.val = source->source_swap_entry;
	if (witness->closed || witness->armed[candidate] ||
	    (candidate == 0U && witness->armed[1]) ||
	    (candidate == 1U && !witness->armed[0]) ||
	    !source->source_swap_entry ||
	    swp_type(original_slot) >= MAX_SWAPFILES ||
	    !swp_offset(original_slot) ||
	    swp_entry(swp_type(original_slot), swp_offset(original_slot)).val !=
		    original_slot.val ||
	    !source->source_slot_epoch || !source->stored_entry_identity ||
	    source->compressed_length == 0U ||
	    source->compressed_length > SWAPZ_MAX_COMPRESSED ||
	    source->decoded_length != SWAPZ_BLOCK_BYTES ||
	    source->representation_version != SWAPZ_ZSWAP_IMPORT_VERSION ||
	    source->codec != SWAPZ_ZSWAP_IMPORT_LZ4_CODEC ||
	    !swapz_round040_dm_same_source(&record->source, source) ||
	    record->write_ticket != ticket ||
	    record->logical_page == 0U ||
	    record->logical_page >= ctx->authority.logical_pages ||
	    record->target_identity != (unsigned long)ctx->target ||
	    record->target_length != ctx->target->len ||
	    !ctx->authority.maps || ctx->authority.maps != ctx->maps ||
	    ctx->gc_recovery.active || !ctx->accepting ||
	    smp_load_acquire(&ctx->failed) ||
	    swapz_zswap_admission_try_live(NULL) != -EOPNOTSUPP)
		return -ESTALE;
	if (candidate == 0U) {
		witness->original_area_cookie = original_area_cookie;
	} else {
		const struct swapz_round038_dm_read_record *old =
			&witness->record[0];
		const struct swapz_round032_dm_owned_view_v1 *prior =
			&witness->source[0];

		if (original_area_cookie != witness->original_area_cookie ||
		    source->source_swap_entry != prior->source_swap_entry ||
		    (source->source_slot_epoch == prior->source_slot_epoch &&
		     source->stored_entry_identity ==
			     prior->stored_entry_identity) ||
		    !memcmp(source->original_sha256, prior->original_sha256,
			    sizeof(source->original_sha256)) ||
		    (source->compressed_crc32c == prior->compressed_crc32c &&
		     source->compressed_length == prior->compressed_length) ||
		    record->logical_page != old->logical_page ||
		    record->target_identity != old->target_identity ||
		    record->fake_start_block == old->fake_start_block ||
		    record->fake_extent_sequence <= old->fake_extent_sequence ||
		    ticket <= witness->ticket[0] ||
		    witness->issue_generation == ~(swapz_u64)0)
			return -ESTALE;
	}
	witness->record[candidate] = *record;
	witness->source[candidate] = *source;
	witness->ticket[candidate] = ticket;
	witness->armed[candidate] = true;
	witness->active_candidate = candidate;
	witness->issue_generation++;
	return 0;
}

/* ordered_owner is the sole owner of witness state. The callbacks never
 * touch this witness; a stale A may complete but cannot enter Round037's
 * actual private map/hypothetical ACK publication after B reissues.
 */
static __used noinline int swapz_round040_dm_reissue_current(
		struct swapz_dm *ctx,
		const struct swapz_round040_dm_reissue_witness *witness,
		swapz_u8 candidate, swapz_u64 original_area_cookie,
		const struct swapz_round032_dm_owned_view_v1 *current_source)
{
	if (!ctx || !witness || !current_source)
		return -EINVAL;
	lockdep_assert_held(&ctx->ordered_owner);
	if (witness->closed || candidate >= SWAPZ_ROUND040_CANDIDATES ||
	    witness->active_candidate != candidate ||
	    !witness->armed[candidate] ||
	    original_area_cookie != witness->original_area_cookie ||
	    !swapz_round040_dm_same_source(
		&witness->source[candidate], current_source) ||
	    !ctx->target ||
	    witness->record[candidate].target_identity !=
		    (unsigned long)ctx->target ||
	    witness->record[candidate].target_length != ctx->target->len ||
	    !ctx->accepting || smp_load_acquire(&ctx->failed))
		return -ESTALE;
	return 0;
}

static __used noinline int swapz_round040_dm_reissue_finish_write(
		struct swapz_dm *ctx,
		const struct swapz_round031_dm_sidecar *sidecar,
		struct swapz_round040_dm_reissue_witness *witness,
		swapz_u8 candidate, swapz_u64 original_area_cookie,
		const struct swapz_round032_dm_owned_view_v1 *current_source,
		struct swapz_round037_dm_async_mailbox *mailbox,
		swapz_u8 *mock_upper_output)
{
	struct swapz_round036_dm_mock_publication publication = {};
	const struct swapz_round038_dm_read_record *record;
	int error;

	if (!ctx || !witness || !mailbox || !mock_upper_output)
		return -EINVAL;
	lockdep_assert_held(&ctx->ordered_owner);
	error = swapz_round040_dm_reissue_current(
		ctx, witness, candidate, original_area_cookie, current_source);
	if (error)
		return error;
	if (witness->hypothetical_ack_count[candidate])
		return -ESTALE;
	record = &witness->record[candidate];
	error = swapz_round037_dm_async_finish(
		ctx, sidecar, witness->ticket[candidate],
		record->fake_extent_sequence, current_source, &publication,
		mock_upper_output, mailbox);
	if (error)
		return error;
	if (publication.hypothetical_ack_count != 1U)
		return -EUCLEAN;
	witness->publication[candidate] = publication;
	witness->hypothetical_ack_count[candidate] = 1U;
	return 0;
}

static __used noinline int swapz_round040_dm_reissue_gc_finish(
		struct swapz_dm *ctx,
		const struct swapz_round031_dm_sidecar *sidecar,
		const struct swapz_round032_dm_owned_view_v1 *current_source,
		struct swapz_round040_dm_reissue_witness *witness,
		swapz_u8 candidate, swapz_u64 original_area_cookie,
		struct swapz_round039_dm_chain *chain, swapz_u64 gc_ticket)
{
	int error;

	if (!ctx || !witness || !chain)
		return -EINVAL;
	lockdep_assert_held(&ctx->ordered_owner);
	error = swapz_round040_dm_reissue_current(
		ctx, witness, candidate, original_area_cookie, current_source);
	if (error)
		return error;
	if (witness->hypothetical_ack_count[candidate] != 1U)
		return -ESTALE;
	return swapz_round039_dm_chain_gc_finish(
		ctx, sidecar, current_source, chain, gc_ticket);
}

static __used noinline int swapz_round040_dm_reissue_read_finish(
		struct swapz_dm *ctx,
		const struct swapz_round031_dm_sidecar *sidecar,
		const struct swapz_round032_dm_owned_view_v1 *current_source,
		struct swapz_round040_dm_reissue_witness *witness,
		swapz_u8 candidate, swapz_u64 original_area_cookie,
		struct swapz_round039_dm_chain *chain,
		swapz_u64 expected_gc_generation, swapz_u64 read_ticket,
		swapz_u8 *mock_upper_output,
		struct swapz_round038_dm_read_mailbox *read_mailbox)
{
	int error;

	if (!ctx || !witness || !chain || !mock_upper_output || !read_mailbox)
		return -EINVAL;
	lockdep_assert_held(&ctx->ordered_owner);
	error = swapz_round040_dm_reissue_current(
		ctx, witness, candidate, original_area_cookie, current_source);
	if (error)
		return error;
	if (witness->hypothetical_ack_count[candidate] != 1U ||
	    chain->hypothetical_write_acks != 1U)
		return -ESTALE;
	return swapz_round039_dm_chain_read_finish(
		ctx, sidecar, current_source, chain, expected_gc_generation,
		read_ticket, mock_upper_output, read_mailbox);
}

/* Tombstone is retained across all fake callback drains. On teardown,
 * caller must first release both WRITE, both READ and both GC references.
 * Do not zero a still-referenced source identity to "fix" a race.
 */
static __used noinline int swapz_round040_dm_reissue_retire(
		struct swapz_dm *ctx,
		struct swapz_round040_dm_reissue_witness *witness,
		const struct swapz_round037_dm_async_mailbox *write_a,
		const struct swapz_round037_dm_async_mailbox *write_b,
		const struct swapz_round038_dm_read_mailbox *read_a,
		const struct swapz_round038_dm_read_mailbox *read_b,
		const struct swapz_round039_dm_chain *chain_a,
		const struct swapz_round039_dm_chain *chain_b)
{
	if (!ctx || !witness || !write_a || !write_b ||
	    !read_a || !read_b || !chain_a || !chain_b)
		return -EINVAL;
	lockdep_assert_held(&ctx->ordered_owner);
	if (write_a->callback_references || write_b->callback_references ||
	    read_a->callback_references || read_b->callback_references ||
	    chain_a->callback_references || chain_b->callback_references)
		return -EBUSY;
	memzero_explicit(witness->record, sizeof(witness->record));
	memzero_explicit(witness->source, sizeof(witness->source));
	memzero_explicit(witness->publication, sizeof(witness->publication));
	witness->closed = true;
	return 0;
}
/* ROUND040_DM_REISSUE_EXACT_END */


/*
 * Round041: CI-only negative witness for the PRODUCT DM mapping/sector boundary.
 * swapz_map() consumes the BIO sector as a target-local page index, whereas
 * ti->begin/ti->len delimit the table interval and the original MM bdev's
 * nonlinear physical sector belongs to an unrelated namespace. This probe
 * explicitly interprets its test BIO's sector as table-absolute; unlike a
 * genuine DM ->map callback it has NO core-owned target/table SRCU lease.
 *
 * All pointers are caller-owned, live through this ordered-owner call only.
 * No callback keeps them, no map is copied back or modified. The synthetic
 * observed epochs/bdev cookies are NOT original MM or DM-issued credentials.
 */
#if defined(SWAPZ_ROUND041_DM_TARGET_INTERVAL_MAP_NONAUTHORITY_TEST) && \
    defined(SWAPZ_ROUND040_DM_SAME_SLOT_REISSUE_CONCURRENCY_TEST) && \
    defined(SWAPZ_ROUND039_DM_FAKE_CHAIN_WRITE_GC_READ_TEST) && \
    defined(SWAPZ_ROUND038_DM_ASYNC_READ_GC_TEST) && \
    defined(SWAPZ_ROUND037_DM_ASYNC_LOWER_LIFETIME_TEST) && \
    defined(SWAPZ_ROUND036_DM_TRANSACTION_PHASE_TEST) && \
    defined(SWAPZ_ROUND035_DM_LZ4_LOWER_ROUNDTRIP_TEST) && \
    defined(SWAPZ_ROUND034_DM_SOURCE_SLOT_AUTHORITY_TEST) && \
    defined(SWAPZ_ROUND033_DM_ORIGINAL_BIO_GPL_LINK_TEST) && \
    defined(SWAPZ_ROUND032_DM_LZ4_VIEW_VALIDATE_TEST) && \
    defined(SWAPZ_ROUND031_DM_LZ4_SIDECAR_TEST) && \
    defined(SWAPZ_ROUND030_DM_COMPRESSED_COMMIT_TEST) && \
    defined(SWAPZ_ROUND028_DM_OWNED_READBACK_TEST) && \
    defined(SWAPZ_ROUND024_DM_IMPORT_KBUILD_PROBE) && \
    defined(SWAPZ_ROUND032_BIO_COPY_VIEW_CI_ONLY) && \
    defined(SWAPZ_ROUND031_MM_BIO_SOURCE) && \
    defined(SWAPZ_ROUND030_EVICTION_SNAPSHOT_SOURCE) && \
    defined(SWAPZ_ROUND028_SLOT_EPOCH_SOURCE) && \
    defined(SWAPZ_ROUND025_SIDEBAND_CI_ONLY)
/* ROUND041_DM_TARGET_INTERVAL_EXACT_START */
#define SWAPZ_ROUND041_SOURCE_MAPPED_AUTHENTICATED 0U

struct swapz_round041_dm_target_claim {
	struct swapz_round032_dm_owned_view_v1 source;
	swapz_u64 original_area_cookie;
	swapz_u64 original_bdev_cookie;
	swapz_u64 original_physical_sector;
	swapz_u64 dm_device_cookie;
	swapz_u64 table_epoch;
	swapz_u64 lifetime_epoch;
	swapz_u64 callback_ticket;
	swapz_u64 target_begin;
	swapz_u64 target_length;
	swapz_u64 relative_sector;
	swapz_u64 expected_lower_sector;
	swapz_u32 logical_page;
	swapz_u32 map_generation;
	swapz_u32 gc_destination;
	swapz_u32 extent_start_block;
	swapz_u32 extent_sequence;
	unsigned long target_identity;
	unsigned long private_identity;
};

struct swapz_round041_dm_target_observed {
	swapz_u64 original_area_cookie;
	swapz_u64 original_bdev_cookie;
	swapz_u64 original_physical_sector;
	swapz_u64 dm_device_cookie;
	swapz_u64 table_epoch;
	swapz_u64 lifetime_epoch;
	swapz_u64 callback_ticket;
};

/*
 * A positive preflight is INTENTIONALLY IMPOSSIBLE: even all equal synthetic
 * observations do not pin the original slot allocation or the DM table/dtr.
 * Never return a current target pointer, map owner, ACK or I/O authorization.
 */
static __used noinline int swapz_round041_dm_target_interval_refuse(
		const struct swapz_dm *ctx, const struct dm_target *target,
		const struct bio *upper_bio,
		const struct swapz_round038_dm_read_record *record,
		const struct swapz_round032_dm_owned_view_v1 *current_source,
		const struct swapz_round041_dm_target_claim *claim,
		const struct swapz_round041_dm_target_observed *observed)
{
	const struct swapz_map *current_map;
	swp_entry_t original_slot;
	swapz_u64 absolute_sector, relative_sector, lower_sector;
	swapz_u64 sector_max = ~(swapz_u64)0;
	swapz_u32 logical_page, extent_blocks;

	if (!ctx || !target || !upper_bio || !record ||
	    !current_source || !claim || !observed)
		return -EINVAL;
	lockdep_assert_held(&ctx->ordered_owner);
	/* No borrowed ctx/ti pointer may be used after dtr or table replacement. */
	if (ctx->target != target || target->private != ctx ||
	    claim->target_identity != (unsigned long)target ||
	    claim->private_identity != (unsigned long)ctx ||
	    !ctx->accepting || smp_load_acquire(&ctx->failed) ||
	    ctx->gc_recovery.active || !ctx->authority.maps ||
	    ctx->authority.maps != ctx->maps)
		return -ESTALE;
	if (!claim->table_epoch || !claim->lifetime_epoch ||
	    claim->table_epoch != observed->table_epoch ||
	    claim->lifetime_epoch != observed->lifetime_epoch ||
	    !claim->dm_device_cookie ||
	    claim->dm_device_cookie != observed->dm_device_cookie ||
	    !claim->callback_ticket ||
	    claim->callback_ticket != observed->callback_ticket)
		return -ESTALE;
	if (!claim->original_area_cookie || !claim->original_bdev_cookie ||
	    !claim->original_physical_sector ||
	    claim->original_area_cookie != observed->original_area_cookie ||
	    claim->original_bdev_cookie != observed->original_bdev_cookie ||
	    claim->original_physical_sector != observed->original_physical_sector)
		return -ESTALE;
	original_slot.val = current_source->source_swap_entry;
	/* A syntactically matching original swap type+offset is insufficient:
	 * the observed allocator incarnation and independently sealed STORE
	 * identity must be nonzero even for this negative-only local witness.
	 * Real source/DM lifetime authority still cannot cross this boundary.
	 */
	if (!current_source->source_slot_epoch ||
	    !current_source->stored_entry_identity ||
	    !original_slot.val || swp_type(original_slot) >= MAX_SWAPFILES ||
	    !swp_offset(original_slot) ||
	    swp_entry(swp_type(original_slot), swp_offset(original_slot)).val !=
		    original_slot.val ||
	    !swapz_round040_dm_same_source(&claim->source, current_source) ||
	    !swapz_round040_dm_same_source(&record->source, current_source))
		return -ESTALE;
	/* The full ORIGINAL 4096-byte upper BIO spans exactly 8 sectors.
	 * Neither swp_entry_t.val nor source physical sector is that index.
	 */
	if (upper_bio->bi_iter.bi_size != SWAPZ_BLOCK_BYTES ||
	    bio_op(upper_bio) != REQ_OP_WRITE ||
	    !(upper_bio->bi_opf & REQ_SWAP))
		return -EINVAL;
	absolute_sector = (swapz_u64)upper_bio->bi_iter.bi_sector;
	if (!target->len || (swapz_u64)target->begin >
		    sector_max - (swapz_u64)target->len ||
	    absolute_sector > sector_max - SWAPZ_SECTORS)
		return -ERANGE;
	if (claim->target_begin != (swapz_u64)target->begin ||
	    claim->target_length != (swapz_u64)target->len ||
	    absolute_sector < (swapz_u64)target->begin)
		return -ESTALE;
	relative_sector = absolute_sector - (swapz_u64)target->begin;
	if (relative_sector % SWAPZ_SECTORS ||
	    relative_sector >= (swapz_u64)target->len ||
	    SWAPZ_SECTORS > (swapz_u64)target->len - relative_sector ||
	    claim->relative_sector != relative_sector)
		return -ERANGE;
	if (relative_sector / SWAPZ_SECTORS > (swapz_u64)~(swapz_u32)0)
		return -ERANGE;
	logical_page = (swapz_u32)(relative_sector / SWAPZ_SECTORS);
	if (!logical_page || logical_page != claim->logical_page ||
	    logical_page >= ctx->authority.logical_pages ||
	    record->logical_page != logical_page ||
	    record->target_identity != (unsigned long)target ||
	    record->target_length != target->len)
		return -ESTALE;
	current_map = &ctx->authority.maps[logical_page];
	if (!current_map->valid || current_map->raw ||
	    !current_map->generation ||
	    current_map->generation != claim->map_generation ||
	    ctx->authority.gc_destination != claim->gc_destination ||
	    current_map->start_block != claim->extent_start_block ||
	    record->fake_start_block != current_map->start_block ||
	    record->fake_extent_sequence != claim->extent_sequence)
		return -ESTALE;
	extent_blocks = current_map->extent_blocks;
	if ((extent_blocks != 1U && extent_blocks != 2U &&
	     extent_blocks != 4U) ||
	    current_map->start_block >= ctx->authority.physical_blocks ||
	    extent_blocks > ctx->authority.physical_blocks -
		    current_map->start_block ||
	    record->extent_bytes != extent_blocks * SWAPZ_BLOCK_BYTES ||
	    current_map->payload_length != current_source->compressed_length ||
	    current_map->payload_crc32c != current_source->compressed_crc32c ||
	    record->payload_offset > record->extent_bytes ||
	    current_source->compressed_length >
		    record->extent_bytes - record->payload_offset)
		return -ESTALE;
	/* Use the REAL product's postheader/bad-page physical conversion.
	 * It is NOT the source swapfile sector or the target logical sector.
	 */
	lower_sector = (swapz_u64)swapz_backing_data_sector(
		ctx, current_map->start_block);
	if (lower_sector < SWAPZ_SECTORS ||
	    lower_sector > sector_max -
		    (swapz_u64)extent_blocks * SWAPZ_SECTORS ||
	    lower_sector != claim->expected_lower_sector)
		return -ERANGE;
	/* Source swap-area ref/epoch and current DM table generation/target
	 * SRCU/dtr ownership are NOT transferable through these values.
	 */
	return -EOPNOTSUPP;
}
/* ROUND041_DM_TARGET_INTERVAL_EXACT_END */
#endif /* SWAPZ_ROUND041_DM_TARGET_INTERVAL_MAP_NONAUTHORITY_TEST */

#endif /* SWAPZ_ROUND040_DM_SAME_SLOT_REISSUE_CONCURRENCY_TEST */
#endif /* SWAPZ_ROUND039_DM_FAKE_CHAIN_WRITE_GC_READ_TEST */
#endif /* SWAPZ_ROUND037_DM_ASYNC_LOWER_LIFETIME_TEST */
#endif /* SWAPZ_ROUND036_DM_TRANSACTION_PHASE_TEST */



/*
 * ID29: media reclamation is allowed only after serialized authority has
 * already proven an entire 1MiB segment non-authoritative. DISCARD never
 * creates deadness. Unsupported/media failures are diagnostic and nonfatal;
 * an ownership inconsistency blocks reuse before any new allocation.
 */
static int swapz_discard_dead_segment(void *opaque, swapz_u32 segment)
{
	struct swapz_dm *ctx = opaque;
	struct swapz_authority *a;
	sector_t start_sector, sectors;
	u64 start_ns;
	swapz_u32 block;
	int error;

	if (!ctx || segment >= ctx->segment_count)
		return -EINVAL;
	a = &ctx->authority;
	/*
	 * Reject only ownership that can reference this physical segment. ID29
	 * must not serialize an unrelated K=1 run or staged batch merely because
	 * some other segment has lower I/O in flight.
	 */
#if defined(SWAPZ_ROUND090_SELECTED_DM_COMPOSITION_TEST)
	if (swapz_shared_original_segment_pinned(a, segment))
		return -EBUSY;
#endif
	if (a->in_flight &&
	    a->active_start / SWAPZ_SEGMENT_BLOCKS == segment)
		return -EBUSY;
	if ((a->batch_pending || a->batch_replaying) &&
	    a->batch_segment == segment)
		return -EBUSY;
	if (swapz_inflight_uses_segment(ctx, segment))
		return -EBUSY;
	/* Never send TRIM against the segment still named as foreground OPEN.
	 * Reuse remains legal; this rare same-segment wrap simply skips TRIM. */
	if (segment == a->open_segment)
		return 0;
	if (a->segment_mapped_pages && a->segment_mapped_pages[segment])
		return -EUCLEAN;
	for (block = segment * SWAPZ_SEGMENT_BLOCKS;
	     block < (segment + 1U) * SWAPZ_SEGMENT_BLOCKS; ++block)
		if (a->live_records[block])
			return -EUCLEAN;

	swapz_invalidate_read_caches_range(
		ctx, segment * SWAPZ_SEGMENT_BLOCKS, SWAPZ_SEGMENT_BLOCKS);
	ctx->segment_discards_eligible++;
	if (ctx->segment_trimmed && READ_ONCE(ctx->segment_trimmed[segment])) {
		ctx->segment_discards_skipped_already_trimmed++;
		return 0;
	}
	sectors = (sector_t)SWAPZ_SEGMENT_BLOCKS * SWAPZ_SECTORS;
	if (!bdev_max_discard_sectors(ctx->backing->bdev)) {
		ctx->segment_discards_unsupported++;
		return 0;
	}
	if (!swapz_backing_range_valid(
		    ctx, segment * SWAPZ_SEGMENT_BLOCKS, SWAPZ_SEGMENT_BLOCKS))
		return -EUCLEAN;
	start_sector = swapz_backing_data_sector(
		ctx, segment * SWAPZ_SEGMENT_BLOCKS);
	ctx->segment_discards_issued++;
	start_ns = ktime_get_ns();
	error = blkdev_issue_discard(ctx->backing->bdev, start_sector, sectors,
				     GFP_NOIO);
	ctx->segment_discard_wall_ns +=
		swapz_elapsed_ns(start_ns, ktime_get_ns());
	if (error == -EOPNOTSUPP) {
		ctx->segment_discards_unsupported++;
		return 0;
	}
	if (error) {
		ctx->segment_discards_failed++;
		return 0;
	}
	ctx->segment_discards_completed++;
	ctx->segment_discard_sectors += sectors;
	if (ctx->segment_trimmed)
		WRITE_ONCE(ctx->segment_trimmed[segment], 1);
	return 0;
}

/* Private read-slot lower adapter. It never mutates target counters: the
 * ordered worker joins the helper and merges these deltas afterwards. */
static int swapz_parallel_lower_read(void *opaque, swapz_u32 block,
				    swapz_u8 blocks, swapz_u8 *destination)
{
	struct swapz_read_slot *slot = opaque;
	struct swapz_dm *ctx = slot->ctx;
	struct dm_io_region region;
	struct dm_io_request req = {
		.bi_opf = REQ_OP_READ | REQ_SWAP | REQ_SYNC,
		.mem = {
			.type = DM_IO_VMA,
			.offset = 0,
			.ptr.vma = destination,
		},
		.notify = { .fn = NULL, .context = NULL },
		.client = ctx->io_client,
	};
	unsigned long bitmap = 0;
	u64 start_ns, elapsed_ns;
	int error;

	if (!swapz_backing_range_valid(ctx, block, blocks))
		return -ERANGE;
	region.bdev = ctx->backing->bdev;
	region.sector = swapz_backing_data_sector(ctx, block);
	region.count = (sector_t)blocks * SWAPZ_SECTORS;
	error = swapz_maybe_inject_read_fault(ctx);
	if (error)
		return error;
	slot->lower_read_submitted_bytes += (u64)blocks * SWAPZ_BLOCK_BYTES;
	slot->lower_read_submitted_reqs++;
	start_ns = ktime_get_ns();
	error = swapz_dm_io(&req, &region, &bitmap);
	elapsed_ns = swapz_elapsed_ns(start_ns, ktime_get_ns());
	slot->lower_read_wall_ns += elapsed_ns;
	if (error || bitmap)
		return error ? error : -EIO;
	slot->physical_read_bytes += (u64)blocks * SWAPZ_BLOCK_BYTES;
	slot->physical_read_reqs++;
	return 0;
}

static void swapz_async_lower_read_done(
	SWAPZ_DM_IO_NOTIFY_PARAMETERS(error, context))
{
	struct swapz_read_slot *slot = context;
	int lower_error;
#ifdef SWAPZ_DM_IO_HAS_UNSUPPORTED_BITS
	bool unsupported_only = !error && unsupported;
#endif

	SWAPZ_DM_IO_MERGE_UNSUPPORTED(error);
	lower_error = error ? -EIO : 0;
#ifdef SWAPZ_DM_IO_HAS_UNSUPPORTED_BITS
	if (unsupported_only)
		lower_error = -EOPNOTSUPP;
#endif
	WRITE_ONCE(slot->lower_error, lower_error);
	WRITE_ONCE(slot->lower_end_ns, ktime_get_ns());
#ifdef __KERNEL__
	/* The ordered owner cannot join this slot until lower_done is visible. */
	if (lower_error)
		swapz_fail_at(slot->ctx, lower_error, "read",
			      swapz_failure_category(lower_error),
			      "parallel-async-completion");
#endif
	complete(&slot->lower_done);
}

static int swapz_submit_read_slot_range(struct swapz_read_slot *slot,
				       swapz_u8 first_block, swapz_u8 blocks)
{
	struct swapz_dm *ctx = slot->ctx;
	struct dm_io_region region;
	struct dm_io_request req = {
		.bi_opf = REQ_OP_READ | REQ_SWAP | REQ_SYNC,
		.mem = {
			.type = DM_IO_VMA,
			.offset = 0,
			.ptr.vma = NULL,
		},
		.notify = {
			.fn = swapz_async_lower_read_done,
			.context = slot,
		},
		.client = ctx->io_client,
	};
	int error;

	if (!blocks || first_block >= slot->extent_blocks ||
	    blocks > slot->extent_blocks - first_block ||
	    slot->start_block >= ctx->physical_blocks ||
	    slot->extent_blocks > ctx->physical_blocks - slot->start_block ||
	    !swapz_backing_range_valid(ctx, slot->start_block + first_block,
				       blocks))
		return -EINVAL;
	/* Form the scratch offset only after the extent/block bounds check. */
	req.mem.ptr.vma = slot->engine.read_scratch +
		(size_t)first_block * SWAPZ_BLOCK_BYTES;
	region.bdev = ctx->backing->bdev;
	region.sector = swapz_backing_data_sector(ctx,
					      slot->start_block + first_block);
	region.count = (sector_t)blocks * SWAPZ_SECTORS;
	error = swapz_maybe_inject_read_fault(ctx);
	if (error) {
		slot->lower_error = error;
		slot->lower_submitted = false;
		return error;
	}
	reinit_completion(&slot->lower_done);
	slot->lower_error = 0;
	slot->lower_first_block = first_block;
	slot->lower_blocks = blocks;
	slot->lower_start_ns = ktime_get_ns();
	slot->lower_end_ns = 0;
	slot->lower_submitted = true;
	slot->lower_read_submitted_bytes += (u64)blocks * SWAPZ_BLOCK_BYTES;
	slot->lower_read_submitted_reqs++;
	error = swapz_dm_io(&req, &region, NULL);
	if (error) {
		slot->lower_error = error;
		slot->lower_end_ns = ktime_get_ns();
		slot->lower_submitted = false;
	}
	return error;
}

static int swapz_finish_read_slot_range(struct swapz_read_slot *slot)
{
	int error;

	if (!slot->lower_submitted)
		return slot->lower_error;
	wait_for_completion(&slot->lower_done);
	slot->lower_submitted = false;
	slot->lower_read_wall_ns += swapz_elapsed_ns(
		slot->lower_start_ns, READ_ONCE(slot->lower_end_ns));
	error = READ_ONCE(slot->lower_error);
	if (error)
		return error;
	slot->physical_read_bytes += (u64)slot->lower_blocks * SWAPZ_BLOCK_BYTES;
	slot->physical_read_reqs++;
	if (slot->raw)
		return 0;
	return swapz_engine_seed_read_range(
		&slot->engine, slot->start_block, slot->extent_blocks,
		slot->lower_first_block, slot->lower_blocks);
}


/*
 * Optional diagnostic verification for raw pages, matching the compressed
 * engine's verify-after-write behavior. The raw page has no spare on-media
 * bytes for CRC, so compare a fresh complete lower read to the original
 * data BEFORE swapz_finish_raw publishes mapping authority. This is not an
 * fsync/power-loss guarantee. Disabled in the default performance policy.
 */
static int swapz_verify_raw_write(struct swapz_dm *ctx, swapz_u32 block,
				const u8 *original)
{
	int error;

	if (!ctx->engine.verify_after_write)
		return 0;
	if (!original || ctx->read_page == original)
		return -EINVAL;
	error = swapz_lower_read(ctx, block, 1, ctx->read_page);
	if (error)
		return error;
	ctx->engine.write_verify_read_blocks++;
	return memcmp(ctx->read_page, original, SWAPZ_BLOCK_BYTES) ?
		-EBADMSG : 0;
}

static int swapz_copy_bio(struct bio *bio, void *buffer, bool to_bio)
{
	struct bio_vec vec;
	struct bvec_iter iter;
	size_t offset = 0;

	if (likely(bio->bi_iter.bi_size == SWAPZ_BLOCK_BYTES)) {
		struct bio_vec bv = bio_iter_iovec(bio, bio->bi_iter);
		if (likely(bv.bv_len == SWAPZ_BLOCK_BYTES)) {
			void *mapped = kmap_local_page(bv.bv_page);
			if (to_bio)
				memcpy((u8 *)mapped + bv.bv_offset,
				       buffer, SWAPZ_BLOCK_BYTES);
			else
				memcpy(buffer,
				       (u8 *)mapped + bv.bv_offset, SWAPZ_BLOCK_BYTES);
			kunmap_local(mapped);
			return 0;
		}
	}

	/*
	 * Validate the complete fragmented iterator before modifying either
	 * destination. A malformed tail must not leave an upper READ BIO or a
	 * candidate RAW staging buffer partially overwritten. This extra pass
	 * is confined to the uncommon non-single-vector path above.
	 */
	bio_for_each_segment(vec, bio, iter) {
		if (vec.bv_len > SWAPZ_BLOCK_BYTES - offset)
			return -EINVAL;
		offset += vec.bv_len;
	}
	if (offset != SWAPZ_BLOCK_BYTES)
		return -EINVAL;

	offset = 0;
	bio_for_each_segment(vec, bio, iter) {
		void *mapped = kmap_local_page(vec.bv_page);

		if (to_bio)
			memcpy((u8 *)mapped + vec.bv_offset,
			       (u8 *)buffer + offset, vec.bv_len);
		else
			memcpy((u8 *)buffer + offset,
			       (u8 *)mapped + vec.bv_offset, vec.bv_len);
		kunmap_local(mapped);
		offset += vec.bv_len;
	}
	return 0;
}

/*
 * A normal swap page commonly arrives as one complete 4KiB bvec. Keep that
 * upper page pinned by BIO ownership and map it only for the synchronous
 * LZ4/zero-scan section. Multi-bvec BIOs retain the established copy fallback.
 */
static const u8 *swapz_map_single_bio_input(struct bio *bio, void **mapped)
{
	struct bio_vec only = { 0 };
	struct bio_vec vec;
	struct bvec_iter iter;
	unsigned int segments = 0;

	*mapped = NULL;
	if (likely(bio->bi_iter.bi_size == SWAPZ_BLOCK_BYTES)) {
		struct bio_vec bv = bio_iter_iovec(bio, bio->bi_iter);
		if (likely(bv.bv_len == SWAPZ_BLOCK_BYTES && bv.bv_offset == 0)) {
			*mapped = kmap_local_page(bv.bv_page);
			return *mapped;
		}
	}
	bio_for_each_segment(vec, bio, iter) {
		if (++segments > 1)
			return NULL;
		only = vec;
	}
	if (segments != 1 || only.bv_len != SWAPZ_BLOCK_BYTES ||
	    only.bv_offset != 0)
		return NULL;
	*mapped = kmap_local_page(only.bv_page);
	return *mapped;
}

static int swapz_copy_bio_accounted(struct bio *bio, void *buffer, bool to_bio,
				    u64 *wall_ns, u64 *bytes)
{
	u64 start_ns = ktime_get_ns();
	int error = swapz_copy_bio(bio, buffer, to_bio);

	*wall_ns += swapz_elapsed_ns(start_ns, ktime_get_ns());
	if (!error)
		*bytes += SWAPZ_BLOCK_BYTES;
	return error;
}

static void swapz_memcpy_accounted(void *destination, const void *source,
				   size_t bytes, u64 *wall_ns, u64 *copied_bytes)
{
	u64 start_ns = ktime_get_ns();

	memcpy(destination, source, bytes);
	*wall_ns += swapz_elapsed_ns(start_ns, ktime_get_ns());
	*copied_bytes += bytes;
}
static void swapz_delta64_note_score(struct swapz_delta64_stats *stats,
				     swapz_u32 score)
{
	if (score < 8U)
		stats->score_0_7++;
	else if (score < 16U)
		stats->score_8_15++;
	else if (score < SWAPZ_PREDICTOR_PRODUCTION_THRESHOLD)
		stats->score_16_23++;
	else
		stats->score_ge24++;
}

/*
 * Predictor-first rescue: score before ordinary LZ4. High-score pages run
 * delta64+shuffle8+LZ4 first and candidates <=2024 bytes may be adopted
 * directly, genuinely skipping ordinary LZ4. Larger candidates retain the old
 * strict comparison after ordinary LZ4. Lower scores run ordinary LZ4 first
 * and may enter only the existing packing-cliff route. Rescue candidates are
 * DELTA64_SHUF8: the byte-plane shuffle turns small deltas into long zero
 * planes that LZ4 encodes faster and smaller. candidate_output is free while
 * the transform runs and holds the intermediate delta words.
 */
static int swapz_compress_page(struct swapz_dm *ctx, const u8 *input,
			       u8 *output, u8 *transform_scratch,
			       u8 *candidate_output, void *lz4_workmem,
			       u64 *lz4_wall_ns, swapz_u8 *encoding,
			       struct swapz_delta64_stats *stats,
			       bool *zero)
{
	struct swapz_delta64_route route;
	swapz_u32 score = 0;
	u64 start, now = 0, elapsed, rescue_wall = 0, saved;
	int baseline, candidate = 0;
	bool high_score = false;

	if (!ctx || !input || !output || !lz4_workmem || !lz4_wall_ns ||
	    !encoding || !zero)
		return -EINVAL;
	*encoding = SWAPZ_ENCODING_LZ4;
	*zero = false;

	if (ctx->delta64_rescue_enabled) {
		if (!transform_scratch || !candidate_output || !stats)
			return -EINVAL;
		start = ktime_get_ns();
		score = swapz_predict_delta64_sample_score(input);
		now = ktime_get_ns();
		rescue_wall += swapz_elapsed_ns(start, now);
		high_score = score >= SWAPZ_PREDICTOR_PRODUCTION_THRESHOLD;
		if (high_score) {
			stats->eligible++;
			swapz_delta64_note_score(stats, score);
			stats->classifier_pass++;
			stats->attempts++;
			start = now;
			if (swapz_predict_delta64_shuf8(input, candidate_output,
							transform_scratch)) {
				now = ktime_get_ns();
				elapsed = swapz_elapsed_ns(start, now);
				stats->transform_wall_ns += elapsed;
				stats->transform_calls++;
				rescue_wall += elapsed;
				goto ordinary;
			}
			now = ktime_get_ns();
			elapsed = swapz_elapsed_ns(start, now);
			stats->transform_wall_ns += elapsed;
			stats->transform_calls++;
			rescue_wall += elapsed;
			start = now;
			candidate = LZ4_compress_fast(
				transform_scratch, output, SWAPZ_BLOCK_BYTES,
				SWAPZ_MAX_COMPRESSED, ctx->delta64_lz4_acceleration,
				lz4_workmem);
			now = ktime_get_ns();
			elapsed = swapz_elapsed_ns(start, now);
			*lz4_wall_ns += elapsed;
			rescue_wall += elapsed;
			if (candidate > 0 &&
			    candidate <= (int)SWAPZ_PREDICTOR_RESCUE_MIN_LENGTH) {
				if (candidate <= 64 && swapz_page_is_zero(input)) {
					stats->first_lz4_skipped++;
					stats->wall_ns += rescue_wall;
					*zero = true;
					return candidate;
				}
				*encoding = SWAPZ_ENCODING_DELTA64_SHUF8;
				stats->adopted++;
				stats->direct_adopted++;
				stats->first_lz4_skipped++;
				stats->wall_ns += rescue_wall;
				return candidate;
			}
			/*
			 * Ordinary LZ4 will overwrite output. Preserve only a viable
			 * non-direct candidate for the later strict comparison path.
			 */
			if (candidate > 0)
				memcpy(candidate_output, output, (size_t)candidate);
		}
	}

ordinary:
	start = (ctx->delta64_rescue_enabled && now) ? now : ktime_get_ns();
	baseline = LZ4_compress_fast(input, output, SWAPZ_BLOCK_BYTES,
				     SWAPZ_MAX_COMPRESSED,
				     SWAPZ_LZ4_ORDINARY_ACCELERATION_DEFAULT,
				     lz4_workmem);
	*lz4_wall_ns += swapz_elapsed_ns(start, ktime_get_ns());
	if (baseline > 0 && baseline <= 64 && swapz_page_is_zero(input)) {
		*zero = true;
		if (ctx->delta64_rescue_enabled)
			stats->wall_ns += rescue_wall;
		return baseline;
	}
	if (!ctx->delta64_rescue_enabled)
		return baseline;

	if (high_score) {
		if (!swapz_delta64_candidate_smaller(baseline, candidate) ||
		    !swapz_delta64_route_init(baseline, &route))
			goto out;
	} else if (score < SWAPZ_PREDICTOR_PACK_THRESHOLD) {
		if (baseline > (int)SWAPZ_BLOCK_BYTES ||
		    (baseline > 0 && baseline < 48))
			goto out;
		stats->eligible++;
		if (baseline > 0 &&
		    baseline <= (int)SWAPZ_PREDICTOR_RESCUE_MIN_LENGTH)
			stats->pack_eligible++;
		swapz_delta64_note_score(stats, score);
		goto out;
	} else if (baseline <= 0 ||
		   baseline > (int)SWAPZ_PREDICTOR_RESCUE_MIN_LENGTH) {
		if (baseline <= (int)SWAPZ_BLOCK_BYTES) {
			stats->eligible++;
			swapz_delta64_note_score(stats, score);
		}
		goto out;
	} else {
		if (!swapz_delta64_route_init(baseline, &route))
			goto out;
		stats->eligible++;
		if (route.pack_path)
			stats->pack_eligible++;
		swapz_delta64_note_score(stats, score);
		if (score < route.threshold)
			goto out;
		stats->classifier_pass++;
		stats->attempts++;
		if (route.pack_path)
			stats->pack_attempts++;
		start = ktime_get_ns();
		if (swapz_predict_delta64_shuf8(input, candidate_output,
						transform_scratch)) {
			now = ktime_get_ns();
			elapsed = swapz_elapsed_ns(start, now);
			stats->transform_wall_ns += elapsed;
			stats->transform_calls++;
			rescue_wall += elapsed;
			goto out;
		}
		now = ktime_get_ns();
		elapsed = swapz_elapsed_ns(start, now);
		stats->transform_wall_ns += elapsed;
		stats->transform_calls++;
		rescue_wall += elapsed;
		start = now;
		candidate = LZ4_compress_fast(
			transform_scratch, candidate_output, SWAPZ_BLOCK_BYTES,
			SWAPZ_MAX_COMPRESSED, ctx->delta64_lz4_acceleration,
			lz4_workmem);
		now = ktime_get_ns();
		elapsed = swapz_elapsed_ns(start, now);
		*lz4_wall_ns += elapsed;
		rescue_wall += elapsed;
	}
	if (!swapz_delta64_candidate_smaller(baseline, candidate))
		goto out;
	if (baseline > 0 && route.pack_limit &&
	    candidate <= (int)route.pack_limit)
		stats->pack_cliff_crossings++;
	if (!swapz_delta64_candidate_adoptable(&route, baseline, candidate))
		goto out;
	memcpy(output, candidate_output, (size_t)candidate);
	*encoding = SWAPZ_ENCODING_DELTA64_SHUF8;
	saved = baseline > 0 ? (u64)baseline : SWAPZ_BLOCK_BYTES;
	saved -= (u64)candidate;
	stats->adopted++;
	if (route.pack_path)
		stats->pack_adopted++;
	stats->payload_bytes_saved += saved;
	if (baseline > 0) {
		stats->lz4_rescues++;
		stats->lz4_payload_bytes_saved += saved;
	} else {
		stats->raw_rescues++;
		stats->raw_payload_bytes_saved += saved;
	}
	baseline = candidate;
out:
	stats->wall_ns += rescue_wall;
	return baseline;
}


/* Both asynchronous owners publish this sample with their READY state. */
static int swapz_compress_prepared_page(
	struct swapz_dm *ctx, struct swapz_prepared_page *prepared,
	u8 *predictor_page, u8 *delta64_candidate_page, void *lz4_workmem,
	u64 *lz4_wall_ns, struct swapz_delta64_stats *delta64)
{
	u64 before = *lz4_wall_ns;
	int length;

	length = swapz_compress_page(
		ctx, prepared->raw_bytes, prepared->bytes,
		predictor_page, delta64_candidate_page, lz4_workmem,
		lz4_wall_ns, &prepared->encoding, delta64, &prepared->zero);
	prepared->lz4_wall_ns = *lz4_wall_ns - before;
	return length;
}

/*
 * Claim both resources while admission is serialized. The prepared page has
 * one reference because the submitting task finishes touching it before the
 * ordered owner is released; unlike the background producer, no second slot
 * reference is required. No allocation or lower I/O is allowed here.
 */
static int swapz_claim_submitter_preparation_locked(
	struct swapz_dm *ctx, struct swapz_bio_ref *entry)
{
	struct swapz_prepared_page *prepared;
	int active, lane_slot, observed, page_slot, peak;

	/*
	 * ID169: while a lower WRITE is in flight the bounded background producer
	 * overlaps preparation with lower service, so leave the descriptor to it.
	 * Idle-lane admissions keep submitter preparation. No ownership, queue,
	 * allocation or module-default change; the mapper's fallback is unchanged.
	 */
	if (!ctx->submitter_prepare || !ctx->submitter_lanes ||
	    atomic_read(&ctx->lower_write_active))
		return -1;
	lane_slot = swapz_preparation_claim_slot(&ctx->submitter_lane_free_mask);
	if (lane_slot < 0) {
		ctx->submitter_preparation_lane_misses++;
		return -1;
	}
	page_slot = swapz_preparation_claim_slot(&ctx->preparation_free_mask);
	if (page_slot < 0) {
		ctx->submitter_preparation_page_misses++;
		swapz_preparation_release_slot(&ctx->submitter_lane_free_mask,
					       (unsigned int)lane_slot);
		return -1;
	}

	prepared = &ctx->preparation_pages[page_slot];
	refcount_set(&prepared->refs, 1);
	atomic_set(&prepared->state, SWAPZ_PREPARATION_PREPARING);
	reinit_completion(&prepared->result_ready);
	active = atomic_inc_return(&ctx->preparation_slots_in_use);
	peak = atomic_read(&ctx->preparation_slots_in_use_max);
	while (active > peak) {
		observed = atomic_cmpxchg(&ctx->preparation_slots_in_use_max,
					 peak, active);
		if (observed == peak)
			break;
		peak = observed;
	}
	WRITE_ONCE(entry->prepared_page, prepared);
	WRITE_ONCE(entry->preparation_error, 0);
	atomic_set(&entry->preparation_submitter_active, 1);
	active = atomic_inc_return(&ctx->submitter_preparation_active);
	peak = atomic_read(&ctx->submitter_preparation_active_max);
	while (active > peak) {
		observed = atomic_cmpxchg(&ctx->submitter_preparation_active_max,
					 peak, active);
		if (observed == peak)
			break;
		peak = observed;
	}
	ctx->submitter_preparation_claims++;
	return lane_slot;
}

/*
 * Fill this task's claimed prepared slot from its still-owned upper BIO:
 * stable RAW snapshot, optional LZ4/delta64 payload and payload CRC, then one
 * terminal READY/ERROR publication. Never publishes a mapping, issues lower
 * I/O or completes a BIO. Shared by ID150 preparation and ID175 dispatch.
 */
static void swapz_submitter_prepare_payload(struct swapz_dm *ctx,
					    struct swapz_bio_ref *entry,
					    struct swapz_submitter_lane *lane)
{
	struct swapz_prepared_page *prepared = READ_ONCE(entry->prepared_page);
	const u8 *input;
	void *mapped_input = NULL;
	u64 cpu_start_ns = swapz_worker_cpu_sample();
	u64 section_start;
	u64 wall_start_ns = ktime_get_ns();
	int active, error, final_state, observed, peak, publish_state;

	if (WARN_ON_ONCE(!prepared)) {
		WRITE_ONCE(entry->preparation_error, -EUCLEAN);
		complete_all(&entry->preparation_snapshot_ready);
		swapz_fail(ctx, -EUCLEAN);
		goto out_account;
	}

	input = swapz_map_single_bio_input(entry->bio, &mapped_input);
	if (input) {
		lane->mapped_snapshot_pages++;
		swapz_memcpy_accounted(prepared->raw_bytes, input,
				      SWAPZ_BLOCK_BYTES,
				      &lane->copy_wall_ns, &lane->copy_bytes);
		kunmap_local(mapped_input);
	} else {
		lane->copy_fallback_pages++;
		error = swapz_copy_bio_accounted(entry->bio, prepared->raw_bytes,
					 false, &lane->copy_wall_ns,
					 &lane->copy_bytes);
		if (error) {
			prepared->length = 0;
			atomic_set(&prepared->state, SWAPZ_PREPARATION_ERROR);
			WRITE_ONCE(entry->preparation_error, error);
			complete_all(&entry->preparation_snapshot_ready);
			complete(&prepared->result_ready);
			goto out_account;
		}
	}

	prepared->length = 0;
	prepared->zero = false;
	prepared->payload_crc32c_valid = false;
	prepared->encoding = SWAPZ_ENCODING_LZ4;
	prepared->payload_crc32c = 0;
	complete_all(&entry->preparation_snapshot_ready);

	error = swapz_maybe_inject_codec_fault(
		ctx, SWAPZ_CODEC_FAULT_SUBMITTER);
	if (error) {
		prepared->length = error;
		prepared->lz4_wall_ns = 0;
	} else {
		prepared->length = swapz_compress_prepared_page(
			ctx, prepared,
			lane->predictor_page, lane->delta64_candidate_page,
			lane->lz4_workmem, &lane->lz4_wall_ns, &lane->delta64);
	}
	lane->lz4_attempts++;
	if (prepared->length == 0) {
		lane->lz4_size_bins[5]++;
	} else if (prepared->length > 0) {
		lane->lz4_accepted_bytes += prepared->length;
		if (prepared->length <= 256)
			lane->lz4_size_bins[0]++;
		else if (prepared->length <= 1024)
			lane->lz4_size_bins[1]++;
		else if (prepared->length <= 2048)
			lane->lz4_size_bins[2]++;
		else if (prepared->length <= 3072)
			lane->lz4_size_bins[3]++;
		else
			lane->lz4_size_bins[4]++;
	}
	if (prepared->length > 0 && !prepared->zero) {
		section_start = ktime_get_ns();
		prepared->payload_crc32c =
			swapz_crc32c_bytes(prepared->bytes, prepared->length);
		lane->crc_wall_ns +=
			swapz_elapsed_ns(section_start, ktime_get_ns());
		prepared->payload_crc32c_valid = true;
	}
	final_state = swapz_preparation_codec_result_state(prepared->length);
	if (final_state == SWAPZ_PREPARATION_ERROR) {
		/*
		 * The submitter still owns entry until its active gate clears.
		 * Elect failure before publishing ERROR so a racing completion
		 * cannot report success after the codec error is known.
		 */
		WRITE_ONCE(entry->preparation_error, prepared->length);
		swapz_fail(ctx, prepared->length);
	} else {
		active = atomic_inc_return(&ctx->preparation_ready_current);
	}
	publish_state = swapz_preparation_publish_codec_result(&prepared->state,
							       prepared->length);
	if (final_state == SWAPZ_PREPARATION_ERROR) {
		if (publish_state != SWAPZ_PREPARATION_PREPARING &&
		    publish_state != SWAPZ_PREPARATION_CANCELLED)
			swapz_fail(ctx, -EUCLEAN);
	} else if (publish_state == SWAPZ_PREPARATION_PREPARING) {
		peak = atomic_read(&ctx->preparation_ready_max);
		while (active > peak) {
			observed = atomic_cmpxchg(&ctx->preparation_ready_max,
						 peak, active);
			if (observed == peak)
				break;
			peak = observed;
		}
	} else if (publish_state == SWAPZ_PREPARATION_CANCELLED) {
		atomic_dec(&ctx->preparation_ready_current);
	} else {
		atomic_dec(&ctx->preparation_ready_current);
		swapz_fail(ctx, -EUCLEAN);
	}
	complete(&prepared->result_ready);
	lane->prepared_pages++;

out_account:
	swapz_account_worker_runtime(&lane->wall_ns, wall_start_ns,
				     &lane->cpu_ns, cpu_start_ns);
}

/*
 * The descriptor is already admitted in FIFO order. The ordered worker may be
 * queued concurrently but cannot consume this entry while the active flag is
 * set. swapz_submitter_prepare_payload() publishes every payload field before
 * the terminal preparation state; this task then releases the descriptor as
 * its last entry/prepared-page access.
 */
static void swapz_submitter_prepare_entry(struct swapz_dm *ctx,
					   struct swapz_bio_ref *entry,
					   unsigned int lane_slot)
{
	swapz_submitter_prepare_payload(ctx, entry,
					&ctx->submitter_lanes[lane_slot]);
	/*
	 * After this release store, the worker may complete the BIO and invalidate
	 * dm_per_bio_data. Do not dereference entry or prepared below this point.
	 */
	atomic_set_release(&entry->preparation_submitter_active, 0);
	/*
	 * swapz_map() skipped its admission wake for this descriptor; apply the
	 * same plain retained/non-retained policy here, after the release store.
	 */
	if (ctx->retain_ms) {
		swapz_note_accepted_lower_idle_wake(ctx);
		mod_delayed_work(ctx->workqueue, &ctx->worker, 0);
	} else {
		queue_delayed_work(ctx->workqueue, &ctx->worker, 0);
	}
	/*
	 * Leave the active count while this task still holds its lane, so the
	 * count can never exceed the lane count. Returning the lane is the final
	 * ctx access; swapz_drain() waits for every lane before draining queues.
	 */
	atomic_dec(&ctx->submitter_preparation_active);
	swapz_preparation_release_slot(&ctx->submitter_lane_free_mask, lane_slot);
}

/*
 * Asynchronous compression is restricted to an independent, finite producer.
 * It neither acknowledges nor publishes any write. queue_lock transfers a
 * BIO descriptor from preparation_incoming to this worker, which can then
 * read its still-pinned upper BIO data. The ordered consumer waits on its
 * completion and is solely responsible for recycling prepared_page.
 *
 * The array/free mask caps prepared pages to SWAPZ_MAX_RECORDS even under
 * unlimited incoming BIOs. The producer never waits for a slot while
 * holding queue_lock. Tail claims cannot deadlock the FIFO consumer because
 * the ordered worker can keep stealing unclaimed head entries inline without
 * consuming preparation slots, then releases prepared slots as it reaches
 * already-completed entries in admission order.
 */
static void swapz_preparation_worker(struct work_struct *work)
{
	struct swapz_preparation_lane *lane =
		container_of(work, struct swapz_preparation_lane, work);
	struct swapz_dm *ctx = lane->ctx;
	struct swapz_bio_ref *entry;
	unsigned long flags;
	u64 wall_start_ns = ktime_get_ns();
	u64 cpu_start_ns = swapz_worker_cpu_sample();
	int active, peak, observed;

	active = atomic_inc_return(&ctx->preparation_workers_active);
	peak = atomic_read(&ctx->preparation_workers_active_max);
	while (active > peak) {
		observed = atomic_cmpxchg(&ctx->preparation_workers_active_max,
					 peak, active);
		if (observed == peak)
			break;
		peak = observed;
	}
	for (;;) {
		struct swapz_prepared_page *prepared;
		const u8 *input;
		void *mapped_input = NULL;
		u64 section_start;
		bool tail_claim = false;
		bool lower_write_active;
		bool detached_lower_write;
		bool lower_write_overlap;
		u64 elapsed_ns;
		int final_state, publish_state;
		int error, slot;

		if (!READ_ONCE(ctx->preparation_queued))
			goto out;
		slot = swapz_preparation_claim_slot(&ctx->preparation_free_mask);
		if (slot < 0)
			goto out;
		prepared = &ctx->preparation_pages[slot];
		spin_lock_irqsave(&ctx->queue_lock, flags);
		if (list_empty(&ctx->preparation_incoming)) {
			spin_unlock_irqrestore(&ctx->queue_lock, flags);
			swapz_preparation_release_slot(&ctx->preparation_free_mask, slot);
			goto out;
		}
		lower_write_active = atomic_read(&ctx->lower_write_active);
		detached_lower_write = lower_write_active && swapz_has_inflight(ctx);
		/*
		 * A synchronous lower WRITE blocks the ordered worker, so preparing
		 * its next FIFO head is useful. A detached K=1 WRITE leaves that worker
		 * runnable: preserve the head for inline steal and prepare only a true
		 * tail, avoiding a producer/consumer completion convoy on the same BIO.
		 */
		if (lower_write_active && !detached_lower_write) {
			atomic_set(&ctx->preparation_tail_credit, 0);
			entry = list_first_entry(&ctx->preparation_incoming,
						 struct swapz_bio_ref, preparation_list);
			ctx->preparation_producer_head_claims++;
		} else {
			if (ctx->preparation_queued < SWAPZ_PREPARATION_TAIL_CLAIM_MIN ||
			    list_is_singular(&ctx->preparation_incoming) ||
			    (!detached_lower_write &&
			     !atomic_xchg(&ctx->preparation_tail_credit, 0))) {
				spin_unlock_irqrestore(&ctx->queue_lock, flags);
				swapz_preparation_release_slot(&ctx->preparation_free_mask,
							 slot);
				goto out;
			}
			if (detached_lower_write)
				atomic_set(&ctx->preparation_tail_credit, 0);
			entry = list_last_entry(&ctx->preparation_incoming,
						struct swapz_bio_ref, preparation_list);
			tail_claim = true;
			ctx->preparation_producer_tail_claims++;
		}
		if (ctx->preparation_queued)
			ctx->preparation_queued--;
		list_del_init(&entry->preparation_list);
		refcount_set(&prepared->refs, 2);
		atomic_set(&prepared->state, SWAPZ_PREPARATION_PREPARING);
		reinit_completion(&prepared->result_ready);
		active = atomic_inc_return(&ctx->preparation_slots_in_use);
		peak = atomic_read(&ctx->preparation_slots_in_use_max);
		while (active > peak) {
			observed = atomic_cmpxchg(&ctx->preparation_slots_in_use_max,
						 peak, active);
			if (observed == peak)
				break;
			peak = observed;
		}
		spin_unlock_irqrestore(&ctx->queue_lock, flags);

		input = swapz_map_single_bio_input(entry->bio, &mapped_input);
		if (input) {
			lane->mapped_snapshot_pages++;
			swapz_memcpy_accounted(prepared->raw_bytes, input,
					      SWAPZ_BLOCK_BYTES,
					      &lane->copy_wall_ns, &lane->copy_bytes);
			kunmap_local(mapped_input);
		} else {
			lane->copy_fallback_pages++;
			error = swapz_copy_bio_accounted(entry->bio, prepared->raw_bytes,
						 false, &lane->copy_wall_ns,
						 &lane->copy_bytes);
			if (error) {
				prepared->length = 0;
				atomic_set(&prepared->state, SWAPZ_PREPARATION_ERROR);
				complete(&prepared->result_ready);
				WRITE_ONCE(entry->prepared_page, prepared);
				WRITE_ONCE(entry->preparation_error, error);
				complete_all(&entry->preparation_snapshot_ready);
				swapz_prepared_put(ctx, prepared);
				spin_lock_irqsave(&ctx->queue_lock, flags);
				if (swapz_preparation_owner_wake_allowed(ctx->accepting)) {
					swapz_note_accepted_lower_idle_wake(ctx);
					mod_delayed_work(ctx->workqueue, &ctx->worker, 0);
				}
				spin_unlock_irqrestore(&ctx->queue_lock, flags);
				continue;
			}
		}
		prepared->length = 0;
		prepared->zero = false;
		prepared->payload_crc32c_valid = false;
		prepared->encoding = SWAPZ_ENCODING_LZ4;
		prepared->payload_crc32c = 0;
		WRITE_ONCE(entry->prepared_page, prepared);
		WRITE_ONCE(entry->preparation_error, 0);
		complete_all(&entry->preparation_snapshot_ready);

		lower_write_overlap = atomic_read(&ctx->lower_write_active);
		if (lower_write_overlap)
			lane->prepared_during_lower_write++;
		section_start = lower_write_overlap ? ktime_get_ns() : 0;
		error = swapz_maybe_inject_codec_fault(
			ctx, SWAPZ_CODEC_FAULT_BACKGROUND);
		if (error) {
			prepared->length = error;
			prepared->lz4_wall_ns = 0;
		} else {
			prepared->length = swapz_compress_prepared_page(
				ctx, prepared,
				lane->predictor_page, lane->delta64_candidate_page,
				lane->lz4_workmem, &lane->lz4_wall_ns, &lane->delta64);
		}
		lane->lz4_attempts++;
		if (prepared->length == 0) {
			lane->lz4_size_bins[5]++;
		} else if (prepared->length > 0) {
			lane->lz4_accepted_bytes += prepared->length;
			if (prepared->length <= 256)
				lane->lz4_size_bins[0]++;
			else if (prepared->length <= 1024)
				lane->lz4_size_bins[1]++;
			else if (prepared->length <= 2048)
				lane->lz4_size_bins[2]++;
			else if (prepared->length <= 3072)
				lane->lz4_size_bins[3]++;
			else
				lane->lz4_size_bins[4]++;
		}
		if (section_start) {
			u64 now_ns = ktime_get_ns();
			elapsed_ns = swapz_elapsed_ns(section_start, now_ns);
			if (lower_write_overlap && atomic_read(&ctx->lower_write_active))
				lane->lower_write_overlap_ns += elapsed_ns;
			section_start = now_ns;
		}
		if (prepared->length > 0 && !prepared->zero) {
			if (!section_start)
				section_start = ktime_get_ns();
			prepared->payload_crc32c =
				swapz_crc32c_bytes(prepared->bytes, prepared->length);
			lane->crc_wall_ns +=
				swapz_elapsed_ns(section_start, ktime_get_ns());
			prepared->payload_crc32c_valid = true;
		}
		final_state = swapz_preparation_codec_result_state(prepared->length);
		/*
		 * READY residency is charged before the state publication: the
		 * ordered consumer may decrement it immediately after acquire.
		 * A real codec error is never READY. Elect terminal failure before
		 * publishing ERROR, even if the consumer already chose RAW.
		 * After snapshot_ready the producer must not dereference entry.
		 */
		if (final_state == SWAPZ_PREPARATION_ERROR)
			swapz_fail(ctx, prepared->length);
		else
			active = atomic_inc_return(&ctx->preparation_ready_current);
		publish_state = swapz_preparation_publish_codec_result(
			&prepared->state, prepared->length);
		if (final_state == SWAPZ_PREPARATION_ERROR) {
			if (publish_state != SWAPZ_PREPARATION_PREPARING &&
			    publish_state != SWAPZ_PREPARATION_RAW_SELECTED &&
			    publish_state != SWAPZ_PREPARATION_CANCELLED)
				swapz_fail(ctx, -EUCLEAN);
		} else if (publish_state == SWAPZ_PREPARATION_PREPARING) {
			peak = atomic_read(&ctx->preparation_ready_max);
			while (active > peak) {
				observed = atomic_cmpxchg(&ctx->preparation_ready_max,
							 peak, active);
				if (observed == peak)
					break;
				peak = observed;
			}
		} else {
			atomic_dec(&ctx->preparation_ready_current);
			if (publish_state == SWAPZ_PREPARATION_RAW_SELECTED)
				lane->late_results_discarded++;
			else if (publish_state != SWAPZ_PREPARATION_CANCELLED)
				swapz_fail(ctx, -EUCLEAN);
		}
		complete(&prepared->result_ready);
		lane->prepared_pages++;
		swapz_prepared_put(ctx, prepared);
		spin_lock_irqsave(&ctx->queue_lock, flags);
		if (swapz_preparation_owner_wake_allowed(ctx->accepting)) {
			swapz_note_accepted_lower_idle_wake(ctx);
			mod_delayed_work(ctx->workqueue, &ctx->worker, 0);
		}
		spin_unlock_irqrestore(&ctx->queue_lock, flags);
		if (tail_claim && !atomic_read(&ctx->lower_write_active) &&
		    !atomic_read(&ctx->preparation_tail_credit))
			goto out;
	}
out:
	lane->worker_wall_ns += swapz_elapsed_ns(wall_start_ns, ktime_get_ns());
	lane->worker_cpu_ns += swapz_elapsed_ns(cpu_start_ns,
					       swapz_worker_cpu_sample());
	atomic_dec(&ctx->preparation_workers_active);
}

/*
 * Sort already-accepted, distinct-slot pages into size-complementary pairs.
 * The greedy largest-plus-best-fitting partner is intentionally bounded by
 * 64 records and stable for equal-size/tie cases. The extent engine then
 * optimizes 4/8/16KiB contiguous physical geometry over this order.
 *
 * NEVER reorder across flush/FUA, discard, dependent reads or duplicate slots.
 */
static void swapz_order_window_greedy(struct swapz_dm *ctx)
{
	swapz_u8 position = 0;
	swapz_u8 first_unused = 0;

	memset(ctx->used, 0, ctx->batch_count);
	while (position < ctx->batch_count) {
		int largest = -1, partner = -1;
		int best_slack = INT_MAX;
		int min_length = INT_MAX;
		swapz_u8 i;

		while (first_unused < ctx->batch_count &&
		       (ctx->used[first_unused] || ctx->batch[first_unused].raw))
			first_unused++;

		for (i = first_unused; i < ctx->batch_count; ++i) {
			if (!ctx->used[i] && !ctx->batch[i].raw) {
				if (largest < 0 ||
				    ctx->batch[i].length > ctx->batch[largest].length) {
					if (largest >= 0 &&
					    ctx->batch[largest].length < min_length)
						min_length = ctx->batch[largest].length;
					largest = i;
				} else if (ctx->batch[i].length < min_length) {
					min_length = ctx->batch[i].length;
				}
			}
		}
		/* All raw pages go after the compressed DP-planned prefix so
		 * they can share one physically contiguous, deferred lower run. */
		if (largest < 0)
			break;
		ctx->used[largest] = 1;
		if (largest == (int)first_unused)
			first_unused++;
		ctx->planned_to_batch[position++] = (u8)largest;

		/* Production extents are payload-only; RAM descriptors consume no
		 * backing bytes. Pair against the complete 4KiB payload budget. */
		if (SWAPZ_BLOCK_BYTES - ctx->batch[largest].length >= min_length) {
			const int budget = (int)SWAPZ_BLOCK_BYTES -
				(int)ctx->batch[largest].length;

			for (i = first_unused; i < ctx->batch_count; ++i) {
				int remaining;

				if (ctx->used[i] || ctx->batch[i].raw)
					continue;
				remaining = budget - (int)ctx->batch[i].length;
				if (remaining >= 0 && remaining < best_slack) {
					best_slack = remaining;
					partner = i;
					if (remaining == 0)
						break;
				}
			}
		}
		if (partner >= 0) {
			ctx->used[partner] = 1;
			ctx->planned_to_batch[position++] = (u8)partner;
		}
	}
	/* The unsorted tail contains raw pages in their original order. */
	{
		swapz_u8 index;

		for (index = 0; index < ctx->batch_count; ++index)
			if (!ctx->used[index])
				ctx->planned_to_batch[position++] = index;
	}
}

static void swapz_order_window(struct swapz_dm *ctx)
{
	swapz_u8 position;

	if (swapz_window_uniform_compressed(ctx->batch, ctx->batch_count)) {
		/* Equal compressed lengths imply stable greedy identity order,
		 * regardless of whether two records share a 4KiB extent.
		 * Avoid scanning every already-consumed record at every step.
		 * The actual extent planner and commit gate are UNCHANGED. */
		for (position = 0; position < ctx->batch_count; ++position)
			ctx->planned_to_batch[position] = position;
	} else {
		swapz_order_window_greedy(ctx);
	}
	for (position = 0; position < ctx->batch_count; ++position) {
		swapz_u8 index = ctx->planned_to_batch[position];

		if (index != position)
			ctx->reordered_records++;
		ctx->planned[position] = (struct swapz_compressed_page) {
			.logical_page = ctx->batch[index].logical,
			.payload = ctx->batch_bytes + (size_t)index * SWAPZ_BLOCK_BYTES,
			.payload_crc32c = ctx->batch[index].payload_crc32c,
			.length = ctx->batch[index].length,
			.payload_crc32c_valid =
				ctx->batch[index].payload_crc32c_valid,
			.encoding = ctx->batch[index].encoding,
			.raw = ctx->batch[index].raw,
		};
	}
}

/*
 * Size-classed live relocation. The victim is NEVER erased by this function.
 * Instead, every live logical map is re-encoded into a new, fully completed
 * physical extent (or raw block), then old per-extent liveness is decremented.
 * Only after a final mapping+refcount scan proves the victim wholly dead may
 * the normal allocator reuse it. All callbacks are synchronous, under one
 * serialized worker; NO recursive GC calls can occur.
 */
static void swapz_gc_sort(struct swapz_dm *ctx)
{
	swapz_u8 position = 0, i;
	swapz_u8 first_unused = 0;

	if (swapz_window_uniform_compressed(ctx->gc_pending, ctx->gc_count)) {
		for (position = 0; position < ctx->gc_count; ++position)
			ctx->gc_to_pending[position] = position;
		goto materialize;
	}
	memset(ctx->gc_used, 0, ctx->gc_count);
	while (position < ctx->gc_count) {
		int largest = -1, partner = -1, slack_best = INT_MAX;
		int min_length = INT_MAX;

		while (first_unused < ctx->gc_count && ctx->gc_used[first_unused])
			first_unused++;

		for (i = first_unused; i < ctx->gc_count; ++i) {
			if (!ctx->gc_used[i]) {
				if (largest < 0 || ctx->gc_pending[i].length >
				    ctx->gc_pending[largest].length) {
					if (largest >= 0 &&
					    ctx->gc_pending[largest].length < min_length)
						min_length = ctx->gc_pending[largest].length;
					largest = i;
				} else if (ctx->gc_pending[i].length < min_length) {
					min_length = ctx->gc_pending[i].length;
				}
			}
		}
		if (largest < 0)
			break;
		ctx->gc_used[largest] = 1;
		if (largest == (int)first_unused)
			first_unused++;
		ctx->gc_to_pending[position++] = largest;
		/* GC repacks the same payload-only extent representation as
		 * foreground writes; volatile descriptors consume no media space. */
		if (SWAPZ_BLOCK_BYTES - ctx->gc_pending[largest].length >= min_length) {
			const int budget = (int)SWAPZ_BLOCK_BYTES -
				(int)ctx->gc_pending[largest].length;

			for (i = first_unused; i < ctx->gc_count; ++i) {
				int slack;

				if (ctx->gc_used[i])
					continue;
				slack = budget - (int)ctx->gc_pending[i].length;
				if (slack >= 0 && slack < slack_best) {
					slack_best = slack;
					partner = i;
					if (slack == 0)
						break;
				}
			}
		}
		if (partner >= 0) {
			ctx->gc_used[partner] = 1;
			ctx->gc_to_pending[position++] = partner;
		}
	}
materialize:
	for (position = 0; position < ctx->gc_count; ++position) {
		swapz_u8 index = ctx->gc_to_pending[position];

		ctx->gc_planned[position] = (struct swapz_compressed_page) {
			.logical_page = ctx->gc_pending[index].logical,
			.payload = ctx->gc_bytes_store +
				(size_t)index * SWAPZ_BLOCK_BYTES,
			.payload_crc32c = ctx->gc_pending[index].payload_crc32c,
			.length = ctx->gc_pending[index].length,
			.payload_crc32c_valid =
				ctx->gc_pending[index].payload_crc32c_valid,
			.encoding = ctx->gc_pending[index].encoding,
		};
	}
}

static int swapz_gc_flush(struct swapz_dm *ctx)
{
	swapz_u8 completed = 0;
	int error;

	if (!ctx->gc_count)
		return 0;
	swapz_gc_sort(ctx);
	error = swapz_engine_write_window_batched(&ctx->engine, ctx->gc_planned,
					 ctx->gc_count, &completed);
	ctx->gc_pages += completed;
	ctx->gc_count = 0;
	/*
	 * The engine may preserve an earlier lower/replay errno while a later
	 * finalization failure leaves authority ownership unresolved. GC normally
	 * retries lower EIO, so explicitly make this combination terminal rather
	 * than misclassifying uncertain ownership as recoverable.
	 */
	if (error && (ctx->authority.in_flight ||
		      ctx->authority.batch_replaying ||
		      ctx->authority.batch_pending))
		swapz_fail_at(ctx, error, "write",
			      swapz_failure_category(error),
			      "gc-engine-finalization");
	return error;
}

static int swapz_gc_move_raw(struct swapz_dm *ctx, swapz_u32 logical,
			   const struct swapz_map *old)
{
	struct swapz_tx *transaction = &ctx->raw_io_transaction;
	swapz_u8 completed = 0;
	int error, finish_error;

	if (old->extent_blocks != 1 || old->start_block >= ctx->physical_blocks)
		return -EUCLEAN;
	error = swapz_lower_read(ctx, old->start_block, 1, ctx->input_page);
	if (error)
		return error;
	/* Never propagate a corrupted raw page into a new GC location. */
	error = swapz_verify_raw(&ctx->authority, logical, ctx->input_page);
	if (error)
		return error;
	error = swapz_stage(&ctx->authority, &logical, 1, 1, transaction);
	if (error)
		return error;
	error = swapz_lower_write(ctx, transaction->start_block, 1,
				ctx->input_page, &completed);
	if (!error && completed == 1)
		error = swapz_verify_raw_write(ctx, transaction->start_block,
					   ctx->input_page);
	finish_error = swapz_finish_raw(&ctx->authority, transaction, ctx->input_page,
				      completed, error);
	if (finish_error && (finish_error != error || ctx->authority.in_flight))
		swapz_fail_at(ctx, error < 0 ? error : finish_error, "write",
			      swapz_failure_category(
				      error < 0 ? error : finish_error),
			      "gc-raw-finalization");
	error = swapz_preserve_first_error(error, finish_error);
	if (!error)
		ctx->gc_pages++;
	return error;
}

/*
 * Evaluate actual authoritative compressed payload BYTES from RAM metadata,
 * rather than treating a live 200-byte record like a live 4096-byte raw
 * page. This is a conservative cost estimate, not a prediction of the
 * optimizer's final physical extent count or actual read amplification.
 * It can be switched to the old count heuristic for matched benchmarks.
 */
static int swapz_gc_choose_victim(struct swapz_dm *ctx, swapz_u32 *victim)
{
	swapz_u32 scan, segment, selected = ~(swapz_u32)0;
	swapz_u32 start_probe = ctx->authority.next_segment_probe;
	swapz_u32 best = ~(swapz_u32)0;
	swapz_u16 best_count = ~(swapz_u16)0;

	ctx->gc_choose_calls++;
	if (ctx->authority.segment_gc_live_bytes != ctx->gc_scores ||
	    ctx->authority.segment_gc_io_cost != ctx->gc_io_scores ||
	    ctx->authority.segment_gc_min_live_blocks !=
		    ctx->gc_min_live_blocks ||
	    ctx->authority.segment_mapped_pages != ctx->segment_mapped_pages)
		return -EUCLEAN;
	if (!ctx->segment_count)
		return -ENOSPC;
	/*
	 * A full candidate sweep can span many thousands of segments.
	 * Divide once for its starting point; preserve circular scan order
	 * without a remainder calculation on every candidate.
	 */
	for (scan = 0, segment = start_probe % ctx->segment_count;
	     scan < ctx->segment_count;
	     ++scan, segment = segment + 1U == ctx->segment_count ?
			      0U : segment + 1U) {
		swapz_u32 mapped = ctx->segment_mapped_pages[segment];
		swapz_u16 count;
		swapz_u32 score;

		ctx->gc_choose_segment_entries++;
		if (mapped > (swapz_u32)(swapz_u16)~0U)
			return -EUCLEAN;
		count = (swapz_u16)mapped;
		if (!count) {
			if (ctx->gc_scores[segment] ||
			    ctx->gc_io_scores[segment] ||
			    ctx->gc_min_live_blocks[segment])
				return -EUCLEAN;
			continue;
		}
		if (!ctx->gc_scores[segment] || !ctx->gc_io_scores[segment] ||
		    ctx->gc_min_live_blocks[segment] > count)
			return -EUCLEAN;
		if (!ctx->segment_roles[segment] ||
		    segment == ctx->authority.open_segment)
			continue;
		if (!swapz_gc_candidate_can_free_block(ctx->gc_scores[segment],
					      ctx->gc_min_live_blocks[segment])) {
			ctx->gc_no_headroom_skips++;
			continue;
		}
		switch (ctx->gc_cost_policy) {
		case 0:
			score = count;
			break;
		case 1:
			score = ctx->gc_scores[segment];
			break;
		default:
			score = ctx->gc_io_scores[segment];
			break;
		}
		if (swapz_gc_prefer(score, count, best, best_count)) {
			best = score;
			best_count = count;
			selected = segment;
		}
	}
	if (selected == ~(swapz_u32)0)
		return -ENOSPC;
	*victim = selected;
	ctx->gc_selected_live_bytes += ctx->gc_scores[selected];
	ctx->gc_selected_live_records += ctx->segment_mapped_pages[selected];
	ctx->gc_selected_io_cost += ctx->gc_io_scores[selected];
	return 0;
}

static int swapz_gc_relocate_one(struct swapz_dm *ctx, swapz_u32 victim,
				 swapz_u32 logical)
{
	struct swapz_map snapshot;
	swapz_u16 length;
	int error;

	if (logical >= ctx->logical_pages)
		return -EUCLEAN;
	snapshot = ctx->maps[logical];
	if (!snapshot.valid || snapshot.start_block >= ctx->physical_blocks ||
	    snapshot.start_block / SWAPZ_SEGMENT_BLOCKS != victim)
		return -EUCLEAN;
#if defined(SWAPZ_ROUND090_SELECTED_DM_COMPOSITION_TEST)
	if (snapshot.state & SWAPZ_MAP_ORIGINAL) {
		const struct swapz_shared_original_record *record;
		u64 pin;
		int release_error;

		if (!ctx->original_storage)
			return -EOPNOTSUPP;
		error = swapz_gc_flush(ctx);
		if (error)
			return error;
		error = swapz_shared_original_pin(&ctx->authority, logical, &pin);
		if (error)
			return error;
		record = swapz_shared_original_view(&ctx->authority, pin);
		if (!record || record->spec.gc_epoch == U64_MAX)
			error = -ESTALE;
		else {
			swapz_invalidate_read_caches(ctx);
			error = swapz_shared_storage_relocate(ctx->original_storage,
					pin, record->spec.gc_epoch + 1);
		}
		release_error = swapz_shared_original_put(&ctx->authority, pin);
		return error ? error : release_error;
	}
#endif
	if (snapshot.raw) {
		error = swapz_gc_flush(ctx);
		if (error)
			return error;
		return swapz_gc_move_raw(ctx, logical, &snapshot);
	}
	error = swapz_engine_read_page(&ctx->engine, logical,
				      ctx->read_compressed,
				      SWAPZ_BLOCK_BYTES, &length);
	if (error)
		return error;
	if (!length || length > SWAPZ_MAX_COMPRESSED)
		return -EUCLEAN;
	memcpy(ctx->gc_bytes_store +
	       (size_t)ctx->gc_count * SWAPZ_BLOCK_BYTES,
	       ctx->read_compressed, length);
	ctx->gc_pending[ctx->gc_count++] =
		(struct swapz_pending_bio) {
			.bio = NULL,
			.logical = logical,
			.payload_crc32c =
				ctx->engine.read_validated_payload_crc32c,
			.length = length,
			.payload_crc32c_valid = 1,
			.encoding = swapz_map_encoding(&snapshot),
		};
	if (ctx->gc_count == SWAPZ_MAX_RECORDS)
		return swapz_gc_flush(ctx);
	return 0;
}

static void swapz_gc_recovery_clear(struct swapz_dm *ctx)
{
	struct swapz_gc_recovery *recovery = &ctx->gc_recovery;

	recovery->victim = ~(swapz_u32)0;
	recovery->destination = ~(swapz_u32)0;
	recovery->forbidden_open = ~(swapz_u32)0;
	recovery->next_segment_probe = ~(swapz_u32)0;
	recovery->minimum_next_block = ~(swapz_u32)0;
	recovery->active = false;
}

static int swapz_gc_recovery_validate(const struct swapz_dm *ctx)
{
	const struct swapz_authority *a = &ctx->authority;
	const struct swapz_gc_recovery *recovery = &ctx->gc_recovery;
	swapz_u32 destination_start;

	if (!recovery->active)
		return a->gc_allocation ? -EUCLEAN : 0;
	if (!a->gc_allocation ||
	    a->segment_foreground != ctx->segment_roles ||
	    a->segment_count != ctx->segment_count ||
	    recovery->victim >= ctx->segment_count ||
	    recovery->destination >= ctx->segment_count ||
	    recovery->victim == recovery->destination ||
	    a->gc_forbidden_victim != recovery->victim ||
	    a->gc_destination != recovery->destination ||
	    a->gc_forbidden_open != recovery->forbidden_open ||
	    a->open_segment != recovery->destination ||
	    a->next_segment_probe != recovery->next_segment_probe ||
	    !ctx->segment_roles[recovery->victim] ||
	    ctx->segment_roles[recovery->destination])
		return -EUCLEAN;
	destination_start = recovery->destination * SWAPZ_SEGMENT_BLOCKS;
	if (recovery->minimum_next_block < destination_start ||
	    recovery->minimum_next_block >
		    destination_start + SWAPZ_SEGMENT_BLOCKS ||
	    a->next_block < recovery->minimum_next_block ||
	    a->next_block > destination_start + SWAPZ_SEGMENT_BLOCKS)
		return -EUCLEAN;
	return 0;
}

static int swapz_gc_recovery_record(struct swapz_dm *ctx, swapz_u32 victim)
{
	struct swapz_authority *a = &ctx->authority;
	struct swapz_gc_recovery *recovery = &ctx->gc_recovery;

	if (recovery->active)
		return -EUCLEAN;
	recovery->victim = victim;
	recovery->destination = a->gc_destination;
	recovery->forbidden_open = a->gc_forbidden_open;
	recovery->next_segment_probe = a->next_segment_probe;
	recovery->minimum_next_block = a->next_block;
	recovery->active = true;
	return swapz_gc_recovery_validate(ctx);
}

/*
 * Rebind the worker token only after authority has atomically rolled a full
 * recovery destination forward. The old destination becomes the next victim;
 * the verified-dead old victim becomes the next destination. Foreground
 * mutation remains fenced because gc_recovery.active never drops.
 */
static int swapz_gc_recovery_advance_destination(struct swapz_dm *ctx)
{
	struct swapz_authority *a = &ctx->authority;
	struct swapz_gc_recovery *recovery = &ctx->gc_recovery;
	swapz_u32 blocked_destination, victim;
	int error;

	error = swapz_gc_recovery_validate(ctx);
	if (error)
		return error;
	if (!ctx->gc_reserve_segments_current)
		return -EUCLEAN;
	if (ctx->gc_reserve_segments_current == 1U)
		return -ENOSPC;
	blocked_destination = recovery->destination;
	victim = recovery->victim;
	error = swapz_gc_advance_rotation_destination(
		a, blocked_destination);
	if (error)
		return error;
	if (a->gc_forbidden_victim != victim ||
	    a->gc_destination == blocked_destination ||
	    !ctx->segment_roles[blocked_destination] ||
	    ctx->segment_roles[a->gc_destination])
		return -EUCLEAN;

	recovery->destination = a->gc_destination;
	recovery->next_segment_probe = a->next_segment_probe;
	recovery->minimum_next_block = a->next_block;
	error = swapz_gc_recovery_validate(ctx);
	if (error)
		return error;
	ctx->gc_reserve_segments_current--;
	if (ctx->gc_destination_advances != U64_MAX)
		ctx->gc_destination_advances++;
	return 0;
}

static int swapz_gc_recovery_roll_forward(struct swapz_dm *ctx)
{
	struct swapz_authority *a = &ctx->authority;
	struct swapz_gc_recovery *recovery = &ctx->gc_recovery;
	swapz_u32 exhausted_destination, source_start, logical, offset;
	int error;

	error = swapz_gc_recovery_validate(ctx);
	if (error)
		return error;

	/*
	 * The exceptional roll-forward may recycle the previous GC victim.
	 * Do not rely solely on segment_mapped_pages or physical refcounts:
	 * independently check every authoritative map before the recycle hook
	 * can discard or reuse a possibly referenced segment. This full scan
	 * is deliberately outside the normal survivor-scaled GC hot path.
	 */
	if (a->segment_mapped_pages &&
	    a->segment_mapped_pages[recovery->victim])
		return -EUCLEAN;
	for (logical = 0; logical < ctx->logical_pages; ++logical) {
		const struct swapz_map *mapping = &ctx->maps[logical];

		if (mapping->valid &&
		    (mapping->start_block >= ctx->physical_blocks ||
		     mapping->start_block / SWAPZ_SEGMENT_BLOCKS ==
			     recovery->victim))
			return -EUCLEAN;
		if (!(logical & 4095U))
			cond_resched();
	}
	source_start = recovery->victim * SWAPZ_SEGMENT_BLOCKS;
	for (offset = 0; offset < SWAPZ_SEGMENT_BLOCKS; ++offset)
		if (a->live_records[source_start + offset])
			return -EUCLEAN;

	exhausted_destination = recovery->destination;
	error = swapz_gc_roll_forward_rotation(a, exhausted_destination);
	if (error)
		return error;

	recovery->victim = exhausted_destination;
	recovery->destination = a->gc_destination;
	recovery->forbidden_open = a->gc_forbidden_open;
	recovery->next_segment_probe = a->next_segment_probe;
	recovery->minimum_next_block = a->next_block;
	error = swapz_gc_recovery_validate(ctx);
	if (error)
		return error;
	if (ctx->gc_roll_forwards != U64_MAX)
		ctx->gc_roll_forwards++;
	return 0;
}

static int swapz_gc_compact_one_inner(struct swapz_dm *ctx)
{
	struct swapz_authority *a = &ctx->authority;
	swapz_u32 old_next = a->next_block;
	swapz_u32 old_open = a->open_segment;
	swapz_u32 old_probe = a->next_segment_probe;
	swapz_u32 victim, logical, block;
	swapz_u32 expected_victim_pages = 0, visited_victim_pages = 0;
	u64 before_read, before_write;
	u64 before_read_reqs, before_write_reqs;
	u64 choose_start;
	bool rotation_committed = false;
	bool recovery_rebound = false;
	int error;

	/*
	 * GC may only run after every deferred contiguous lower WRITE has been
	 * completely replayed or aborted. A retained recovery owns its exact
	 * victim/destination until commit; foreground mutation is fenced by the
	 * serialized worker before another WRITE or DISCARD can reach authority.
	 */
	if (a->in_flight || a->batch_pending || a->batch_replaying)
		return -EBUSY;
	if (ctx->gc_recovery.active) {
		error = swapz_gc_recovery_validate(ctx);
		if (error) {
			swapz_fail(ctx, error);
			return error;
		}
		victim = ctx->gc_recovery.victim;
		/*
		 * A full owned destination cannot itself become useful foreground.
		 * If the original victim is already fully evacuated, roll the
		 * authenticated recovery forward: the full destination becomes the
		 * next victim and the verified-dead old victim becomes its reserve.
		 * One bounded handoff occurs per foreground retry; persistent lower
		 * errors therefore still fail closed without an internal spin loop.
		 */
		if (a->next_block ==
		    (ctx->gc_recovery.destination + 1U) * SWAPZ_SEGMENT_BLOCKS) {
			/*
			 * Preserve the reserve pool when the original victim is already
			 * empty. If it is still live, the full destination cannot become
			 * useful foreground without first claiming another reserve.
			 */
			if (a->segment_mapped_pages &&
			    a->segment_mapped_pages[victim])
				error = swapz_gc_recovery_advance_destination(ctx);
			else
				error = swapz_gc_recovery_roll_forward(ctx);
			if (error == -ENOSPC) {
				error = -EUCLEAN;
				swapz_fail(ctx, error);
			}
			if (error)
				return error;
			recovery_rebound = true;
			victim = ctx->gc_recovery.victim;
		}
	} else {
		if (a->gc_allocation) {
			/* An authority-side rotation without the worker token is stale
			 * or unrelated state. Never adopt it opportunistically. */
			swapz_fail(ctx, -EUCLEAN);
			return -EUCLEAN;
		}
		choose_start = ktime_get_ns();
		error = swapz_gc_choose_victim(ctx, &victim);
		ctx->gc_choose_wall_ns +=
			swapz_elapsed_ns(choose_start, ktime_get_ns());
		if (error)
			return error;
	}
	before_read = ctx->physical_read_bytes;
	before_write = ctx->physical_write_bytes;
	before_read_reqs = ctx->physical_read_reqs;
	before_write_reqs = ctx->physical_write_reqs;

	if (!ctx->gc_recovery.active) {
		/*
		 * Copying GC: choose exactly ONE wholly dead reserve segment. Once
		 * begin succeeds, the cursor becomes recovery-owned and is never
		 * restored after a lower/publication failure: published mappings may
		 * already make this reserve authoritative.
		 */
		error = swapz_gc_begin_rotation(a, victim);
		if (error) {
			/* begin_rotation may temporarily clear OPEN while searching. No
			 * relocation was published, so restoring the saved foreground
			 * cursor is still safe on this pre-ownership failure. */
			a->next_block = old_next;
			a->open_segment = old_open;
			a->next_segment_probe = old_probe;
			goto out;
		}
		error = swapz_gc_recovery_record(ctx, victim);
		if (error) {
			swapz_fail(ctx, error);
			goto out;
		}
	}
retry_relocation:
	ctx->gc_count = 0;
	expected_victim_pages = 0;
	visited_victim_pages = 0;
	if (a->segment_mapped_pages)
		expected_victim_pages = a->segment_mapped_pages[victim];

	if (a->segment_first_page && a->page_next_in_segment) {
		const swapz_u32 none = ~(swapz_u32)0;

		logical = a->segment_first_page[victim];
		while (logical != none) {
			swapz_u32 next;

			if (logical >= ctx->logical_pages ||
			    visited_victim_pages >= expected_victim_pages ||
			    visited_victim_pages >= ctx->logical_pages) {
				error = -EUCLEAN;
				goto out;
			}
			next = a->page_next_in_segment[logical];
			ctx->gc_relocation_map_entries++;
			visited_victim_pages++;
			if (!(visited_victim_pages & 63U))
				cond_resched();
			error = swapz_gc_relocate_one(ctx, victim, logical);
			if (error)
				goto out;
			logical = next;
		}
		if (visited_victim_pages != expected_victim_pages) {
			error = -EUCLEAN;
			goto out;
		}
	} else {
		for (logical = 0; logical < ctx->logical_pages; ++logical) {
			const struct swapz_map *snapshot = &ctx->maps[logical];

			ctx->gc_relocation_map_entries++;
			if (!(logical & 63U))
				cond_resched();
			if (!snapshot->valid ||
			    snapshot->start_block / SWAPZ_SEGMENT_BLOCKS != victim)
				continue;
			error = swapz_gc_relocate_one(ctx, victim, logical);
			if (error)
				goto out;
		}
	}
	error = swapz_gc_flush(ctx);
	if (error)
		goto out;

	/*
	 * Do not deem the victim reclaimable merely because GC wrote some
	 * replacements. Independently verify no live mapping and no physical
	 * liveness record remain in the original segment. If this test fails,
	 * return an error without recycling any physical bytes.
	 */
	if (a->segment_mapped_pages) {
		if (victim >= a->segment_count ||
		    a->segment_mapped_pages[victim]) {
			error = -EUCLEAN;
			goto out;
		}
	} else {
		for (logical = 0; logical < ctx->logical_pages; ++logical) {
			const struct swapz_map *m = &ctx->maps[logical];

			if (m->valid &&
			    m->start_block / SWAPZ_SEGMENT_BLOCKS == victim) {
				error = -EUCLEAN;
				goto out;
			}
		}
	}
	for (block = victim * SWAPZ_SEGMENT_BLOCKS;
	     block < (victim + 1) * SWAPZ_SEGMENT_BLOCKS; ++block) {
		if (a->live_records[block]) {
			error = -EUCLEAN;
			goto out;
		}
	}
	/* Atomically exchange reserve/foreground ownership only after ALL
	 * authoritative mappings and live refcounts vacate the victim. */
	{
		swapz_u32 destination = a->gc_destination;

		error = swapz_gc_commit_rotation(a, victim);
		if (error)
			goto out;
		rotation_committed = true;
		swapz_gc_recovery_clear(ctx);
		/* Only now is the old foreground victim a dead reserve. */
		error = swapz_discard_dead_segment(ctx, victim);
		if (error) {
			swapz_fail(ctx, error);
			goto out;
		}
		ctx->last_gc_victim = victim;
		ctx->last_gc_destination = destination;
		if (ctx->gc_segment_evictions[victim] != U32_MAX)
			ctx->gc_segment_evictions[victim]++;
		ctx->gc_role_rotations++;
	}
	ctx->gc_victims++;
out:
	/*
	 * A compressed 2/4-block extent can fail allocation with one to three
	 * physical tail blocks still unused. Numerical fullness is therefore not
	 * a sufficient recovery trigger. Advance into one separately proven dead
	 * reserve, rebind the exact worker token, and restart the survivor scan.
	 * One destination/role handoff per worker call keeps this path bounded.
	 */
	if (error == -ENOSPC && !rotation_committed &&
	    ctx->gc_recovery.active && !recovery_rebound &&
	    a->next_block <
		(ctx->gc_recovery.destination + 1U) * SWAPZ_SEGMENT_BLOCKS) {
		ctx->gc_count = 0;
		error = swapz_gc_recovery_advance_destination(ctx);
		if (!error) {
			recovery_rebound = true;
			victim = ctx->gc_recovery.victim;
			goto retry_relocation;
		}
		if (error == -ENOSPC) {
			/* Foreground mutation is fenced by this token, so with no spare
			 * reserve the same non-fitting extent can never make progress. */
			error = -EUCLEAN;
			swapz_fail(ctx, error);
		}
	}
	ctx->gc_read_bytes += ctx->physical_read_bytes - before_read;
	ctx->gc_write_bytes += ctx->physical_write_bytes - before_write;
	ctx->gc_read_reqs += ctx->physical_read_reqs - before_read_reqs;
	ctx->gc_write_reqs += ctx->physical_write_reqs - before_write_reqs;
	ctx->gc_count = 0;
	if (!rotation_committed && ctx->gc_recovery.active &&
	    a->next_block > ctx->gc_recovery.minimum_next_block)
		ctx->gc_recovery.minimum_next_block = a->next_block;
	if (error && !rotation_committed && ctx->gc_recovery.active) {
		/*
		 * Keep the exact active destination and its monotonic cursor. Current
		 * victim membership is re-read on the next attempt, so already-
		 * published relocations are skipped while failed/uncertain blocks
		 * remain quarantined. A completely full destination is rolled
		 * forward only after its original victim is independently proven
		 * dead; otherwise the same authenticated state remains fail-closed.
		 */
		WARN_ON_ONCE(a->gc_destination != ctx->gc_recovery.destination);
	}
	return error;
}

/* Measure every foreground compaction attempt in one place, including RAW
 * callers and failed/no-headroom attempts. The metric is wall residency of the
 * existing serialized GC path, not scheduler CPU time. */
static int swapz_gc_compact_one(struct swapz_dm *ctx)
{
	u64 start_ns = ktime_get_ns();
	int error = swapz_gc_compact_one_inner(ctx);

	ctx->gc_wall_ns += swapz_elapsed_ns(start_ns, ktime_get_ns());
	/*
	 * The active recovery token proves ownership, NOT that every failure
	 * was a transient lower-I/O fault. dm_io's failed completion is -EIO;
	 * -ENOSPC remains a per-write capacity result. A corrupted source
	 * record, invalid authority transaction, unsupported lower operation
	 * or inconsistent GC state must instead fail the target closed.
	 *
	 * Classify here for both the packed-window and standalone RAW callers,
	 * before either caller can suppress swapz_fail() based on recovery.
	 */
	if (error && error != -EIO && error != -ENOSPC &&
	    ctx->gc_recovery.active)
		swapz_fail(ctx, error);
	return error;
}

/*
 * Foreground authority mutation must not enter an owned GC destination.
 * READs remain safe because every published generation stays authoritative.
 */
static int swapz_gc_require_foreground(struct swapz_dm *ctx)
{
	if (!ctx->gc_recovery.active && !ctx->authority.gc_allocation)
		return 0;
	return swapz_gc_compact_one(ctx);
}


static void swapz_window_admit_clock(struct swapz_dm *ctx)
{
	/* Serialized worker: do not refresh the start for later records. */
	if (!ctx->batch_count)
		ctx->window_first_ns = ktime_get_ns();
	/* The newly staged WRITE follows and invalidates any earlier READ. */
	ctx->retained_post_pack_read_boundary = false;
}

static void swapz_account_single_tail_terminal(struct swapz_dm *ctx,
					       bool companion,
					       bool deadline);

static int swapz_flush_window(struct swapz_dm *ctx)
{
	struct swapz_ack_dwell_batch acknowledgements = {};
	swapz_u8 committed = 0, index, count = ctx->batch_count;
	swapz_u8 gc_attempts = 0;
	bool needs_fua = false;
	bool packed_close = ctx->next_window_close == SWAPZ_CLOSE_PACK_READY;
	enum swapz_pack_close_cause pack_close_cause =
		ctx->next_pack_close_cause;
	enum swapz_burst_close_site burst_close_site =
		ctx->next_burst_close_site;
	swapz_u8 burst_close_target = ctx->next_burst_close_target;
	swapz_u8 tail_target_at_close = ctx->retained_tail_target;
	bool win1_pack_tail_target = count == 1U && packed_close &&
		ctx->retained_tail_target == 1U;
	bool win1_pack_read_bypass = count == 1U && packed_close &&
		!ctx->retained_tail_target && ctx->retained_window_read_bypasses;
	bool win1_pack_wave_interrupted = count == 1U && packed_close &&
		!ctx->retained_tail_target && !ctx->retained_window_read_bypasses &&
		ctx->retained_wave_interrupted;
	bool accepted_burst_extended = ctx->accepted_burst_pack_ready;
	enum swapz_window_close_reason close_reason = ctx->next_window_close;
	swapz_u8 planning_read_cap = ctx->engine.max_read_blocks_per_record;
	u64 end_ns, open_age_ns, section_start;
	bool interrupted_close =
		close_reason == SWAPZ_CLOSE_ZERO ||
		close_reason == SWAPZ_CLOSE_DUPLICATE ||
		close_reason == SWAPZ_CLOSE_RAW ||
		close_reason == SWAPZ_CLOSE_READ_CONFLICT ||
		close_reason == SWAPZ_CLOSE_READ_UNRELATED;
	bool ordering_boundary =
		close_reason == SWAPZ_CLOSE_FUA ||
		close_reason == SWAPZ_CLOSE_PREFLUSH ||
		close_reason == SWAPZ_CLOSE_DISCARD ||
		close_reason == SWAPZ_CLOSE_SHUTDOWN ||
		close_reason == SWAPZ_CLOSE_OTHER;
	bool hard_boundary =
		ordering_boundary ||
		close_reason == SWAPZ_CLOSE_DEADLINE ||
		close_reason == SWAPZ_CLOSE_IDLE ||
		close_reason == SWAPZ_CLOSE_QUANTUM;
	bool chain_continues;
	bool deferred_single_tail = ctx->retained_single_tail_deferred;
	bool async_submitted = false;
	bool recoverable_gc_error = false;
	bool async_detach_ready;
	struct swapz_inflight_write *detached_inflight = NULL;
	int error = 0;

	/*
	 * An empty flush cannot form another physical run. Preserve the original
	 * drain boundary for empty barriers/reads; a nonempty write window decides
	 * below whether the depth=2 diagnostic can safely append one more run.
	 */
	if (!count && swapz_has_inflight(ctx)) {
		error = swapz_finalize_all_inflight(ctx, true);
		if (error)
			return error;
	}
	/*
	 * Learned singleton bypass describes one uninterrupted admission stream.
	 * Explicit ordering boundaries end that stream even when they carry no
	 * data window, while ordinary IDLE/DEADLINE closes intentionally retain
	 * the learned QD1 behavior.
	 */
	if (ordering_boundary) {
		ctx->singleton_deadline_streak = 0;
		ctx->singleton_fast_close = false;
		ctx->retained_wave_read_seen = false;
	}
	if (deferred_single_tail && (count || hard_boundary)) {
		if (count == 1U && close_reason == SWAPZ_CLOSE_DEADLINE) {
			ctx->win1_deadline_deferred_tail++;
			swapz_account_single_tail_terminal(ctx, false, true);
		} else if (count == 1U && close_reason == SWAPZ_CLOSE_IDLE) {
			ctx->win1_idle_deferred_tail++;
			swapz_account_single_tail_terminal(ctx, false, false);
		} else {
			ctx->single_tail_other_clears++;
			swapz_account_single_tail_terminal(ctx, false, false);
		}
		ctx->retained_single_tail_deferred = false;
	}

	/*
	 * An empty flush is not a committed write window. In particular, a READ
	 * or zero-page immediately after PACK_READY must not erase the serviced
	 * chain before the ordered worker can observe already-accepted followers.
	 * Real ordering barriers still terminate scheduling evidence.
	 */
	if (!count) {
		if (hard_boundary) {
			swapz_end_accepted_lower_idle(ctx, ktime_get_ns());
			if (!swapz_has_inflight(ctx))
				ctx->single_pack_deferred = false;
			ctx->accepted_burst_pack_ready = false;
			ctx->retained_tail_target = 0;
			ctx->pack_close_pending_tail_sample = false;
			ctx->retained_chain_completed = 0;
			ctx->retained_window_read_bypasses = 0;
			ctx->retained_wave_interrupted = false;
			ctx->retained_wave_read_seen = false;
		} else if (ctx->retain_ms && interrupted_close &&
			   ctx->worker_has_immediate_followup) {
			ctx->retained_wave_interrupted = true;
		}
		ctx->next_window_close = SWAPZ_CLOSE_UNKNOWN;
		ctx->next_pack_close_cause = SWAPZ_PACK_CLOSE_NONE;
		ctx->next_burst_close_site = SWAPZ_BURST_CLOSE_NONE;
		ctx->next_burst_close_target = 0;
		ctx->window_first_ns = 0;
		return 0;
	}

	/*
	 * A real nonempty window close ends any unconsumed preparation token
	 * earned by that window. Lower-WRITE overlap below has its own explicit
	 * head-first producer wake and does not depend on this tail credit.
	 */
	atomic_set(&ctx->preparation_tail_credit, 0);
	ctx->work_conserving_window = false;

	/*
	 * DUPLICATE/FULL flush older writes before the current WRITE continues.
	 * ZERO/RAW continue a chain only when a later BIO was already accepted.
	 * PACK_READY is always a serviced chain. Only PACK_READY requests a
	 * post-I/O admitted-tail sample; the other cases are service evidence,
	 * not permission to infer a future burst width.
	 */
	chain_continues = ctx->retain_ms &&
		(packed_close ||
		 close_reason == SWAPZ_CLOSE_DUPLICATE ||
		 close_reason == SWAPZ_CLOSE_FULL ||
		 ((close_reason == SWAPZ_CLOSE_ZERO ||
		   close_reason == SWAPZ_CLOSE_RAW) &&
		  ctx->worker_has_immediate_followup));
	ctx->single_pack_deferred = false;
	ctx->accepted_burst_pack_ready = false;
	ctx->retained_tail_target = 0;
	/* A real multi-record window disproves isolated closed-loop behavior.
	 * Before bypass is learned, any non-deadline singleton also breaks the
	 * consecutive-deadline evidence chain. Learned singleton fast-close
	 * persists across its own ordinary idle closes until concurrency appears. */
	if (count > 1U) {
		ctx->singleton_deadline_streak = 0;
		ctx->singleton_fast_close = false;
	} else if (count == 1U &&
		   ctx->next_window_close != SWAPZ_CLOSE_DEADLINE &&
		   !ctx->singleton_fast_close) {
		ctx->singleton_deadline_streak = 0;
	}
	/* Measure BEFORE any dm_io, GC, verification or lower FUA. */
	end_ns = ktime_get_ns();
	swapz_end_accepted_lower_idle(ctx, end_ns);
	/* The timer can only be armed by opted-in retained windows.
	 * Nonretained singleton windows have no callback to synchronize,
	 * so avoid a needless hrtimer_cancel() on every physical WRITE.
	 * With retention enabled, cancellation remains synchronous and
	 * outside queue_lock because the callback takes that lock.
	 * Shutdown/free retain unconditional cancellation. */
	if (swapz_window_timer_enabled(ctx->retain_ms))
		hrtimer_cancel(&ctx->retention_timer);
	open_age_ns = ctx->window_first_ns && end_ns >= ctx->window_first_ns ?
		end_ns - ctx->window_first_ns : 0;
	ctx->window_first_ns = 0;
	ctx->window_age_sum_ns += open_age_ns;
	if (open_age_ns > ctx->window_age_max_ns)
		ctx->window_age_max_ns = open_age_ns;
	if (open_age_ns <= 100000ULL)
		ctx->window_age_le_100us++;
	else if (open_age_ns <= 1000000ULL)
		ctx->window_age_101_1000us++;
	else
		ctx->window_age_gt_1000us++;
	ctx->window_close_reasons[close_reason]++;
	ctx->next_window_close = SWAPZ_CLOSE_UNKNOWN;
	if (packed_close) {
		switch (pack_close_cause) {
		case SWAPZ_PACK_CLOSE_TAIL_TARGET:
			ctx->pack_close_tail_target++;
			if (count <= 4U)
				ctx->pack_close_tail_target_le4++;
			switch (tail_target_at_close) {
			case 2U:
				ctx->pack_close_tail_target_2++;
				break;
			case 3U:
				ctx->pack_close_tail_target_3++;
				break;
			case 4U:
				ctx->pack_close_tail_target_4++;
				break;
			default:
				break;
			}
			break;
		case SWAPZ_PACK_CLOSE_BURST_TARGET:
			ctx->pack_close_burst_target++;
			if (burst_close_site == SWAPZ_BURST_CLOSE_ADMISSION)
				ctx->pack_close_burst_admission++;
			else if (burst_close_site == SWAPZ_BURST_CLOSE_WORKER)
				ctx->pack_close_burst_worker++;
			if (burst_close_target <= 4U)
				ctx->pack_close_burst_target_le4++;
			else if (burst_close_target <= 8U)
				ctx->pack_close_burst_target_5_8++;
			else if (burst_close_target <= 16U)
				ctx->pack_close_burst_target_9_16++;
			else
				ctx->pack_close_burst_target_17_64++;
			if (count <= 4U)
				ctx->pack_close_burst_count_le4++;
			else if (count <= 8U)
				ctx->pack_close_burst_count_5_8++;
			else if (count <= 16U)
				ctx->pack_close_burst_count_9_16++;
			else
				ctx->pack_close_burst_count_17_64++;
			if (burst_close_target && count > burst_close_target)
				ctx->pack_close_burst_overshoot++;
			break;
		case SWAPZ_PACK_CLOSE_SERVICE_DRY:
			ctx->pack_close_service_dry++;
			break;
		default:
			break;
		}
	}
	ctx->next_pack_close_cause = SWAPZ_PACK_CLOSE_NONE;
	ctx->next_burst_close_site = SWAPZ_BURST_CLOSE_NONE;
	ctx->next_burst_close_target = 0;
	/* An independent READ can fail while older writes are only prepared.
	 * Complete their original owners once, without ordering/staging or
	 * submitting any unpublished bytes after the target has failed. */
	if (smp_load_acquire(&ctx->failed)) {
		int failure = READ_ONCE(ctx->last_error);

		error = failure ? failure : -EIO;
		for (index = 0; index < count; ++index)
			swapz_complete(ctx->batch[index].bio, error);
		goto accounted;
	}
	/* The accepted-burst experiment may aggregate many logical records
	 * without waiting for future arrivals. Keep that lower-run opportunity,
	 * but cap only ITS write planner to at most two cold read blocks per
	 * record. Runtime reads retain the target's configured policy. */
	if (accepted_burst_extended && !planning_read_cap) {
		planning_read_cap = 2U;
		ctx->accepted_burst_read_caps++;
	}
	section_start = ktime_get_ns();
	swapz_order_window(ctx);
	ctx->window_sort_wall_ns +=
		swapz_elapsed_ns(section_start, ktime_get_ns());
	for (index = 0; index < count; ++index)
		if (ctx->batch[index].bio->bi_opf & REQ_FUA)
			needs_fua = true;
	/*
	 * ID175: a submitter-owned lone WRITE runs inside ->map, where a lower BIO
	 * is only queued until ->map returns. It must detach; it can never wait.
	 */
	async_detach_ready =
		ctx->async_prepare && READ_ONCE(ctx->accepting) &&
		(count > SWAPZ_WINDOW_DRY_PACK_MIN_RECORDS ||
		 READ_ONCE(ctx->preparation_queued) > 0U ||
		 ctx->submitter_dispatch_active) &&
		!needs_fua && ctx->engine.bulk_enabled &&
		!ctx->engine.verify_after_write &&
		(close_reason == SWAPZ_CLOSE_FULL ||
		 close_reason == SWAPZ_CLOSE_DUPLICATE ||
		 close_reason == SWAPZ_CLOSE_QUANTUM ||
		 close_reason == SWAPZ_CLOSE_IDLE ||
		 close_reason == SWAPZ_CLOSE_DEADLINE ||
		 close_reason == SWAPZ_CLOSE_PACK_READY);
	/*
	 * The read-bypass guard is fixed after the two-host A/B showed no service
	 * benefit from relaxing it. Keep passive pressure attribution, but do not
	 * carry an alternate scheduling branch in production.
	 */
	if (async_detach_ready && ctx->retained_window_read_bypasses &&
	    swapz_has_inflight(ctx))
		ctx->pipeline_read_bypass_skips++;

	if (swapz_has_inflight(ctx)) {
		struct swapz_inflight_write *head = swapz_inflight_head_slot(ctx);
		bool k1_ready_wait = SWAPZ_WRITE_PIPELINE_DEPTH == 1U && count &&
			head && !completion_done(&head->lower_done);
		u64 wait_before = ctx->pipeline_finalize_wait_wall_ns;

		error = swapz_finalize_all_inflight(ctx, true);
		if (k1_ready_wait) {
			u64 waited = ctx->pipeline_finalize_wait_wall_ns - wait_before;

			ctx->k1_ready_wait_windows++;
			ctx->k1_ready_wait_records += count;
			ctx->k1_ready_wait_wall_ns += waited;
			ctx->k1_ready_wait_max_records =
				max_t(u64, ctx->k1_ready_wait_max_records, count);
			switch (close_reason) {
			case SWAPZ_CLOSE_PACK_READY:
				ctx->k1_ready_wait_pack_ready++;
				break;
			case SWAPZ_CLOSE_FULL:
				ctx->k1_ready_wait_full++;
				break;
			case SWAPZ_CLOSE_DEADLINE:
				ctx->k1_ready_wait_deadline++;
				break;
			case SWAPZ_CLOSE_FUA:
			case SWAPZ_CLOSE_PREFLUSH:
			case SWAPZ_CLOSE_DISCARD:
			case SWAPZ_CLOSE_SHUTDOWN:
				ctx->k1_ready_wait_fence++;
				break;
			default:
				ctx->k1_ready_wait_other++;
				break;
			}
		}
		if (error)
			goto commit_done;
	}
	/*
	 * Only a complete multi-record window with no hard immediate fence and no
	 * read bypass is detached. If geometry yields only a prefix, complete that
	 * prefix synchronously and keep the existing retry path for the remainder.
	 */
	if (async_detach_ready &&
	    (!ctx->retained_window_read_bypasses || !swapz_has_inflight(ctx))) {
		struct swapz_inflight_write *inflight =
			swapz_inflight_tail_slot(ctx);
		swapz_u8 prior_inflight_count = ctx->inflight_count;
		swapz_u8 prepared = 0;
		u64 plan_before = ctx->engine.plan_wall_ns;
		u64 pack_before = ctx->engine.pack_wall_ns;
		u64 prepare_start = ktime_get_ns();
		u64 prepare_elapsed;

		if (!inflight) {
			error = -EUCLEAN;
			goto commit_done;
		}
		inflight->commit_start_ns = prepare_start;
		error = swapz_engine_prepare_batched_run(
			&ctx->engine, ctx->planned, count, &inflight->run,
			&prepared, planning_read_cap);
		prepare_elapsed = swapz_elapsed_ns(prepare_start, ktime_get_ns());
		ctx->engine_plan_wall_ns +=
			ctx->engine.plan_wall_ns - plan_before;
		ctx->engine_pack_wall_ns +=
			ctx->engine.pack_wall_ns - pack_before;
		if (!error && prepared == count) {
			inflight->prepare_nonio_ns = prepare_elapsed;
			inflight->count = count;
			error = swapz_submit_inflight_write(ctx, inflight);
			if (!error) {
				committed = count; /* ownership detached, not ACKed */
				async_submitted = true;
				detached_inflight = inflight;
				inflight->submitter_dispatched =
					ctx->submitter_dispatch_active;
			} else {
				u64 complete_start = ktime_get_ns();
				int complete_error;

				if (prior_inflight_count)
					complete_error =
						swapz_engine_abort_batched_run_tail(
							&ctx->engine,
							&inflight->run);
				else {
					swapz_u8 aborted = 0;

					complete_error =
						swapz_engine_complete_batched_run(
							&ctx->engine,
							&inflight->run, 0,
							error, &aborted);
				}
				ctx->window_commit_nonio_wall_ns +=
					prepare_elapsed +
					swapz_elapsed_ns(complete_start,
							 ktime_get_ns());
				/* An abort failure must not replace the submission errno. */
				if (complete_error && !error)
					error = complete_error;
				inflight->count = 0;
			}
		} else if (!error && prepared) {
			swapz_u16 completed_blocks = 0;
			swapz_u8 published = 0;
			u64 complete_start;
			int io_error;

			if (prior_inflight_count) {
				int older_error =
					swapz_finalize_all_inflight(ctx, true);

				if (older_error) {
					swapz_u8 aborted = 0;
					int cleanup = swapz_engine_complete_batched_run(
						&ctx->engine, &inflight->run, 0,
						older_error, &aborted);

					error = swapz_preserve_first_error(older_error,
									 cleanup);
					goto commit_done;
				}
			}
			ctx->engine.submitted_blocks += inflight->run.blocks;
			/* ID178: a successful prepared prefix is a foreground run,
			 * not a GC/metadata foreign WRITE; it began sealing at
			 * prepare_start and covers planned pages [0, prepared). */
			swapz_lane_gap_sync_window_begin(ctx, 0, prepare_start);
			swapz_lane_gap_sync_sealed(ctx, prepared);
			io_error = swapz_lower_write_run(
				ctx, inflight->run.start_block,
				inflight->run.blocks, inflight->run.bytes,
				&completed_blocks);
			complete_start = ktime_get_ns();
			error = swapz_engine_complete_batched_run(
				&ctx->engine, &inflight->run, completed_blocks,
				io_error, &published);
			if (!error && published == prepared)
				swapz_lane_gap_sync_published(ctx, published);
			swapz_lane_gap_sync_window_end(
				ctx, error ? error : (published == prepared ?
						      0 : -EIO));
			ctx->window_commit_nonio_wall_ns +=
				prepare_elapsed +
				swapz_elapsed_ns(complete_start, ktime_get_ns());
			if (!error) {
				committed = published;
				if (published != prepared)
					error = -EUCLEAN;
			}
		}
		if (error == -ENOSPC && prior_inflight_count) {
			int older_error = swapz_finalize_all_inflight(ctx, true);

			if (older_error) {
				error = older_error;
				goto commit_done;
			}
		}
		if (error && error != -ENOSPC)
			goto commit_done;
		if (error == -ENOSPC)
			error = 0; /* existing loop/GC path retries unchanged */
	}
	/*
	 * ID175 eligibility proved one open-segment extent with no GC, segment
	 * recycle, FUA or in-flight predecessor. The synchronous loop below would
	 * wait for lower I/O queued behind this very ->map call: fail closed.
	 */
	if (ctx->submitter_dispatch_active && !async_submitted && !error) {
		WARN_ON_ONCE(1);
		error = -EUCLEAN;
		goto commit_done;
	}
	if (async_submitted || count != 4U || committed)
		WRITE_ONCE(ctx->sync4_last_done_ns, 0);
	while (!async_submitted && committed < count) {
		swapz_u8 succeeded = 0;
		bool sync4_candidate = count == 4U && committed == 0U;
		u64 sync4_previous_done_ns =
			sync4_candidate ? READ_ONCE(ctx->sync4_last_done_ns) : 0;

		u64 lower_write_before = ctx->lower_write_wall_ns;
		u64 plan_before = ctx->engine.plan_wall_ns;
		u64 pack_before = ctx->engine.pack_wall_ns;
		u64 publish_before = ctx->engine.publish_wall_ns;
		u64 publish_crc_before = ctx->authority.publish_crc_wall_ns;
		u64 commit_end;
		u64 commit_elapsed;
		u64 lower_write_elapsed;

		section_start = ktime_get_ns();
		/* Sealing of the window's first run starts with this flush. */
		swapz_lane_gap_sync_window_begin(ctx, committed, section_start);
		/*
		 * Scope FUA to this foreground engine call only. If planning reports
		 * ENOSPC, clear the flag before GC relocation: those copies preserve
		 * already-authoritative data and are not part of this upper FUA.
		 */
		ctx->prepublication_fua = needs_fua;
		error = swapz_engine_write_window_batched_read_cap(&ctx->engine,
				ctx->planned + committed,
				count - committed, &succeeded,
				planning_read_cap);
		ctx->prepublication_fua = false;
		commit_end = ktime_get_ns();
		/*
		 * A successful synchronous publication consumes each run through
		 * the engine observer; any residue is a failure or missing observer
		 * and must not become a predecessor.
		 */
		swapz_lane_gap_sync_window_end(ctx, error);
		commit_elapsed = swapz_elapsed_ns(section_start, commit_end);
		lower_write_elapsed = ctx->lower_write_wall_ns - lower_write_before;
		ctx->window_commit_wall_ns += commit_elapsed;
		if (commit_elapsed >= lower_write_elapsed)
			ctx->window_commit_nonio_wall_ns +=
				commit_elapsed - lower_write_elapsed;
		ctx->engine_plan_wall_ns +=
			ctx->engine.plan_wall_ns - plan_before;
		ctx->engine_pack_wall_ns +=
			ctx->engine.pack_wall_ns - pack_before;
		ctx->engine_publish_wall_ns +=
			ctx->engine.publish_wall_ns - publish_before;
		if (ctx->authority.publish_crc_wall_ns >= publish_crc_before)
			ctx->engine_publish_crc_wall_ns +=
				ctx->authority.publish_crc_wall_ns - publish_crc_before;
		if (sync4_candidate) {
			if (!error && succeeded == 4U) {
				u64 done_ns = commit_end;

				ctx->sync4_windows++;
				ctx->sync4_wall_ns += commit_elapsed;
				ctx->sync4_lower_write_ns += lower_write_elapsed;
				if (commit_elapsed >= lower_write_elapsed)
					ctx->sync4_nonio_ns +=
						commit_elapsed - lower_write_elapsed;
				if (sync4_previous_done_ns &&
				    section_start >= sync4_previous_done_ns) {
					ctx->sync4_reissue_samples++;
					ctx->sync4_reissue_gap_ns +=
						swapz_elapsed_ns(sync4_previous_done_ns,
								 section_start);
				}
				WRITE_ONCE(ctx->sync4_last_done_ns, done_ns);
			} else {
				WRITE_ONCE(ctx->sync4_last_done_ns, 0);
			}
		}
		committed += succeeded;
		if (!error)
			continue;
		/*
		 * Authority capacity exhaustion is local and may trigger GC. Lower
		 * or FUA failures elect ctx->failed before returning here; never
		 * reinterpret their errno as reusable capacity or publish a retry
		 * after a terminal lower failure.
		 */
		if (smp_load_acquire(&ctx->failed))
			break;
		if (error == -ENOSPC)
			ctx->window_gc_pressure++;
		if (error == -ENOSPC && gc_attempts++ < 4) {
			/*
			 * The engine committed only the explicitly returned
			 * prefix. Keep pending BIOs and buffers intact while
			 * relocating one fully verified low-live segment.
			 * Retry ONLY the remaining logical records afterwards.
			 */
			error = swapz_gc_compact_one(ctx);
			if (!error)
				continue;
			/*
			 * A post-begin GC fault owns a resumable destination. It did
			 * not invalidate already-committed foreground generations, so
			 * do not poison the entire target merely because this window
			 * could not obtain space on this attempt.
			 */
			recoverable_gc_error = ctx->gc_recovery.active;
		}
		break;
	}
commit_done:
	/* Lower WRITE adapters already fenced each successful FUA run before
	 * authority replay. A post-publication flush here would be too late. */
	if (error && needs_fua &&
	    (!recoverable_gc_error || committed))
		swapz_fail(ctx, error);
	/*
	 * A synchronous lower run may also contain scheduler-selected RAW pages.
	 * The lower write may overlap their speculative compression, but a success
	 * ACK must wait for that producer so a late negative result fails this BIO.
	 */
	if (!async_submitted && committed && !READ_ONCE(ctx->failed)) {
		for (index = 0; index < committed; ++index) {
			struct bio *bio =
				ctx->batch[ctx->planned_to_batch[index]].bio;
			int preparation_error =
				swapz_wait_raw_selected_preparation(bio);

			if (preparation_error) {
				error = preparation_error;
				swapz_fail(ctx, error);
				break;
			}
		}
	}
	/* A producer may have failed after the lower fence and authority replay.
	 * Keep the exact committed prefix, but return the elected terminal errno
	 * instead of reporting a successful window with failed upper BIOs.
	 * A detached window is still owned by its asynchronous finalizer. */
	if (!async_submitted && !error && smp_load_acquire(&ctx->failed)) {
		int failure = READ_ONCE(ctx->last_error);

		error = failure ? failure : -EIO;
	}
	/*
	 * Successful synchronous records are one terminal ACK cohort. The engine
	 * normally stamps publication; if an exceptional successful mapping lacks
	 * that observer mark, reuse this delivery mark as a conservative zero-dwell
	 * fallback instead of taking another clock reading for each BIO.
	 */
	if (!async_submitted && committed && !READ_ONCE(ctx->failed))
		acknowledgements.delivered_ns = ktime_get_ns();
	for (index = 0; index < count; ++index) {
		struct bio *bio = ctx->batch[ctx->planned_to_batch[index]].bio;

		if (async_submitted) {
			detached_inflight->bios[index] = bio;
			detached_inflight->raw[index] = ctx->planned[index].raw;
		} else if (index < committed && !READ_ONCE(ctx->failed)) {
			struct swapz_bio_ref *entry =
				dm_per_bio_data(bio, sizeof(*entry));

			/*
			 * Synchronous lower-backed records were stamped by the engine
			 * publication observer. Keep a fallback for successful mappings
			 * that complete without a lower-WRITE publication callback.
			 */
			if (!entry->published_ns)
				entry->published_ns = acknowledgements.delivered_ns;
			entry->published_deferred = false;
			entry->ack_batch = &acknowledgements;
			ctx->logical_write_bytes += SWAPZ_BLOCK_BYTES;
			if (ctx->planned[index].raw)
				ctx->raw_pages++;
			else
				ctx->compressed_pages++;
			swapz_count_verified_zswap_writeback_commit(ctx, bio);
			swapz_complete(bio, 0);
		} else {
			swapz_complete(bio, error ? error : -EIO);
		}
	}
	if (acknowledgements.delivered_ns)
		swapz_lane_gap_ack_flush(ctx, &acknowledgements);
accounted:
	/* Defensive invariant: every foreground lower-write scope clears this
	 * before error recovery, completion, or release of ordered_owner. */
	ctx->prepublication_fua = false;
	ctx->windows++;
	ctx->window_records_total += count;
	ctx->window_size_counts[count]++;
	if (count == 1)
		ctx->window_bins[0]++;
	else if (count == 2)
		ctx->window_bins[1]++;
	else if (count <= 4)
		ctx->window_bins[2]++;
	else if (count <= 8)
		ctx->window_bins[3]++;
	else if (count <= 16)
		ctx->window_bins[4]++;
	else
		ctx->window_bins[5]++;
	if (count == 1) {
		ctx->one_page_windows++;
		ctx->one_page_close_reasons[close_reason]++;
		if (close_reason == SWAPZ_CLOSE_PACK_READY) {
			if (win1_pack_tail_target)
				ctx->win1_pack_tail_target++;
			else if (win1_pack_read_bypass)
				ctx->win1_pack_read_bypass++;
			else if (win1_pack_wave_interrupted)
				ctx->win1_pack_wave_interrupted++;
		}
	}
	ctx->batch_count = 0;
	/* Post-PACK READ evidence belongs to the staged tail just flushed;
	 * a distinct successful-READ wave mark has chain-scoped lifetime. */
	ctx->retained_post_pack_read_boundary = false;
	/* Carry READ proof only across a continuing, successful WRITE chain. */
	if (error || committed != count || !chain_continues)
		ctx->retained_wave_read_seen = false;
	if (error || committed != count) {
		ctx->retained_chain_completed = 0;
		ctx->pack_close_pending_tail_sample = false;
		ctx->retained_window_read_bypasses = 0;
		ctx->retained_wave_interrupted = false;
		if (!recoverable_gc_error || (needs_fua && committed))
			swapz_fail(ctx, error ? error : -EIO);
		return error ? error : -EIO;
	}
	if (chain_continues) {
		unsigned int chain = packed_close ?
			count : (unsigned int)ctx->retained_chain_completed + count;

		ctx->retained_chain_completed = (swapz_u8)min_t(
			unsigned int, chain, ctx->max_window);
		ctx->pack_close_pending_tail_sample = packed_close;
	} else {
		ctx->retained_chain_completed = 0;
		ctx->pack_close_pending_tail_sample = false;
	}
	/*
	 * READ service evidence belongs to the write window that was just
	 * committed. Never carry it into the next nonempty window: stale bypass
	 * evidence can otherwise authorize a false service-dry close or block a
	 * K=1 detach before the new window has serviced any READ. Empty flushes
	 * returned above retain their separate boundary semantics.
	 */
	ctx->retained_window_read_bypasses = 0;
	if (!ctx->retain_ms || hard_boundary ||
	    (packed_close && !ctx->worker_has_immediate_followup)) {
		ctx->retained_wave_interrupted = false;
	} else if (interrupted_close &&
		   (ctx->worker_has_immediate_followup ||
		    close_reason == SWAPZ_CLOSE_DUPLICATE)) {
		ctx->retained_wave_interrupted = true;
	}
	return 0;
}

static int swapz_raw_write(struct swapz_dm *ctx, struct bio *bio, swapz_u32 logical)
{
	struct swapz_tx *transaction = &ctx->raw_io_transaction;
	swapz_u8 completed = 0;
	int error, finish_error;
#if defined(SWAPZ_ROUND104_INTEGRATION_TEST)
	struct swapz_bio_ref *entry = dm_per_bio_data(bio, sizeof(*entry));
	bool observed = swapz_scope_observation_live(entry);
	bool witness = observed && (entry->observation_plain_write || entry->observation_fallback) &&
		       !entry->original_claimed && (bio->bi_opf & REQ_FUA);

	if (observed && !witness)
		swapz_scope_observe_invalid();
#endif

	error = swapz_copy_bio_accounted(bio, ctx->input_page, false,
					 &ctx->ordered_write_copy_wall_ns,
					 &ctx->ordered_write_copy_bytes);
	if (error)
		return error;
	error = swapz_stage(&ctx->authority, &logical, 1, 1, transaction);
	if (error == -ENOSPC) {
#if defined(SWAPZ_ROUND104_INTEGRATION_TEST)
		if (observed)
			swapz_scope_observe_invalid(); /* v2 GC witness unavailable */
		witness = false;
#endif
		/* GC may use input_page, so recopy the still-owned upper BIO
		 * after victim relocation, before writing a raw replacement. */
		error = swapz_gc_compact_one(ctx);
		if (error)
			return error;
		error = swapz_copy_bio_accounted(bio, ctx->input_page, false,
					 &ctx->ordered_write_copy_wall_ns,
					 &ctx->ordered_write_copy_bytes);
		if (error)
			return error;
		error = swapz_stage(&ctx->authority, &logical, 1, 1, transaction);
	}
	if (error)
		return error;
	/*
	 * Any GC needed to obtain this reservation has finished. Apply FUA only
	 * to the actual foreground RAW lower write, never to GC relocation I/O.
	 */
	ctx->prepublication_fua = !!(bio->bi_opf & REQ_FUA);
#if defined(SWAPZ_ROUND104_INTEGRATION_TEST)
	if (witness) {
		if (entry->observation_plain_write)
			swapz_scope_observe_simple(entry, SWAPZ_OBS_DISPATCH, 1, 0);
		entry->observation_extent = swapz_trial_observation_mint();
		if (!entry->observation_extent) {
			swapz_scope_observe_invalid();
			witness = false;
		} else {
			ctx->observation_commit = entry;
		}
	}
#endif
	error = swapz_lower_write(ctx, transaction->start_block, 1, ctx->input_page,
				&completed);
#if defined(SWAPZ_ROUND104_INTEGRATION_TEST)
	if (witness)
		ctx->observation_commit = NULL;
#endif
	ctx->prepublication_fua = false;
	if (!error && completed == 1)
		error = swapz_verify_raw_write(ctx, transaction->start_block,
					   ctx->input_page);
	finish_error = swapz_finish_raw(&ctx->authority, transaction, ctx->input_page,
				      completed, error);
	error = swapz_preserve_first_error(error, finish_error);
#if defined(SWAPZ_ROUND120_ORDINARY_FACTS_TEST) && defined(SWAPZ_ROUND121_ORDINARY_ORIGIN_TEST)
	if (!error)
		swapz_ordinary_target_publish(ctx, entry, logical, completed == 1 &&
			ctx->maps[logical].generation == transaction->records[0].generation &&
			ctx->maps[logical].start_block == transaction->start_block);
#endif
#if defined(SWAPZ_ROUND104_INTEGRATION_TEST)
	if (witness) {
		const struct swapz_map *map = &ctx->maps[logical];

		if (!error && map->valid && map->raw &&
		    map->start_block == transaction->start_block &&
		    map->generation == transaction->records[0].generation &&
		    map->payload_length == SWAPZ_BLOCK_BYTES) {
			struct swapz_observation_record record = {
				.event = SWAPZ_OBS_PUBLISH, .operation = entry->observation_operation,
				.extent = entry->observation_extent, .new_generation = map->generation,
				.compressed_length = SWAPZ_BLOCK_BYTES, .decoded_length = SWAPZ_BLOCK_BYTES,
			};

			memcpy(record.compressed_sha256, entry->observation_compressed_sha256, 32);
			memcpy(record.page_sha256, entry->observation_compressed_sha256, 32);
			if (logical && logical <= SWAPZ_ROUND094_GENERATION_PAGES)
				memset(&ctx->observation_extent_by_page[logical - 1U],
				       0, sizeof(ctx->observation_extent_by_page[0]));
			swapz_scope_observe_event(&record, NULL, 0);
		} else {
			swapz_scope_observe_invalid();
		}
	}
#endif
	if (!error) {
		ctx->raw_pages++;
		ctx->logical_write_bytes += SWAPZ_BLOCK_BYTES;
		swapz_count_verified_zswap_writeback_commit(ctx, bio);
	}
	return error;
}

/*
 * Refresh only from BIOs already admitted under queue_lock. This never waits
 * for a future arrival and never moves ownership; it closes the stale-snapshot
 * gap while preparation/copy/LZ4 work was running on the ordered worker.
 */
static void swapz_refresh_accepted_followup(struct swapz_dm *ctx)
{
	unsigned long flags;

	if (ctx->worker_has_immediate_followup)
		return;
	spin_lock_irqsave(&ctx->queue_lock, flags);
	if (!list_empty(&ctx->incoming))
		ctx->worker_has_immediate_followup = true;
	spin_unlock_irqrestore(&ctx->queue_lock, flags);
	if (ctx->worker_has_immediate_followup) {
		ctx->singleton_deadline_streak = 0;
		ctx->singleton_fast_close = false;
	}
}

static bool swapz_plain_retained_write(const struct bio *bio)
{
	return bio_op(bio) == REQ_OP_WRITE && bio_sectors(bio) &&
		!(bio->bi_opf & (REQ_PREFLUSH | REQ_FUA));
}

static bool swapz_local_head_is_plain_write(const struct list_head *local)
{
	struct swapz_bio_ref *entry;

	if (list_empty(local))
		return false;
	entry = list_first_entry(local, struct swapz_bio_ref, list);
	return swapz_plain_retained_write(entry->bio);
}
static void swapz_reset_single_tail_observation(struct swapz_dm *ctx)
{
	ctx->single_tail_deferred_start_ns = 0;
	ctx->single_tail_lower_done_seen = false;
	ctx->single_tail_read_bypass_seen = false;
}

static void swapz_account_single_tail_terminal(struct swapz_dm *ctx,
					       bool companion,
					       bool deadline)
{
	u64 now = ktime_get_ns();
	u64 elapsed = ctx->single_tail_deferred_start_ns &&
		now >= ctx->single_tail_deferred_start_ns ?
		now - ctx->single_tail_deferred_start_ns : 0;
	u64 *le250, *to500, *to1000, *gt1000;

	if (!companion && !deadline) {
		swapz_reset_single_tail_observation(ctx);
		return;
	}
	if (companion) {
		le250 = &ctx->single_tail_companion_age_le250us;
		to500 = &ctx->single_tail_companion_age_251_500us;
		to1000 = &ctx->single_tail_companion_age_501_1000us;
		gt1000 = &ctx->single_tail_companion_age_gt1000us;
		if (ctx->single_tail_lower_done_seen)
			ctx->single_tail_companion_after_lower_done++;
		if (ctx->single_tail_read_bypass_seen)
			ctx->single_tail_companion_after_read_bypass++;
		if (ctx->single_tail_lower_done_seen &&
		    ctx->single_tail_read_bypass_seen)
			ctx->single_tail_companion_after_both++;
	} else {
		le250 = &ctx->single_tail_deadline_age_le250us;
		to500 = &ctx->single_tail_deadline_age_251_500us;
		to1000 = &ctx->single_tail_deadline_age_501_1000us;
		gt1000 = &ctx->single_tail_deadline_age_gt1000us;
		if (ctx->single_tail_lower_done_seen)
			ctx->single_tail_deadline_after_lower_done++;
		if (ctx->single_tail_read_bypass_seen)
			ctx->single_tail_deadline_after_read_bypass++;
		if (ctx->single_tail_lower_done_seen &&
		    ctx->single_tail_read_bypass_seen)
			ctx->single_tail_deadline_after_both++;
	}
	if (elapsed <= 250000ULL)
		(*le250)++;
	else if (elapsed <= 500000ULL)
		(*to500)++;
	else if (elapsed <= 1000000ULL)
		(*to1000)++;
	else {
		(*gt1000)++;
		if (companion) {
			if (elapsed <= 1250000ULL)
				ctx->single_tail_companion_age_1001_1250us++;
			else if (elapsed <= 1500000ULL)
				ctx->single_tail_companion_age_1251_1500us++;
			else if (elapsed <= 1750000ULL)
				ctx->single_tail_companion_age_1501_1750us++;
			else
				ctx->single_tail_companion_age_gt1750us++;
		}
	}
	swapz_reset_single_tail_observation(ctx);
}

static void swapz_note_single_tail_read_bypass(struct swapz_dm *ctx)
{
	if (ctx->retained_single_tail_deferred)
		ctx->single_tail_read_bypass_seen = true;
}

/*
 * The post-PACK sampler observes accepted READs without servicing them.
 * Skip only a complete independent page READ: earlier staged or queued
 * same-page WRITEs and ordering/authority fences must remain boundaries.
 * Queue scanning is serialized under queue_lock after K=1 finalization.
 */
static bool swapz_tail_read_is_independent_locked(
		const struct swapz_dm *ctx, const struct bio *bio,
		const swapz_u32 *queued_writes, swapz_u8 queued_count)
{
	swapz_u32 logical;
	swapz_u8 index;

	if (!ctx->retain_ms || bio_op(bio) != REQ_OP_READ ||
	    bio_sectors(bio) != SWAPZ_SECTORS ||
	    (bio->bi_opf & (REQ_PREFLUSH | REQ_FUA)) ||
	    !READ_ONCE(ctx->accepting) || READ_ONCE(ctx->failed) ||
	    ctx->authority.in_flight || ctx->authority.batch_replaying ||
	    ctx->authority.batch_pending || swapz_has_inflight(ctx))
		return false;
	logical = (swapz_u32)(bio->bi_iter.bi_sector / SWAPZ_SECTORS);
	for (index = 0; index < ctx->batch_count; ++index)
		if (ctx->batch[index].logical == logical)
			return false;
	for (index = 0; index < queued_count; ++index)
		if (queued_writes[index] == logical)
			return false;
	return true;
}

static void swapz_sample_pack_tail_locked(struct swapz_dm *ctx,
					  struct list_head *local)
{
	struct swapz_bio_ref *entry;
	swapz_u32 queued_writes[SWAPZ_MAX_RECORDS];
	unsigned int scanned_bios = 0;
	swapz_u8 staged_tail = 0;
	swapz_u8 queued_tail = 0;
	swapz_u8 tail;
	swapz_u8 room;
	bool prefix_open = true;
	bool saw_independent_read = false;
	bool scan_truncated = false;

	/*
	 * Sample only after a real PACK_READY lower write. Sampling before the
	 * first lower I/O observes thread-submission gaps rather than a stable
	 * accepted tail and can pin QD8/QD32 to a transient four-record prefix.
	 */
	if (!ctx->pack_close_pending_tail_sample)
		return;
	/*
	 * A detached K=1 PACK_READY close has not reached a stable tail until
	 * its lower run is finalized and its upper BIO completions are delivered.
	 * Preserve the sample across interim worker passes.
	 */
	if (swapz_has_inflight(ctx))
		return;
	room = ctx->retained_chain_completed < ctx->max_window ?
		ctx->max_window - ctx->retained_chain_completed : 0;
	/*
	 * Followers already in batch[] were admitted while the older K=1 run was
	 * still in flight. They are stable evidence of the same burst width, but
	 * not by themselves proof of a terminal tail: bio_endio() has only just
	 * released the older writers, which may immediately submit again.
	 */
	if (ctx->batch_count && room) {
		staged_tail = min_t(swapz_u8, ctx->batch_count, room);
		room -= staged_tail;
	}
	/*
	 * local is older than incoming. Count the complete plain-WRITE prefix in
	 * that order. These queued followers prove that the post-completion
	 * admission gap has ended; they are intentionally kept distinct from the
	 * pre-completion batch[] prefix.
	 */
	if (local) {
		list_for_each_entry(entry, local, list) {
			if (!room)
				break;
			if (scanned_bios++ >= SWAPZ_WORK_QUANTUM_BIOS) {
				scan_truncated = true;
				break;
			}
			if (!swapz_plain_retained_write(entry->bio)) {
				if (swapz_tail_read_is_independent_locked(
						ctx, entry->bio,
						queued_writes, queued_tail)) {
					saw_independent_read = true;
					continue;
				}
				prefix_open = false;
				break;
			}
			queued_writes[queued_tail] =
				(swapz_u32)(entry->bio->bi_iter.bi_sector /
					    SWAPZ_SECTORS);
			queued_tail++;
			room--;
		}
	}
	if (prefix_open && room && !scan_truncated) {
		list_for_each_entry(entry, &ctx->incoming, list) {
			if (!room)
				break;
			if (scanned_bios++ >= SWAPZ_WORK_QUANTUM_BIOS) {
				scan_truncated = true;
				break;
			}
			if (!swapz_plain_retained_write(entry->bio)) {
				if (swapz_tail_read_is_independent_locked(
						ctx, entry->bio,
						queued_writes, queued_tail)) {
					saw_independent_read = true;
					continue;
				}
				prefix_open = false;
				break;
			}
			queued_writes[queued_tail] =
				(swapz_u32)(entry->bio->bi_iter.bi_sector /
					    SWAPZ_SECTORS);
			queued_tail++;
			room--;
		}
	}
	tail = staged_tail + queued_tail;
	ctx->pack_tail_samples++;
	if (!tail)
		ctx->pack_tail_zero_idle++;
	else if (tail == 1U)
		ctx->pack_tail_one_idle++;
	else
		ctx->pack_tail_many_idle++;

	/* A later sample supersedes any still-open deferred singleton. Account
	 * that old lifecycle before starting a new one so cumulative counters
	 * conserve exactly at quiescent boundaries. */
	if (ctx->retained_single_tail_deferred) {
		ctx->single_tail_other_clears++;
		ctx->retained_single_tail_deferred = false;
		swapz_account_single_tail_terminal(ctx, false, false);
	}
	if (tail) {
		swapz_u8 old_target = ctx->retained_burst_target;

		/*
		 * Only batch[] is known to have been admitted before the just-finished
		 * K=1 generation completed. local/incoming can already contain BIOs
		 * resubmitted by those completed writers, so adding queued_tail to the
		 * completed count can still learn a target above live closed-loop QD.
		 */
		ctx->retained_burst_target = swapz_window_grow_burst_target(
			ctx->retained_burst_target, ctx->retained_chain_completed,
			staged_tail, ctx->max_window);
		if (ctx->retained_burst_target != old_target)
			ctx->burst_target_grows++;
		if (tail == 1U) {
			ctx->retained_tail_target = 0;
			ctx->single_tail_deferrals++;
			ctx->single_tail_deferred_start_ns = ktime_get_ns();
			ctx->single_tail_lower_done_seen = false;
			ctx->single_tail_read_bypass_seen = false;
			ctx->retained_single_tail_deferred = true;
		} else {
			/* A staged-only pure-WRITE prefix may be joined by writers
			 * released by the just-finalized K=1 run, so queued follower
			 * evidence still protects the four-record floor. A serviced READ
			 * or accepted non-WRITE boundary proves a finite mixed tail.
			 * Earlier successful READ evidence is allowed only for this
			 * continuing chain with a current queued WRITE follower;
			 * staged-only residues retain the four-record floor. */
			bool mixed_wave = !prefix_open || saw_independent_read ||
				(queued_tail && ctx->retained_wave_read_seen);

			ctx->retained_tail_target = scan_truncated ? 0 :
				swapz_window_sampled_tail_target(
					tail, queued_tail, mixed_wave);
			if (swapz_window_pure_write_below_burst(
				    mixed_wave, ctx->retained_tail_target,
				    ctx->retained_burst_target))
				ctx->retained_tail_target = 0;
		}
	} else {
		ctx->retained_chain_completed = 0;
		ctx->retained_tail_target = 0;
		/* A zero sampled tail ends the preceding accepted WRITE chain. */
		ctx->retained_wave_read_seen = false;
	}
	ctx->pack_close_pending_tail_sample = false;
}

/*
 * A retained pack may close below the learned target after earlier synchronous
 * service, or at the four-record floor when the lower path is idle and the
 * serialized worker has proven there is no accepted immediate follower. The
 * caller supplies that FIFO-dry proof; this helper supplies the staged-pack,
 * lower-idle and sampled-tail policy.
 *
 * Count one retains the pinned deadline. SERVICE_DRY never invents a new
 * two/three-record exception: sub-four service still requires existing
 * read-bypass or wave-interruption evidence. A mixed-wave sampled target is
 * handled separately as authoritative finite accepted work.
 */
/*
 * Observe only successful independent READ service after the staged tail.
 * The preceding K=1 sample may still be pending at READ completion: its
 * eventual completion gates dispatch, not observation. This is worker-owned.
 */
static void swapz_note_post_pack_read_boundary(struct swapz_dm *ctx)
{
	if (ctx->retain_ms &&
	    swapz_window_post_pack_read_boundary_observed(
		    ctx->batch_count, ctx->retained_chain_completed))
		ctx->retained_post_pack_read_boundary = true;
}

/* A staged pure-WRITE half burst waits for its released writers. */
static bool swapz_pure_write_below_burst(const struct swapz_dm *ctx,
					 bool post_pack_read_boundary)
{
	return !ctx->retained_tail_target &&
		swapz_window_pure_write_below_burst(
			ctx->retained_wave_read_seen || post_pack_read_boundary ||
			ctx->retained_window_read_bypasses ||
			ctx->retained_wave_interrupted,
			ctx->batch_count, ctx->retained_burst_target);
}

static bool swapz_service_proven_dry_pack(const struct swapz_dm *ctx)
{
	bool lower_idle = !swapz_has_inflight(ctx);
	bool post_pack_read_boundary =
		swapz_window_post_pack_read_boundary_ready(
			lower_idle, ctx->batch_count, ctx->retained_tail_target,
			ctx->retained_chain_completed,
			ctx->retained_post_pack_read_boundary,
			ctx->pack_close_pending_tail_sample);
	bool valid_pack = ctx->single_pack_deferred ||
		ctx->accepted_burst_pack_ready || post_pack_read_boundary;
	int read_bypasses = ctx->retained_window_read_bypasses ||
		post_pack_read_boundary;

	if (swapz_pure_write_below_burst(ctx, post_pack_read_boundary))
		return false;
	return swapz_window_service_close_ready(
		valid_pack, lower_idle, ctx->batch_count, ctx->retained_tail_target,
		ctx->retained_chain_completed, read_bypasses,
		ctx->retained_wave_interrupted);
}

static bool swapz_retained_pack_close_ready(struct swapz_dm *ctx)
{
	bool service_proven_dry_pack;

	if (ctx->retained_single_tail_deferred && ctx->batch_count == 1U)
		return false;
	service_proven_dry_pack = swapz_service_proven_dry_pack(ctx);
	return swapz_window_burst_close_ready(
		ctx->single_pack_deferred, service_proven_dry_pack,
		ctx->batch_count, ctx->retained_burst_target,
		ctx->retained_tail_target);
}

static bool swapz_retention_expired(struct swapz_dm *ctx);

static bool swapz_worker_pack_close_ready(struct swapz_dm *ctx)
{
	return swapz_retained_pack_close_ready(ctx) &&
		!ctx->worker_has_immediate_followup &&
		!(SWAPZ_WRITE_PIPELINE_DEPTH == 1U &&
		  swapz_inflight_lower_pending(ctx)) &&
		ctx->batch_count && !READ_ONCE(ctx->failed) &&
		READ_ONCE(ctx->accepting) &&
		!swapz_retention_expired(ctx);
}

static void swapz_close_worker_pack_cause(
	struct swapz_dm *ctx, enum swapz_pack_close_cause cause)
{
	ctx->next_pack_close_cause = cause != SWAPZ_PACK_CLOSE_NONE ?
		cause :
		(swapz_service_proven_dry_pack(ctx) ?
		 SWAPZ_PACK_CLOSE_SERVICE_DRY :
		 (ctx->retained_tail_target ?
		  SWAPZ_PACK_CLOSE_TAIL_TARGET :
		  SWAPZ_PACK_CLOSE_BURST_TARGET));
	if (ctx->next_pack_close_cause == SWAPZ_PACK_CLOSE_BURST_TARGET) {
		ctx->next_burst_close_site = SWAPZ_BURST_CLOSE_WORKER;
		ctx->next_burst_close_target = ctx->retained_burst_target;
	}
	ctx->next_window_close = SWAPZ_CLOSE_PACK_READY;
	ctx->packed_early_commits++;
	if (ctx->accepted_burst_pack_ready)
		ctx->accepted_burst_tail_flushes++;
	swapz_flush_window(ctx);
}

static void swapz_close_worker_pack(struct swapz_dm *ctx)
{
	swapz_close_worker_pack_cause(ctx, SWAPZ_PACK_CLOSE_NONE);
}

static enum swapz_pack_close_cause
swapz_work_conserving_pack_close_cause(const struct swapz_dm *ctx)
{
	swapz_u8 target = swapz_window_effective_burst_target(
		ctx->retained_burst_target, ctx->retained_tail_target);

	return target && ctx->batch_count < target ?
		SWAPZ_PACK_CLOSE_SERVICE_DRY : SWAPZ_PACK_CLOSE_NONE;
}

static void swapz_resolve_single_tail_companion(struct swapz_dm *ctx)
{
	if (!ctx->retained_single_tail_deferred || ctx->batch_count < 2U)
		return;
	ctx->single_tail_companions++;
	swapz_account_single_tail_terminal(ctx, true, false);
	ctx->retained_single_tail_deferred = false;
}

static void swapz_record_pack_geometry(struct swapz_dm *ctx)
{
	if (!ctx->single_pack_deferred &&
	    (swapz_window_single_pack_ready(
		ctx->batch, ctx->batch_count, ctx->retain_ms,
		ctx->engine.max_read_blocks_per_record) ||
	     swapz_window_prior_single_pack_ready(
		ctx->batch, ctx->batch_count, ctx->retain_ms,
		ctx->engine.max_read_blocks_per_record))) {
		ctx->single_pack_deferred = true;
		ctx->single_pack_deferrals++;
	}
	if (!ctx->accepted_burst_pack_ready &&
	    swapz_window_pack_ready(
		ctx->batch, ctx->batch_count, ctx->retain_ms,
		ctx->engine.max_read_blocks_per_record)) {
		ctx->accepted_burst_pack_ready = true;
		ctx->accepted_burst_extensions++;
	}
}

/* The ordered owner alone updates the adaptive cost, across all preparers. */
static void swapz_observe_prepared_lz4_cost(
	struct swapz_dm *ctx, const struct swapz_prepared_page *prepared, int state)
{
	/* PREPARING/RAW_SELECTED metadata may still be written by its producer. */
	if (state != SWAPZ_PREPARATION_READY_COMPRESSED &&
	    state != SWAPZ_PREPARATION_READY_RAW)
		return;
	ctx->ordered_lz4_page_ewma_ns = swapz_window_ewma_update(
		ctx->ordered_lz4_page_ewma_ns, prepared->lz4_wall_ns);
}

/*
 * Mapper-local mapping bounds guard. Authority owns publication/liveness, but
 * callers that inspect segment sidecars before authority validation must first
 * prove that the complete extent is addressable and segment-contained.
 */
static bool swapz_map_extent_bounds_valid(const struct swapz_dm *ctx,
					 const struct swapz_map *map)
{
	swapz_u32 start = map->start_block;
	swapz_u8 blocks = map->extent_blocks;

	if (start >= ctx->physical_blocks ||
	    (blocks != 1 && blocks != 2 && blocks != 4))
		return false;
	return blocks <= ctx->physical_blocks - start &&
	       start % SWAPZ_SEGMENT_BLOCKS + blocks <= SWAPZ_SEGMENT_BLOCKS;
}

static int swapz_accept_write(struct swapz_dm *ctx, struct bio *bio)
{
	swapz_u32 logical = (swapz_u32)(bio->bi_iter.bi_sector / SWAPZ_SECTORS);
	struct swapz_bio_ref *entry = dm_per_bio_data(bio, sizeof(*entry));
	const u8 *input = NULL;
	void *mapped_input = NULL;
	swapz_u8 i;
	u64 section_start;
	swapz_u32 payload_crc32c = 0;
	bool payload_crc32c_valid = false;
	swapz_u8 encoding = SWAPZ_ENCODING_LZ4;
	bool inline_zero = false;
	bool raw_staged_in_batch = false;
	bool bulk_raw_eligible = ctx->engine.bulk_enabled &&
				 !ctx->engine.verify_after_write;
	bool prepared_async = ctx->async_prepare && !entry->preparation_inline;
	bool force_raw = entry->preparation_force_raw;
	int prepared_state = SWAPZ_PREPARATION_EMPTY;
	int length;
	int error;

	for (i = 0; i < ctx->batch_count; ++i)
		if (ctx->batch[i].logical == logical) {
			ctx->next_window_close = SWAPZ_CLOSE_DUPLICATE;
			error = swapz_flush_window(ctx);
			if (error)
				return error;
			break;
		}
	if (ctx->batch_count == ctx->max_window) {
		ctx->next_window_close = SWAPZ_CLOSE_FULL;
		error = swapz_flush_window(ctx);
		if (error)
			return error;
	}

	if (prepared_async) {
		struct swapz_prepared_page *prepared = READ_ONCE(entry->prepared_page);

		if (entry->preparation_error || !prepared)
			return entry->preparation_error ? entry->preparation_error : -EIO;
		prepared_state = bulk_raw_eligible ?
			swapz_preparation_select_raw(&prepared->state) :
			swapz_preparation_read_state(&prepared->state);
		swapz_observe_prepared_lz4_cost(ctx, prepared, prepared_state);
		if (prepared_state == SWAPZ_PREPARATION_READY_COMPRESSED) {
			if (swapz_preparation_consume_ready(&prepared->state) !=
			    SWAPZ_PREPARATION_READY_COMPRESSED) {
				swapz_fail(ctx, -EUCLEAN);
				return -EUCLEAN;
			}
			atomic_dec(&ctx->preparation_ready_current);
			ctx->work_conserving_compressed_ready++;
			ctx->work_conserving_window = true;
			length = prepared->length;
			payload_crc32c = prepared->payload_crc32c;
			payload_crc32c_valid = prepared->payload_crc32c_valid;
			encoding = prepared->encoding;
			if (length <= 0)
				return -EUCLEAN;
			if (!prepared->zero)
				swapz_memcpy_accounted(
					ctx->batch_bytes +
						(size_t)ctx->batch_count * SWAPZ_BLOCK_BYTES,
					prepared->bytes, (size_t)length,
					&ctx->ordered_write_copy_wall_ns,
					&ctx->ordered_write_copy_bytes);
		} else if (prepared_state == SWAPZ_PREPARATION_READY_RAW) {
			if (swapz_preparation_consume_ready(&prepared->state) !=
			    SWAPZ_PREPARATION_READY_RAW) {
				swapz_fail(ctx, -EUCLEAN);
				return -EUCLEAN;
			}
			atomic_dec(&ctx->preparation_ready_current);
			if (unlikely(prepared->length != 0)) {
				swapz_fail(ctx, -EUCLEAN);
				return -EUCLEAN;
			}
			ctx->work_conserving_raw_ready++;
			ctx->work_conserving_window = true;
			length = 0;
		} else if (prepared_state == SWAPZ_PREPARATION_ERROR) {
			/*
			 * Acquiring ERROR makes the producer's errno visible.
			 * Keep the prepared reference until swapz_process() owns
			 * the single failed BIO completion.
			 */
			error = READ_ONCE(prepared->length);
			if (error >= 0)
				error = -EUCLEAN;
			swapz_fail(ctx, error);
			return error;
		} else if (prepared_state == SWAPZ_PREPARATION_RAW_SELECTED &&
			   bulk_raw_eligible) {
			ctx->work_conserving_raw_not_ready++;
			ctx->work_conserving_window = true;
			length = 0;
		} else {
			return -EUCLEAN;
		}
	} else {
		input = swapz_map_single_bio_input(bio, &mapped_input);
		if (!input) {
			ctx->ordered_copy_fallback_pages++;
			error = swapz_copy_bio_accounted(
				bio, ctx->input_page, false,
				&ctx->ordered_write_copy_wall_ns,
				&ctx->ordered_write_copy_bytes);
			if (error)
				return error;
			input = ctx->input_page;
		}
		if (force_raw && bulk_raw_eligible) {
			length = 0;
			ctx->work_conserving_raw_not_ready++;
			ctx->work_conserving_window = true;
		} else {
			u64 lz4_before = ctx->lz4_wall_ns;

			if (mapped_input)
				ctx->ordered_direct_lz4_pages++;
			error = swapz_maybe_inject_codec_fault(
				ctx, SWAPZ_CODEC_FAULT_INLINE);
			if (error) {
				length = error;
			} else {
				length = swapz_compress_page(
					ctx, input,
					ctx->batch_bytes +
						(size_t)ctx->batch_count * SWAPZ_BLOCK_BYTES,
					ctx->predictor_page,
					ctx->delta64_candidate_page,
					ctx->lz4_workmem, &ctx->lz4_wall_ns, &encoding,
					&ctx->ordered_delta64, &inline_zero);
				ctx->ordered_lz4_page_ewma_ns =
					swapz_window_ewma_update(
						ctx->ordered_lz4_page_ewma_ns,
						ctx->lz4_wall_ns - lz4_before);
			}
			if (length > 0 && !inline_zero) {
				section_start = ktime_get_ns();
				payload_crc32c = swapz_crc32c_bytes(
					ctx->batch_bytes +
						(size_t)ctx->batch_count * SWAPZ_BLOCK_BYTES,
					(swapz_u32)length);
				ctx->ordered_crc_wall_ns +=
					swapz_elapsed_ns(section_start, ktime_get_ns());
				payload_crc32c_valid = true;
			}
		}
		if (length == 0 && mapped_input && bulk_raw_eligible) {
			swapz_memcpy_accounted(
				ctx->batch_bytes +
					(size_t)ctx->batch_count * SWAPZ_BLOCK_BYTES,
				input, SWAPZ_BLOCK_BYTES,
				&ctx->ordered_write_copy_wall_ns,
				&ctx->ordered_write_copy_bytes);
			raw_staged_in_batch = true;
		}
		if (mapped_input)
			kunmap_local(mapped_input);
	}
	/*
	 * Zero alone authorizes ordinary RAW fallback. A negative codec
	 * result never reaches staging, CRC authority or successful completion.
	 * The mapped input has already been unmapped on this failure path.
	 */
	if (unlikely(length < 0)) {
		swapz_fail(ctx, length);
		return length;
	}
	/* Account for compressibility as the kernel itself observes it.
	 * A file extension or userspace fixture label is not the codec result;
	 * raw fallback is already selected when the configured output cap
	 * cannot be met. Do not interpret these attempt counters as committed
	 * pages, or infer the original anonymous/file-backed memory type. */
	if (!prepared_async && !force_raw) {
		ctx->lz4_attempts++;
		if (length <= 0)
			ctx->lz4_size_bins[5]++;
		else {
			ctx->lz4_accepted_bytes += length;
			if (length <= 256)
				ctx->lz4_size_bins[0]++;
			else if (length <= 1024)
				ctx->lz4_size_bins[1]++;
			else if (length <= 2048)
				ctx->lz4_size_bins[2]++;
			else if (length <= 3072)
				ctx->lz4_size_bins[3]++;
			else
				ctx->lz4_size_bins[4]++;
		}
	}
	/*
	 * Zero is a first-class logical value: an invalid authoritative
	 * mapping already reads as an exact 4KiB zero page. Only inspect
	 * complete input for zero when LZ4 reported an exceptionally tiny
	 * payload; never mistake ordinary compressible data for zero.
	 *
	 * Any earlier accepted upper writes must be physically committed
	 * before invalidating this mapping. swapz_discard_page advances its
	 * generation and releases prior liveness without a lower WRITE.
	 * PREFLUSH was already honored in swapz_process(); FUA still requires
	 * the lower flush before this upper BIO completes.
	 */
#if defined(SWAPZ_ROUND104_INTEGRATION_TEST)
	/* The frozen v2 ordinary contract describes a full RAW page and real
	 * FUA. Packed/compressed/zero-elided paths cannot fabricate it. */
	if ((length > 0 || bulk_raw_eligible) && swapz_scope_observation_live(entry))
		swapz_scope_observe_invalid();
#endif
	if (length > 0 && length <= 64 &&
	    (prepared_async ? entry->prepared_page->zero : inline_zero)) {
#if defined(SWAPZ_ROUND120_ORDINARY_FACTS_TEST) && defined(SWAPZ_ROUND121_ORDINARY_ORIGIN_TEST)
		/* An invalid zero map is not a live data extent witness. */
		swapz_ordinary_target_refuse(entry);
#endif
		swapz_u32 old_segment = ~(swapz_u32)0;
		bool became_dead = false;

		ctx->next_window_close = SWAPZ_CLOSE_ZERO;
		error = swapz_flush_window(ctx);
		if (!error) {
			const struct swapz_map *old = &ctx->maps[logical];

			/*
			 * Mirror upper DISCARD: after all older accepted writes are
			 * committed, snapshot whether removing this mapping kills a
			 * closed segment. The advisory TRIM occurs only after authority
			 * has removed the final live mapping.
			 */
			/* Validate the physical index and full extent before probing
			 * segment liveness. The authority's later discard validation
			 * cannot protect this earlier array access from a corrupt map. */
			if (old->valid &&
			    !swapz_map_extent_bounds_valid(ctx, old))
				error = -EUCLEAN;
			if (!error && old->valid && ctx->segment_mapped_pages) {
				old_segment =
					old->start_block / SWAPZ_SEGMENT_BLOCKS;
				became_dead =
					ctx->segment_mapped_pages[old_segment] == 1U;
			}
			/* Zero overwrite is a publication too: require the lower FUA
			 * before the generation becomes an authoritative zero. */
			if (!error && (bio->bi_opf & REQ_FUA))
				error = swapz_issue_flush(ctx);
			if (!error)
				error = swapz_discard_page(&ctx->authority, logical);
		}
		if (!error && became_dead &&
		    old_segment != ctx->authority.open_segment)
			error = swapz_discard_dead_segment(ctx, old_segment);
		if (error) {
			if (!swapz_gc_recovery_retryable_propagated_write_error(
				    ctx->gc_recovery.active,
				    smp_load_acquire(&ctx->failed),
				    error == -EIO))
				swapz_fail(ctx, error);
		} else {
			ctx->logical_write_bytes += SWAPZ_BLOCK_BYTES;
			ctx->zero_elided_pages++;
			swapz_count_verified_zswap_writeback_commit(ctx, bio);
		}
		swapz_complete(bio, error);
		return 0;
	}
	if (length <= 0 && bulk_raw_eligible) {
		/* Preserve the complete original 4KiB page in worker-owned
		 * staging. Admission and FUA ordering match compressed BIOs;
		 * CRC authority is published only after the shared lower write. */
		if (prepared_async)
			swapz_memcpy_accounted(
				ctx->batch_bytes +
					(size_t)ctx->batch_count * SWAPZ_BLOCK_BYTES,
				entry->prepared_page->raw_bytes, SWAPZ_BLOCK_BYTES,
				&ctx->ordered_write_copy_wall_ns,
				&ctx->ordered_write_copy_bytes);
		else if (!raw_staged_in_batch)
			swapz_memcpy_accounted(
				ctx->batch_bytes +
					(size_t)ctx->batch_count * SWAPZ_BLOCK_BYTES,
				ctx->input_page, SWAPZ_BLOCK_BYTES,
				&ctx->ordered_write_copy_wall_ns,
				&ctx->ordered_write_copy_bytes);
		if (!prepared_async ||
		    prepared_state != SWAPZ_PREPARATION_RAW_SELECTED)
			swapz_release_prepared(bio);
		swapz_window_admit_clock(ctx);
		ctx->batch[ctx->batch_count++] = (struct swapz_pending_bio) {
			.bio = bio,
			.logical = logical,
			.length = SWAPZ_BLOCK_BYTES,
			.raw = 1,
		};
		swapz_record_pack_geometry(ctx);
		swapz_resolve_single_tail_companion(ctx);
		if (swapz_has_inflight(ctx))
			ctx->pipeline_collected_pages++;
		if (bio->bi_opf & REQ_FUA) {
			ctx->next_window_close = SWAPZ_CLOSE_FUA;
			swapz_flush_window(ctx);
		}
		return 0;
	}
	if (length <= 0) {
		ctx->next_window_close = SWAPZ_CLOSE_RAW;
		error = swapz_flush_window(ctx);
		if (error)
			return error;
		error = swapz_raw_write(ctx, bio, logical);
		/*
		 * A standalone RAW write can be the request that first discovers
		 * foreground ENOSPC and starts GC. If that GC then hits a transient
		 * lower READ/WRITE fault, no authority for this RAW write was
		 * published and the authenticated GC destination remains resumable.
		 * Every non-capacity non-GC RAW/FUA error, and any GC error that
		 * already marked the target failed, remains terminal.
		 */
		if (error &&
		    !swapz_gc_recovery_retryable_propagated_write_error(
			    ctx->gc_recovery.active,
			    smp_load_acquire(&ctx->failed),
			    error == -EIO))
			swapz_fail(ctx, error);
		swapz_complete(bio, error);
		return 0;
	}

	/* batch_bytes now owns an immutable copy; release producer capacity
	 * before waiting for a packed window's synchronous lower I/O. */
	swapz_release_prepared(bio);
	swapz_window_admit_clock(ctx);
	ctx->batch[ctx->batch_count] = (struct swapz_pending_bio) {
		.bio = bio,
		.logical = logical,
		.payload_crc32c = payload_crc32c,
		.length = (swapz_u16)length,
		.payload_crc32c_valid = payload_crc32c_valid,
		.encoding = encoding,
	};
	ctx->batch_count++;
	swapz_resolve_single_tail_companion(ctx);
	if (swapz_has_inflight(ctx)) {
		ctx->pipeline_collected_pages++;
		ctx->work_conserving_window = true;
	}
	/*
	 * Compression/preparation can take long enough for another upper BIO
	 * to reach ->map after the worker's initial queue snapshot. Refresh the
	 * already-admitted tail before deciding that a useful pack is isolated.
	 */
	if (!(bio->bi_opf & REQ_FUA) && ctx->retain_ms)
		swapz_refresh_accepted_followup(ctx);
	/* FUA remains an immediate drained, lower-flushed fence. */
	if (bio->bi_opf & REQ_FUA) {
		ctx->next_window_close = SWAPZ_CLOSE_FUA;
		swapz_flush_window(ctx);
	} else {
		swapz_record_pack_geometry(ctx);
		/*
		 * PACK_READY is worker-tail owned. Admission records only finite
		 * pack geometry; the worker must first reap completed K=1 work,
		 * sample any pending post-PACK tail, and refresh accepted followers.
		 */
	}
	return 0;
}

#if defined(SWAPZ_ROUND090_SELECTED_DM_COMPOSITION_TEST)
/* ROUND091_TYPED_READ_BEGIN */
/* Ordered owner holds storage and bridge alive. On success the native caller
 * receives the exact record pin and retains it through the final BIO copy.
 * The caller owns disjoint full pages; a failed decode never transfers a pin.
 */
static int swapz_round096_read_original_pinned(struct swapz_authority *authority,
		struct swapz_shared_storage *storage,
		struct swapz_original_decoder_bridge *bridge, swapz_u32 logical,
		swapz_u8 *compressed, swapz_u8 *scratch, swapz_u8 *verified,
		swapz_u8 *output, swapz_u64 *retained_pin)
{
	struct swapz_shared_storage_snapshot snapshot;
	struct swapz_original_decoder_snapshot decoder = {};
	const struct swapz_map *map;
	swapz_u64 pin;
	int error, release_error;

	if (retained_pin)
		*retained_pin = 0;
	if (!authority || !storage || !bridge || storage->authority != authority ||
	    storage->ops.context != bridge || !authority->maps ||
	    logical >= authority->logical_pages || !compressed || !scratch ||
	    !verified || !output)
		return -EOPNOTSUPP;
	map = &authority->maps[logical];
	if (!map->valid || map->raw || !(map->state & SWAPZ_MAP_ORIGINAL))
		return -ESTALE;
	error = swapz_shared_original_pin(authority, logical, &pin);
	if (error)
		return error;
	error = swapz_shared_storage_read_pinned(storage, pin, compressed,
						 SWAPZ_BLOCK_BYTES, &snapshot);
	if (error)
		goto release;
	/* Same authoritative immutable map and typed sidecar; never substitute
	 * an ordinary cache entry, legacy codec tag or independently guessed token.
	 */
	if (snapshot.spec.logical_page != logical ||
	    snapshot.map.state != map->state ||
	    snapshot.map.generation != map->generation ||
	    snapshot.map.start_block != map->start_block ||
	    snapshot.map.payload_offset != map->payload_offset ||
	    snapshot.map.payload_crc32c != map->payload_crc32c ||
	    snapshot.map.payload_length != map->payload_length ||
	    snapshot.map.record_index != map->record_index ||
	    snapshot.spec.compressed_length != map->payload_length ||
	    snapshot.spec.compressed_crc32c != map->payload_crc32c ||
	    !snapshot.decoder) {
		error = -ESTALE;
		goto release;
	}
	decoder.record.compressed_length = snapshot.spec.compressed_length;
	decoder.record.decoded_length = SWAPZ_BLOCK_BYTES;
	decoder.record.compressed_crc32c = snapshot.spec.compressed_crc32c;
	memcpy(decoder.record.original_sha256, snapshot.spec.original_sha256,
	       sizeof(decoder.record.original_sha256));
	decoder.record.representation = SWAPZ_TICKET_ORIGINAL;
	decoder.record.codec = snapshot.spec.codec;
	decoder.record.version = snapshot.spec.codec_version;
	decoder.compressed_bytes = compressed;
	decoder.compressed_capacity = SWAPZ_BLOCK_BYTES;
	decoder.record_token = snapshot.decoder;
	error = swapz_original_decoder_bridge_read(bridge, &decoder,
		SWAPZ_ORIGINAL_DECODE_M3568, scratch, SWAPZ_BLOCK_BYTES,
		verified, SWAPZ_BLOCK_BYTES, output, SWAPZ_BLOCK_BYTES);
	if (!error && retained_pin) {
		*retained_pin = pin;
		return 0;
	}
release:
	release_error = swapz_shared_original_put(authority, pin);
	return error ? error : release_error;
}

/* Historical source-linked entry only: private output, no upper BIO copy. */
static __maybe_unused int swapz_round091_read_original(struct swapz_authority *authority,
		struct swapz_shared_storage *storage,
		struct swapz_original_decoder_bridge *bridge, swapz_u32 logical,
		swapz_u8 *compressed, swapz_u8 *scratch, swapz_u8 *verified,
		swapz_u8 *output)
{
	return swapz_round096_read_original_pinned(authority, storage, bridge,
		logical, compressed, scratch, verified, output, NULL);
}
#if defined(SWAPZ_ROUND097_GATED_TARGET_TEST)
/* One ordered owner, one authoritative pin and four disjoint pages.
 * Never refresh the captured epoch for an old pin or consult ordinary cache.
 */
#if defined(SWAPZ_ROUND104_INTEGRATION_TEST)
static u64 swapz_scope_observe_read_pin(struct swapz_dm *, struct bio *, u32, u64, bool);
static void swapz_scope_observe_read_release(struct bio *, u64, int);
#endif
static int swapz_round097_read_original_pinned(struct swapz_dm *ctx,
		swapz_u32 logical, swapz_u8 *compressed, swapz_u8 *output,
		swapz_u64 *retained_pin
#if defined(SWAPZ_ROUND104_INTEGRATION_TEST)
		, struct bio *bio, u64 *observation_pin, bool independent
#endif
		)
{
	struct swapz_shared_storage_decoder *storage = ctx->original_gated_storage;
	swapz_u64 pin, epoch;
	int error, release_error;

	lockdep_assert_held(&ctx->ordered_owner);
	*retained_pin = 0;
	if (!storage || !ctx->original_storage_ready ||
	    ctx->original_storage != &storage->storage ||
	    storage->storage.authority != &ctx->authority)
		return -EOPNOTSUPP;
	epoch = storage->epoch;
	error = swapz_shared_original_pin(&ctx->authority, logical, &pin);
	if (error)
		return error;
#if defined(SWAPZ_ROUND104_INTEGRATION_TEST)
	*observation_pin = swapz_scope_observe_read_pin(ctx, bio, logical, pin, independent);
#endif
	error = swapz_shared_storage_decoder_read(storage, epoch, pin, compressed,
		ctx->original_decode_scratch, ctx->original_decode_verified,
		output, SWAPZ_BLOCK_BYTES);
#if defined(SWAPZ_ROUND104_INTEGRATION_TEST)
	if (*observation_pin && !ctx->observation_read_seen)
		swapz_scope_observe_invalid();
	ctx->observation_read_operation = 0;
	ctx->observation_read_extent = 0;
	ctx->observation_read_seen = false;
#endif
	if (!error) {
		*retained_pin = pin;
		return 0;
	}
	release_error = swapz_shared_original_put(&ctx->authority, pin);
#if defined(SWAPZ_ROUND104_INTEGRATION_TEST)
	swapz_scope_observe_read_release(bio, *observation_pin, release_error);
#endif
	return release_error ? release_error : error;
}
#endif
/* ROUND091_TYPED_READ_END */
#endif

#if defined(SWAPZ_ROUND104_INTEGRATION_TEST)
/* Ordered READ only; map-time classification would race preceding writes.
 * The pin resolves the authoritative original record, not decoder scratch.
 * Only exact single-page BIO shapes are witnessed by this bounded subset. */
static u64 swapz_scope_observe_read_pin(struct swapz_dm *ctx, struct bio *bio,
		u32 logical, u64 authority_pin, bool independent)
{
	struct swapz_bio_ref *entry = dm_per_bio_data(bio, sizeof(*entry));
	const struct swapz_shared_original_record *pinned;
	struct swapz_observation_record record = {};
	swp_entry_t slot;
	u64 operation = 0, original = 0, clone, descriptor, pin;
	unsigned int index;

	lockdep_assert_held(&ctx->ordered_owner);
	if (!entry->observation_read_selected || !swapz_trial_observation_active())
		return 0;
	if (!swapz_trial_byte_active())
		goto incomplete;
	if (!logical || logical > SWAPZ_ROUND094_GENERATION_PAGES ||
	    entry->observation_operation)
		goto incomplete;
	index = logical - 1U;
	pinned = swapz_shared_original_view(&ctx->authority, authority_pin);
	if (!pinned || !ctx->observation_extent_by_page[index].extent ||
	    ctx->observation_extent_by_page[index].generation != ctx->maps[logical].generation ||
	    ctx->observation_extent_by_page[index].gc_epoch != pinned->spec.gc_epoch ||
	    pinned->spec.logical_page != logical || !pinned->spec.compressed_length ||
	    pinned->spec.compressed_length > SWAPZ_MAX_COMPRESSED ||
	    pinned->map.payload_offset != 0 || ctx->observation_read_operation)
		goto incomplete;
	slot.val = pinned->spec.source_swap_slot;
	clone = swapz_trial_observation_mint();
	descriptor = swapz_trial_observation_mint();
	pin = swapz_trial_observation_mint();
	if (!clone || !descriptor || !pin ||
	    !dm_swapz_trial_observation_origin(ctx->target, bio, &operation, &original))
		goto incomplete;
	entry->observation_operation = operation;
	entry->observation_original = original;
	entry->observation_clone = clone;
	entry->observation_descriptor = descriptor;
	record = (struct swapz_observation_record){
		.event = SWAPZ_OBS_ACCEPT, .operation = operation,
		.operation_kind = SWAPZ_OBS_TYPED_READ, .original = original,
		.clone = clone, .descriptor = descriptor, .logical = logical,
	};
	swapz_scope_observe_event(&record, NULL, 0);
	/* v2 noncapture ACCEPT has zero source fields. The actual pinned
	 * authority supplies the source key at PIN, not at ACCEPT. */
	swapz_scope_observe_simple(entry, SWAPZ_OBS_DISPATCH, independent ? 2U : 1U, 0);
	record = (struct swapz_observation_record){
		.event = SWAPZ_OBS_PIN, .operation = operation, .pin = pin,
		.extent = ctx->observation_extent_by_page[index].extent,
		.gc_epoch = pinned->spec.gc_epoch, .logical = logical,
		.slot = swp_offset(slot), .swap_type = swp_type(slot),
		.area_epoch = pinned->spec.source_entry_identity,
		.store = pinned->spec.source_store_generation,
		.generation = ctx->maps[logical].generation,
	};
	swapz_scope_observe_event(&record, NULL, 0);
	ctx->observation_read_operation = operation;
	ctx->observation_read_extent = record.extent;
	ctx->observation_read_block = pinned->map.start_block;
	ctx->observation_read_length = pinned->spec.compressed_length;
	memcpy(ctx->observation_read_sha256,
	       ctx->observation_extent_by_page[index].compressed_sha256, 32);
	ctx->observation_read_seen = false;
	return pin;
incomplete:
	swapz_scope_observe_invalid();
	return 0;
}

static void swapz_scope_observe_read_release(struct bio *bio, u64 observation_pin, int error)
{
	const struct swapz_bio_ref *entry = dm_per_bio_data(bio, sizeof(*entry));
	const struct swapz_observation_record record = {
		.event = SWAPZ_OBS_PIN_RELEASE, .operation = entry->observation_operation,
		.pin = observation_pin, .status = swapz_scope_status(error),
	};

	if (observation_pin)
		swapz_scope_observe_event(&record, NULL, 0);
}

static void swapz_scope_observe_read_copy(struct swapz_dm *ctx, struct bio *bio,
		u64 authority_pin, u64 observation_pin, int error)
{
	const struct swapz_bio_ref *entry = dm_per_bio_data(bio, sizeof(*entry));
	const struct swapz_shared_original_record *pinned;
	struct swapz_observation_record record = {};
	void *mapped;
	const u8 *bytes;

	if (!observation_pin)
		return;
	lockdep_assert_held(&ctx->ordered_owner);
	pinned = swapz_shared_original_view(&ctx->authority, authority_pin);
	if (error || !pinned)
		goto incomplete;
	bytes = swapz_map_single_bio_input(bio, &mapped);
	if (!bytes)
		goto incomplete;
	record = (struct swapz_observation_record){
		.event = SWAPZ_OBS_ORACLE, .operation = entry->observation_operation,
		.pin = observation_pin, .decoded_length = SWAPZ_BLOCK_BYTES,
		.compared = SWAPZ_BLOCK_BYTES, .flags = 1,
	};
	memcpy(record.page_sha256, pinned->spec.original_sha256, 32);
	sha256(bytes, SWAPZ_BLOCK_BYTES, record.observed_sha256);
	if (memcmp(bytes, ctx->read_page, SWAPZ_BLOCK_BYTES) ||
	    memcmp(record.page_sha256, record.observed_sha256, 32))
		record.status = EBADMSG;
	swapz_scope_observe_event(&record, bytes, SWAPZ_BLOCK_BYTES);
	kunmap_local(mapped);
	return;
incomplete:
	swapz_scope_observe_invalid();
}
#endif

static int swapz_read(struct swapz_dm *ctx, struct bio *bio
#if defined(SWAPZ_ROUND104_INTEGRATION_TEST)
		, bool independent
#endif
		)
{
	swapz_u32 logical = (swapz_u32)(bio->bi_iter.bi_sector / SWAPZ_SECTORS);
	const struct swapz_map *map = &ctx->maps[logical];
	swapz_u16 payload_bytes = 0;
	u64 section_start;
	int error, decompressed;
#if defined(SWAPZ_ROUND120_ORDINARY_FACTS_TEST) && defined(SWAPZ_ROUND121_ORDINARY_ORIGIN_TEST)
	struct swapz_bio_ref *ordinary_entry = dm_per_bio_data(bio, sizeof(*ordinary_entry));
	u64 ordinary_generation = swapz_ordinary_target_read_generation(ctx, ordinary_entry, logical);

#ifdef SWAPZ_ROUND152_ORDINARY_LOWER_TEST
	struct swapz_r152_lower_receipt ordinary_lower = {
		.operation = ordinary_entry->ordinary_operation.origin.operation,
		.generation = ordinary_generation,
	};
#endif
#endif

#if defined(SWAPZ_ROUND090_SELECTED_DM_COMPOSITION_TEST)
	u64 original_pin = 0;
#if defined(SWAPZ_ROUND104_INTEGRATION_TEST)
	u64 observation_pin = 0;
#endif

	/* Never interpret the typed original namespace as predictor/RAW/LZ4
	 * or consult ordinary caches. Decode using the frozen pinned lease.
	 */
	if (map->state & SWAPZ_MAP_ORIGINAL) {
#if defined(SWAPZ_ROUND097_GATED_TARGET_TEST)
		error = swapz_round097_read_original_pinned(ctx, logical,
			ctx->read_compressed, ctx->read_page, &original_pin
#if defined(SWAPZ_ROUND104_INTEGRATION_TEST)
			, bio, &observation_pin, independent
#endif
			);
#else
		error = swapz_round096_read_original_pinned(&ctx->authority,
			ctx->original_storage, ctx->original_decoder_bridge, logical,
			ctx->read_compressed, ctx->original_decode_scratch,
			ctx->original_decode_verified, ctx->read_page, &original_pin);
#endif
		if (error) {
#if defined(SWAPZ_SCOPED_TARGET_OBSERVATION)
			/* The pinned helper already released on decode failure. */
			swapz_scope_observe_invalid();
#endif
			return error;
		}
	} else
#endif
	if (!map->valid) {
		memset(ctx->read_page, 0, SWAPZ_BLOCK_BYTES);
	} else if (map->raw) {
		if (map->extent_blocks != 1 ||
		    map->start_block >= ctx->physical_blocks)
			return -EUCLEAN;

#ifdef SWAPZ_ROUND152_ORDINARY_LOWER_TEST
		if (ordinary_generation && ordinary_lower.operation) {
			error = swapz_lower_observed(ctx, REQ_OP_READ, map->start_block,
				1, ctx->read_page, &ordinary_lower);
			if (ordinary_lower.device != ctx->backing->bdev->bd_dev ||
			    ordinary_lower.sector != swapz_backing_data_sector(ctx, map->start_block))
				ordinary_lower.failed = true;
		} else
#endif
		error = swapz_lower_read(ctx, map->start_block, 1, ctx->read_page);
		if (error)
			return error;
		error = swapz_verify_raw(&ctx->authority, logical, ctx->read_page);
		if (error)
			return error;
	} else {
		u64 lower_read_before = ctx->lower_read_wall_ns;
		u64 read_engine_start = ktime_get_ns();
		u64 read_engine_elapsed;
		u64 lower_read_elapsed;

		error = swapz_engine_read_page(&ctx->engine, logical,
				ctx->read_compressed, SWAPZ_BLOCK_BYTES,
				&payload_bytes);
		section_start = ktime_get_ns();
		read_engine_elapsed =
			swapz_elapsed_ns(read_engine_start, section_start);
		lower_read_elapsed = ctx->lower_read_wall_ns - lower_read_before;
		if (read_engine_elapsed >= lower_read_elapsed)
			ctx->read_engine_nonio_wall_ns +=
				read_engine_elapsed - lower_read_elapsed;
		if (error)
			return error;
		if (swapz_map_encoding(map) != SWAPZ_ENCODING_LZ4) {
			if (!ctx->predictor_page)
				return -EUCLEAN;
			decompressed = LZ4_decompress_safe(ctx->read_compressed,
						  ctx->predictor_page,
						  payload_bytes,
						  SWAPZ_BLOCK_BYTES);
			/* The consumed compressed page is the unshuffle scratch. */
			if (decompressed == SWAPZ_BLOCK_BYTES &&
			    swapz_map_encoding(map) ==
				    SWAPZ_ENCODING_DELTA64_SHUF8)
				swapz_unpredict_delta64_shuf8(ctx->predictor_page,
							      ctx->read_compressed,
							      ctx->read_page);
			else if (decompressed == SWAPZ_BLOCK_BYTES)
				swapz_unpredict_delta64(ctx->predictor_page,
						       ctx->read_page);
		} else {
			decompressed = LZ4_decompress_safe(ctx->read_compressed,
						  ctx->read_page,
						  payload_bytes,
						  SWAPZ_BLOCK_BYTES);
		}
		ctx->decode_wall_ns +=
			swapz_elapsed_ns(section_start, ktime_get_ns());
		if (decompressed != SWAPZ_BLOCK_BYTES)
			return -EBADMSG;
	}
	error = swapz_copy_bio_accounted(bio, ctx->read_page, true,
					 &ctx->read_copy_wall_ns,
					 &ctx->read_copy_bytes);
#if defined(SWAPZ_ROUND120_ORDINARY_FACTS_TEST) && defined(SWAPZ_ROUND121_ORDINARY_ORIGIN_TEST)
	swapz_ordinary_target_read_note(ctx, ordinary_entry, logical, ordinary_generation, error
#ifdef SWAPZ_ROUND152_ORDINARY_LOWER_TEST
		, &ordinary_lower
#endif
		);
#endif
#if defined(SWAPZ_ROUND090_SELECTED_DM_COMPOSITION_TEST)
	if (original_pin) {
		int release_error;

#if defined(SWAPZ_SCOPED_TARGET_OBSERVATION)
		/* Actual final BIO copy has returned and the authority pin is
		 * still live. No independent reference/collector is available;
		 * never use the decoded scratch as a successful byte oracle.
		 * Loss applies even when the final copy itself succeeded.
		 */
#if defined(SWAPZ_ROUND104_INTEGRATION_TEST)
		swapz_scope_observe_read_copy(ctx, bio, original_pin, observation_pin, error);
#else
		swapz_scope_observe_invalid();
#endif
#endif
		release_error = swapz_shared_original_put(&ctx->authority, original_pin);
#if defined(SWAPZ_ROUND104_INTEGRATION_TEST)
		swapz_scope_observe_read_release(bio, observation_pin, release_error);
#endif
		if (!error)
			error = release_error;
	}
#endif
#if defined(SWAPZ_ROUND104_INTEGRATION_TEST)
	if (!original_pin && swapz_trial_observation_active()) {
		const struct swapz_bio_ref *entry = dm_per_bio_data(bio, sizeof(*entry));

		if (entry->observation_read_selected)
			swapz_scope_observe_invalid(); /* v2 has no ordinary READ kind */
	}
#endif
	if (!error)
		ctx->logical_read_bytes += SWAPZ_BLOCK_BYTES;
	return error;
}

static void swapz_read_slot_prepare(struct swapz_read_slot *slot,
				    swapz_u32 start_block,
				    swapz_u8 extent_blocks)
{
	swapz_engine_invalidate_read_cache(&slot->engine);
	slot->bio_count = 0;
	slot->start_block = start_block;
	slot->extent_blocks = extent_blocks;
	slot->raw = false;
	slot->error = 0;
	slot->lower_error = 0;
	slot->lower_first_block = 0;
	slot->lower_blocks = 0;
	slot->lower_submitted = false;
	slot->lower_start_ns = 0;
	slot->lower_end_ns = 0;
	slot->lower_read_submitted_bytes = 0;
	slot->lower_read_submitted_reqs = 0;
	slot->physical_read_bytes = 0;
	slot->physical_read_reqs = 0;
	slot->lower_read_wall_ns = 0;
	slot->read_engine_nonio_wall_ns = 0;
	slot->decode_wall_ns = 0;
}

static int swapz_read_slot_run(struct swapz_read_slot *slot)
{
	struct swapz_dm *ctx = slot->ctx;
	swapz_u8 index;

	if (!slot->bio_count || slot->bio_count > SWAPZ_MAX_RECORDS)
		return -EINVAL;
	for (index = 0; index < slot->bio_count; ++index) {
		struct bio *bio = slot->bios[index];
		swapz_u32 logical =
			(swapz_u32)(bio->bi_iter.bi_sector / SWAPZ_SECTORS);
		const struct swapz_map *map = &ctx->maps[logical];
		swapz_u8 *read_page = slot->read_pages +
			(size_t)index * SWAPZ_BLOCK_BYTES;
		swapz_u16 payload_bytes = 0;
		u64 lower_before, engine_start, engine_elapsed, lower_elapsed;
		u64 section_start;
		int error, decompressed;

		if (!map->valid || map->raw != slot->raw ||
		    map->start_block != slot->start_block ||
		    map->extent_blocks != slot->extent_blocks)
			return -ESTALE;
		if (slot->raw) {
			if (slot->extent_blocks != 1)
				return -EUCLEAN;
			error = swapz_verify_raw(&ctx->authority, logical,
						 slot->engine.read_scratch);
			if (error)
				return error;
			memcpy(read_page, slot->engine.read_scratch,
			       SWAPZ_BLOCK_BYTES);
			continue;
		}
		lower_before = slot->lower_read_wall_ns;
		engine_start = ktime_get_ns();
		error = swapz_engine_read_page(&slot->engine, logical,
				slot->read_compressed, SWAPZ_BLOCK_BYTES,
				&payload_bytes);
		section_start = ktime_get_ns();
		engine_elapsed = swapz_elapsed_ns(engine_start, section_start);
		lower_elapsed = slot->lower_read_wall_ns - lower_before;
		if (engine_elapsed >= lower_elapsed)
			slot->read_engine_nonio_wall_ns += engine_elapsed - lower_elapsed;
		if (error)
			return error;
		if (swapz_map_encoding(map) != SWAPZ_ENCODING_LZ4) {
			if (!slot->predictor_page)
				return -EUCLEAN;
			decompressed = LZ4_decompress_safe(slot->read_compressed,
						 slot->predictor_page,
						 payload_bytes,
						 SWAPZ_BLOCK_BYTES);
			/* The consumed compressed page is the unshuffle scratch. */
			if (decompressed == SWAPZ_BLOCK_BYTES &&
			    swapz_map_encoding(map) ==
				    SWAPZ_ENCODING_DELTA64_SHUF8)
				swapz_unpredict_delta64_shuf8(slot->predictor_page,
							      slot->read_compressed,
							      read_page);
			else if (decompressed == SWAPZ_BLOCK_BYTES)
				swapz_unpredict_delta64(slot->predictor_page,
						       read_page);
		} else {
			decompressed = LZ4_decompress_safe(slot->read_compressed,
						 read_page, payload_bytes,
						 SWAPZ_BLOCK_BYTES);
		}
		slot->decode_wall_ns +=
			swapz_elapsed_ns(section_start, ktime_get_ns());
		if (decompressed != SWAPZ_BLOCK_BYTES)
			return -EBADMSG;
	}
	return 0;
}

static void swapz_merge_read_slot(struct swapz_dm *ctx,
				  struct swapz_read_slot *slot,
				  bool absorb_cache)
{
	ctx->lower_read_submitted_bytes += slot->lower_read_submitted_bytes;
	ctx->lower_read_submitted_reqs += slot->lower_read_submitted_reqs;
	ctx->physical_read_bytes += slot->physical_read_bytes;
	ctx->physical_read_reqs += slot->physical_read_reqs;
	ctx->lower_read_wall_ns += slot->lower_read_wall_ns;
	ctx->read_engine_nonio_wall_ns += slot->read_engine_nonio_wall_ns;
	ctx->decode_wall_ns += slot->decode_wall_ns;
	if (absorb_cache)
		swapz_engine_absorb_read_slot(&ctx->engine, &slot->engine);
	else
		swapz_engine_merge_read_telemetry(&ctx->engine, &slot->engine);
	slot->lower_read_submitted_bytes = 0;
	slot->lower_read_submitted_reqs = 0;
	slot->physical_read_bytes = 0;
	slot->physical_read_reqs = 0;
	slot->lower_read_wall_ns = 0;
	slot->read_engine_nonio_wall_ns = 0;
	slot->decode_wall_ns = 0;
	slot->engine.read_cache_valid = 0;
	slot->engine.read_cached_full = 0;
	slot->engine.read_cached_block_mask = 0;
	slot->engine.read_coalesced_block_mask = 0;
}

static int swapz_discard(struct swapz_dm *ctx, struct bio *bio)
{
	sector_t sector = bio->bi_iter.bi_sector;
	sector_t remaining = bio_sectors(bio);
	int error;

	if (sector % SWAPZ_SECTORS || remaining % SWAPZ_SECTORS ||
	    sector / SWAPZ_SECTORS >= ctx->logical_pages ||
	    remaining / SWAPZ_SECTORS >
			ctx->logical_pages - sector / SWAPZ_SECTORS)
		return -ERANGE;
	error = swapz_prevalidate_discard_range(
		&ctx->authority, (swapz_u32)(sector / SWAPZ_SECTORS),
		(swapz_u32)(remaining / SWAPZ_SECTORS));
	if (error)
		return error;
	/*
	 * The discard must be all-or-nothing on any detectable mapping,
	 * generation or liveness corruption. Validate every affected logical
	 * page and restore temporary liveness accounting before committing the
	 * first generation or persistent refcount change.
	 */
	{
		sector_t check_sector = sector;
		sector_t check_remaining = remaining;
		sector_t restore_sector;
		int check_error = 0;

		/*
		 * Account shared extents by temporarily consuming one live-record
		 * reference per validated logical page. The ordered worker is the sole
		 * authority mutator and this pass performs no I/O, so the exact prefix
		 * is restored before either returning or committing the discard.
		 */
		while (check_remaining) {
			swapz_u32 logical = (swapz_u32)(check_sector / SWAPZ_SECTORS);
			const struct swapz_map *m = &ctx->maps[logical];

			if (m->generation == ~(swapz_u32)0) {
				check_error = -EOVERFLOW;
				break;
			}
			if (m->valid) {
				swapz_u32 start = m->start_block;

				/* An extent must fit both media and its segment. */
				if (!swapz_map_extent_bounds_valid(ctx, m) ||
				    ctx->extent_classes[start] != m->extent_blocks ||
				    !ctx->live_records[start]) {
					check_error = -EUCLEAN;
					break;
				}
				ctx->live_records[start]--;
			}
			check_sector += SWAPZ_SECTORS;
			check_remaining -= SWAPZ_SECTORS;
		}
		for (restore_sector = sector; restore_sector < check_sector;
		     restore_sector += SWAPZ_SECTORS) {
			swapz_u32 logical =
				(swapz_u32)(restore_sector / SWAPZ_SECTORS);
			const struct swapz_map *m = &ctx->maps[logical];

			if (m->valid)
				ctx->live_records[m->start_block]++;
		}
		if (check_error)
			return check_error;
	}
	while (remaining) {
		swapz_u32 logical =
			(swapz_u32)(sector / SWAPZ_SECTORS);
		const struct swapz_map *old = &ctx->maps[logical];
		swapz_u32 old_segment = ~(swapz_u32)0;
		bool became_dead = false;

		if (old->valid && ctx->segment_mapped_pages) {
			old_segment = old->start_block / SWAPZ_SEGMENT_BLOCKS;
			became_dead =
				ctx->segment_mapped_pages[old_segment] == 1U;
		}
		error = swapz_discard_page(&ctx->authority, logical);
		if (error)
			return error;
		/*
		 * Upper DISCARD already owns the ordered worker and has removed the
		 * final authoritative mapping. Reclaim a newly-dead CLOSED segment
		 * now; ID70a makes a later allocator recycle a zero-I/O duplicate
		 * skip. Device DISCARD failures remain advisory in the helper.
		 */
		if (became_dead &&
		    old_segment != ctx->authority.open_segment) {
			error = swapz_discard_dead_segment(ctx, old_segment);
			if (error)
				return error;
		}
		ctx->discard_pages++;
		sector += SWAPZ_SECTORS;
		remaining -= SWAPZ_SECTORS;
	}
	return 0;
}

static bool swapz_retention_expired(struct swapz_dm *ctx);
static u64 swapz_first_record_deadline_ns(struct swapz_dm *ctx);

static bool swapz_read_is_independent(struct swapz_dm *ctx, struct bio *bio)
{
	swapz_u32 logical = (swapz_u32)(bio->bi_iter.bi_sector / SWAPZ_SECTORS);
	bool inflight_active = swapz_has_inflight(ctx);
	bool blocked = !ctx->retain_ms ||
		(!ctx->batch_count && !inflight_active) ||
		!READ_ONCE(ctx->accepting) || READ_ONCE(ctx->failed) ||
		ctx->authority.in_flight || ctx->authority.batch_replaying ||
		(ctx->authority.batch_pending && !inflight_active) ||
		(bio->bi_opf & (REQ_PREFLUSH | REQ_FUA)) ||
		(inflight_active &&
		 swapz_inflight_run_touches_logical(ctx, logical));

#if defined(SWAPZ_ROUND090_SELECTED_DM_COMPOSITION_TEST)
	if (ctx->maps[logical].state & SWAPZ_MAP_ORIGINAL)
		return false;
#endif
	/*
	 * A K=1 lower run has reserved unpublished generations, but its committed
	 * predecessor mappings remain authoritative until ordered completion.
	 * Unrelated reads may therefore use those committed mappings while the
	 * lower WRITE is active, including after its window was dispatched and
	 * before the next one opens: draining there would sleep the only ordered
	 * worker for a whole lower WRITE while cache hits and stragglers queue.
	 * Same-page reads and collector conflicts still fence and force ordered
	 * finalization.
	 */
	if (!ctx->batch_count)
		return !blocked;
	return swapz_window_read_independent(ctx->batch, ctx->batch_count,
					 logical, ctx->retain_ms, blocked);
}

static bool swapz_read_can_parallel(struct swapz_dm *ctx, struct bio *bio)
{
	swapz_u32 logical;
	bool inflight_active;
	bool blocked;

	if (bio_op(bio) != REQ_OP_READ ||
	    (bio->bi_opf & (REQ_PREFLUSH | REQ_FUA)))
		return false;
#if defined(SWAPZ_ROUND090_SELECTED_DM_COMPOSITION_TEST)
	if (ctx->maps[bio->bi_iter.bi_sector / SWAPZ_SECTORS].state &
	    SWAPZ_MAP_ORIGINAL)
		return false;
#endif
	if (ctx->batch_count)
		return swapz_read_is_independent(ctx, bio);
	logical = (swapz_u32)(bio->bi_iter.bi_sector / SWAPZ_SECTORS);
	inflight_active = swapz_has_inflight(ctx);
	blocked = !READ_ONCE(ctx->accepting) || READ_ONCE(ctx->failed) ||
		ctx->authority.in_flight || ctx->authority.batch_replaying ||
		(ctx->authority.batch_pending && !inflight_active) ||
		(inflight_active &&
		 swapz_inflight_run_touches_logical(ctx, logical));
	return !blocked;
}

static bool swapz_parallel_read_extent_mapped(struct swapz_dm *ctx,
					      struct bio *bio,
					      swapz_u32 *start_block,
					      swapz_u8 *extent_blocks)
{
	swapz_u32 logical;
	const struct swapz_map *map;

	logical = (swapz_u32)(bio->bi_iter.bi_sector / SWAPZ_SECTORS);
	map = &ctx->maps[logical];
#if defined(SWAPZ_ROUND090_SELECTED_DM_COMPOSITION_TEST)
	if (map->state & SWAPZ_MAP_ORIGINAL)
		return false;
#endif
	if (!map->valid || map->raw ||
	    !swapz_map_extent_bounds_valid(ctx, map))
		return false;
	*start_block = map->start_block;
	*extent_blocks = map->extent_blocks;
	return true;
}

static bool swapz_parallel_read_extent(struct swapz_dm *ctx,
				       struct bio *bio,
				       swapz_u32 *start_block,
				       swapz_u8 *extent_blocks,
				       bool allow_raw)
{
	swapz_u32 logical;
	const struct swapz_map *map;

	if (bio_op(bio) != REQ_OP_READ ||
	    (bio->bi_opf & (REQ_PREFLUSH | REQ_FUA)))
		return false;
	logical = (swapz_u32)(bio->bi_iter.bi_sector / SWAPZ_SECTORS);
	map = &ctx->maps[logical];
	if (allow_raw && map->valid && map->raw) {
		if (map->extent_blocks != 1 ||
		    map->start_block >= ctx->physical_blocks)
			return false;
		*start_block = map->start_block;
		*extent_blocks = 1;
	} else if (!swapz_parallel_read_extent_mapped(ctx, bio, start_block,
						  extent_blocks)) {
		return false;
	}
	return swapz_read_can_parallel(ctx, bio);
}

/*
 * Find the longest physically adjacent sequence containing the FIFO-head
 * extent whose complete span fits the selected 2..8-block evidence cap.
 * The scratch remains sized for the hard eight-block/32KiB maximum. Exact
 * missing ranges are checked before FIFO ownership or cache copies.
 */
static unsigned int swapz_adjacent_extent_chain_candidate(
					struct swapz_dm *ctx,
					struct list_head *local,
					unsigned int prefix,
					swapz_u32 required_start,
					swapz_u32 *chain_starts,
					swapz_u8 *chain_extents,
					swapz_u16 *blocks_out)
{
	struct swapz_bio_ref *entry;
	swapz_u32 starts[SWAPZ_MAX_RECORDS];
	swapz_u8 extents[SWAPZ_MAX_RECORDS];
	swapz_u32 required_segment = required_start / SWAPZ_SEGMENT_BLOCKS;
	unsigned int seen = 0, unique = 0, best_index = 0;
	unsigned int best_extents = 0, index;
	swapz_u16 best_blocks = 0;

	if (!chain_starts || !chain_extents || !blocks_out)
		return 0;
	*blocks_out = 0;
	list_for_each_entry(entry, local, list) {
		swapz_u32 start;
		swapz_u8 blocks;
		unsigned int position;

		if (seen++ >= prefix)
			break;
		if (!swapz_parallel_read_extent_mapped(ctx, entry->bio, &start, &blocks))
			continue;
		if (start / SWAPZ_SEGMENT_BLOCKS != required_segment ||
		    start + SWAPZ_READ_COALESCE_MAX_BLOCKS <= required_start ||
		    required_start + SWAPZ_READ_COALESCE_MAX_BLOCKS <= start)
			continue;
		for (position = 0; position < unique; ++position) {
			if (starts[position] == start || starts[position] > start)
				break;
		}
		if (position < unique && starts[position] == start)
			continue;
		if (unique >= SWAPZ_MAX_RECORDS)
			break;
		for (index = unique; index > position; --index) {
			starts[index] = starts[index - 1U];
			extents[index] = extents[index - 1U];
		}
		starts[position] = start;
		extents[position] = blocks;
		unique++;
	}
	if (unique < 2U)
		return 0;
	for (index = 0; index < unique; ++index) {
		swapz_u32 next_start = starts[index];
		swapz_u32 segment = starts[index] / SWAPZ_SEGMENT_BLOCKS;
		swapz_u16 chain_blocks = 0;
		unsigned int chain_count = 0, next = index;
		bool contains_required = false;

		if (starts[index] > required_start)
			break;
		while (next < unique && starts[next] == next_start &&
		       starts[next] / SWAPZ_SEGMENT_BLOCKS == segment &&
		       chain_blocks + extents[next] <=
			SWAPZ_READ_COALESCE_MAX_BLOCKS) {
			if (starts[next] == required_start)
				contains_required = true;
			chain_blocks += extents[next];
			next_start += extents[next];
			chain_count++;
			next++;
		}
		if (contains_required &&
		    (chain_count > best_extents ||
		     (chain_count == best_extents && chain_blocks > best_blocks))) {
			best_index = index;
			best_extents = chain_count;
			best_blocks = chain_blocks;
		}
	}
	if (best_extents < 2U || best_extents > SWAPZ_PARALLEL_READ_SLOTS)
		return 0;
	for (index = 0; index < best_extents; ++index) {
		chain_starts[index] = starts[best_index + index];
		chain_extents[index] = extents[best_index + index];
	}
	*blocks_out = best_blocks;
	return best_extents;
}

/* Scan only the already-admitted independent READ prefix. ID63 consumes the
 * longest exact contiguous missing-range chain that includes the FIFO head.
 * Two through eight immutable extents may share one zero-padding lower read,
 * bounded by the existing eight-block/32KiB scratch. */
static bool swapz_try_concurrent_read_slots(struct swapz_dm *ctx,
					    struct list_head *local,
					    unsigned int remaining,
					    unsigned int *processed_out)
{
	struct swapz_bio_ref *entry;
	struct list_head *position;
	swapz_u32 starts[SWAPZ_PARALLEL_READ_SLOTS] = { 0 };
	swapz_u8 extents[SWAPZ_PARALLEL_READ_SLOTS] = { 0 };
	swapz_u8 first[SWAPZ_PARALLEL_READ_SLOTS] = { 0 };
	swapz_u8 blocks[SWAPZ_PARALLEL_READ_SLOTS] = { 0 };
	swapz_u32 skipped_writes[SWAPZ_MAX_RECORDS];
	unsigned int skipped_write_count = 0, scanned = 0;
	unsigned int slot_count = 0, selected = 0, output_pages = 0;
	unsigned int missing_slots = 0;
	unsigned int slot_index, index, completed = 0;
	bool retained_bypass, any_same_extent = false;
	u64 read_start_ns, read_end_ns;
	int batch_error = 0;

	/*
	 * Independent lower-READ fan-out is fixed-on production infrastructure.
	 * read_coalesce controls only adjacent exact-range merging, so the ID63
	 * control still varies one mechanism while this fallback remains common.
	 *
	 * A retained plain WRITE has only staged immutable RAM state and no
	 * ordering flag. Independent READs may pass such queued WRITEs exactly as
	 * they may bypass the already-staged retained window. Preserve same-page
	 * ordering by rejecting a READ that conflicts with any earlier skipped
	 * WRITE in this local FIFO prefix.
	 */
	if (!ctx->read_slots || !ctx->read_pages_store ||
	    remaining < 2U || list_empty(local) || list_is_singular(local))
		return false;

	entry = list_first_entry(local, struct swapz_bio_ref, list);
	if (bio_op(entry->bio) != REQ_OP_READ)
		return false;

	list_for_each(position, local) {
		struct bio *bio;
		swapz_u32 start_block, logical;
		swapz_u8 extent_blocks;
		unsigned int write_index;
		bool write_conflict = false;
		int found = -1;

		if (scanned >= remaining || scanned >= SWAPZ_MAX_RECORDS ||
		    selected >= remaining || selected >= SWAPZ_MAX_RECORDS)
			break;
		scanned++;
		entry = list_entry(position, struct swapz_bio_ref, list);
		bio = entry->bio;
		if (ctx->retain_ms &&
		    swapz_plain_retained_write(bio)) {
			if (skipped_write_count >= SWAPZ_MAX_RECORDS)
				break;
			skipped_writes[skipped_write_count++] =
				(swapz_u32)(bio->bi_iter.bi_sector / SWAPZ_SECTORS);
			continue;
		}
		if (!swapz_parallel_read_extent(ctx, bio, &start_block,
						&extent_blocks, true))
			break;
		logical = (swapz_u32)(bio->bi_iter.bi_sector / SWAPZ_SECTORS);
		for (write_index = 0; write_index < skipped_write_count;
		     ++write_index) {
			if (skipped_writes[write_index] == logical) {
				write_conflict = true;
				break;
			}
		}
		if (write_conflict)
			break;
		for (slot_index = 0; slot_index < slot_count; ++slot_index)
			if (starts[slot_index] == start_block &&
			    extents[slot_index] == extent_blocks) {
				found = (int)slot_index;
				break;
			}
		if (found < 0) {
			if (slot_count == SWAPZ_PARALLEL_READ_SLOTS)
				break;
			found = (int)slot_count++;
			starts[found] = start_block;
			extents[found] = extent_blocks;
			swapz_read_slot_prepare(&ctx->read_slots[found],
						start_block, extent_blocks);
			ctx->read_slots[found].raw = ctx->maps[logical].raw;
		}
		if (ctx->read_slots[found].bio_count == SWAPZ_MAX_RECORDS)
			break;
		ctx->read_slots[found].bios[ctx->read_slots[found].bio_count] = bio;
		ctx->read_slots[found].logical_pages[
			ctx->read_slots[found].bio_count++] = logical;
		selected++;
	}
	if (slot_count < 2U || selected < 2U)
		return false;

	for (slot_index = 0; slot_index < slot_count; ++slot_index) {
		struct swapz_read_slot *slot = &ctx->read_slots[slot_index];
		int error;

		if (output_pages + slot->bio_count > SWAPZ_MAX_RECORDS)
			return false;
		slot->read_pages = ctx->read_pages_store +
			(size_t)output_pages * SWAPZ_BLOCK_BYTES;
		output_pages += slot->bio_count;
		if (slot->raw) {
			/* RAW uses one dedicated block and has no reusable compressed-payload cache entry. */
			first[slot_index] = 0;
			blocks[slot_index] = 1;
		} else {
			error = swapz_engine_required_read_range_cached(
				&ctx->engine, slot->logical_pages, slot->bio_count,
				starts[slot_index], extents[slot_index],
				&first[slot_index], &blocks[slot_index]);
			if (error)
				return false;
		}
		if (blocks[slot_index])
			missing_slots++;
	}
	if (missing_slots < 2U)
		return false;

	for (slot_index = 0; slot_index < slot_count; ++slot_index) {
		struct swapz_read_slot *slot = &ctx->read_slots[slot_index];

		if (!slot->raw)
			swapz_engine_prime_read_slot(&ctx->engine, &slot->engine,
						     starts[slot_index], extents[slot_index]);
		for (index = 0; index < slot->bio_count; ++index) {
			entry = dm_per_bio_data(slot->bios[index], sizeof(*entry));
			list_del_init(&entry->list);
		}
		if (slot->bio_count > 1U)
			any_same_extent = true;
	}
	ctx->worker_has_immediate_followup = !list_empty(local);
	if (ctx->async_prepare)
		atomic_set(&ctx->preparation_tail_credit, 0);
	retained_bypass = ctx->batch_count && ctx->retain_ms;
	read_start_ns = ktime_get_ns();

	/* Submit every independent missing range before joining any slot. */
	for (slot_index = 0; slot_index < slot_count; ++slot_index) {
		int error;

		if (!blocks[slot_index])
			continue;
		error = swapz_submit_read_slot_range(
			&ctx->read_slots[slot_index], first[slot_index],
			blocks[slot_index]);
		if (error && !batch_error)
			batch_error = error;
		else if (!error)
			ctx->parallel_read_async_slots++;
	}
	for (slot_index = 0; slot_index < slot_count; ++slot_index) {
		struct swapz_read_slot *slot = &ctx->read_slots[slot_index];
		int error;

		if (!slot->lower_submitted)
			continue;
		error = swapz_finish_read_slot_range(slot);
		if (error && !batch_error)
			batch_error = error;
	}
	if (!batch_error)
		ctx->parallel_read_async_batches++;

	if (!batch_error)
		for (slot_index = 0; slot_index < slot_count; ++slot_index) {
			struct swapz_read_slot *slot = &ctx->read_slots[slot_index];

			slot->error = swapz_read_slot_run(slot);
			if (slot->error) {
				batch_error = slot->error;
				break;
			}
			for (index = 0; index < slot->bio_count; ++index) {
				batch_error = swapz_copy_bio_accounted(
					slot->bios[index],
					slot->read_pages +
						(size_t)index * SWAPZ_BLOCK_BYTES,
					true, &ctx->read_copy_wall_ns,
					&ctx->read_copy_bytes);
				if (batch_error)
					break;
			}
			if (batch_error)
				break;
			for (index = 0; index < slot->bio_count; ++index) {
				swapz_complete(slot->bios[index], 0);
				slot->bios[index] = NULL;
				completed++;
			}
			if (!slot->raw)
				swapz_engine_absorb_read_slot(&ctx->engine, &slot->engine);
		}
	read_end_ns = ktime_get_ns();

	for (slot_index = 0; slot_index < slot_count; ++slot_index)
		swapz_merge_read_slot(ctx, &ctx->read_slots[slot_index], false);
	ctx->parallel_read_pairs++;
	ctx->parallel_read_distinct_extent_pairs++;
	if (any_same_extent)
		ctx->parallel_read_same_extent_pairs++;
	*processed_out = selected;
	if (batch_error) {
		swapz_fail_at(ctx, batch_error, "read",
			      swapz_failure_category(batch_error),
			      "parallel-async-completion");
		ctx->next_window_close = SWAPZ_CLOSE_OTHER;
		if (ctx->batch_count)
			swapz_flush_window(ctx);
		for (slot_index = 0; slot_index < slot_count; ++slot_index) {
			struct swapz_read_slot *slot = &ctx->read_slots[slot_index];

			for (index = 0; index < slot->bio_count; ++index)
				if (slot->bios[index])
					swapz_complete(slot->bios[index], batch_error);
		}
		ctx->logical_read_bytes += (u64)completed * SWAPZ_BLOCK_BYTES;
		atomic_set(&ctx->preparation_tail_credit, 0);
		return true;
	}

	/* Skipped FIFO WRITEs are accepted follower evidence, not a staged
	 * window for lower READ-bypass accounting. Observe successful reads only. */
	if (ctx->retain_ms &&
	    (ctx->batch_count || skipped_write_count ||
	     ctx->retained_chain_completed))
		ctx->retained_wave_read_seen = true;
	/* Completed independent READs may follow an already-staged tail. */
	swapz_note_post_pack_read_boundary(ctx);
	ctx->logical_read_bytes += (u64)selected * SWAPZ_BLOCK_BYTES;
	swapz_refresh_accepted_followup(ctx);
	if (retained_bypass) {
		u64 elapsed = read_end_ns > read_start_ns ?
			read_end_ns - read_start_ns : 0;
		unsigned int bypasses =
			(unsigned int)ctx->retained_window_read_bypasses + selected;

		ctx->retained_read_bypasses += selected;
		swapz_note_single_tail_read_bypass(ctx);
		ctx->retained_window_read_bypasses = (swapz_u8)min_t(
			unsigned int, bypasses, SWAPZ_MAX_RECORDS);
		if (ctx->window_first_ns && elapsed) {
			if (ctx->window_first_ns <= read_start_ns)
				ctx->window_first_ns += elapsed;
			else
				ctx->window_first_ns = read_end_ns;
		}
	}
	atomic_set(&ctx->preparation_tail_credit, 0);
	if (retained_bypass && !ctx->worker_has_immediate_followup &&
	    swapz_retention_expired(ctx)) {
		ctx->next_window_close = SWAPZ_CLOSE_DEADLINE;
		ctx->deadline_after_read++;
		swapz_flush_window(ctx);
	}
	return true;
}

static bool swapz_try_parallel_read_batch(struct swapz_dm *ctx,
					  struct list_head *local,
					  unsigned int remaining,
					  unsigned int *processed_out)
{
	struct swapz_engine *chain_engines[SWAPZ_PARALLEL_READ_SLOTS];
	struct swapz_bio_ref *entry;
	swapz_u32 chain_starts[SWAPZ_PARALLEL_READ_SLOTS];
	swapz_u32 execute_starts[SWAPZ_PARALLEL_READ_SLOTS];
	swapz_u32 start0, start, head_logical;
	swapz_u8 chain_extents[SWAPZ_PARALLEL_READ_SLOTS];
	swapz_u8 request_first[SWAPZ_PARALLEL_READ_SLOTS] = { 0 };
	swapz_u8 request_blocks[SWAPZ_PARALLEL_READ_SLOTS] = { 0 };
	swapz_u8 execute_extents[SWAPZ_PARALLEL_READ_SLOTS];
	swapz_u8 execute_first[SWAPZ_PARALLEL_READ_SLOTS];
	swapz_u8 execute_blocks[SWAPZ_PARALLEL_READ_SLOTS];
	int range_errors[SWAPZ_PARALLEL_READ_SLOTS] = { 0 };
	swapz_u8 blocks0, blocks, head_first = 0, head_blocks = 0;
	unsigned int prefix = 0, covered_prefix = 0, seen = 0, index, slot_index;
	unsigned int chain_count, head_index = SWAPZ_PARALLEL_READ_SLOTS;
	unsigned int chain_first, chain_last, execute_count, selected = 0;
	unsigned int output_pages = 0;
	swapz_u16 candidate_blocks = 0, full_span_blocks = 0;
	swapz_u16 combined_blocks;
	swapz_u32 combined_start, combined_end;
	bool retained_bypass, any_same_extent = false;
	u64 read_start_ns, read_end_ns;
	int batch_error = 0, head_range_error;

	*processed_out = 0;
	/*
	 * The disabled arm is the performance control: it must not execute any
	 * ID63 cache probe, candidate scan, private-slot preparation or counters.
	 */
	if (!ctx->read_grouping_enabled || !ctx->read_coalescing_enabled ||
	    !ctx->read_slots || !ctx->read_pages_store ||
	    remaining < 2U || list_empty(local) || list_is_singular(local))
		return false;
	entry = list_first_entry(local, struct swapz_bio_ref, list);
	if (!swapz_parallel_read_extent(ctx, entry->bio, &start0, &blocks0,
					 false))
		return false;
	/*
	 * If the FIFO head's exact extent range is already resident, no lower
	 * merge is possible for that BIO. Avoid rebuilding the same 64-BIO chain
	 * for each cached sibling in a multi-record extent.
	 */
	head_logical =
		(swapz_u32)(entry->bio->bi_iter.bi_sector / SWAPZ_SECTORS);
	head_range_error = swapz_engine_required_read_range_cached(
		&ctx->engine, &head_logical, 1U, start0, blocks0,
		&head_first, &head_blocks);
	if (!head_range_error && !head_blocks) {
		ctx->parallel_read_coalesce_skip_cached++;
		return false;
	}
	list_for_each_entry(entry, local, list) {
		if (prefix >= remaining ||
		    (prefix && !swapz_read_can_parallel(ctx, entry->bio)))
			break;
		prefix++;
	}
	if (prefix < 2U)
		return false;

	chain_count = swapz_adjacent_extent_chain_candidate(
		ctx, local, prefix, start0, chain_starts, chain_extents,
		&candidate_blocks);
	if (chain_count >= 3U) {
		ctx->parallel_read_adjacent_chain_3plus++;
		if (chain_count > ctx->parallel_read_adjacent_chain_extent_max)
			ctx->parallel_read_adjacent_chain_extent_max = chain_count;
		if (candidate_blocks > ctx->parallel_read_adjacent_chain_blocks_max)
			ctx->parallel_read_adjacent_chain_blocks_max = candidate_blocks;
	}
	if (chain_count < 2U)
		return false;

	for (slot_index = 0; slot_index < chain_count; ++slot_index) {
		struct swapz_read_slot *slot = &ctx->read_slots[slot_index];

		swapz_read_slot_prepare(slot, chain_starts[slot_index],
					chain_extents[slot_index]);
		if (chain_starts[slot_index] == start0)
			head_index = slot_index;
	}
	if (head_index >= chain_count)
		return false;

	list_for_each_entry(entry, local, list) {
		if (seen++ >= prefix)
			break;
		if (!swapz_parallel_read_extent_mapped(ctx, entry->bio, &start, &blocks))
			continue;
		for (slot_index = 0; slot_index < chain_count; ++slot_index)
			if (chain_starts[slot_index] == start &&
			    chain_extents[slot_index] == blocks)
				break;
		if (slot_index == chain_count)
			continue;
		covered_prefix++;
		if (ctx->read_slots[slot_index].bio_count >= SWAPZ_MAX_RECORDS)
			return false;
		ctx->read_slots[slot_index].bios[
			ctx->read_slots[slot_index].bio_count] = entry->bio;
		ctx->read_slots[slot_index].logical_pages[
			ctx->read_slots[slot_index].bio_count++] =
			(swapz_u32)(entry->bio->bi_iter.bi_sector / SWAPZ_SECTORS);
	}
	/*
	 * Do not synchronously coalesce a small adjacent subset while unrelated
	 * independent READs from the same admitted prefix wait unsubmitted. When
	 * the chain does not cover the whole parallel prefix, fall back to the
	 * asynchronous private-slot path so device queue parallelism wins. A chain
	 * reaching the maximum coalesced block cap is already full.
	 */
	if (covered_prefix != prefix &&
	    chain_count < SWAPZ_PARALLEL_READ_SLOTS &&
	    candidate_blocks < SWAPZ_READ_COALESCE_MAX_BLOCKS)
		return false;

	for (slot_index = 0; slot_index < chain_count; ++slot_index) {
		struct swapz_read_slot *slot = &ctx->read_slots[slot_index];

		if (!slot->bio_count)
			return false;
		range_errors[slot_index] = swapz_engine_required_read_range_cached(
			&ctx->engine, slot->logical_pages, slot->bio_count,
			chain_starts[slot_index], chain_extents[slot_index],
			&request_first[slot_index], &request_blocks[slot_index]);
	}

	if (range_errors[head_index] || !request_blocks[head_index])
		goto rejected_chain;
	chain_first = head_index;
	chain_last = head_index;
	combined_start = chain_starts[head_index] + request_first[head_index];
	combined_end = combined_start + request_blocks[head_index];
	combined_blocks = request_blocks[head_index];
	while (chain_first > 0U) {
		unsigned int previous = chain_first - 1U;
		swapz_u32 physical;

		if (range_errors[previous] || !request_blocks[previous])
			break;
		physical = chain_starts[previous] + request_first[previous];
		if (physical + request_blocks[previous] != combined_start ||
		    combined_blocks + request_blocks[previous] >
				SWAPZ_READ_COALESCE_MAX_BLOCKS)
			break;
		combined_start = physical;
		combined_blocks += request_blocks[previous];
		chain_first = previous;
	}
	while (chain_last + 1U < chain_count) {
		unsigned int next = chain_last + 1U;
		swapz_u32 physical;

		if (range_errors[next] || !request_blocks[next])
			break;
		physical = chain_starts[next] + request_first[next];
		if (physical != combined_end ||
		    combined_blocks + request_blocks[next] >
				SWAPZ_READ_COALESCE_MAX_BLOCKS)
			break;
		combined_end += request_blocks[next];
		combined_blocks += request_blocks[next];
		chain_last = next;
	}
	if (chain_last == chain_first)
		goto rejected_chain;

	execute_count = chain_last - chain_first + 1U;
	/*
	 * If cache residency or a gap shrinks the merged span below the candidate
	 * fan-out batch, let the asynchronous path submit all independent missing
	 * ranges together instead of blocking them behind a partial sync merge.
	 * A merged span retaining at least two adjacent extents remains eligible.
	 */
	if (execute_count != chain_count) {
		if (execute_count < 2U)
			return false;
	}
	for (slot_index = chain_first; slot_index <= chain_last; ++slot_index) {
		struct swapz_read_slot *slot = &ctx->read_slots[slot_index];
		unsigned int execute_index = slot_index - chain_first;

		if (output_pages + slot->bio_count > SWAPZ_MAX_RECORDS)
			return false;
		slot->read_pages = ctx->read_pages_store +
			(size_t)output_pages * SWAPZ_BLOCK_BYTES;
		output_pages += slot->bio_count;
		chain_engines[execute_index] = &slot->engine;
		execute_starts[execute_index] = chain_starts[slot_index];
		execute_extents[execute_index] = chain_extents[slot_index];
		execute_first[execute_index] = request_first[slot_index];
		execute_blocks[execute_index] = request_blocks[slot_index];
		full_span_blocks += chain_extents[slot_index];
		swapz_engine_prime_read_slot(&ctx->engine, &slot->engine,
					     chain_starts[slot_index],
					     chain_extents[slot_index]);
	}
	for (slot_index = chain_first; slot_index <= chain_last; ++slot_index) {
		struct swapz_read_slot *slot = &ctx->read_slots[slot_index];

		for (index = 0; index < slot->bio_count; ++index) {
			entry = dm_per_bio_data(slot->bios[index], sizeof(*entry));
			list_del_init(&entry->list);
		}
		selected += slot->bio_count;
		if (slot->bio_count > 1U)
			any_same_extent = true;
	}
	ctx->parallel_read_distinct_extent_pairs++;
	ctx->parallel_read_adjacent_extent_pairs++;
	ctx->parallel_read_adjacent_extent_blocks += full_span_blocks;
	ctx->worker_has_immediate_followup = !list_empty(local);
	if (ctx->async_prepare)
		atomic_set(&ctx->preparation_tail_credit, 0);

	retained_bypass = ctx->batch_count && ctx->retain_ms;
	read_start_ns = ktime_get_ns();
	batch_error = swapz_engine_coalesce_read_chain(
		chain_engines, execute_starts, execute_extents, execute_first,
		execute_blocks, (swapz_u8)execute_count,
		ctx->read_coalesce_scratch, SWAPZ_READ_COALESCE_MAX_BLOCKS);
	if (!batch_error) {
		ctx->parallel_read_coalesced_pairs++;
		ctx->parallel_read_coalesced_reqs_saved += execute_count - 1U;
		ctx->parallel_read_coalesced_blocks += combined_blocks;
		ctx->parallel_read_coalesce_extra_blocks += 0;
		for (slot_index = chain_first; slot_index <= chain_last; ++slot_index) {
			struct swapz_read_slot *slot = &ctx->read_slots[slot_index];

			slot->error = swapz_read_slot_run(slot);
			if (slot->error) {
				batch_error = slot->error;
				break;
			}
			for (index = 0; index < slot->bio_count; ++index) {
				batch_error = swapz_copy_bio_accounted(
					slot->bios[index],
					slot->read_pages +
						(size_t)index * SWAPZ_BLOCK_BYTES,
					true, &ctx->read_copy_wall_ns,
					&ctx->read_copy_bytes);
				if (batch_error)
					break;
			}
			if (batch_error)
				break;
			for (index = 0; index < slot->bio_count; ++index) {
				swapz_complete(slot->bios[index], 0);
				slot->bios[index] = NULL;
			}
			swapz_engine_absorb_read_slot(&ctx->engine, &slot->engine);
		}
	}
	read_end_ns = ktime_get_ns();

	for (slot_index = chain_first; slot_index <= chain_last; ++slot_index)
		swapz_merge_read_slot(ctx, &ctx->read_slots[slot_index], false);
	ctx->parallel_read_pairs++;
	if (any_same_extent)
		ctx->parallel_read_same_extent_pairs++;
	*processed_out = selected;
	if (batch_error) {
		swapz_fail_at(ctx, batch_error, "read",
			      swapz_failure_category(batch_error),
			      "coalesced-read");
		ctx->next_window_close = SWAPZ_CLOSE_OTHER;
		if (ctx->batch_count)
			swapz_flush_window(ctx);
		for (slot_index = chain_first; slot_index <= chain_last; ++slot_index) {
			struct swapz_read_slot *slot = &ctx->read_slots[slot_index];

			for (index = 0; index < slot->bio_count; ++index)
				if (slot->bios[index])
					swapz_complete(slot->bios[index], batch_error);
		}
		atomic_set(&ctx->preparation_tail_credit, 0);
		return true;
	}

	/* Only a successful READ in a staged/continuing WRITE chain may
	 * certify later accepted followers; READ errors cannot create proof. */
	if (ctx->retain_ms &&
	    (ctx->batch_count || ctx->retained_chain_completed))
		ctx->retained_wave_read_seen = true;
	/* Completed independent READs may follow an already-staged tail. */
	swapz_note_post_pack_read_boundary(ctx);
	ctx->logical_read_bytes += (u64)selected * SWAPZ_BLOCK_BYTES;
	swapz_refresh_accepted_followup(ctx);
	if (retained_bypass) {
		u64 elapsed = read_end_ns > read_start_ns ?
			read_end_ns - read_start_ns : 0;
		unsigned int bypasses =
			(unsigned int)ctx->retained_window_read_bypasses + selected;

		ctx->retained_read_bypasses += selected;
		swapz_note_single_tail_read_bypass(ctx);
		ctx->retained_window_read_bypasses = (swapz_u8)min_t(
			unsigned int, bypasses, SWAPZ_MAX_RECORDS);
		if (ctx->window_first_ns && elapsed) {
			if (ctx->window_first_ns <= read_start_ns)
				ctx->window_first_ns += elapsed;
			else
				ctx->window_first_ns = read_end_ns;
		}
	}
	atomic_set(&ctx->preparation_tail_credit, 0);
	if (retained_bypass && !ctx->worker_has_immediate_followup &&
	    swapz_retention_expired(ctx)) {
		ctx->next_window_close = SWAPZ_CLOSE_DEADLINE;
		ctx->deadline_after_read++;
		swapz_flush_window(ctx);
	}
	return true;

rejected_chain:
	for (slot_index = 0; slot_index < chain_count; ++slot_index)
		if (!range_errors[slot_index] && !request_blocks[slot_index]) {
			ctx->parallel_read_coalesce_skip_cached++;
			return false;
		}
	for (slot_index = 0; slot_index < chain_count; ++slot_index)
		if (range_errors[slot_index] == -EOPNOTSUPP) {
			ctx->parallel_read_coalesce_skip_noncontig_slot++;
			return false;
		}
	for (slot_index = 0; slot_index < chain_count; ++slot_index)
		if (range_errors[slot_index]) {
			ctx->parallel_read_coalesce_skip_other++;
			return false;
		}
	ctx->parallel_read_coalesce_skip_gap++;
	return false;
}

#if defined(SWAPZ_ROUND090_SELECTED_DM_COMPOSITION_TEST)
/* ROUND091_TRANSACTION_BEGIN */
/* Sole sleepable owner, with all unrelated windows drained. Reserve performs
 * no lower I/O. The callback only takes queue_lock, revalidates and attempts
 * the broker trylock once; no owner handoff or other authority mutation.
 * False means ordinary fallback with no active reservation; true means this
 * descriptor must terminate here, even when commit/cancellation failed.
 */
#if defined(SWAPZ_ROUND098_SCOPED_TARGET_TEST)
__maybe_unused
#endif
static bool swapz_round091_reserve_claim_commit(
		struct swapz_shared_storage *storage,
		const struct swapz_authority_import_spec *spec,
		const struct swapz_original_extent_input *input,
		int (*try_claim)(void *, swapz_u32), void *context, int *error)
{
	swapz_u32 credit = 0;

	*error = swapz_shared_storage_reserve(storage, spec, input, &credit);
	if (*error)
		return *error == -EUCLEAN || *error == -EIO;
	if (try_claim(context, credit)) {
		*error = swapz_shared_storage_cancel_reserved(storage, credit);
		return *error != 0;
	}
	/* Claim succeeded: commit consumes the exact reserved token once.
	 * Lower error/short completion/flush failure can never fall back.
	 */
	*error = swapz_shared_storage_commit_reserved(storage, credit);
	return true;
}
/* ROUND091_TRANSACTION_END */

/* Frozen R091 broker now permits same-descriptor ordered-head claim, and
 * cancellation restores a verified never-issued active tail without sequence
 * rewind. The MM provider still cannot publish a trustworthy ordered generation.
 * Never enable by changing just this boolean: real module/core lifetime,
 * route generation publication and storage/decoder setup/teardown are absent.
 */
#if defined(SWAPZ_ROUND098_SCOPED_TARGET_TEST)
__maybe_unused
#endif
static bool swapz_round091_ordered_claim_permitted(void)
{
	return false;
}

/* ROUND098_SCOPE_BEGIN */
#if defined(SWAPZ_ROUND098_SCOPED_TARGET_TEST)
/* Only a target-local route availability hint: MM independently validates
 * actual area/type/codec and retains the scope capability. No fabricated
 * area/type at provider lookup; no observation flag grants admission.
 */
static bool swapz_scope_route_ready_locked(const struct swapz_dm *ctx,
		struct block_device *bdev, sector_t sector)
{
	const struct swapz_mm_trial_scope *scope = &ctx->original_scope;
	const struct swapz_round089_route *route = &ctx->original_route;

	lockdep_assert_held(&ctx->queue_lock);
	return ctx->original_trial && ctx->accepting && !ctx->failed &&
	       ctx->original_storage_ready && ctx->original_cap.broker &&
	       scope->identity && scope->bdev == bdev && scope->broker == ctx->original_cap.broker &&
	       scope->session == ctx->original_cap.session &&
	       scope->table_epoch == ctx->original_cap.epoch &&
	       route->registration_epoch && scope->session == route->broker_session &&
	       scope->table_epoch == route->table_epoch &&
	       scope->target_epoch == route->target_epoch &&
	       sector >= scope->first_sector && !(sector % SWAPZ_SECTORS) &&
	       scope->sector_count >= SWAPZ_SECTORS &&
	       sector - scope->first_sector <= scope->sector_count - SWAPZ_SECTORS;
}

static bool swapz_scope_key_matches_locked(const struct swapz_dm *ctx,
		struct block_device *bdev, sector_t sector,
		const struct swapz_ticket_key *key, u64 identity)
{
	const struct swapz_mm_trial_scope *scope = &ctx->original_scope;
	const struct swapz_mm_route route = {
		.broker = ctx->original_cap.broker,
		.target_session = key->target_session, .table_epoch = key->table_epoch,
		.target_epoch = key->target_epoch, .logical_page = key->logical_page,
		.dm_generation = key->dm_generation,
	};

	if (
#if defined(SWAPZ_ROUND102_CONTROLLER_TEST)
	    ctx->original_scope_capture_stopped ||
#endif
	    !swapz_scope_route_ready_locked(ctx, bdev, sector) ||
	    !identity || identity != scope->identity ||
	    key->target_session != scope->session || key->table_epoch != scope->table_epoch ||
	    key->target_epoch != scope->target_epoch || key->area_epoch != scope->area_epoch ||
	    key->swap_type != scope->swap_type || key->logical_page != sector / SWAPZ_SECTORS ||
	    !key->dm_generation || key->dm_generation > U32_MAX || !key->store_sequence ||
	    !key->length || key->length > SWAPZ_MAX_COMPRESSED ||
	    key->decoded_length != SWAPZ_BLOCK_BYTES || key->representation != SWAPZ_TICKET_ORIGINAL ||
	    (key->codec != SWAPZ_TICKET_LZ4 && key->codec != SWAPZ_TICKET_LZO1X) ||
	    key->version != 1 || key->dictionary)
		return false;
	return swapz_mm_trial_scope_matches_route(bdev, sector, key->area_epoch,
		key->swap_type, key->codec, key->length, &route);
}

/* Private source-only control boundary, no message/sysfs/module parameter or
 * unrestricted export. Caller must be the independently approved controller
 * holding target lifecycle and retained scope bdev/cap through revoke+grace.
 * R098 intentionally installs no native caller. MM scope must already be
 * published and queryable. One hint per fresh session; no re-arm on revoke.
 */
static __maybe_unused int swapz_scope_install_locked(struct swapz_dm *ctx,
		const struct swapz_mm_trial_scope *scope
#if defined(SWAPZ_ROUND102_CONTROLLER_TEST)
		, struct file *mapper_file
#if defined(SWAPZ_ROUND104_INTEGRATION_TEST)
		, u64 registration_epoch
#endif
#endif
		)
{
	struct swapz_mm_route route;
	u64 generation;
	int error = -ESTALE;

	lockdep_assert_held(&ctx->queue_lock);
	if (!scope || !scope->identity || !scope->bdev || !scope->area_epoch ||
	    scope->swap_type >= MAX_SWAPFILES || !scope->first_sector ||
	    scope->first_sector % SWAPZ_SECTORS || !scope->sector_count ||
	    scope->sector_count % SWAPZ_SECTORS ||
	    scope->first_sector > (sector_t)-1 - scope->sector_count ||
	    (scope->first_sector + scope->sector_count) / SWAPZ_SECTORS >
		SWAPZ_ROUND094_GENERATION_PAGES + 1U ||
	    (scope->first_sector + scope->sector_count) / SWAPZ_SECTORS > ctx->logical_pages)
		return -EINVAL;
	if (!ctx->original_trial || !ctx->accepting || ctx->failed ||
	    !ctx->original_storage_ready || !ctx->original_cap.broker ||
#if defined(SWAPZ_ROUND102_CONTROLLER_TEST)
	    ctx->original_retained_scope.identity || ctx->original_scope_file ||
	    ctx->original_scope_capture_stopped || !mapper_file ||
#if defined(SWAPZ_ROUND104_INTEGRATION_TEST)
	    registration_epoch != ctx->original_route.registration_epoch ||
#endif
#endif
	    ctx->original_scope.identity || scope->session <= ctx->original_scope_used_session ||
	    scope->broker != ctx->original_cap.broker ||
	    scope->session != ctx->original_cap.session || scope->table_epoch != ctx->original_cap.epoch ||
	    scope->session != ctx->original_route.broker_session ||
	    scope->table_epoch != ctx->original_route.table_epoch ||
	    scope->target_epoch != ctx->original_route.target_epoch ||
	    !ctx->original_route.registration_epoch ||
	    ctx->original_snapshot_epoch != ctx->original_route.registration_epoch)
		return error;
	generation = (u64)ctx->original_generations[scope->first_sector / SWAPZ_SECTORS - 1U] + 1U;
	if (generation > U32_MAX)
		return -EOVERFLOW;
	route = (struct swapz_mm_route){
		.broker = scope->broker, .target_session = scope->session,
		.table_epoch = scope->table_epoch, .target_epoch = scope->target_epoch,
		.logical_page = scope->first_sector / SWAPZ_SECTORS, .dm_generation = generation,
	};
	/* Query tests route and range for one supported geometry only; actual
	 * candidate codec/length/area are independently checked at accept/claim.
	 */
	rcu_read_lock();
	if (dm_swapz_round090_route_live(ctx->target, scope->bdev, scope->first_sector) &&
#if defined(SWAPZ_ROUND104_INTEGRATION_TEST)
	    swapz_mm_trial_scope_matches_exact(scope, mapper_file) &&
#endif
	    swapz_mm_trial_scope_matches_route(scope->bdev, scope->first_sector,
		scope->area_epoch, scope->swap_type, SWAPZ_TICKET_LZ4, 1U, &route))
		error = 0;
	rcu_read_unlock();
	if (!error) {
		ctx->original_scope = *scope;
		ctx->original_scope_used_session = scope->session;
#if defined(SWAPZ_ROUND102_CONTROLLER_TEST)
		ctx->original_retained_scope = (struct swapz_trial_retained_scope){
			.identity = scope->identity, .session = scope->session,
			.epoch = scope->table_epoch, .target_epoch = scope->target_epoch,
			.registration_epoch = ctx->original_route.registration_epoch,
		};
		ctx->original_scope_file = mapper_file; /* transferred counted ref */
#if defined(SWAPZ_ROUND104_INTEGRATION_TEST)
		ctx->original_scope_first_logical = (u32)(scope->first_sector / SWAPZ_SECTORS);
		ctx->original_scope_page_count = (u32)(scope->sector_count / SWAPZ_SECTORS);
#endif
#endif
	}
	return error;
}
#if defined(SWAPZ_ROUND102_CONTROLLER_TEST)
/* Cold target-local transaction for an independently admitted caller holding
 * the live table/target lifecycle and an opened mapper. MM publication is
 * independently checked by install_locked; the caller must already own it.
 * No caller is wired until external admission and terminal join exist.
 * A failed target install releases only this attempt's file reference, not
 * the caller's independently published MM scope. No sleeping under queue_lock. */
static __used noinline int swapz_scope_install(struct swapz_dm *ctx,
		const struct swapz_mm_trial_scope *scope, struct file *mapper_file
#if defined(SWAPZ_ROUND104_INTEGRATION_TEST)
		, u64 registration_epoch
#endif
		)
{
	unsigned long flags;
	int error;

	if (!ctx || !scope || !mapper_file || !scope->bdev ||
	    !S_ISBLK(file_inode(mapper_file)->i_mode) ||
	    file_bdev(mapper_file) != scope->bdev || bdev_is_partition(scope->bdev) ||
	    !scope->sector_count || scope->first_sector > bdev_nr_sectors(scope->bdev) ||
	    scope->sector_count > bdev_nr_sectors(scope->bdev) - scope->first_sector)
		return -EINVAL;
	get_file(mapper_file);
	spin_lock_irqsave(&ctx->queue_lock, flags);
	error = swapz_scope_install_locked(ctx, scope, mapper_file
#if defined(SWAPZ_ROUND104_INTEGRATION_TEST)
			, registration_epoch
#endif
			);
	spin_unlock_irqrestore(&ctx->queue_lock, flags);
	if (error)
		fput(mapper_file);
	return error;
}
#if defined(SWAPZ_ROUND104_INTEGRATION_TEST)
/* Module-lifetime rendezvous callbacks; the caller independently holds the
 * live target/table and lifecycle through return. No retained target pointer,
 * user entry, or authorization follows from registering the callbacks.
 */
static struct target_type swapz_target;

/* Cold pre-install query, independent of provider lookup (which requires
 * an installed MM scope). Caller owns live table/mapper and lifecycle;
 * registry pins this module. Queue lock snapshots the existing route/cap
 * together; RCU validates the actual live DM mapping, not a caller hint.
 * No capability is acquired or returned. */
static int swapz_scope_query_controller(void *context, struct file *mapper_file,
		const struct swapz_ticket_broker *expected_broker,
		sector_t first_sector, sector_t sector_count,
		struct swapz_trial_target_preflight *result)
{
	struct dm_target *ti = context;
	struct swapz_dm *ctx;
	struct block_device *bdev;
	const struct swapz_round089_route *route;
	sector_t end_sector, sector;
	unsigned long flags;
	int error = -ESTALE;

	if (!result)
		return -EINVAL;
	*result = (struct swapz_trial_target_preflight){};
	if (!ti || ti->type != &swapz_target || !ti->private || !mapper_file ||
	    !S_ISBLK(file_inode(mapper_file)->i_mode))
		return -EINVAL;
	bdev = file_bdev(mapper_file);
	if (!bdev || bdev_is_partition(bdev) ||
	    !first_sector || first_sector % SWAPZ_SECTORS ||
	    !sector_count || sector_count % SWAPZ_SECTORS ||
	    first_sector > (sector_t)-1 - sector_count)
		return -EINVAL;
	end_sector = first_sector + sector_count;
	ctx = ti->private;
	if (end_sector > bdev_nr_sectors(bdev) ||
	    end_sector / SWAPZ_SECTORS > ctx->logical_pages ||
	    end_sector / SWAPZ_SECTORS > SWAPZ_ROUND094_GENERATION_PAGES + 1U)
		return -ERANGE;

	spin_lock_irqsave(&ctx->queue_lock, flags);
	route = &ctx->original_route;
	if (ctx->target != ti || !ctx->original_trial || !ctx->accepting ||
	    ctx->failed || !ctx->original_listed || !ctx->original_storage_ready ||
	    !ctx->original_storage || !ctx->original_cap.broker ||
	    (expected_broker && expected_broker != ctx->original_cap.broker) ||
	    ctx->original_scope.identity || ctx->original_retained_scope.identity ||
	    ctx->original_scope_file || ctx->original_scope_capture_stopped ||
	    !ctx->original_cap.session || !ctx->original_cap.epoch ||
	    ctx->original_cap.session <= ctx->original_scope_used_session ||
	    ctx->original_cap.session != ctx->original_owner_session ||
	    ctx->original_cap.epoch != ctx->original_owner_epoch ||
	    ctx->original_cap.session != route->broker_session ||
	    ctx->original_cap.epoch != route->table_epoch ||
	    !route->target_epoch || !route->registration_epoch ||
	    route->registration_epoch != ctx->original_snapshot_epoch)
		goto unlock;
	/* Bounded to the frozen trial's sixteen pages. No provider lookup,
	 * scope publication, reference acquisition or I/O on this path. */
	rcu_read_lock();
	for (sector = first_sector; sector < end_sector; sector += SWAPZ_SECTORS)
		if (!dm_swapz_round090_route_live(ti, bdev, sector))
			break;
	rcu_read_unlock();
	if (sector != end_sector)
		goto unlock;
	*result = (struct swapz_trial_target_preflight){
		.session = route->broker_session, .table_epoch = route->table_epoch,
		.target_epoch = route->target_epoch,
		.registration_epoch = route->registration_epoch,
		.first_sector = first_sector, .sector_count = sector_count,
	};
	error = 0;
unlock:
	spin_unlock_irqrestore(&ctx->queue_lock, flags);
	return error;
}

static int swapz_scope_validate_controller(void *context,
		const struct swapz_mm_trial_scope *scope, struct file *mapper_file,
		u64 registration_epoch)
{
	struct dm_target *ti = context;
	struct swapz_dm *ctx;
	unsigned long flags;
	int error = -ESTALE;

	if (!ti || ti->type != &swapz_target || !ti->private || !scope ||
	    !mapper_file || !scope->bdev || !scope->identity ||
	    !S_ISBLK(file_inode(mapper_file)->i_mode) ||
	    file_bdev(mapper_file) != scope->bdev || bdev_is_partition(scope->bdev))
		return -EINVAL;
	ctx = ti->private;
	spin_lock_irqsave(&ctx->queue_lock, flags);
	if (ctx->original_trial && ctx->accepting && !ctx->failed &&
	    ctx->original_storage_ready && ctx->original_cap.broker &&
	    !ctx->original_scope.identity && !ctx->original_retained_scope.identity &&
	    !ctx->original_scope_file && !ctx->original_scope_capture_stopped &&
	    scope->session > ctx->original_scope_used_session &&
	    scope->broker == ctx->original_cap.broker &&
	    scope->session == ctx->original_cap.session &&
	    scope->table_epoch == ctx->original_cap.epoch &&
	    scope->session == ctx->original_route.broker_session &&
	    scope->table_epoch == ctx->original_route.table_epoch &&
	    scope->target_epoch == ctx->original_route.target_epoch &&
	    registration_epoch && registration_epoch == ctx->original_route.registration_epoch &&
	    registration_epoch == ctx->original_snapshot_epoch &&
	    scope->first_sector && !(scope->first_sector % SWAPZ_SECTORS) &&
	    scope->sector_count && !(scope->sector_count % SWAPZ_SECTORS) &&
	    scope->first_sector <= (sector_t)-1 - scope->sector_count &&
	    (scope->first_sector + scope->sector_count) / SWAPZ_SECTORS <= ctx->logical_pages &&
	    (scope->first_sector + scope->sector_count) / SWAPZ_SECTORS <=
		SWAPZ_ROUND094_GENERATION_PAGES + 1U) {
		rcu_read_lock();
		if (dm_swapz_round090_route_live(ti, scope->bdev, scope->first_sector))
			error = 0;
		rcu_read_unlock();
	}
	spin_unlock_irqrestore(&ctx->queue_lock, flags);
	/* This local preflight is not authority. The controller validates the
	 * real swap area and installation rechecks actual MM publication. */
	return error;
}

static __used noinline int swapz_scope_install_controller(void *context,
		const struct swapz_mm_trial_scope *scope, struct file *mapper_file,
		u64 registration_epoch)
{
	struct dm_target *ti = context;

	if (!ti || ti->type != &swapz_target || !ti->private)
		return -ESTALE;
	return swapz_scope_install(ti->private, scope, mapper_file, registration_epoch);
}
#endif
#endif
#endif
/* ROUND098_SCOPE_END */

struct swapz_round091_claim_context {
	struct swapz_dm *ctx;
	struct swapz_bio_ref *entry;
};

static int swapz_round091_claim_reserved(void *opaque, swapz_u32 credit)
{
	struct swapz_round091_claim_context *claim_context = opaque;
	struct swapz_dm *ctx = claim_context->ctx;
	struct swapz_bio_ref *entry = claim_context->entry;
	const struct swapz_ticket_key *key = &entry->original_view.key;
	const struct swapz_round089_route *route = &ctx->original_route;
	unsigned long flags;
	int error = -ESTALE;
	bool selected;

	lockdep_assert_held(&ctx->ordered_owner);
	spin_lock_irqsave(&ctx->queue_lock, flags);
	if (!ctx->accepting || ctx->failed || entry->original_claimed ||
	    !entry->original_candidate.broker ||
	    !list_empty(&entry->list) || !list_empty(&entry->preparation_list) ||
	    entry->prepared_page ||
	    atomic_read(&entry->preparation_submitter_active) ||
	    (ctx->async_prepare && !entry->preparation_inline) ||
	    !route->registration_epoch ||
	    entry->original_registration_epoch != route->registration_epoch ||
	    entry->original_candidate.broker != ctx->original_cap.broker ||
	    entry->original_candidate.session != route->broker_session ||
	    ctx->original_cap.session != route->broker_session ||
	    ctx->original_cap.epoch != route->table_epoch ||
	    key->target_session != route->broker_session ||
	    key->table_epoch != route->table_epoch ||
	    key->target_epoch != route->target_epoch ||
	    key->logical_page >= ctx->logical_pages ||
	    key->logical_page != entry->bio->bi_iter.bi_sector / SWAPZ_SECTORS ||
	    ctx->maps[key->logical_page].generation == U32_MAX ||
	    key->dm_generation != (u64)ctx->maps[key->logical_page].generation + 1 ||
	    !ctx->authority.in_flight || ctx->authority.active_sequence != credit)
		goto unlock;
	/* Unlike the synchronous map accessor, this core helper must not
	 * dereference the transient tio->len_ptr. The accepted clone remains
	 * owned by this descriptor until its sole upper completion.
	 */
	rcu_read_lock();
	selected = dm_swapz_round091_accepted_clone_matches(ctx->target, entry->bio) &&
		dm_swapz_round090_route_live(ctx->target, entry->bio->bi_bdev,
					   entry->bio->bi_iter.bi_sector);
	rcu_read_unlock();
	if (!selected)
		goto unlock;
#if defined(SWAPZ_ROUND098_SCOPED_TARGET_TEST)
	if (!swapz_scope_key_matches_locked(ctx, entry->bio->bi_bdev,
		entry->bio->bi_iter.bi_sector, key, entry->original_scope_identity))
		goto unlock;
#endif
	/* Frozen R091 implementation permits this same-descriptor trylock once.
	 * No storage/decoder call here; the live gate remains hard-disabled.
	 */
	error = swapz_ticket_claim_under_queue_lock(&entry->original_candidate, key);
	if (!error) {
		entry->original_claimed = true; /* same accepted descriptor, no enqueue */
#if defined(SWAPZ_SCOPED_TARGET_OBSERVATION)
		swapz_scope_observe_credit(entry, SWAPZ_OBS_CLAIM, credit);
#endif
	}
unlock:
	spin_unlock_irqrestore(&ctx->queue_lock, flags);
	return error;
}

/* ROUND097_SCOPE_BEGIN */
#if defined(SWAPZ_ROUND097_GATED_TARGET_TEST)
/* The ordered owner pins storage; queue_lock pins the published cap and
 * excludes route withdrawal before reading lifecycle identity. The
 * global policy still refuses; this is additional bounded entry readiness,
 * not a source credential or a runtime authorization.
 */
static bool swapz_round097_scope_ready(struct swapz_dm *ctx)
{
	unsigned long flags;
	bool ready;

	lockdep_assert_held(&ctx->ordered_owner);
	spin_lock_irqsave(&ctx->queue_lock, flags);
	ready = ctx->accepting && ctx->original_cap.broker &&
	       ctx->original_trial && ctx->original_storage_ready &&
	       ctx->original_gated_storage && ctx->original_epoch_consumed &&
	       ctx->original_storage == &ctx->original_gated_storage->storage &&
	       ctx->original_owner_session && ctx->original_owner_epoch &&
	       !ctx->original_owner_closing &&
	       ctx->original_cap.session == ctx->original_owner_session &&
	       ctx->original_cap.epoch == ctx->original_owner_epoch &&
	       ctx->original_gated_storage->epoch == ctx->original_owner_session;
	spin_unlock_irqrestore(&ctx->queue_lock, flags);
	return ready;
}
#endif
#if defined(SWAPZ_ROUND097_TARGET_OBSERVATION_TEST) && !defined(SWAPZ_SCOPED_TARGET_OBSERVATION)
/* Frozen carrier exposes no run-local operation/origin/clone token. Do not
 * manufacture correlations from addresses or slot IDs. An active observation
 * of a retained candidate without lineage must invalidate the capture. NULL
 * is explicitly rejected with sticky INVALID loss by the selected adapter.
 * This has no effect on product completion or authorization.
 */
static void swapz_round097_observe_missing_lineage(void)
{
	if (swapz_trial_observation_active())
		(void)swapz_trial_observation_append(NULL);
}
#endif
/* ROUND097_SCOPE_END */
#if defined(SWAPZ_ROUND098_SCOPED_TARGET_TEST)
/* ROUND098_TRANSACTION_BEGIN */
static bool swapz_scope_transaction(struct swapz_dm *ctx,
		const struct swapz_authority_import_spec *spec,
		const struct swapz_original_extent_input *input,
		struct swapz_round091_claim_context *claim, int *error)
{
#if defined(SWAPZ_SCOPED_TARGET_OBSERVATION)
	struct swapz_bio_ref *entry = claim->entry;
#endif
	u32 credit = 0;
	int refused;
#if defined(SWAPZ_ROUND104_INTEGRATION_TEST)
	u64 abandoned_before;
#endif

	*error = swapz_shared_storage_reserve(ctx->original_storage, spec, input, &credit);
	if (*error) {
#if defined(SWAPZ_SCOPED_TARGET_OBSERVATION)
		swapz_scope_observe_simple(entry, SWAPZ_OBS_REFUSE, 0, *error);
		if (*error != -EUCLEAN && *error != -EIO) {
			swapz_scope_observe_simple(entry, SWAPZ_OBS_FALLBACK, 0, 0);
#if defined(SWAPZ_ROUND104_INTEGRATION_TEST)
			/* No reserved credit to cancel in this branch; keep loss
			 * explicit until the frozen oracle supports this outcome. */
			swapz_scope_observe_invalid();
#endif
		}
#endif
		return *error == -EUCLEAN || *error == -EIO;
	}
#if defined(SWAPZ_SCOPED_TARGET_OBSERVATION)
	if (swapz_scope_observation_live(entry)) {
		entry->observation_extent = swapz_trial_observation_mint();
		if (!entry->observation_extent)
			swapz_scope_observe_invalid();
		swapz_scope_observe_credit(entry, SWAPZ_OBS_RESERVE, credit);
	}
#endif
	refused = swapz_round091_claim_reserved(claim, credit);
	if (refused) {
#if defined(SWAPZ_SCOPED_TARGET_OBSERVATION)
		swapz_scope_observe_simple(entry, SWAPZ_OBS_REFUSE, 0, refused);
#endif
		*error = swapz_shared_storage_cancel_reserved(ctx->original_storage, credit);
#if defined(SWAPZ_SCOPED_TARGET_OBSERVATION)
		if (!*error) {
			swapz_scope_observe_credit(entry, SWAPZ_OBS_CANCEL, credit);
			swapz_scope_observe_simple(entry, SWAPZ_OBS_FALLBACK, 0, 0);
#if defined(SWAPZ_ROUND104_INTEGRATION_TEST)
			entry->observation_fallback = true;
#endif
		} else
			swapz_scope_observe_invalid();
#endif
		return *error != 0;
	}
#if defined(SWAPZ_SCOPED_TARGET_OBSERVATION)
	ctx->observation_commit = entry;
#endif
#if defined(SWAPZ_ROUND104_INTEGRATION_TEST)
	abandoned_before = ctx->authority.abandoned_blocks;
	entry->observation_claim_lower_failed = false;
#endif
	*error = swapz_shared_storage_commit_reserved(ctx->original_storage, credit);
#if defined(SWAPZ_SCOPED_TARGET_OBSERVATION)
	ctx->observation_commit = NULL;
	if (!*error && swapz_scope_observation_live(entry)) {
		const struct swapz_ticket_key *key = &entry->original_view.key;
		struct swapz_observation_record record = {
			.event = SWAPZ_OBS_PUBLISH, .operation = entry->observation_operation,
			.extent = entry->observation_extent, .new_generation = (u32)key->dm_generation,
			.gc_epoch = spec->gc_epoch, .compressed_length = key->length,
			.decoded_length = key->decoded_length, .codec = key->codec,
			.tag = key->representation, .version = key->version, .dictionary = key->dictionary,
		};

		memcpy(record.compressed_sha256, entry->observation_compressed_sha256, 32);
		memcpy(record.page_sha256, key->sha256, 32);
#if defined(SWAPZ_ROUND104_INTEGRATION_TEST)
		if (key->logical_page && key->logical_page <= SWAPZ_ROUND094_GENERATION_PAGES) {
			unsigned int index = (unsigned int)key->logical_page - 1U;

			ctx->observation_extent_by_page[index].extent = entry->observation_extent;
			ctx->observation_extent_by_page[index].gc_epoch = spec->gc_epoch;
			ctx->observation_extent_by_page[index].generation = (u32)key->dm_generation;
			memcpy(ctx->observation_extent_by_page[index].compressed_sha256,
			       entry->observation_compressed_sha256, 32);
		}
#endif
		swapz_scope_observe_event(&record, NULL, 0);
	}
#if defined(SWAPZ_ROUND104_INTEGRATION_TEST)
	if (*error && swapz_scope_observation_live(entry)) {
		const struct swapz_ticket_key *key = &entry->original_view.key;
		u32 block = ctx->original_storage->transaction.start_block;

		/* Issued lower/flush failure and the exact allocator abandonment
		 * must both be real; a mere commit errno is not quarantine proof. */
		if (entry->original_claimed && entry->observation_claim_lower_failed &&
		    entry->observation_extent && !ctx->authority.in_flight &&
		    !ctx->original_storage->pending_decoder &&
		    ctx->authority.abandoned_blocks > abandoned_before &&
		    ctx->authority.abandoned_blocks - abandoned_before == 1U &&
		    block < ctx->authority.physical_blocks &&
		    !ctx->authority.live_records[block] && !ctx->authority.extent_classes[block] &&
		    key->logical_page < ctx->logical_pages &&
		    key->dm_generation == (u64)ctx->maps[key->logical_page].generation + 1U) {
			const struct swapz_observation_record record = {
				.event = SWAPZ_OBS_QUARANTINE, .operation = entry->observation_operation,
				.extent = entry->observation_extent,
			};

			swapz_scope_observe_event(&record, NULL, 0);
		} else {
			swapz_scope_observe_invalid();
		}
	}
#endif
#endif
	return true;
}
/* ROUND098_TRANSACTION_END */
#endif

/* Actual ordered owner after normal preparation synchronization and dequeue.
 * The optional candidate never owns another BIO or a producer lane.
 */
static bool swapz_round091_process_candidate(struct swapz_dm *ctx,
					      struct swapz_bio_ref *entry,
					      bool permit_claim)
{
	const struct swapz_ticket_key *key = &entry->original_view.key;
	struct swapz_authority_import_spec spec = {};
	struct swapz_original_extent_input input = {};
	struct swapz_round091_claim_context claim_context = { ctx, entry };
	swp_entry_t slot;
	int error;

	if (!entry->original_candidate.broker)
		return false;
	lockdep_assert_held(&ctx->ordered_owner);
#if defined(SWAPZ_SCOPED_TARGET_OBSERVATION)
	swapz_scope_observe_simple(entry, SWAPZ_OBS_DISPATCH, 1, 0);
	if (entry->prepared_page)
		swapz_scope_observe_simple(entry, SWAPZ_OBS_PREPARATION, 2, 0);
#elif defined(SWAPZ_ROUND097_TARGET_OBSERVATION_TEST)
	swapz_round097_observe_missing_lineage();
#endif
	/* Only the source-extracted rootless fixture supplies true; the sole
	 * native caller supplies the hard-false live gate. Even that modeled
	 * entry must have a complete bounded owner/storage incarnation.
	 */
#if defined(SWAPZ_ROUND097_GATED_TARGET_TEST)
	if (!swapz_round097_scope_ready(ctx) || !key->logical_page ||
	    key->logical_page > SWAPZ_ROUND094_GENERATION_PAGES)
		permit_claim = false;
#elif defined(SWAPZ_ROUND094_TARGET_OWNER_TEST)
	if (!ctx->original_trial || !ctx->original_storage_ready ||
	    !ctx->original_bridge_ready || !ctx->original_owner_session ||
	    !ctx->original_owner_epoch || ctx->original_owner_closing)
		permit_claim = false;
#endif
	if (!permit_claim ||
#if defined(SWAPZ_ROUND097_GATED_TARGET_TEST)
	    !ctx->original_storage ||
	    ctx->original_storage->authority != &ctx->authority ||
	    ctx->original_storage->ops.context != ctx->original_gated_storage ||
#else
	    !ctx->original_storage || !ctx->original_decoder_bridge ||
	    ctx->original_storage->authority != &ctx->authority ||
	    ctx->original_storage->ops.context != ctx->original_decoder_bridge ||
#endif
	    ctx->gc_recovery.active || ctx->authority.gc_allocation ||
	    smp_load_acquire(&ctx->failed) ||
	    !key->dm_generation || key->dm_generation > U32_MAX ||
	    key->logical_page >= ctx->logical_pages ||
	    key->swap_type >= MAX_SWAPFILES || !key->area_epoch ||
	    !key->store_sequence)
		goto decline;
	slot = swp_entry(key->swap_type, key->slot_offset);
	if (swp_type(slot) != key->swap_type || swp_offset(slot) != key->slot_offset)
		goto decline;
	ctx->next_window_close = SWAPZ_CLOSE_OTHER;
	error = swapz_flush_window(ctx);
	if (!error)
		error = swapz_finalize_all_inflight(ctx, true);
	if (error)
		goto complete;
	if (ctx->gc_recovery.active || ctx->authority.gc_allocation ||
	    ctx->authority.in_flight || ctx->authority.batch_pending ||
	    smp_load_acquire(&ctx->failed) ||
	    ctx->maps[key->logical_page].generation == U32_MAX ||
	    key->dm_generation != (u64)ctx->maps[key->logical_page].generation + 1)
		goto decline;
	/* Proposed opaque source tuple, still unauthenticated. A fresh foreground
	 * record starts its independent relocation epoch at one; GC increments
	 * that retained record's epoch, never the source activation epoch.
	 */
	spec.source_swap_slot = slot.val;
	spec.source_entry_identity = key->area_epoch;
	spec.source_store_generation = key->store_sequence;
	spec.gc_epoch = 1;
	spec.logical_page = (u32)key->logical_page;
	spec.compressed_crc32c = key->crc;
	spec.compressed_length = (u16)key->length;
	spec.codec = key->codec;
	spec.codec_version = key->version;
	spec.requested_fua = 1;
	memcpy(spec.original_sha256, key->sha256, sizeof(spec.original_sha256));
	input = (struct swapz_original_extent_input){
		.bytes = entry->original_view.bytes,
		.bytes_available = key->length,
		.logical_page = spec.logical_page,
		.generation = (u32)key->dm_generation,
		.length = key->length,
		.decoded_length = key->decoded_length,
		.crc32c = key->crc,
		.representation = key->representation,
		.codec = key->codec,
		.version = key->version,
		.dictionary_id = key->dictionary,
	};
	swapz_invalidate_read_caches(ctx);
#if defined(SWAPZ_ROUND098_SCOPED_TARGET_TEST)
	if (!swapz_scope_transaction(ctx, &spec, &input, &claim_context, &error))
		goto decline;
#else
	if (!swapz_round091_reserve_claim_commit(ctx->original_storage, &spec,
			&input, swapz_round091_claim_reserved, &claim_context, &error))
		goto decline;
#endif
	if (!error && entry->original_claimed) {
		entry->published_ns = ktime_get_ns();
		ctx->logical_write_bytes += SWAPZ_BLOCK_BYTES;
		ctx->compressed_pages++;
		swapz_count_verified_zswap_writeback_commit(ctx, entry->bio);
	} else if (!entry->original_claimed) {
		/* Cancellation/authority invariant error must not enter ordinary
		 * allocation with an outstanding credit.
		 */
		swapz_fail(ctx, error ? error : -EUCLEAN);
		if (!error)
			error = -EUCLEAN;
	}
complete:
	swapz_complete(entry->bio, error);
	return true;
decline:
#if defined(SWAPZ_SCOPED_TARGET_OBSERVATION)
	/* Only a real exact cancellation can enter the supported ordinary
	 * RAW/FUA witness. Other declines keep evidence loss sticky. */
	if (entry->observation_operation
#if defined(SWAPZ_ROUND104_INTEGRATION_TEST)
	    && !entry->observation_fallback
#endif
	   )
		swapz_scope_observe_invalid();
#endif
	swapz_round091_release_candidate(ctx, entry);
	return false;
}
#endif

static void swapz_process(struct swapz_dm *ctx, struct bio *bio)
{
	int error = 0;
	const enum req_op op = bio_op(bio);

#if defined(SWAPZ_ROUND090_SELECTED_DM_COMPOSITION_TEST)
	{
		struct swapz_bio_ref *entry = dm_per_bio_data(bio, sizeof(*entry));

#if defined(SWAPZ_ROUND098_SCOPED_TARGET_TEST)
		if (swapz_round091_process_candidate(ctx, entry,
					entry->original_scope_identity != 0))
#else
		if (swapz_round091_process_candidate(ctx, entry,
					swapz_round091_ordered_claim_permitted()))
#endif
			return;
	}
#endif
	/*
	 * Ordinary WRITE admission only stages immutable upper data in RAM.
	 * Do not discard validated read residency until a path can actually
	 * change media: synchronous/asynchronous lower WRITE submission already
	 * invalidates immediately before that mutation. Keep DISCARD conservative
	 * in this first A/B because it changes mapping authority even without
	 * lower media I/O, and keep hard ordering barriers as explicit resets.
	 */
	if (op == REQ_OP_DISCARD ||
	    (op == REQ_OP_WRITE && ctx->invalidate_cache_on_write_admit) ||
	    (bio->bi_opf & (REQ_PREFLUSH | REQ_FUA)))
		swapz_invalidate_read_caches(ctx);
	if (smp_load_acquire(&ctx->failed)) {
		int failure = READ_ONCE(ctx->last_error);

		swapz_complete(bio, failure ? failure : -EIO);
		return;
	}
	/*
	 * A failed partial GC keeps its destination authoritative and owned.
	 * Before any later mapping mutation, resume that exact rotation. This
	 * also rejects an authority-side GC state that has no worker token.
	 */
	if (((op == REQ_OP_WRITE && bio_sectors(bio)) ||
	     op == REQ_OP_DISCARD) &&
	    (ctx->gc_recovery.active || ctx->authority.gc_allocation)) {
		error = swapz_gc_require_foreground(ctx);
		if (error) {
			swapz_complete(bio, error);
			return;
		}
	}
	/* Future arrivals never refresh the retention budget. Expiry bounds
	 * idle waiting, not finite already-accepted work or synchronous service
	 * of an independent read. Let accepted work reach the existing
	 * pack/order gates before applying the remaining idle budget. A
	 * device-relative idle bound that expired as this BIO arrived does not
	 * split it from the window: the end-of-pass expiry still closes both. */
	if (ctx->batch_count && ctx->retain_ms &&
	    !ctx->worker_has_immediate_followup &&
	    swapz_window_deadline_expired(swapz_first_record_deadline_ns(ctx),
					  ktime_get_ns())) {
		ctx->next_window_close = SWAPZ_CLOSE_DEADLINE;
		ctx->deadline_before_bio++;
		error = swapz_flush_window(ctx);
		if (error && !(op == REQ_OP_READ && error == -ENOSPC &&
			     !smp_load_acquire(&ctx->failed))) {
			swapz_complete(bio, error);
			return;
		}
		if (op == REQ_OP_READ && error == -ENOSPC)
			error = 0;
	}
	/* Only the opt-in retained stream can service a disjoint READ from
	 * committed authority. Read scratch is separate from batch_bytes;
	 * one worker still owns every mapping and all lower I/O. */
	if (op == REQ_OP_READ && swapz_read_is_independent(ctx, bio)) {
		u64 read_start_ns = ktime_get_ns();
		u64 lower_reqs_before = ctx->lower_read_submitted_reqs;

		error = swapz_read(ctx, bio
#if defined(SWAPZ_ROUND104_INTEGRATION_TEST)
			, true
#endif
			);
		if (error) {
			swapz_fail_at(ctx, error, "read",
				      swapz_failure_category(error),
				      "independent-read");
			/* The detailed election above wins the terminal attribution. */
			swapz_fail(ctx, error);
			ctx->next_window_close = SWAPZ_CLOSE_OTHER;
			/* Abort pending owners without submitting their data. */
			swapz_flush_window(ctx);
		}
		if (!error) {
			u64 read_end_ns = ktime_get_ns();

			if (ctx->retain_ms) {
				/* Successful cached READs can delimit an already-
				 * active WRITE chain without consuming lower I/O.
				 * Earlier unrelated READs never certify later waves. */
				if (ctx->batch_count || ctx->retained_chain_completed)
					ctx->retained_wave_read_seen = true;
				/* The post-PACK observation is restricted to a
				 * two/three-record tail already staged before READ. */
				swapz_note_post_pack_read_boundary(ctx);
			}
			bool had_lower_io =
				ctx->lower_read_submitted_reqs != lower_reqs_before;

			/* BIOs may have arrived while synchronous lower READ I/O ran. */
			swapz_refresh_accepted_followup(ctx);
			ctx->retained_read_bypasses++;
			/*
			 * Cache hits do not prove a lower-device service interval, so
			 * they still do not enter general retained_window_read_bypasses
			 * or extend the ordinary retention deadline. The worker-owned
			 * wave mark above records successful upper READ completion
			 * within an existing chain. Lower READ attribution and
			 * deadline adjustment still require real lower READ I/O.
			 */
			if (had_lower_io && ctx->batch_count) {
				swapz_note_single_tail_read_bypass(ctx);
				if (ctx->retained_window_read_bypasses < SWAPZ_MAX_RECORDS)
					ctx->retained_window_read_bypasses++;
				if (ctx->window_first_ns && read_end_ns > read_start_ns) {
					u64 read_elapsed = read_end_ns - read_start_ns;

					if (ctx->window_first_ns <= read_start_ns)
						ctx->window_first_ns += read_elapsed;
					else
						ctx->window_first_ns = read_end_ns;
				}
			}
		}
		swapz_complete(bio, error);
		/* A successful independent read is already authoritative.
		 * Do not add an unrelated lower WRITE's latency/error to its
		 * completion. A slow read may cross the pinned deadline, but
		 * already-accepted follow-up work is finite and must not be
		 * fragmented merely because the ordered worker serviced that read. */
		if (!error && ctx->batch_count &&
		    !ctx->worker_has_immediate_followup &&
		    swapz_retention_expired(ctx)) {
			ctx->next_window_close = SWAPZ_CLOSE_DEADLINE;
			ctx->deadline_after_read++;
			swapz_flush_window(ctx);
		}
		return;
	}
	/* Dependencies and barriers drain in original admission order. */
	if (op != REQ_OP_WRITE || (bio->bi_opf & REQ_PREFLUSH)) {
		if (bio->bi_opf & REQ_PREFLUSH) {
			ctx->next_window_close = SWAPZ_CLOSE_PREFLUSH;
		} else if (op == REQ_OP_READ) {
			swapz_u32 logical = (swapz_u32)(bio->bi_iter.bi_sector /
						      SWAPZ_SECTORS);
			swapz_u8 index;

			ctx->next_window_close = SWAPZ_CLOSE_READ_UNRELATED;
			for (index = 0; index < ctx->batch_count; ++index) {
				if (ctx->batch[index].logical == logical) {
					ctx->next_window_close = SWAPZ_CLOSE_READ_CONFLICT;
					break;
				}
			}
		} else if (op == REQ_OP_DISCARD) {
			ctx->next_window_close = SWAPZ_CLOSE_DISCARD;
		} else {
			ctx->next_window_close = SWAPZ_CLOSE_OTHER;
		}
		error = swapz_flush_window(ctx);
		if (error && !(op == REQ_OP_READ && error == -ENOSPC &&
			     !smp_load_acquire(&ctx->failed))) {
			swapz_complete(bio, error);
			return;
		}
		if (op == REQ_OP_READ && error == -ENOSPC)
			error = 0;
	}
	if (bio->bi_opf & REQ_PREFLUSH) {
		error = swapz_issue_flush(ctx);
		if (error) {
			swapz_fail(ctx, error);
			swapz_complete(bio, error);
			return;
		}
		if (op == REQ_OP_WRITE && !bio_sectors(bio)) {
			swapz_complete(bio, 0);
			return;
		}
	}
	switch (op) {
	case REQ_OP_WRITE:
		/* A write BIO is completed by raw_write or flush_window. */
		error = swapz_accept_write(ctx, bio);
		if (error) {
			/*
			 * Capacity exhaustion and an authenticated GC lower-WRITE EIO
			 * remain local to this WRITE. The next nonempty mutation resumes
			 * the retained GC token before touching authority.
			 */
			if (error != -ENOSPC &&
			    !swapz_gc_recovery_retryable_propagated_write_error(
				    ctx->gc_recovery.active,
				    smp_load_acquire(&ctx->failed),
				    error == -EIO))
				swapz_fail_at(ctx, error, "write",
					      swapz_failure_category(error),
					      "write-admission");
			swapz_complete(bio, error);
		}
		return;
	case REQ_OP_READ:
		error = swapz_read(ctx, bio
#if defined(SWAPZ_ROUND104_INTEGRATION_TEST)
			, false
#endif
			);
		if (!error && ctx->retain_ms)
			swapz_refresh_accepted_followup(ctx);
		break;
	case REQ_OP_DISCARD:
#if defined(SWAPZ_ROUND104_INTEGRATION_TEST)
		{
			struct swapz_bio_ref *entry = dm_per_bio_data(bio, sizeof(*entry));
			u32 logical = (u32)(bio->bi_iter.bi_sector / SWAPZ_SECTORS);

			swapz_scope_observe_simple(entry, SWAPZ_OBS_DISPATCH, 1, 0);
			error = swapz_discard(ctx, bio);
			if (swapz_scope_observation_live(entry)) {
				if (!error && bio_sectors(bio) == SWAPZ_SECTORS &&
				    logical && logical <= SWAPZ_ROUND094_GENERATION_PAGES &&
				    logical < ctx->logical_pages && !ctx->maps[logical].valid) {
					const struct swapz_observation_record record = {
						.event = SWAPZ_OBS_DISCARD,
						.operation = entry->observation_operation,
						.new_generation = ctx->maps[logical].generation,
					};

					memset(&ctx->observation_extent_by_page[logical - 1U],
					       0, sizeof(ctx->observation_extent_by_page[0]));
					swapz_scope_observe_event(&record, NULL, 0);
				} else {
					swapz_scope_observe_invalid();
				}
			}
		}
#else
		error = swapz_discard(ctx, bio);
#endif
		break;
	default:
		error = -EOPNOTSUPP;
		break;
	}
	/* ->map admits only READ, WRITE and DISCARD. Unsupported lower
	 * service is terminal; only WRITE ENOSPC is a per-BIO result. */
	if (error && (error != -ENOSPC || op != REQ_OP_WRITE))
		swapz_fail_at(ctx, error,
			      op == REQ_OP_READ ? "read" :
			      op == REQ_OP_DISCARD ? "discard" : "write",
			      swapz_failure_category(error),
			      "ordered-completion");
	swapz_complete(bio, error);
}

/*
 * Normal operation: a finite quantum keeps write ownership and CPU
 * latency bounded, with older queued BIOs ahead of new admissions.
 * Presuspend: admission is closed under queue_lock, so the same worker
 * may finish ALL previously accepted BIOs without building a potentially
 * unbounded chain of requeued delayed works during drain_workqueue().
 */
/* The ordinary first-record absolute deadline. ID53's singleton cutoff and
 * ID83's 500us suppressed-tail wake are both rejected; finite mixed-wave
 * targets are serviced without timer rearm. */
static u64 swapz_first_record_deadline_ns(struct swapz_dm *ctx)
{
	return swapz_window_retention_deadline_ns(
		ctx->window_first_ns, ctx->retain_ms);
}

/*
 * The first-record deadline, made earlier only while a proven-dry staged
 * window waits with no lower WRITE in flight (see window-policy.h).
 */
static u64 swapz_retention_deadline_ns(struct swapz_dm *ctx)
{
	u64 idle_start_ns = swapz_has_inflight(ctx) ? 0 :
		READ_ONCE(ctx->accepted_work_lower_idle_start_ns);

	return swapz_window_effective_deadline_ns(
		swapz_first_record_deadline_ns(ctx), idle_start_ns,
		swapz_window_idle_bound_ns(ctx->lower_write_service_ewma_ns,
					   ctx->retain_ms));
}

static bool swapz_retention_expired(struct swapz_dm *ctx)
{
	return swapz_window_deadline_expired(swapz_retention_deadline_ns(ctx),
					     ktime_get_ns());
}

/*
 * Continue past the first pressure hand only when the next accepted WRITE has
 * a completed representation. Never steal an unprepared descriptor merely to
 * extend the current window: dispatch ready lower work and let preparation
 * overlap that I/O instead of idling the lower device for ordered LZ4.
 */
static bool swapz_next_local_write_ready(struct swapz_dm *ctx,
					 const struct list_head *local)
{
	struct swapz_bio_ref *next_entry;
	const struct swapz_prepared_page *prepared;
	int state;

	if (list_empty(local) || ctx->batch_count >= ctx->max_window)
		return false;
	next_entry = list_first_entry(local, struct swapz_bio_ref, list);
	if (!swapz_plain_retained_write(next_entry->bio))
		return false;
	prepared = READ_ONCE(next_entry->prepared_page);
	if (!prepared)
		return false;
	if (!completion_done(&next_entry->preparation_snapshot_ready))
		return false;
	state = swapz_preparation_read_state(&prepared->state);
	return state == SWAPZ_PREPARATION_READY_COMPRESSED ||
	       state == SWAPZ_PREPARATION_READY_RAW;
}

static enum hrtimer_restart swapz_retention_wake(struct hrtimer *timer)
{
	struct swapz_dm *ctx = container_of(timer, struct swapz_dm, retention_timer);
	unsigned long flags;

	/* No batch/map accesses or sleeping I/O in timer context. The same
	 * admission lock prevents a wake from racing past suspend/free. */
	spin_lock_irqsave(&ctx->queue_lock, flags);
	if (ctx->accepting) {
		swapz_note_accepted_lower_idle_wake(ctx);
		mod_delayed_work(ctx->workqueue, &ctx->worker, 0);
	}
	spin_unlock_irqrestore(&ctx->queue_lock, flags);
	return HRTIMER_NORESTART;
}

static void swapz_worker_pass(struct swapz_dm *ctx)
{
	LIST_HEAD(local);
	struct swapz_bio_ref *entry;
	unsigned long flags;
	unsigned int remaining;
	u64 wall_start_ns = ktime_get_ns();
	u64 cpu_start_ns = swapz_worker_cpu_sample();

	swapz_account_accepted_lower_idle_worker_entry(ctx, wall_start_ns);
	for (;;) {
		while (swapz_has_inflight(ctx)) {
			struct swapz_inflight_write *head =
				swapz_inflight_head_slot(ctx);
			int inflight_error;

			if (!head || !completion_done(&head->lower_done))
				break;
			inflight_error = swapz_finalize_inflight_write(ctx, false);
			if (inflight_error) {
				swapz_finalize_all_inflight(ctx, true);
				if (ctx->batch_count) {
					ctx->next_window_close = SWAPZ_CLOSE_OTHER;
					swapz_flush_window(ctx);
				}
				break;
			}
		}
		remaining = SWAPZ_WORK_QUANTUM_BIOS;
		spin_lock_irqsave(&ctx->queue_lock, flags);
		/*
		 * A completion finalized at the top of this pass must sample the
		 * entire already-accepted tail before incoming BIOs are spliced and
		 * consumed into the next batch.
		 */
		swapz_sample_pack_tail_locked(ctx, &local);
		list_splice_init(&ctx->incoming, &local);
		/*
		 * An idle producer starts only when the accepted wave contains the
		 * ordered head plus at least four unclaimed tails. This keeps QD4
		 * entirely inline while preserving an immediate producer start for
		 * QD8/QD32. Real active lower WRITE service is an independent
		 * overlap signal and is not subject to this idle threshold. Synchronous
		 * service prepares the FIFO head; detached K=1 service preserves that
		 * head for the still-runnable ordered worker and prepares true tails.
		 */
		if (ctx->async_prepare &&
		    ctx->preparation_queued >=
			    SWAPZ_PREPARATION_STARTER_WAKE_MIN) {
			atomic_set(&ctx->preparation_tail_credit, 1);
			ctx->preparation_wave_kicks++;
			swapz_queue_preparation_workers(ctx);
		}
		spin_unlock_irqrestore(&ctx->queue_lock, flags);

		while (remaining && !list_empty(&local)) {
			bool inline_preparation = false;
			unsigned int processed_bios = 1;

			if (remaining > 1U &&
			    bio_op(list_first_entry(&local, struct swapz_bio_ref,
						   list)->bio) == REQ_OP_READ) {
				u64 read_start_ns = ktime_get_ns();

				if (swapz_try_parallel_read_batch(ctx, &local, remaining,
								 &processed_bios)) {
					swapz_lane_gap_note_owner_read(
						ctx, read_start_ns, ktime_get_ns(),
						processed_bios);
					goto processed_bio;
				}
				if (swapz_try_concurrent_read_slots(ctx, &local, remaining,
								  &processed_bios)) {
					swapz_lane_gap_note_owner_read(
						ctx, read_start_ns, ktime_get_ns(),
						processed_bios);
					goto processed_bio;
				}
			}
			/*
			 * Rejected batch probes may clear their speculative count.
			 * The ordinary path below always consumes exactly one BIO.
			 */
			processed_bios = 1;
			entry = list_first_entry(&local, struct swapz_bio_ref, list);
			if (unlikely(atomic_read_acquire(
					&entry->preparation_submitter_active))) {
				spin_lock_irqsave(&ctx->queue_lock, flags);
				list_splice_init(&local, &ctx->incoming);
				ctx->submitter_owner_deferrals++;
				spin_unlock_irqrestore(&ctx->queue_lock, flags);
				swapz_account_worker_runtime(
					&ctx->ordered_worker_wall_ns,
					wall_start_ns,
					&ctx->ordered_worker_cpu_ns,
					cpu_start_ns);
				return;
			}
			if (entry->admitted_ns &&
			    bio_op(entry->bio) == REQ_OP_WRITE &&
			    bio_sectors(entry->bio)) {
				u64 owned_ns = ktime_get_ns();

				ctx->write_admit_worker_samples++;
				ctx->write_admit_worker_wall_ns +=
					swapz_elapsed_ns(entry->admitted_ns, owned_ns);
				entry->lane_owned_ns = owned_ns;
				entry->admitted_ns = 0;
			}
			/*
			 * The two queues share queue_lock. If the bounded producer has
			 * not claimed this FIFO entry yet, the ordered worker may steal
			 * only that unstarted preparation and compress it inline with its
			 * own scratch/workmem. If the producer already removed it, retain
			 * the original completion handoff and never touch its scratch.
			 */
			/* Optional original candidates use the same ordered preparation
			 * and dequeue path; no early swapz_process bypass.
			 */
			if (ctx->async_prepare && bio_op(entry->bio) == REQ_OP_WRITE &&
			    bio_sectors(entry->bio)) {
				bool accepted_backlog;
				bool lower_write_busy;
				bool raw_pressure_hand_dispatchable;

				struct swapz_prepared_page *prepared =
					READ_ONCE(entry->prepared_page);

				if (!prepared && !entry->preparation_inline) {
					spin_lock_irqsave(&ctx->queue_lock, flags);
					accepted_backlog =
						(ctx->batch_count ||
						 entry->list.next != &local ||
						 !list_empty(&ctx->incoming)) &&
						ctx->batch_count <
							ctx->work_conserving_hand_records &&
						ctx->batch_count + ctx->preparation_queued >=
							ctx->work_conserving_hand_records;
					raw_pressure_hand_dispatchable =
						swapz_window_raw_pressure_hand_dispatchable(
							ctx->retain_ms,
							ctx->retained_burst_target,
							ctx->retained_tail_target,
							ctx->work_conserving_hand_records);
					lower_write_busy = swapz_has_inflight(ctx) ||
						atomic_read(&ctx->lower_write_active);
					if (!list_empty(&entry->preparation_list)) {
						/*
						 * queue_work() is only a request, not an ownership
						 * transfer. Never return with this FIFO head still
						 * unclaimed: the ordered lane owns it until the
						 * producer has actually removed preparation_list.
						 * This keeps accepted progress independent of a
						 * producer/lower-completion wake race.
						 */
						if (ctx->preparation_queued)
							ctx->preparation_queued--;
						list_del_init(&entry->preparation_list);
						entry->preparation_inline = true;
						inline_preparation = true;
						if (ctx->engine.bulk_enabled &&
						    !ctx->engine.verify_after_write &&
						    ctx->batch_count >=
							SWAPZ_WINDOW_DRY_PACK_MIN_RECORDS - 1U &&
						    raw_pressure_hand_dispatchable &&
						    swapz_window_raw_hand_pays(
							ctx->ordered_lz4_page_ewma_ns,
							ctx->lower_write_block_service_ewma_ns) &&
						    !lower_write_busy && accepted_backlog &&
						    !(entry->bio->bi_opf &
						      (REQ_PREFLUSH | REQ_FUA))) {
							entry->preparation_force_raw = true;
							ctx->preparation_ordered_raw++;
							ctx->work_conserving_window = true;
						} else {
							ctx->preparation_ordered_inline++;
						}
						atomic_set(&ctx->preparation_tail_credit, 1);
						if (!list_empty(&ctx->preparation_incoming) &&
						    (atomic_read(&ctx->lower_write_active) ||
						     ctx->preparation_queued >=
							SWAPZ_PREPARATION_TAIL_WAKE_MIN))
							swapz_queue_preparation_workers(ctx);
					} else {
						atomic_set(&ctx->preparation_tail_credit, 0);
						ctx->preparation_ordered_handoffs++;
					}
					spin_unlock_irqrestore(&ctx->queue_lock, flags);
				} else if (!entry->preparation_inline) {
					atomic_set(&ctx->preparation_tail_credit, 0);
				}

				if (!entry->preparation_inline) {
					u64 wait_start = 0;

					if (!completion_done(&entry->preparation_snapshot_ready)) {
						ctx->preparation_ordered_waits++;
						wait_start = ktime_get_ns();
					}
					if (wait_start)
						swapz_account_accepted_lower_idle_segment(
							ctx, wait_start,
							&ctx->accepted_work_lower_idle_no_ready_work_ns);
					wait_for_completion(&entry->preparation_snapshot_ready);
					if (wait_start) {
						u64 wait_end = ktime_get_ns();

						ctx->preparation_ordered_wait_wall_ns +=
							swapz_elapsed_ns(wait_start, wait_end);
						swapz_account_accepted_lower_idle_segment(
							ctx, wait_end,
							&ctx->accepted_work_lower_idle_preparing_head_ns);
					}
				} else {
					inline_preparation = true;
				}
				prepared = READ_ONCE(entry->prepared_page);
				if (prepared &&
				    swapz_preparation_read_state(
					&prepared->state) ==
					SWAPZ_PREPARATION_PREPARING) {
					if (ctx->engine.bulk_enabled &&
					    !ctx->engine.verify_after_write &&
					    swapz_inflight_lower_pending(ctx)) {
						spin_lock_irqsave(&ctx->queue_lock,
								 flags);
						list_splice_init(&local,
							       &ctx->incoming);
						spin_unlock_irqrestore(&ctx->queue_lock,
								 flags);
						swapz_account_worker_runtime(
							&ctx->ordered_worker_wall_ns,
							wall_start_ns,
							&ctx->ordered_worker_cpu_ns,
							cpu_start_ns);
						return;
					}
					if (!ctx->engine.bulk_enabled ||
					    ctx->engine.verify_after_write) {
						u64 wait_start = 0;

						if (!completion_done(&prepared->result_ready)) {
							wait_start = ktime_get_ns();
							swapz_account_accepted_lower_idle_segment(
								ctx, wait_start,
								&ctx->accepted_work_lower_idle_no_ready_work_ns);
						}
						wait_for_completion(&prepared->result_ready);
						if (wait_start)
							swapz_account_accepted_lower_idle_segment(
								ctx, ktime_get_ns(),
								&ctx->accepted_work_lower_idle_preparing_head_ns);
					}
				}
			} else if (ctx->async_prepare) {
				/* READs/barriers revoke idle WRITE-wave credit. */
				atomic_set(&ctx->preparation_tail_credit, 0);
			} else {
				atomic_set(&ctx->preparation_tail_credit, 0);
			}
			ctx->worker_has_immediate_followup =
				entry->list.next != &local;
			swapz_refresh_accepted_followup(ctx);
			list_del_init(&entry->list);
			{
				bool read = bio_op(entry->bio) == REQ_OP_READ;
				u64 read_start_ns = read ? ktime_get_ns() : 0;

				swapz_process(ctx, entry->bio);
				if (read)
					swapz_lane_gap_note_owner_read(
						ctx, read_start_ns, ktime_get_ns(), 1);
			}
			/*
			 * An inline WRITE earns one producer token. Keep an unconsumed
			 * token across the inter-BIO gap only while this worker still owns
			 * an open retained window. A nonempty flush clears it in
			 * swapz_flush_window(); all other paths expire it here.
			 *
			 * Use the local flag: swapz_process() may complete the BIO, so the
			 * dm_per_bio_data entry must not be dereferenced afterwards.
			 */
		processed_bio:
			if (swapz_has_inflight(ctx) &&
			    !swapz_inflight_lower_pending(ctx)) {
				int inflight_error =
					swapz_finalize_inflight_write(ctx, false);

				if (inflight_error && ctx->batch_count) {
					ctx->next_window_close = SWAPZ_CLOSE_OTHER;
					swapz_flush_window(ctx);
				} else if (!inflight_error) {
					/*
					 * Do not consume the remaining local FIFO before
					 * recording followers accumulated during K=1 I/O.
					 */
					spin_lock_irqsave(&ctx->queue_lock, flags);
					swapz_sample_pack_tail_locked(ctx, &local);
					spin_unlock_irqrestore(&ctx->queue_lock, flags);
				}
			}

			if (!inline_preparation || !ctx->retain_ms ||
			    !ctx->batch_count || ctx->singleton_fast_close ||
			    READ_ONCE(ctx->failed) || !READ_ONCE(ctx->accepting))
				atomic_set(&ctx->preparation_tail_credit, 0);

			/*
			 * If this was the local tail, BIOs may have been admitted while
			 * swapz_process() copied/compressed the page. Consume only those
			 * already present now, append them in FIFO order, and stay within
			 * the same hard 64-BIO quantum. There is no wait for future work.
			 */
			if (remaining > 1U && list_empty(&local)) {
				spin_lock_irqsave(&ctx->queue_lock, flags);
				swapz_sample_pack_tail_locked(ctx, &local);
				if (!list_empty(&ctx->incoming)) {
					list_splice_tail_init(&ctx->incoming, &local);
					ctx->worker_has_immediate_followup = true;
					if (ctx->async_prepare &&
					    ctx->preparation_queued >=
						SWAPZ_PREPARATION_TAIL_WAKE_MIN) {
						atomic_set(&ctx->preparation_tail_credit, 1);
						ctx->preparation_wave_kicks++;
						swapz_queue_preparation_workers(ctx);
					}
				}
				spin_unlock_irqrestore(&ctx->queue_lock, flags);
				if (ctx->worker_has_immediate_followup) {
					ctx->singleton_deadline_streak = 0;
					ctx->singleton_fast_close = false;
				}
			}
			if (swapz_worker_pack_close_ready(ctx))
				swapz_close_worker_pack(ctx);
			else if (ctx->work_conserving_window &&
				 !swapz_has_inflight(ctx) &&
				 ctx->batch_count >= ctx->work_conserving_hand_records &&
				 !swapz_next_local_write_ready(ctx, &local) &&
				 swapz_window_work_conserving_close_ready(
					 ctx->retain_ms,
					 ctx->single_pack_deferred ||
					 ctx->accepted_burst_pack_ready,
					 ctx->batch_count, ctx->retained_burst_target,
					 ctx->retained_tail_target,
					 ctx->work_conserving_hand_records,
					 swapz_local_head_is_plain_write(&local)) &&
				 !READ_ONCE(ctx->failed) && READ_ONCE(ctx->accepting)) {
				ctx->work_conserving_hand_closes++;
				if (ctx->batch_count >= 2U &&
				    (ctx->single_pack_deferred ||
				     ctx->accepted_burst_pack_ready))
					swapz_close_worker_pack_cause(
						ctx,
						swapz_work_conserving_pack_close_cause(ctx));
				else {
					ctx->next_window_close = SWAPZ_CLOSE_IDLE;
					swapz_flush_window(ctx);
				}
			}
			ctx->worker_has_immediate_followup = false;
			/*
			 * Hold a finalized run's acknowledgements only while
			 * already-accepted local work may still complete the next
			 * window on an idle K=1 lane; once that window is in flight,
			 * or nothing is staged, wake its writers.
			 */
			if (list_empty(&local) || !ctx->batch_count ||
			    swapz_has_inflight(ctx))
				swapz_deliver_upper_completions(ctx);
			if (!(remaining & 7U))
				cond_resched();
			remaining -= processed_bios;
		}
		/*
		 * Opt-in 3B: a pending window retains worker-owned copies
		 * and upper BIO ownership across quanta ONLY until the
		 * pinned deadline. Dependencies and barriers drain before
		 * observing older writes; disjoint reads use committed maps.
		 */
		if (ctx->batch_count &&
		    (!ctx->retain_ms || READ_ONCE(ctx->failed) ||
		     !READ_ONCE(ctx->accepting) ||
		     ctx->batch_count >= ctx->max_window ||
		     swapz_retention_expired(ctx))) {
			if (!READ_ONCE(ctx->accepting))
				ctx->next_window_close = SWAPZ_CLOSE_SHUTDOWN;
			else if (ctx->retain_ms &&
				 ctx->batch_count >= ctx->max_window)
				ctx->next_window_close = SWAPZ_CLOSE_FULL;
			else if (ctx->retain_ms &&
				 swapz_retention_expired(ctx)) {
				ctx->next_window_close = SWAPZ_CLOSE_DEADLINE;
				if (!swapz_window_deadline_expired(
					    swapz_first_record_deadline_ns(ctx),
					    ktime_get_ns()))
					ctx->idle_bound_closes++;
				if (!list_empty(&local)) {
					ctx->deadline_worker_with_local++;
					ctx->singleton_deadline_streak = 0;
					ctx->singleton_fast_close = false;
				} else {
					ctx->deadline_worker_empty++;
					if (ctx->batch_count == 1U) {
						if (ctx->singleton_deadline_streak <
						    SWAPZ_SINGLETON_DEADLINE_STREAK)
							ctx->singleton_deadline_streak++;
						if (ctx->singleton_deadline_streak >=
						    SWAPZ_SINGLETON_DEADLINE_STREAK)
							ctx->singleton_fast_close = true;
					} else {
						ctx->singleton_deadline_streak = 0;
						ctx->singleton_fast_close = false;
						if ((ctx->single_pack_deferred ||
						     ctx->accepted_burst_pack_ready) &&
						    !ctx->retained_tail_target) {
							swapz_u8 old_target =
								ctx->retained_burst_target;
							swapz_u8 candidate_target =
								swapz_window_shrink_burst_target(
									old_target,
									ctx->batch_count);

							if (candidate_target != old_target) {
								ctx->retained_burst_target = candidate_target;
								ctx->burst_target_shrinks++;
								if (ctx->retained_window_read_bypasses)
									ctx->burst_shrink_after_read_bypass++;
								else
									ctx->burst_shrink_other++;
								if (ctx->retained_burst_target <= 8U)
									ctx->burst_shrink_target_le8++;
								else if (ctx->retained_burst_target <= 32U)
									ctx->burst_shrink_target_9_32++;
								else
									ctx->burst_shrink_target_gt32++;
							}
						}
					}
				}
			} else {
				ctx->next_window_close = !remaining ?
					SWAPZ_CLOSE_QUANTUM : SWAPZ_CLOSE_IDLE;
			}
			swapz_flush_window(ctx);
		} else if (ctx->batch_count) {
			ctx->retain_worker_passes++;
		}

		if (swapz_has_inflight(ctx) &&
		    !swapz_inflight_lower_pending(ctx)) {
			int inflight_error =
				swapz_finalize_inflight_write(ctx, false);

			if (inflight_error && ctx->batch_count) {
				ctx->next_window_close = SWAPZ_CLOSE_OTHER;
				swapz_flush_window(ctx);
			}
		}

		spin_lock_irqsave(&ctx->queue_lock, flags);
		swapz_sample_pack_tail_locked(ctx, &local);
		if (!list_empty(&local))
			list_splice_init(&local, &ctx->incoming);
		if (list_empty(&ctx->incoming) &&
		    swapz_worker_pack_close_ready(ctx)) {
			/*
			 * The accepted FIFO is dry under queue_lock after K=1
			 * finalization and tail sampling. A BIO admitted after this
			 * decision belongs to the next wave; never wait for it, but do
			 * not strand this already-ready window on retention_timer.
			 */
			spin_unlock_irqrestore(&ctx->queue_lock, flags);
			swapz_close_worker_pack(ctx);
			ctx->worker_has_immediate_followup = false;
			continue;
		}
		if (list_empty(&ctx->incoming)) {
			/*
			 * With no pending retained window and no accepted FIFO work, this
			 * invocation has reached a real burst boundary. Do not let read or
			 * forced-fence service evidence leak into a later unrelated wave.
			 */
			if (!ctx->batch_count && !swapz_has_inflight(ctx)) {
				ctx->retained_window_read_bypasses = 0;
				ctx->retained_wave_interrupted = false;
				ctx->retained_wave_read_seen = false;
				ctx->retained_chain_completed = 0;
				ctx->retained_tail_target = 0;
				if (ctx->retained_single_tail_deferred) {
					ctx->single_tail_other_clears++;
					swapz_account_single_tail_terminal(ctx, false, false);
					ctx->retained_single_tail_deferred = false;
				}
				ctx->pack_close_pending_tail_sample = false;
			}
			if (ctx->batch_count >= 2U && ctx->work_conserving_window &&
			    !swapz_has_inflight(ctx) && ctx->accepting && !READ_ONCE(ctx->failed) &&
			    !swapz_pure_write_below_burst(ctx, false) &&
			    swapz_window_work_conserving_close_ready(
				ctx->retain_ms,
				ctx->single_pack_deferred ||
					ctx->accepted_burst_pack_ready,
				ctx->batch_count, ctx->retained_burst_target,
				ctx->retained_tail_target,
				ctx->work_conserving_hand_records, 0)) {
				ctx->work_conserving_dry_closes++;
				spin_unlock_irqrestore(&ctx->queue_lock, flags);
				if (ctx->single_pack_deferred ||
				    ctx->accepted_burst_pack_ready)
					swapz_close_worker_pack_cause(
						ctx,
						swapz_work_conserving_pack_close_cause(ctx));
				else {
					ctx->next_window_close = SWAPZ_CLOSE_IDLE;
					swapz_flush_window(ctx);
				}
				ctx->worker_has_immediate_followup = false;
				continue;
			}
			if (ctx->batch_count && ctx->work_conserving_window &&
			    swapz_has_inflight(ctx) && ctx->accepting && !READ_ONCE(ctx->failed)) {
				spin_unlock_irqrestore(&ctx->queue_lock, flags);
				swapz_account_worker_runtime(&ctx->ordered_worker_wall_ns,
							 wall_start_ns,
							 &ctx->ordered_worker_cpu_ns,
							 cpu_start_ns);
				return;
			}

			/*
			 * Once repeated full-deadline singleton closes prove that no
			 * companion work arrives, stop charging the same closed-loop
			 * stream another retention deadline. This changes no lower byte
			 * geometry: a one-record window already occupies one 4KiB block.
			 * Any accepted concurrency above clears the learned bypass.
			 */
			if (ctx->accepting && !READ_ONCE(ctx->failed) &&
			    ctx->singleton_fast_close && ctx->batch_count == 1U &&
			    !ctx->retained_single_tail_deferred &&
			    ctx->retain_ms && !swapz_retention_expired(ctx)) {
				spin_unlock_irqrestore(&ctx->queue_lock, flags);
				ctx->next_window_close = SWAPZ_CLOSE_IDLE;
				swapz_flush_window(ctx);
				swapz_account_worker_runtime(&ctx->ordered_worker_wall_ns,
						 wall_start_ns,
						 &ctx->ordered_worker_cpu_ns,
						 cpu_start_ns);
				return;
			}
			if (ctx->batch_count &&
			    swapz_window_timer_enabled(ctx->retain_ms) &&
			    ctx->accepting && !READ_ONCE(ctx->failed)) {
				if (!swapz_has_inflight(ctx) &&
				    !ctx->accepted_work_lower_idle_start_ns) {
					u64 idle_start_ns = ktime_get_ns();

					WRITE_ONCE(ctx->accepted_work_lower_idle_start_ns,
						   idle_start_ns);
					ctx->accepted_work_lower_idle_accounted_until_ns =
						idle_start_ns;
					atomic64_set(&ctx->accepted_work_lower_idle_wake_ns, 0);
					ctx->accepted_work_lower_idle_events++;
				}
				if (swapz_retention_timer_needs_arm(
						ctx->retain_ms,
						hrtimer_is_queued(&ctx->retention_timer)) ||
				    ktime_to_ns(hrtimer_get_expires(
					    &ctx->retention_timer)) >
					    swapz_retention_deadline_ns(ctx)) {
					/* Earlier only: never extend a queued deadline. */
					ctx->retain_timer_arms++;
					hrtimer_start(&ctx->retention_timer,
						ns_to_ktime(swapz_retention_deadline_ns(ctx)),
						HRTIMER_MODE_ABS);
				} else {
					ctx->retain_timer_arm_skips++;
				}
				spin_unlock_irqrestore(&ctx->queue_lock, flags);
				swapz_account_worker_runtime(&ctx->ordered_worker_wall_ns,
						 wall_start_ns,
						 &ctx->ordered_worker_cpu_ns,
						 cpu_start_ns);
				return;
			}
			if (ctx->batch_count && !ctx->accepting) {
				spin_unlock_irqrestore(&ctx->queue_lock, flags);
				ctx->next_window_close = SWAPZ_CLOSE_SHUTDOWN;
				swapz_flush_window(ctx);
				swapz_account_worker_runtime(&ctx->ordered_worker_wall_ns,
						 wall_start_ns,
						 &ctx->ordered_worker_cpu_ns,
						 cpu_start_ns);
				return;
			}
			spin_unlock_irqrestore(&ctx->queue_lock, flags);
			swapz_account_worker_runtime(&ctx->ordered_worker_wall_ns,
					 wall_start_ns,
					 &ctx->ordered_worker_cpu_ns,
					 cpu_start_ns);
			return;
		}
		if (ctx->accepting) {
			/*
			 * Preserves FIFO: unfinished older BIOs are already
			 * at the head, ahead of concurrently admitted BIOs.
			 */
			ctx->worker_requeues++;
			swapz_note_accepted_lower_idle_wake(ctx);
			mod_delayed_work(ctx->workqueue, &ctx->worker, 0);
			spin_unlock_irqrestore(&ctx->queue_lock, flags);
			swapz_account_worker_runtime(&ctx->ordered_worker_wall_ns,
					 wall_start_ns,
					 &ctx->ordered_worker_cpu_ns,
					 cpu_start_ns);
			return;
		}
		spin_unlock_irqrestore(&ctx->queue_lock, flags);
		/*
		 * Shutdown: no new admissions. Complete every previously
		 * accepted BIO in this invocation. Avoid requeue chains or
		 * leaving accepted BIOs behind flush_delayed_work().
		 */
		cond_resched();
	}
}

#if defined(SWAPZ_ROUND094_TARGET_OWNER_TEST)
/* ROUND094_GENERATION_BEGIN */
static void swapz_round094_invalidate_locked(struct swapz_dm *ctx)
{
	lockdep_assert_held(&ctx->queue_lock);
	ctx->original_snapshot_epoch = 0;
}

/* A conservative whole-trial invalidation covers every admitted BIO, not
 * just writes: ordinary/typed commit, discard, GC and async completion may
 * all change authority during an ordered pass. Refresh only at a quiescent
 * boundary while holding ordered_owner AND queue_lock. Pending FIFO work,
 * detached batches, GC and failed/revoked routes prohibit publication.
 */
static void swapz_round094_publish_generations(struct swapz_dm *ctx)
{
	unsigned long flags;
	u32 index;

	lockdep_assert_held(&ctx->ordered_owner);
	spin_lock_irqsave(&ctx->queue_lock, flags);
	swapz_round094_invalidate_locked(ctx);
	if (ctx->accepting && !ctx->failed && ctx->original_storage_ready &&
	    ctx->original_cap.broker && ctx->original_route.registration_epoch &&
	    list_empty(&ctx->incoming) && list_empty(&ctx->preparation_incoming) &&
	    !ctx->preparation_queued && !ctx->batch_count &&
	    !swapz_has_inflight(ctx) && !ctx->authority.in_flight &&
	    !ctx->authority.batch_pending && !ctx->authority.batch_replaying &&
	    !ctx->authority.gc_allocation && !ctx->gc_recovery.active) {
		for (index = 0; index < SWAPZ_ROUND094_GENERATION_PAGES; ++index)
			ctx->original_generations[index] = index + 1U < ctx->logical_pages ?
				ctx->maps[index + 1U].generation : U32_MAX;
		ctx->original_snapshot_epoch = ctx->original_route.registration_epoch;
	}
	spin_unlock_irqrestore(&ctx->queue_lock, flags);
}

static bool swapz_round094_snapshot_next_locked(const struct swapz_dm *ctx,
		u64 logical, u64 *generation)
{
	u32 current_generation;

	lockdep_assert_held(&ctx->queue_lock);
	if (!ctx->accepting || ctx->failed || !ctx->original_snapshot_epoch ||
	    ctx->original_snapshot_epoch != ctx->original_route.registration_epoch ||
	    !logical || logical > SWAPZ_ROUND094_GENERATION_PAGES ||
	    logical >= ctx->logical_pages)
		return false;
	current_generation = ctx->original_generations[logical - 1U];
	if (current_generation == U32_MAX)
		return false;
	*generation = (u64)current_generation + 1U;
	return true;
}
/* ROUND094_GENERATION_END */
#endif

/*
 * The ordered workqueue never runs this work concurrently with itself, so the
 * deferred acknowledgement list is owned by exactly one invocation and is
 * always empty when it returns, including on shutdown/drain passes.
 */
static void swapz_worker(struct work_struct *work)
{
	struct swapz_dm *ctx =
		container_of(to_delayed_work(work), struct swapz_dm, worker);
	struct bio_list ready;

	/*
	 * ID175: a lone idle-lane submitter may own the ordered domain for one
	 * bounded, I/O-wait-free dispatch. Wait for it rather than duplicating
	 * any worker-owned state; it never waits for this work item.
	 */
	mutex_lock(&ctx->ordered_owner);
#if defined(SWAPZ_ROUND094_TARGET_OWNER_TEST)
	{
		unsigned long flags;

		spin_lock_irqsave(&ctx->queue_lock, flags);
		swapz_round094_invalidate_locked(ctx);
		spin_unlock_irqrestore(&ctx->queue_lock, flags);
	}
#endif
	if (!READ_ONCE(ctx->accepting) || READ_ONCE(ctx->failed))
		WRITE_ONCE(ctx->lane_prev_valid, false);
	ctx->defer_upper_completions = true;
	swapz_worker_pass(ctx);
	ctx->defer_upper_completions = false;
	if (!READ_ONCE(ctx->accepting) || READ_ONCE(ctx->failed))
		WRITE_ONCE(ctx->lane_prev_valid, false);
	/*
	 * Published successes are acknowledged after the ordered domain is free,
	 * so a woken closed-loop writer finds an idle owner for its next WRITE.
	 * Only this non-reentrant work item touches the private list; delivery
	 * reads no mapping, inflight or batch state.
	 */
	bio_list_init(&ready);
	bio_list_merge(&ready, &ctx->deferred_upper_completions);
	bio_list_init(&ctx->deferred_upper_completions);
#if defined(SWAPZ_ROUND094_TARGET_OWNER_TEST)
	swapz_round094_publish_generations(ctx);
#endif
	mutex_unlock(&ctx->ordered_owner);
	swapz_deliver_bio_list(ctx, &ready);
}

/*
 * ID175 idle-lane submitter dispatch. swapz_map() admitted this lone plain
 * WRITE, claimed a submitter lane, won ordered_owner and unlinked the
 * descriptor from incoming under queue_lock, so neither the ordered worker
 * nor the producer can observe it. This task is therefore the serialized
 * ordered-domain owner, exactly as the worker would be.
 *
 * It runs inside ->map: a lower BIO submitted here stays on current->bio_list
 * until ->map returns, so nothing below may wait for lower I/O. Eligibility
 * (under the owner mutex and queue_lock) proves: no staged window, no in-flight
 * run to finalize, no queued follower to aggregate, a learned isolated stream
 * the ordinary policy would close at once, a nonzero READY representation
 * (zero elision may issue a synchronous segment DISCARD) and placement inside
 * the open segment (no GC or segment-recycle DISCARD). The one-record window
 * then detaches as an immutable K=1 run; lower completion wakes the ordered
 * worker, which finalizes, publishes and acknowledges as for any detached run.
 * Any other outcome restores the untouched descriptor at the FIFO head and
 * releases it to the ordinary ID150 owner path.
 */
static void swapz_submitter_dispatch(struct swapz_dm *ctx,
				     struct swapz_bio_ref *entry,
				     unsigned int lane_slot)
{
	struct swapz_prepared_page *prepared;
	unsigned long flags;
	bool dispatch;
	int state;

	swapz_submitter_prepare_payload(ctx, entry,
					&ctx->submitter_lanes[lane_slot]);
	prepared = READ_ONCE(entry->prepared_page);
	state = prepared ? swapz_preparation_read_state(&prepared->state) :
		SWAPZ_PREPARATION_ERROR;
	spin_lock_irqsave(&ctx->queue_lock, flags);
	/* swapz_process() would resume GC (and wait for lower I/O) before
	 * staging this WRITE. The submitter still executes inside ->map, so a
	 * retained GC recovery or hard FUA/preflush fence must use the ordinary
	 * ordered worker even when an open-segment placement quote still fits.
	 */
	dispatch = ctx->accepting && !READ_ONCE(ctx->failed) && prepared &&
		!ctx->gc_recovery.active && !ctx->authority.gc_allocation &&
		!(entry->bio->bi_opf & (REQ_PREFLUSH | REQ_FUA)) &&
		!READ_ONCE(entry->preparation_error) &&
		((state == SWAPZ_PREPARATION_READY_COMPRESSED &&
		  !prepared->zero) ||
		 state == SWAPZ_PREPARATION_READY_RAW) &&
		ctx->engine.bulk_enabled && !ctx->engine.verify_after_write &&
		!atomic_read(&ctx->lower_write_active) &&
		swapz_window_submitter_dispatch_ready(
			ctx->retain_ms, ctx->singleton_fast_close,
			ctx->retained_single_tail_deferred,
			ctx->pack_close_pending_tail_sample, ctx->batch_count,
			swapz_has_inflight(ctx),
			list_empty(&ctx->incoming) &&
			list_empty(&ctx->preparation_incoming) &&
			!ctx->preparation_queued ? 0U : 1U) &&
		swapz_open_segment_fits(&ctx->authority, SWAPZ_MAX_BLOCKS);
	if (!dispatch)
		/* Older than any later admission: restore it at the FIFO head. */
		list_add(&entry->list, &ctx->incoming);
	spin_unlock_irqrestore(&ctx->queue_lock, flags);

	if (dispatch) {
		struct bio *bio = entry->bio;

		/* Unlinked from every FIFO: the active gate has no other reader. */
		atomic_set(&entry->preparation_submitter_active, 0);
		entry->admitted_ns = 0;
		entry->lane_owned_ns = ktime_get_ns();
		ctx->submitter_dispatches++;
		/* Same per-BIO follower evidence the worker sets for a lone head. */
		ctx->worker_has_immediate_followup = false;
		swapz_process(ctx, bio);
		/* swapz_process() may already have completed the BIO: no entry access. */
		if (ctx->batch_count) {
			ctx->submitter_dispatch_active = true;
			ctx->next_window_close = SWAPZ_CLOSE_IDLE;
			swapz_flush_window(ctx);
			ctx->submitter_dispatch_active = false;
		}
		ctx->worker_has_immediate_followup = false;
#if defined(SWAPZ_ROUND094_TARGET_OWNER_TEST)
		swapz_round094_publish_generations(ctx);
#endif
		mutex_unlock(&ctx->ordered_owner);
	} else {
		ctx->submitter_dispatch_declines++;
		mutex_unlock(&ctx->ordered_owner);
		/*
		 * After this release store the worker may complete the BIO and
		 * invalidate dm_per_bio_data; same tail as the ID150 owner path.
		 */
		atomic_set_release(&entry->preparation_submitter_active, 0);
		swapz_note_accepted_lower_idle_wake(ctx);
		mod_delayed_work(ctx->workqueue, &ctx->worker, 0);
	}
	/* The drain-visible lane is held through every ordered-domain access. */
	atomic_dec(&ctx->submitter_preparation_active);
	swapz_preparation_release_slot(&ctx->submitter_lane_free_mask, lane_slot);
}


/*
 * Round043: CI-ONLY observation at the ACTUAL production swapz_map() entry.
 * Source BIO and target/ctx are live solely for the synchronous DM ->map call.
 * This does not pin the original swap slot/area, original physical nonlinear
 * source sector, current DM table across reload/dtr, or map/GC generation.
 * No borrowed BIO/zpool pointer, private copied LZ4 byte or value escapes.
 * A copied original v1 value is NOT an authenticated source-to-DM lease.
 *
 * No allocation or GPL call exists in the default-undefined product build.
 */
#if defined(SWAPZ_ROUND043_DM_REAL_MAP_INGRESS_OBSERVATION_TEST) && \
    defined(SWAPZ_ROUND041_DM_TARGET_INTERVAL_MAP_NONAUTHORITY_TEST) && \
    defined(SWAPZ_ROUND033_DM_ORIGINAL_BIO_GPL_LINK_TEST) && \
    defined(SWAPZ_ROUND032_BIO_COPY_VIEW_CI_ONLY)
/* ROUND043_DM_REAL_MAP_INGRESS_EXACT_START */
#define SWAPZ_ROUND043_SOURCE_MAPPED_AUTHENTICATED 0U

static __used noinline int swapz_round043_dm_observe_real_map_v1(
		const struct dm_target *target, const struct swapz_dm *ctx,
		const struct bio *upper_bio)
{
	struct swapz_ci_lz4_owned_view_v1 source_view = {};
	swapz_u8 *private_compressed_bytes;
	sector_t target_relative_sector;
	unsigned int digest_offset;
	swapz_u8 digest_present = 0;
	int error;

	if (!target || !ctx || !upper_bio)
		return -EINVAL;
	/* The DM core owns this callback's BIO and target only until return.
	 * Neither ctx->target nor a matching sector authenticates any future
	 * original MM allocation incarnation or current target/GC lifetime.
	 */
	if (target->private != ctx || ctx->target != target ||
	    !READ_ONCE(ctx->accepting))
		return -ESTALE;
	if (bio_op(upper_bio) != REQ_OP_WRITE ||
	    !(upper_bio->bi_opf & REQ_SWAP) ||
	    upper_bio->bi_iter.bi_size != SWAPZ_BLOCK_BYTES ||
	    bio_sectors(upper_bio) != SWAPZ_SECTORS)
		return -EOPNOTSUPP;
	/* The CURRENT original GPL v1 snapshot refuses DM-cloned BIOs.
	 * Do not pretend a cloned view's numerical sector or copied bytes
	 * reacquire the original active swap-area or slot allocation lease.
	 */
	if (upper_bio->bi_flags & (1U << BIO_CLONED))
		return -EOPNOTSUPP;
	/* swapz_map() uses target-RELATIVE 512-byte BIO sectors. ti->begin
	 * is the DM table's absolute origin, never this BIO's source
	 * swapfile physical sector or packed swp_entry_t offset.
	 */
	target_relative_sector = upper_bio->bi_iter.bi_sector;
	if (target_relative_sector % SWAPZ_SECTORS ||
	    target_relative_sector >= target->len ||
	    SWAPZ_SECTORS > target->len - target_relative_sector)
		return -ERANGE;
	if (target->len % SWAPZ_SECTORS ||
	    target->len / SWAPZ_SECTORS != ctx->logical_pages ||
	    target_relative_sector / SWAPZ_SECTORS >= ctx->logical_pages)
		return -ESTALE;
	/* ->map must not sleep. This temporary bounded GFP_ATOMIC byte
	 * owner is TEST ONLY, never allocated in normal/default product.
	 * Failure is an observation, not a change to ordinary RAW I/O.
	 */
	private_compressed_bytes = kmalloc(SWAPZ_MAX_COMPRESSED, GFP_ATOMIC);
	if (!private_compressed_bytes)
		return -ENOMEM;
	error = swapz_ci_bio_snapshot_lz4_v1(
		upper_bio, &source_view, private_compressed_bytes,
		SWAPZ_MAX_COMPRESSED);
	if (error)
		goto scrub_private;
	if (!source_view.source_swap_entry ||
	    !source_view.source_slot_epoch ||
	    !source_view.stored_entry_identity) {
		error = -ESTALE;
		goto scrub_private;
	}
	if (source_view.representation_version != 1U ||
	    source_view.codec != SWAPZ_ZSWAP_IMPORT_LZ4_CODEC) {
		error = -EOPNOTSUPP;
		goto scrub_private;
	}
	if (!source_view.compressed_length ||
	    source_view.compressed_length > SWAPZ_MAX_COMPRESSED ||
	    source_view.decoded_length != SWAPZ_BLOCK_BYTES) {
		error = -EMSGSIZE;
		goto scrub_private;
	}
	for (digest_offset = 0;
	     digest_offset < sizeof(source_view.original_sha256);
	     ++digest_offset)
		digest_present |= source_view.original_sha256[digest_offset];
	if (!digest_present) {
		error = -ENODATA;
		goto scrub_private;
	}
	if (swapz_crc32c_bytes(private_compressed_bytes,
			      source_view.compressed_length) !=
	    source_view.compressed_crc32c) {
		error = -EBADMSG;
		goto scrub_private;
	}
	/* A successful private byte copy has NO original swap allocation,
	 * current bdev/nonlinear source sector, DM table epoch or GC/dtr
	 * reference; never return an admitted mapping or lower-I/O owner.
	 */
	error = -EOPNOTSUPP;

scrub_private:
	memzero_explicit(private_compressed_bytes, SWAPZ_MAX_COMPRESSED);
	kfree(private_compressed_bytes);
	memzero_explicit(&source_view, sizeof(source_view));
	return error;
}
/* ROUND043_DM_REAL_MAP_INGRESS_EXACT_END */
#endif /* SWAPZ_ROUND043_DM_REAL_MAP_INGRESS_OBSERVATION_TEST */

/*
 * Round046: genuine product-side map-entry lifetime refusal, compiled only
 * by the opt-in original-kernel source-qualification guard. The DM core lends
 * ti/ctx/bio only through this synchronous ->map invocation. A copied scalar
 * report (including a matching pointer value) cannot retain a DM table, map,
 * extent, GC generation, or dtr lifetime across asynchronous completion.
 *
 * No target/map pointer is dereferenced after teardown. Only the CURRENT live
 * callback's ti/ctx are inspected; the synthetic submitted/observed reports
 * have no source or DM credential authority. There is deliberately no
 * success result, lower I/O, publication, ACK or external ABI.
 */
#if defined(SWAPZ_ROUND046_DM_LIFETIME_NONAUTHORITY_TEST) && \
    defined(SWAPZ_ROUND043_DM_REAL_MAP_INGRESS_OBSERVATION_TEST) && \
    defined(SWAPZ_ROUND041_DM_TARGET_INTERVAL_MAP_NONAUTHORITY_TEST) && \
    defined(SWAPZ_ROUND033_DM_ORIGINAL_BIO_GPL_LINK_TEST) && \
    defined(SWAPZ_ROUND032_BIO_COPY_VIEW_CI_ONLY)
/* ROUND046_DM_LIFETIME_HELPER_EXACT_START */
#define SWAPZ_ROUND046_SOURCE_MAPPED_AUTHENTICATED 0U

struct swapz_round046_dm_lifetime_report {
	unsigned long target_identity;
	unsigned long context_identity;
	swapz_u64 target_begin;
	swapz_u64 target_length;
	swapz_u64 target_relative_sector;
	swapz_u64 original_bdev_cookie;
	swapz_u64 original_physical_sector;
	swapz_u64 dm_device_cookie;
	swapz_u64 table_epoch;
	swapz_u64 callback_ticket;
	swapz_u32 map_generation;
	swapz_u32 extent_start_block;
	swapz_u32 gc_destination;
};

static __used noinline int swapz_round046_dm_lifetime_refuse(
		const struct dm_target *target, const struct swapz_dm *ctx,
		const struct bio *upper_bio,
		const struct swapz_round046_dm_lifetime_report *submitted,
		const struct swapz_round046_dm_lifetime_report *observed)
{
	sector_t target_relative_sector;

	if (!target || !ctx || !upper_bio)
		return -EINVAL;
	/*
	 * A missing source-to-current-table live reference is NOT replaceable
	 * with a zero/matching fake report. Production passes NULL here.
	 */
	if (!submitted || !observed)
		return -EOPNOTSUPP;
	if (target->private != ctx || ctx->target != target ||
	    !READ_ONCE(ctx->accepting) || !ctx->authority.maps ||
	    ctx->authority.maps != ctx->maps)
		return -ESTALE;
	if (bio_op(upper_bio) != REQ_OP_WRITE ||
	    !(upper_bio->bi_opf & REQ_SWAP) ||
	    upper_bio->bi_iter.bi_size != SWAPZ_BLOCK_BYTES ||
	    bio_sectors(upper_bio) != SWAPZ_SECTORS)
		return -EOPNOTSUPP;
	/* The original swapfile bdev/absolute LBA cannot substitute for the
	 * CURRENT DM target-relative eight-sector domain, even when equal.
	 */
	target_relative_sector = upper_bio->bi_iter.bi_sector;
	if (target_relative_sector % SWAPZ_SECTORS ||
	    target_relative_sector >= target->len ||
	    SWAPZ_SECTORS > target->len - target_relative_sector)
		return -ERANGE;
	if (target->len % SWAPZ_SECTORS ||
	    target->len / SWAPZ_SECTORS != ctx->logical_pages)
		return -ESTALE;
	/*
	 * All these values are host-synthetic observations, NOT an acquired
	 * dm_table SRCU/dtr reference or an ordered-owner GC map lease.
	 * Exact equality is a NEGATIVE CONTROL, not a positive credential.
	 */
	if (submitted->target_identity != (unsigned long)target ||
	    submitted->context_identity != (unsigned long)ctx ||
	    submitted->target_begin != target->begin ||
	    submitted->target_length != target->len ||
	    submitted->target_relative_sector != target_relative_sector ||
	    submitted->target_identity != observed->target_identity ||
	    submitted->context_identity != observed->context_identity ||
	    submitted->target_begin != observed->target_begin ||
	    submitted->target_length != observed->target_length ||
	    submitted->target_relative_sector != observed->target_relative_sector)
		return -ESTALE;
	if (!submitted->table_epoch || !submitted->callback_ticket ||
	    !submitted->dm_device_cookie ||
	    submitted->table_epoch != observed->table_epoch ||
	    submitted->callback_ticket != observed->callback_ticket ||
	    submitted->dm_device_cookie != observed->dm_device_cookie ||
	    submitted->map_generation != observed->map_generation ||
	    submitted->extent_start_block != observed->extent_start_block ||
	    submitted->gc_destination != observed->gc_destination)
		return -ESTALE;
	if (!submitted->original_bdev_cookie ||
	    !submitted->original_physical_sector ||
	    submitted->original_bdev_cookie != observed->original_bdev_cookie ||
	    submitted->original_physical_sector != observed->original_physical_sector)
		return -ESTALE;
	/* Not a live original source incarnation, table/GC/dtr retention,
	 * durable lower WRITE, current map publication or upper completion.
	 */
	return -EOPNOTSUPP;
}
/* ROUND046_DM_LIFETIME_HELPER_EXACT_END */
#endif /* SWAPZ_ROUND046_DM_LIFETIME_NONAUTHORITY_TEST */

/*
 * ROUND050: CI-ONLY, default-UNDEFINED, read-only negative observation of
 * future in-band lower-LZ4 staging. This is NOT a source slot reference, a
 * live dm_table/GC lease, a durable lower write or permission to ACK.
 * Production must never make a mapping/ACK decision from these scalars.
 */
#if defined(SWAPZ_ROUND050_DM_ONE_SHOT_NEGATIVE_TEST)
/* ROUND050_DM_ONE_SHOT_NEGATIVE_HELPER_START */
#define SWAPZ_ROUND050_SOURCE_MAPPED_AUTHENTICATED 0U

struct swapz_round050_dm_pending_report {
	unsigned long target_identity;
	unsigned long context_identity;
	unsigned long upper_bio_identity;
	swapz_u64 target_relative_sector;
	swapz_u64 original_bdev_cookie;
	swapz_u64 original_physical_sector;
	swapz_u64 table_epoch;
	swapz_u64 callback_ticket;
	swapz_u32 map_generation;
	swapz_u32 gc_epoch;
	swapz_u32 extent_start_block;
	swapz_u32 extent_blocks;
	swapz_u32 compressed_length;
	swapz_u32 lower_write_bytes;
	unsigned int lower_completion_count;
	unsigned int map_publications;
	unsigned int upper_ack_attempts;
	int lower_error;
	bool teardown_started;
	bool lower_write_durable;
	bool compressed_crc_valid;
	bool source_counted_owner_reported;
	bool current_table_lease_reported;
};

static __used noinline int swapz_round050_dm_one_shot_refuse(
		const struct dm_target *target, const struct swapz_dm *ctx,
		const struct bio *upper_bio,
		const struct swapz_round050_dm_pending_report *submitted,
		const struct swapz_round050_dm_pending_report *observed)
{
	sector_t target_relative_sector;

	if (!target || !ctx || !upper_bio)
		return -EINVAL;
	/* Even an in-band clone with no new source provenance must be refused. */
	if (!submitted || !observed)
		return -EOPNOTSUPP;
	/*
	 * Stop on an already-known teardown BEFORE dereferencing live target
	 * state. This is not a remedy for a previously freed ctx/ti pointer:
	 * the caller must be the genuine in-band core ->map owner. A late
	 * external callback is NEVER permitted to call this observer.
	 */
	if (submitted->teardown_started || observed->teardown_started)
		return -ESHUTDOWN;
	if (!READ_ONCE(ctx->accepting) || smp_load_acquire(&ctx->failed))
		return -ESHUTDOWN;
	if (target->private != ctx || ctx->target != target ||
	    !ctx->authority.maps || ctx->authority.maps != ctx->maps)
		return -ESTALE;
	if (bio_op(upper_bio) != REQ_OP_WRITE ||
	    !(upper_bio->bi_opf & REQ_SWAP) ||
	    upper_bio->bi_iter.bi_size != SWAPZ_BLOCK_BYTES ||
	    bio_sectors(upper_bio) != SWAPZ_SECTORS)
		return -ERANGE;

	/* Original swapfile absolute sectors NEVER replace relative DM sectors. */
	target_relative_sector = upper_bio->bi_iter.bi_sector;
	if (target_relative_sector % SWAPZ_SECTORS ||
	    target_relative_sector >= target->len ||
	    SWAPZ_SECTORS > target->len - target_relative_sector)
		return -ERANGE;
	if (target->len % SWAPZ_SECTORS ||
	    target->len / SWAPZ_SECTORS != ctx->logical_pages)
		return -ESTALE;

	/*
	 * Two matching snapshots may still refer to reloaded/reused targets,
	 * slot incarnation ABA or GC relocated extents. Equality is only an
	 * early REJECTION predicate, never positive current ownership.
	 */
	if (submitted->target_identity != (unsigned long)target ||
	    observed->target_identity != submitted->target_identity ||
	    submitted->context_identity != (unsigned long)ctx ||
	    observed->context_identity != submitted->context_identity ||
	    submitted->upper_bio_identity != (unsigned long)upper_bio ||
	    observed->upper_bio_identity != submitted->upper_bio_identity ||
	    submitted->target_relative_sector != target_relative_sector ||
	    observed->target_relative_sector != target_relative_sector ||
	    !submitted->table_epoch || !submitted->callback_ticket ||
	    submitted->table_epoch != observed->table_epoch ||
	    submitted->callback_ticket != observed->callback_ticket ||
	    submitted->map_generation != observed->map_generation ||
	    submitted->gc_epoch != observed->gc_epoch ||
	    submitted->extent_start_block != observed->extent_start_block ||
	    submitted->extent_blocks != observed->extent_blocks ||
	    !submitted->original_bdev_cookie ||
	    submitted->original_bdev_cookie != observed->original_bdev_cookie ||
	    !submitted->original_physical_sector ||
	    submitted->original_physical_sector != observed->original_physical_sector)
		return -ESTALE;
	if ((submitted->extent_blocks != 1U &&
	     submitted->extent_blocks != 2U &&
	     submitted->extent_blocks != 4U) ||
	    submitted->compressed_length == 0U ||
	    submitted->compressed_length > SWAPZ_MAX_COMPRESSED ||
	    submitted->compressed_length >
		    submitted->extent_blocks * SWAPZ_BLOCK_BYTES ||
	    submitted->extent_start_block >= ctx->physical_blocks ||
	    submitted->extent_blocks >
		    ctx->physical_blocks - submitted->extent_start_block)
		return -ERANGE;
	if (!submitted->compressed_crc_valid ||
	    !observed->compressed_crc_valid)
		return -EBADMSG;

	/* A second clone ACK or lower callback is terminally ineligible. */
	if (submitted->upper_ack_attempts || observed->upper_ack_attempts ||
	    submitted->lower_completion_count > 1U ||
	    observed->lower_completion_count > 1U)
		return -EALREADY;
	/* A numeric "durable" flag is NOT evidence of a real completed FUA. */
	if (!submitted->lower_write_durable ||
	    !observed->lower_write_durable ||
	    submitted->lower_completion_count != 1U ||
	    observed->lower_completion_count != 1U ||
	    submitted->lower_error || observed->lower_error ||
	    submitted->lower_write_bytes !=
		    submitted->extent_blocks * SWAPZ_BLOCK_BYTES ||
	    observed->lower_write_bytes != submitted->lower_write_bytes)
		return -EAGAIN;
	if (submitted->map_publications != 1U ||
	    observed->map_publications != 1U)
		return -EUCLEAN;

	/*
	 * Reported source counts, table tokens, callback tickets, checksums,
	 * one publication and zero ACKs are not real independently retained
	 * original MM/DM ownership. There is NO success or map/ACK mutation.
	 */
	return -EOPNOTSUPP;
}
/* ROUND050_DM_ONE_SHOT_NEGATIVE_HELPER_END */
#endif /* SWAPZ_ROUND050_DM_ONE_SHOT_NEGATIVE_TEST */

/*
 * Round052: test-only receipt for the EXISTING accepted NORMAL full-page
 * target-owned clone. Synthetic generation/extent arguments are REJECTION
 * predicates, NEVER an independently held current table/GC or source owner.
 * A simulated ACK transition does NOT call bio_endio(), submit lower I/O or
 * grant permission to pass zswap STORED bytes as an ordinary RAW_4096 BIO.
 * Callers must already own live ctx/target/bio while inspecting them; after
 * the terminal transition this helper only checks the local ticket state.
 */
#if defined(SWAPZ_ROUND052_DM_INTERNAL_ONE_SHOT_TEST)
/* ROUND052_DM_INTERNAL_TICKET_HELPER_START */
static __used noinline int swapz_round052_internal_ticket_step(
		const struct dm_target *target, const struct swapz_dm *ctx,
		const struct bio *upper_bio,
		struct swapz_round052_internal_ticket *ticket,
		enum swapz_round052_internal_event event,
		swapz_u32 map_generation, swapz_u32 gc_epoch,
		swapz_u32 extent_start_block, swapz_u32 extent_blocks,
		bool lower_durable, int lower_error)
{
	sector_t target_relative_sector;

	if (!ticket)
		return -EINVAL;
	/* Do not inspect ctx/bio after their sole terminal owner released them. */
	if (ticket->phase == SWAPZ_ROUND052_COMPLETED ||
	    ticket->phase == SWAPZ_ROUND052_ABORTED)
		return -EALREADY;
	if (event == SWAPZ_ROUND052_ABORT) {
		if (ticket->phase == SWAPZ_ROUND052_NOT_ACCEPTED)
			return -ENOENT;
		if (ticket->target != target || ticket->context != ctx ||
		    ticket->upper_bio != upper_bio)
			return -ESTALE;
		ticket->phase = SWAPZ_ROUND052_ABORTED;
		ticket->terminal_releases++;
		ticket->terminal_error = lower_error < 0 ? lower_error : -ECANCELED;
		return ticket->terminal_error;
	}
	if (!target || !ctx || !upper_bio)
		return -EINVAL;
	if (event == SWAPZ_ROUND052_ACCEPT) {
		if (ticket->phase != SWAPZ_ROUND052_NOT_ACCEPTED)
			return -EALREADY;
		if (!READ_ONCE(ctx->accepting) || smp_load_acquire(&ctx->failed))
			return -ESHUTDOWN;
		if (target->private != ctx || ctx->target != target ||
		    !ctx->maps || ctx->authority.maps != ctx->maps ||
		    target->len % SWAPZ_SECTORS ||
		    target->len / SWAPZ_SECTORS != ctx->logical_pages)
			return -ESTALE;
		if (bio_op(upper_bio) != REQ_OP_WRITE ||
		    !(upper_bio->bi_opf & REQ_SWAP) ||
		    upper_bio->bi_iter.bi_size != SWAPZ_BLOCK_BYTES ||
		    bio_sectors(upper_bio) != SWAPZ_SECTORS)
			return -ERANGE;
		target_relative_sector = upper_bio->bi_iter.bi_sector;
		if (target_relative_sector % SWAPZ_SECTORS ||
		    target_relative_sector >= target->len ||
		    SWAPZ_SECTORS > target->len - target_relative_sector ||
		    !map_generation || !gc_epoch ||
		    (extent_blocks != 1U && extent_blocks != 2U &&
		     extent_blocks != 4U) ||
		    extent_start_block >= ctx->physical_blocks ||
		    extent_blocks > ctx->physical_blocks - extent_start_block)
			return -ERANGE;
		ticket->target = target;
		ticket->context = ctx;
		ticket->upper_bio = upper_bio;
		ticket->target_relative_sector = target_relative_sector;
		ticket->map_generation = map_generation;
		ticket->gc_epoch = gc_epoch;
		ticket->extent_start_block = extent_start_block;
		ticket->extent_blocks = extent_blocks;
		ticket->phase = SWAPZ_ROUND052_ACCEPTED;
		return 0;
	}
	if (ticket->phase == SWAPZ_ROUND052_NOT_ACCEPTED)
		return -EPERM;
	if (ticket->target != target || ticket->context != ctx ||
	    ticket->upper_bio != upper_bio ||
	    ticket->target_relative_sector != upper_bio->bi_iter.bi_sector ||
	    ticket->map_generation != map_generation ||
	    ticket->gc_epoch != gc_epoch ||
	    ticket->extent_start_block != extent_start_block ||
	    ticket->extent_blocks != extent_blocks ||
	    target->private != ctx || ctx->target != target ||
	    !ctx->maps || ctx->authority.maps != ctx->maps)
		return -ESTALE;
	if (!READ_ONCE(ctx->accepting) || smp_load_acquire(&ctx->failed))
		return -ESHUTDOWN;
	if (event == SWAPZ_ROUND052_LOWER_COMPLETE) {
		if (ticket->phase != SWAPZ_ROUND052_ACCEPTED)
			return -EALREADY;
		if (lower_error < 0) {
			ticket->phase = SWAPZ_ROUND052_ABORTED;
			ticket->terminal_releases++;
			ticket->terminal_error = lower_error;
			return lower_error;
		}
		if (lower_error || !lower_durable)
			return -EAGAIN;
		ticket->lower_callbacks++;
		ticket->phase = SWAPZ_ROUND052_LOWER_DONE;
		return 0;
	}
	if (event == SWAPZ_ROUND052_PUBLISH) {
		if (ticket->phase != SWAPZ_ROUND052_LOWER_DONE)
			return -EAGAIN;
		ticket->map_publications++;
		ticket->phase = SWAPZ_ROUND052_PUBLISHED;
		return 0;
	}
	if (event == SWAPZ_ROUND052_ACK) {
		if (ticket->phase != SWAPZ_ROUND052_PUBLISHED ||
		    ticket->map_publications != 1U ||
		    ticket->lower_callbacks != 1U)
			return -EAGAIN;
		ticket->upper_ack_attempts++;
		ticket->terminal_releases++;
		ticket->phase = SWAPZ_ROUND052_COMPLETED;
		return 0;
	}
	return -EINVAL;
}
/* ROUND052_DM_INTERNAL_TICKET_HELPER_END */
#endif /* SWAPZ_ROUND052_DM_INTERNAL_ONE_SHOT_TEST */

/* Test-only lifecycle ordering; no actual lower I/O, mapping or ACK. */
#if defined(SWAPZ_ROUND053_DM_ACCEPTED_BIO_LIFECYCLE_TEST)
/* ROUND053_DM_ACCEPTED_LIFECYCLE_HELPER_START */
static __used noinline int swapz_round053_internal_receipt_step(
		struct swapz_round053_internal_receipt *receipt,
		const struct swapz_round053_internal_observation *observation,
		enum swapz_round053_internal_event event,
		bool lower_durable, int lower_error)
{
	const struct dm_target *target;
	const struct swapz_dm *ctx;
	const struct bio *upper_bio;

	if (!receipt)
		return -EINVAL;
	/* After terminal release, never dereference ctx, target or upper BIO. */
	if (receipt->phase == SWAPZ_ROUND053_COMPLETED ||
	    receipt->phase == SWAPZ_ROUND053_ABORTED)
		return -EALREADY;
	if (event == SWAPZ_ROUND053_ABORT) {
		if (receipt->phase == SWAPZ_ROUND053_NOT_ACCEPTED)
			return -ENOENT;
		if (observation &&
		    (receipt->target != observation->target ||
		     receipt->context != observation->context ||
		     receipt->upper_bio != observation->upper_bio))
			return -ESTALE;
		/* Round054: a late cancellation may reuse all three addresses.
		 * Compare the recorded incarnation without dereferencing them.
		 * A NULL observation remains reserved for the receipt owner.
		 */
		if (observation &&
		    (observation->target_relative_sector != receipt->target_relative_sector ||
		     observation->map_generation != receipt->map_generation ||
		     observation->gc_epoch != receipt->gc_epoch ||
		     observation->extent_start_block != receipt->extent_start_block ||
		     observation->extent_blocks != receipt->extent_blocks ||
		     receipt->synthetic_lease_token != observation->synthetic_lease_token))
			return -ESTALE;
		receipt->phase = SWAPZ_ROUND053_ABORTED;
		receipt->terminal_releases++;
		receipt->terminal_error = lower_error < 0 ? lower_error : -ECANCELED;
		return receipt->terminal_error;
	}
	if (!observation || !observation->target || !observation->context ||
	    !observation->upper_bio)
		return -EINVAL;
	target = observation->target;
	ctx = observation->context;
	upper_bio = observation->upper_bio;
	if (event == SWAPZ_ROUND053_ACCEPT) {
		if (receipt->phase != SWAPZ_ROUND053_NOT_ACCEPTED)
			return -EALREADY;
		if (!READ_ONCE(ctx->accepting) || smp_load_acquire(&ctx->failed))
			return -ESHUTDOWN;
		if (!observation->synthetic_live_lease ||
		    !observation->worker_owns_bio || observation->dtr_started ||
		    !observation->synthetic_lease_token ||
		    target->private != ctx || ctx->target != target ||
		    !ctx->maps || ctx->authority.maps != ctx->maps ||
		    target->len % SWAPZ_SECTORS ||
		    target->len / SWAPZ_SECTORS != ctx->logical_pages)
			return -ESTALE;
		/* NORMAL RAW is the original uncompressed whole page, never STORED. */
		if (observation->external_stored ||
		    observation->original_uncompressed_bytes != SWAPZ_BLOCK_BYTES)
			return -EOPNOTSUPP;
		if (bio_op(upper_bio) != REQ_OP_WRITE ||
		    !(upper_bio->bi_opf & REQ_SWAP) ||
		    upper_bio->bi_iter.bi_size != SWAPZ_BLOCK_BYTES ||
		    bio_sectors(upper_bio) != SWAPZ_SECTORS)
			return -ERANGE;
		if (observation->target_relative_sector !=
			    upper_bio->bi_iter.bi_sector ||
		    observation->target_relative_sector % SWAPZ_SECTORS ||
		    observation->target_relative_sector >= target->len ||
		    SWAPZ_SECTORS > target->len -
			    observation->target_relative_sector ||
		    !observation->map_generation || !observation->gc_epoch ||
		    (observation->extent_blocks != 1U &&
		     observation->extent_blocks != 2U &&
		     observation->extent_blocks != 4U) ||
		    observation->extent_start_block >= ctx->physical_blocks ||
		    observation->extent_blocks > ctx->physical_blocks -
			    observation->extent_start_block)
			return -ERANGE;
		receipt->target = target;
		receipt->context = ctx;
		receipt->upper_bio = upper_bio;
		receipt->target_relative_sector = observation->target_relative_sector;
		receipt->map_generation = observation->map_generation;
		receipt->gc_epoch = observation->gc_epoch;
		receipt->extent_start_block = observation->extent_start_block;
		receipt->extent_blocks = observation->extent_blocks;
		receipt->synthetic_lease_token = observation->synthetic_lease_token;
		receipt->phase = SWAPZ_ROUND053_LOWER_PENDING;
		return 0;
	}
	if (receipt->phase == SWAPZ_ROUND053_NOT_ACCEPTED)
		return -EPERM;
	/* The caller MUST independently hold all real objects during this check. */
	if (!observation->synthetic_live_lease || observation->dtr_started)
		return -ESHUTDOWN;
	if (!observation->worker_owns_bio ||
	    receipt->target != target || receipt->context != ctx ||
	    receipt->upper_bio != upper_bio ||
	    receipt->target_relative_sector != observation->target_relative_sector ||
	    receipt->target_relative_sector != upper_bio->bi_iter.bi_sector ||
	    receipt->map_generation != observation->map_generation ||
	    receipt->gc_epoch != observation->gc_epoch ||
	    receipt->extent_start_block != observation->extent_start_block ||
	    receipt->extent_blocks != observation->extent_blocks ||
	    observation->synthetic_lease_token != receipt->synthetic_lease_token ||
	    target->private != ctx || ctx->target != target ||
	    !ctx->maps || ctx->authority.maps != ctx->maps)
		return -ESTALE;
	/* Closing new admission must NOT cancel a still-owned accepted worker. */
	if (smp_load_acquire(&ctx->failed))
		return -ESHUTDOWN;
	if (event == SWAPZ_ROUND053_LOWER_COMPLETE) {
		if (receipt->phase != SWAPZ_ROUND053_LOWER_PENDING)
			return -EALREADY;
		if (lower_error < 0) {
			receipt->phase = SWAPZ_ROUND053_ABORTED;
			receipt->terminal_releases++;
			receipt->terminal_error = lower_error;
			return lower_error;
		}
		if (lower_error || !lower_durable)
			return -EAGAIN;
		receipt->lower_callbacks++;
		receipt->phase = SWAPZ_ROUND053_DURABLE;
		return 0;
	}
	if (event == SWAPZ_ROUND053_PUBLISH) {
		if (receipt->phase != SWAPZ_ROUND053_DURABLE)
			return -EAGAIN;
		receipt->map_publications++;
		receipt->phase = SWAPZ_ROUND053_MAPPED;
		return 0;
	}
	if (event == SWAPZ_ROUND053_ACK) {
		if (receipt->phase != SWAPZ_ROUND053_MAPPED ||
		    receipt->lower_callbacks != 1U ||
		    receipt->map_publications != 1U)
			return -EAGAIN;
		receipt->upper_ack_attempts++;
		receipt->terminal_releases++;
		receipt->phase = SWAPZ_ROUND053_COMPLETED;
		return 0;
	}
	return -EINVAL;
}
/* ROUND053_DM_ACCEPTED_LIFECYCLE_HELPER_END */
#endif /* SWAPZ_ROUND053_DM_ACCEPTED_BIO_LIFECYCLE_TEST */


#if defined(SWAPZ_ROUND088_SELECTED_DM_CANDIDATE_TEST)
/*
 * Dormant target-side insertion at the genuine incoming FIFO boundary.
 * No normal Kbuild definition, registered carrier or activation interface.
 */
/* ROUND088_SELECTED_DM_GUARD_BEGIN */
/* Identity values are supplied by a future retained core carrier and observed
 * target registration, not inferred from sector, pointers or REQ_SWAP.
 * No broker operation is permitted under the target's queue_lock.
 */
struct swapz_round088_candidate {
	const void *origin;
	const void *clone;
	const void *target;
	const void *table;
	u64 table_epoch;
	u64 target_epoch;
	u64 generation;
};

static int swapz_round088_claim_refuse(
		const struct swapz_round088_candidate *candidate,
		const struct swapz_round088_candidate *observed,
		bool accepting, bool failed, bool fresh_descriptor)
{
	if (!accepting || failed)
		return -ESHUTDOWN;
	if (!fresh_descriptor)
		return -EALREADY;
	if (!candidate || !observed)
		return -EOPNOTSUPP;
	if (!candidate->origin || !candidate->clone ||
	    candidate->origin == candidate->clone ||
	    candidate->origin != observed->origin ||
	    candidate->clone != observed->clone ||
	    !candidate->target || candidate->target != observed->target ||
	    !candidate->table || candidate->table != observed->table ||
	    !candidate->table_epoch || candidate->table_epoch != observed->table_epoch ||
	    !candidate->target_epoch || candidate->target_epoch != observed->target_epoch ||
	    !candidate->generation || candidate->generation != observed->generation)
		return -ESTALE;
	/* Matching identities alone do not authorize ownership. A broker
	 * claim/revocation primitive valid under queue_lock is still missing.
	 */
	return -EOPNOTSUPP;
}
/* ROUND088_SELECTED_DM_GUARD_END */

/* Registration is metadata only, not authentication. A future caller must
 * supply the actual selected ti under core SRCU plus an independently retained
 * broker capability and trusted route epochs. No caller exists in this tree.
 * The target never stores a raw external target/table pointer or broker ref.
 * Publish once, never reuse a revoked epoch. One CAS attempt; no wait.
 */
static __maybe_unused int swapz_round089_register_route(
		struct dm_target *ti, u64 broker_session, u64 table_epoch,
		u64 target_epoch, struct swapz_round089_route *published)
{
	struct swapz_dm *ctx;
	unsigned long flags;
	s64 previous;
	int error = -EAGAIN;

	if (!published)
		return -EINVAL;
	*published = (struct swapz_round089_route){};
	if (!ti)
		return -EINVAL;
	ctx = ti->private;
	if (!ctx || ctx->target != ti || !ti->table || ti->begin ||
	    !broker_session || !table_epoch || !target_epoch)
		return -EINVAL;

	spin_lock_irqsave(&ctx->queue_lock, flags);
	if (!ctx->accepting || READ_ONCE(ctx->failed)) {
		error = -ESHUTDOWN;
		goto out;
	}
	if (ctx->original_route.registration_epoch
#if defined(SWAPZ_ROUND102_CONTROLLER_TEST)
	    || ctx->original_retained_scope.identity || ctx->original_scope_file
#endif
	   ) {
		error = -EALREADY;
		goto out;
	}
	previous = atomic64_read(&swapz_round089_route_sequence);
	if (previous < 0 || previous == S64_MAX) {
		error = -EOVERFLOW;
		goto out;
	}
	if (atomic64_cmpxchg(&swapz_round089_route_sequence, previous,
			    previous + 1) != previous)
		goto out;
	ctx->original_route = (struct swapz_round089_route){
		.broker_session = broker_session,
		.table_epoch = table_epoch,
		.target_epoch = target_epoch,
		.registration_epoch = (u64)(previous + 1),
	};
	*published = ctx->original_route;
	error = 0;
out:
	spin_unlock_irqrestore(&ctx->queue_lock, flags);
	return error;
}

/* A retained core candidate must carry this value snapshot. A match only
 * proves local registry freshness, not broker state or source authenticity.
 */
static bool swapz_round089_route_matches_locked(
		struct swapz_dm *ctx, const struct swapz_round089_route *route)
{
	const struct swapz_round089_route *current_route = &ctx->original_route;

	lockdep_assert_held(&ctx->queue_lock);
	return route && current_route->registration_epoch &&
	       route->registration_epoch == current_route->registration_epoch &&
	       route->broker_session == current_route->broker_session &&
	       route->table_epoch == current_route->table_epoch &&
	       route->target_epoch == current_route->target_epoch;
}

/* Original core validation runs in the selected map SRCU scope, before
 * queue_lock. No carrier exists yet; no caller may synthesize one.
 */
#if defined(SWAPZ_ROUND089_ORIGINAL_DM_CORE_TEST)
extern bool dm_swapz_round088_clone_matches(struct dm_target *ti,
		struct bio *clone, const struct bio *expected_origin);
#endif

static bool swapz_round089_core_matches(struct dm_target *ti, struct bio *bio,
		const struct swapz_round088_candidate *candidate)
{
#if defined(SWAPZ_ROUND089_ORIGINAL_DM_CORE_TEST)
	return candidate && candidate->clone == bio &&
	       candidate->target == ti && candidate->table == ti->table &&
	       dm_swapz_round088_clone_matches(ti, bio, candidate->origin);
#else
	/* Standalone target-only candidate build has no patched core. */
	(void)ti;
	(void)bio;
	(void)candidate;
	return false;
#endif
}

static int swapz_round088_try_claim_locked(
		struct dm_target *ti, struct swapz_dm *ctx,
		struct swapz_bio_ref *entry,
		const struct swapz_round088_candidate *candidate,
		const struct swapz_round088_candidate *observed,
		const struct swapz_round089_route *route, bool core_matches)
{
	struct bio *bio = entry->bio;
	struct bio_vec vec;
	sector_t sector = bio->bi_iter.bi_sector;
	bool fresh_descriptor = list_empty(&entry->list) &&
		list_empty(&entry->preparation_list) && !entry->prepared_page;

	lockdep_assert_held(&ctx->queue_lock);
	if (!ctx->accepting || READ_ONCE(ctx->failed))
		return -ESHUTDOWN;
	if (!fresh_descriptor)
		return -EALREADY;
	if (!core_matches || !swapz_round089_route_matches_locked(ctx, route))
		return -EOPNOTSUPP;
	if (!observed || observed->table_epoch != route->table_epoch ||
	    observed->target_epoch != route->target_epoch)
		return -ESTALE;
	if (ctx->target != ti || !ti->table || ti->begin ||
	    ti->len < SWAPZ_SECTORS || sector > ti->len - SWAPZ_SECTORS ||
	    sector % SWAPZ_SECTORS || sector / SWAPZ_SECTORS >= ctx->logical_pages ||
	    bio_op(bio) != REQ_OP_WRITE || !(bio->bi_opf & REQ_SWAP) ||
	    (bio->bi_opf & (REQ_PREFLUSH | REQ_FUA | REQ_NOWAIT | REQ_POLLED)) ||
	    bio->bi_iter.bi_size != SWAPZ_BLOCK_BYTES ||
	    bio->bi_iter.bi_idx || bio->bi_iter.bi_offset)
		return -EOPNOTSUPP;
	vec = bio_iter_iovec(bio, bio->bi_iter);
	if (!vec.bv_page || vec.bv_offset || vec.bv_len != SWAPZ_BLOCK_BYTES ||
	    PageCompound(vec.bv_page))
		return -EOPNOTSUPP;
	if (observed && (observed->clone != bio || observed->target != ti ||
			 observed->table != ti->table))
		return -ESTALE;

	/* Broker reserve/claim/put prohibit foreign locks. Do not call any
	 * of them here, even the trylock claim. The missing adapter must
	 * atomically claim the retained carrier, arbitrate revoke, and move
	 * one reference into this descriptor with NO fallible step before
	 * list_add_tail(). Until then, even a matched snapshot is refused.
	 */
	return swapz_round088_claim_refuse(candidate, observed,
			ctx->accepting, READ_ONCE(ctx->failed), fresh_descriptor);
}

#endif /* SWAPZ_ROUND088_SELECTED_DM_CANDIDATE_TEST */

#if defined(SWAPZ_ROUND090_SELECTED_DM_COMPOSITION_TEST)
extern const struct bio *dm_swapz_round090_selected_origin(struct dm_target *,
							 struct bio *);
extern bool dm_swapz_round090_route_live(struct dm_target *,
				       struct block_device *, sector_t);

/* Sleepable lifecycle writers; producer readers use RCU and one queue
 * trylock. Only actual resumed target instances enter this registry.
 */
static LIST_HEAD(swapz_round090_targets);
static DEFINE_MUTEX(swapz_round090_registry_mutex);

static void swapz_round090_publish_target(struct swapz_dm *ctx)
{
	mutex_lock(&swapz_round090_registry_mutex);
	if (!ctx->original_listed) {
		list_add_tail_rcu(&ctx->original_registry, &swapz_round090_targets);
		ctx->original_listed = true;
	}
	mutex_unlock(&swapz_round090_registry_mutex);
}

#if defined(SWAPZ_ROUND094_TARGET_OWNER_TEST)
/* ROUND094_OWNER_CLOSE_BEGIN */
#if defined(SWAPZ_ROUND097_GATED_TARGET_TEST)
/* Lifecycle only after unpublish/grace and work joins. This is target debt,
 * not broker debt. The permanent owner may still hold independent tickets.
 */
static bool swapz_round097_target_debt_free(const struct swapz_dm *ctx)
{
	return !ctx->original_listed && !ctx->original_route.registration_epoch &&
	       !ctx->original_snapshot_epoch && !ctx->original_storage &&
	       !ctx->original_gated_storage && !ctx->original_decoder_bridge &&
	       !ctx->original_decode_scratch && !ctx->original_decode_verified &&
	       !ctx->original_storage_ready && !ctx->original_bridge_ready &&
	       !ctx->original_retired_cap.broker && !ctx->original_cap.broker &&
	       !ctx->original_release_ref.broker &&
	       !atomic_read(&ctx->original_release_busy);
}
#endif
/* No target spinlock or ordered_owner held. On EBUSY the built-in owner
 * stays closed with its arrays intact; retain only the identity for retry.
 */
static int swapz_round094_close_owner(struct swapz_dm *ctx,
		struct swapz_ticket_cap *cap, bool finish)
{
	int error;

#if defined(SWAPZ_ROUND097_GATED_TARGET_TEST)
	if (cap->broker && (cap->session != ctx->original_owner_session ||
			   cap->epoch != ctx->original_owner_epoch))
		return -ESTALE;
#endif
	if (!ctx->original_owner_session)
		return 0;
	if (!ctx->original_owner_closing) {
		error = swapz_mm_broker_owner_begin_close(ctx->original_owner_session,
							 ctx->original_owner_epoch);
		if (error)
			return error;
		ctx->original_owner_closing = true;
	}
	if (cap->broker) {
		error = swapz_ticket_broker_put(cap);
		if (error)
			return error;
	}
	if (!finish)
		return 0;
	error = swapz_mm_broker_owner_finish_close(ctx->original_owner_session,
						  ctx->original_owner_epoch);
	if (!error) {
		ctx->original_owner_session = 0;
		ctx->original_owner_epoch = 0;
		ctx->original_owner_closing = false;
	}
	return error;
}
#if defined(SWAPZ_ROUND097_GATED_TARGET_TEST)
/* Only this exact call to the selected R096 built-in finish can transfer
 * remaining independent debt. begin_close and cap put already succeeded.
 * The staged finish arms retry before inspecting entrant or ticket debt;
 * any other errno (including ESTALE) retains identity and fails closed.
 */
static int swapz_round097_finish_owner(struct swapz_dm *ctx)
{
	int error;

	if (!ctx->original_owner_session)
		return 0;
	if (!ctx->original_owner_closing || !ctx->original_owner_epoch ||
	    !swapz_round097_target_debt_free(ctx))
		return -EBUSY;
	error = swapz_round094_close_owner(ctx, &ctx->original_retired_cap, true);
	if (error == -EBUSY && ctx->original_target_drained) {
		ctx->original_retry_transferred = true;
		ctx->original_owner_session = 0;
		ctx->original_owner_epoch = 0;
		ctx->original_owner_closing = false;
		return 0; /* permanent built-in work owns this exact closed session */
	}
	return error;
}
#endif
/* ROUND094_OWNER_CLOSE_END */
#endif

static void swapz_round090_cap_release_work(struct work_struct *work)
{
	struct swapz_dm *ctx = container_of(work, struct swapz_dm,
					 original_cap_release_work);

#if defined(SWAPZ_ROUND094_TARGET_OWNER_TEST)
	if (ctx->original_owner_session) {
		ctx->original_teardown_error =
			swapz_round094_close_owner(ctx, &ctx->original_retired_cap, false);
		return;
	}
#endif
	if (ctx->original_retired_cap.broker)
		WARN_ON_ONCE(swapz_ticket_broker_put(&ctx->original_retired_cap));
}

static void swapz_round090_unpublish_target(struct swapz_dm *ctx)
{
	bool release_cap;
	unsigned long flags;

	mutex_lock(&swapz_round090_registry_mutex);
	if (ctx->original_listed) {
		list_del_rcu(&ctx->original_registry);
		synchronize_rcu();
		INIT_LIST_HEAD(&ctx->original_registry);
		ctx->original_listed = false;
	}
	spin_lock_irqsave(&ctx->queue_lock, flags);
	/* Core may hold suspend_lock during drain/dtr. Move the independent
	 * capability to work instead of taking the broker lock here.
	 * Lifecycle calls serialize; no new binding until later resume.
	 */
	release_cap = ctx->original_cap.broker != NULL;
#if defined(SWAPZ_ROUND102_CONTROLLER_TEST)
	/* Registry removal joins readers, not retained scope or external debt. */
	if ((ctx->original_retained_scope.identity || ctx->original_scope_file)
#if defined(SWAPZ_ROUND104_INTEGRATION_TEST)
	    && !ctx->original_scope_mm_revoked
#endif
	   )
		release_cap = false;
#endif
	if (release_cap) {
		ctx->original_retired_cap = ctx->original_cap;
		ctx->original_cap = (struct swapz_ticket_cap){};
	}
	spin_unlock_irqrestore(&ctx->queue_lock, flags);
	mutex_unlock(&swapz_round090_registry_mutex);
	if (release_cap) {
		queue_work(system_unbound_wq, &ctx->original_cap_release_work);
		flush_work(&ctx->original_cap_release_work);
	}
}

/* Setup-only adapter: independent owner must keep broker arrays/code live
 * through the RCU grace and all MM carrier/claimed leases. No current caller
 * supplies that lifetime. Caller must be sleepable and outside all foreign
 * locks; serialize against target lifecycle. Registration is not authentication.
 */
static __maybe_unused int swapz_round090_bind_capability(
		struct dm_target *ti, struct swapz_ticket_broker *broker,
		u64 session, u64 table_epoch, u64 target_epoch)
{
	struct swapz_dm *ctx;
	struct swapz_ticket_cap cap = {};
	struct swapz_round089_route route;
	unsigned long flags;
	int error;

	if (!ti || !ti->private)
		return -EINVAL;
	ctx = ti->private;
	error = swapz_ticket_broker_try_get(broker, session, table_epoch, &cap);
	if (error)
		return error;
	error = swapz_round089_register_route(ti, session, table_epoch,
					    target_epoch, &route);
	if (!error) {
		spin_lock_irqsave(&ctx->queue_lock, flags);
		if (!ctx->accepting || ctx->failed || ctx->original_cap.broker ||
		    !swapz_round089_route_matches_locked(ctx, &route)) {
			/* Roll back only this attempt's published incarnation. A
			 * concurrent revoke or replacement must not be undone.
			 * The uninstalled capability is released after unlock.
			 */
			if (swapz_round089_route_matches_locked(ctx, &route))
				swapz_round089_revoke_route_locked(ctx);
			error = -ESTALE;
		} else {
			ctx->original_cap = cap;
			cap = (struct swapz_ticket_cap){};
		}
		spin_unlock_irqrestore(&ctx->queue_lock, flags);
	}
	if (cap.broker)
		WARN_ON_ONCE(swapz_ticket_broker_put(&cap));
	return error;
}

/* ROUND090_DESTINATION_CREDIT_BEGIN */
/* The frozen shared storage preflight is ordered-owner-only and does not
 * reserve an extent, sidecar slot, decoder lease or generation. No map-time
 * admission credit or generation fence exists. Do not read a worker-owned
 * map generation under queue_lock or manufacture a route generation.
 * This precise adapter remains a hard decline until all four reservations
 * and their revocation semantics can be implemented together.
 */
#if !defined(SWAPZ_ROUND094_TARGET_OWNER_TEST)
static bool swapz_round090_destination_credit(const struct swapz_dm *ctx,
		u64 logical, swapz_u8 codec, swapz_u32 length,
		u64 *generation, u64 *gc_epoch)
{
	(void)ctx;
	(void)logical;
	(void)codec;
	(void)length;
	*generation = 0;
	*gc_epoch = 0;
	return false;
}
#endif
/* ROUND090_DESTINATION_CREDIT_END */

#if defined(SWAPZ_ROUND094_TARGET_OWNER_TEST)
/* ROUND094_SETUP_BEGIN */
/* One active built-in owner returns one counted capability. Transfer that
 * exact cap, do not take a second route capability. Session/epoch are issued
 * by the built-in owner; target incarnation is independently allocated here.
 */
static atomic64_t swapz_round094_target_sequence = ATOMIC64_INIT(0);

static int swapz_round094_install_owner(struct swapz_dm *ctx,
		struct swapz_ticket_cap *cap)
{
	struct swapz_round089_route route;
	unsigned long flags;
	s64 previous;
	int error;

	previous = atomic64_read(&swapz_round094_target_sequence);
	if (previous < 0 || previous == S64_MAX)
		return -EOVERFLOW;
	if (atomic64_cmpxchg(&swapz_round094_target_sequence, previous,
			     previous + 1) != previous)
		return -EAGAIN;
	error = swapz_round089_register_route(ctx->target, cap->session,
					     cap->epoch, (u64)(previous + 1), &route);
	if (error)
		return error;
	spin_lock_irqsave(&ctx->queue_lock, flags);
	if (!ctx->accepting || ctx->failed || ctx->original_cap.broker ||
	    !swapz_round089_route_matches_locked(ctx, &route)) {
		if (swapz_round089_route_matches_locked(ctx, &route))
			swapz_round089_revoke_route_locked(ctx);
		error = -ESTALE;
	} else {
		ctx->original_cap = *cap;
		*cap = (struct swapz_ticket_cap){};
	}
	spin_unlock_irqrestore(&ctx->queue_lock, flags);
	return error;
}

#if defined(SWAPZ_ROUND097_GATED_TARGET_TEST)
/* Module-lifetime gate. Never reinitialize on target resume. All entry is
 * through a retained target under ordered_owner, joined before close; the
 * built-in broker serializes the sole active binding across targets.
 */
static struct swapz_original_decoder_shared_gate swapz_round097_decoder_gate;

static int swapz_round097_reserve_epoch(void *opaque, swapz_u64 *epoch)
{
	struct swapz_dm *ctx = opaque;
	const struct swapz_ticket_cap *cap = &ctx->original_retired_cap;

	lockdep_assert_held(&ctx->ordered_owner);
	if (!epoch || ctx->original_epoch_consumed || !cap->broker ||
	    !cap->session || cap->session != cap->epoch ||
	    cap->session != ctx->original_owner_session ||
	    cap->epoch != ctx->original_owner_epoch || ctx->original_owner_closing)
		return -ESTALE;
	ctx->original_epoch_consumed = true;
	*epoch = cap->session;
	return 0;
}
#endif
/* All decoder/storage calls serialized by ordered_owner. Close before
 * freeing any callback storage; errors retain the still-owned allocations.
 */
static int swapz_round094_close_storage(struct swapz_dm *ctx)
{
	int error;

	lockdep_assert_held(&ctx->ordered_owner);
#if defined(SWAPZ_ROUND097_GATED_TARGET_TEST)
	if (ctx->original_gated_storage) {
		struct swapz_shared_storage_decoder *storage = ctx->original_gated_storage;

		if (ctx->original_storage_ready) {
			error = swapz_shared_storage_decoder_close(storage);
			if (error)
				return error;
		} else if (swapz_round097_decoder_gate.owner == &storage->provider ||
			   ctx->authority.original == &storage->storage.owner) {
			/* Failed init/close can retain a quarantined provider. */
			return -EUCLEAN;
		}
		ctx->original_storage_ready = false;
		ctx->original_storage = NULL;
		ctx->original_gated_storage = NULL;
		vfree(storage);
	}
	vfree(ctx->original_decode_verified);
	vfree(ctx->original_decode_scratch);
	ctx->original_decode_verified = NULL;
	ctx->original_decode_scratch = NULL;
	return 0;
#else
	if (ctx->original_storage_ready) {
		error = swapz_shared_storage_close(ctx->original_storage);
		if (error)
			return error;
		ctx->original_storage_ready = false;
	}
	if (ctx->original_bridge_ready) {
		error = swapz_original_decoder_bridge_close(ctx->original_decoder_bridge);
		if (error)
			return error;
		ctx->original_bridge_ready = false;
	}
	vfree(ctx->original_decode_verified);
	vfree(ctx->original_decode_scratch);
	vfree(ctx->original_storage);
	vfree(ctx->original_decoder_bridge);
	ctx->original_decode_verified = NULL;
	ctx->original_decode_scratch = NULL;
	ctx->original_storage = NULL;
	ctx->original_decoder_bridge = NULL;
	return 0;
#endif
}

static int swapz_round094_open_storage(struct swapz_dm *ctx)
{
#if defined(SWAPZ_ROUND097_GATED_TARGET_TEST)
	const struct swapz_shared_storage_decoder_ops ops = {
		.context = ctx,
		.write = swapz_round090_storage_write,
		.read = swapz_round090_storage_read,
		.flush = swapz_round090_storage_flush,
		.reserve_epoch = swapz_round097_reserve_epoch,
		.gate = &swapz_round097_decoder_gate,
		.session = ctx->original_owner_session,
		.broker_epoch = ctx->original_owner_epoch,
	};
	int error;

	lockdep_assert_held(&ctx->ordered_owner);
	if (ctx->original_storage || ctx->original_gated_storage ||
	    ctx->original_decoder_bridge || !ctx->original_retired_cap.broker ||
	    ctx->original_epoch_consumed)
		return -EBUSY;
	ctx->original_gated_storage = vzalloc(sizeof(*ctx->original_gated_storage));
	ctx->original_decode_scratch = vzalloc(SWAPZ_BLOCK_BYTES);
	ctx->original_decode_verified = vzalloc(SWAPZ_BLOCK_BYTES);
	if (!ctx->original_gated_storage || !ctx->original_decode_scratch ||
	    !ctx->original_decode_verified)
		return -ENOMEM;
	error = swapz_shared_storage_decoder_init(ctx->original_gated_storage,
			&ctx->authority, &ops);
	if (!error) {
		ctx->original_storage = &ctx->original_gated_storage->storage;
		ctx->original_storage_ready = true;
	}
	return error;
#else
	struct swapz_original_storage_ops lower = {
		.context = ctx,
		.write = swapz_round090_storage_write,
		.read = swapz_round090_storage_read,
		.flush = swapz_round090_storage_flush,
	};
	struct swapz_original_storage_ops wrapped = {};
	int error;

	lockdep_assert_held(&ctx->ordered_owner);
	if (ctx->original_storage || ctx->original_decoder_bridge)
		return -EBUSY;
	ctx->original_storage = vzalloc(sizeof(*ctx->original_storage));
	ctx->original_decoder_bridge = vzalloc(sizeof(*ctx->original_decoder_bridge));
	ctx->original_decode_scratch = vzalloc(SWAPZ_BLOCK_BYTES);
	ctx->original_decode_verified = vzalloc(SWAPZ_BLOCK_BYTES);
	if (!ctx->original_storage || !ctx->original_decoder_bridge ||
	    !ctx->original_decode_scratch || !ctx->original_decode_verified)
		return -ENOMEM;
	error = swapz_original_decoder_bridge_init(ctx->original_decoder_bridge,
						    &lower, &wrapped);
	if (error)
		return error;
	ctx->original_bridge_ready = true;
	error = swapz_shared_storage_init(ctx->original_storage, &ctx->authority,
					  &wrapped);
	if (!error)
		ctx->original_storage_ready = true;
	return error;
#endif
}

static int swapz_round094_setup(struct swapz_dm *ctx)
{
	struct swapz_ticket_cap cap = {};
	int error, cleanup_error;

	if (!ctx->original_trial || ctx->failed)
		return -EOPNOTSUPP;
#if defined(SWAPZ_ROUND102_CONTROLLER_TEST)
	if (ctx->original_retained_scope.identity || ctx->original_scope_file)
		return -EBUSY;
#if defined(SWAPZ_ROUND104_INTEGRATION_TEST)
	if (ctx->original_scope_used_session)
		return -EALREADY; /* one-shot; no new owner after exact retirement */
#endif
#endif
	if (ctx->original_cap.broker)
		return -EALREADY;
	/* Refuse reuse of an unsuccessfully closed storage/decoder lifetime. */
#if defined(SWAPZ_ROUND097_GATED_TARGET_TEST)
	if (ctx->original_gated_storage || ctx->original_storage ||
	    ctx->original_decoder_bridge)
		return -EBUSY;
	/* No new provider is bound until the exact old owner has finished.
	 * On an autonomous transfer the saved identity is already zero;
	 * owner_open independently refuses while the old work/debt persists.
	 */
	error = swapz_round097_finish_owner(ctx);
	if (error)
		return error;
	error = swapz_mm_broker_owner_open(SWAPZ_ROUND094_BROKER_SLOTS,
			SWAPZ_MAX_COMPRESSED,
			(u64)SWAPZ_ROUND094_BROKER_SLOTS * SWAPZ_MAX_COMPRESSED, &cap);
	if (error)
		return error;
	ctx->original_owner_session = cap.session;
	ctx->original_owner_epoch = cap.epoch;
	ctx->original_epoch_consumed = false;
	ctx->original_retry_transferred = false;
	ctx->original_retired_cap = cap;
	cap = (struct swapz_ticket_cap){};
	mutex_lock(&ctx->ordered_owner);
	error = swapz_round094_open_storage(ctx);
	mutex_unlock(&ctx->ordered_owner);
	if (!error)
		error = swapz_round094_install_owner(ctx, &ctx->original_retired_cap);
	if (!error) {
		mutex_lock(&ctx->ordered_owner);
		swapz_round094_publish_generations(ctx);
		mutex_unlock(&ctx->ordered_owner);
		return 0;
	}
	/* No route was published by setup_work on error. Fence exact cap,
	 * retain any uncertain storage lifetime, finish only after clean close.
	 */
	cleanup_error = swapz_round094_close_owner(ctx, &ctx->original_retired_cap, false);
	if (!cleanup_error) {
		mutex_lock(&ctx->ordered_owner);
		cleanup_error = swapz_round094_close_storage(ctx);
		mutex_unlock(&ctx->ordered_owner);
	}
	if (!cleanup_error)
		cleanup_error = swapz_round097_finish_owner(ctx);
	ctx->original_teardown_error = cleanup_error;
	return error;
#else
	if (ctx->original_storage || ctx->original_decoder_bridge)
		return -EBUSY;
	/* Retry a closed built-in owner only after its external refs drain. */
	error = swapz_round094_close_owner(ctx, &ctx->original_retired_cap, true);
	if (error)
		return error;
	mutex_lock(&ctx->ordered_owner);
	error = swapz_round094_open_storage(ctx);
	mutex_unlock(&ctx->ordered_owner);
	if (error)
		goto cleanup_storage;
	error = swapz_mm_broker_owner_open(SWAPZ_ROUND094_BROKER_SLOTS,
			SWAPZ_MAX_COMPRESSED,
			(u64)SWAPZ_ROUND094_BROKER_SLOTS * SWAPZ_MAX_COMPRESSED, &cap);
	if (error)
		goto cleanup_storage;
	ctx->original_owner_session = cap.session;
	ctx->original_owner_epoch = cap.epoch;
	error = swapz_round094_install_owner(ctx, &cap);
	if (!error) {
		mutex_lock(&ctx->ordered_owner);
		swapz_round094_publish_generations(ctx);
		mutex_unlock(&ctx->ordered_owner);
		return 0;
	}
	/* Preserve the temporary cap if close itself refuses; no lost lease. */
	ctx->original_retired_cap = cap;
	cap = (struct swapz_ticket_cap){};
	cleanup_error = swapz_round094_close_owner(ctx, &ctx->original_retired_cap, false);
	if (cleanup_error)
		ctx->original_teardown_error = cleanup_error;
cleanup_storage:
	mutex_lock(&ctx->ordered_owner);
	cleanup_error = swapz_round094_close_storage(ctx);
	mutex_unlock(&ctx->ordered_owner);
	if (!cleanup_error)
		cleanup_error = swapz_round094_close_owner(ctx, &ctx->original_retired_cap, true);
	if (cleanup_error)
		ctx->original_teardown_error = cleanup_error;
	return error;
#endif
}
#if defined(SWAPZ_ROUND097_GATED_TARGET_TEST)
/* Final dtr only, never suspend: mappings must survive suspend/resume.
 * After all ordinary work is joined, retire at most eight typed records
 * in RAM. No lower discard, no extra BIO, no physical mutation.
 */
static int swapz_round097_retire_target_records(struct swapz_dm *ctx)
{
	struct swapz_shared_storage_decoder *storage = ctx->original_gated_storage;
	unsigned int index;
	int error;

	lockdep_assert_held(&ctx->ordered_owner);
	if (!storage)
		return 0;
	if (!ctx->original_target_drained || !ctx->original_storage_ready ||
	    ctx->authority.original != &storage->storage.owner ||
	    storage->storage.pending_decoder)
		return -EBUSY;
	for (index = 0; index < SWAPZ_SHARED_ORIGINAL_CAPACITY; ++index) {
		const struct swapz_shared_original_record *record =
			&storage->storage.owner.records[index];

		if (record->pins || storage->storage.owner.pins[index].id)
			return -EBUSY;
		if (!record->decoder)
			continue;
		if (!record->is_current)
			return -EUCLEAN;
		error = swapz_prevalidate_discard_range(&ctx->authority,
				record->spec.logical_page, 1U);
		if (error)
			return error;
	}
	for (index = 0; index < SWAPZ_SHARED_ORIGINAL_CAPACITY; ++index) {
		const struct swapz_shared_original_record *record =
			&storage->storage.owner.records[index];

		if (!record->decoder)
			continue;
		error = swapz_discard_page(&ctx->authority, record->spec.logical_page);
		if (error)
			return error;
	}
	return 0;
}
#endif
/* ROUND094_SETUP_END */

static void swapz_round094_setup_work(struct work_struct *work)
{
	struct swapz_dm *ctx = container_of(work, struct swapz_dm, original_setup_work);

	ctx->original_setup_error = swapz_round094_setup(ctx);
	if (!ctx->original_setup_error)
		swapz_round090_publish_target(ctx);
}

static void swapz_round094_teardown_work(struct work_struct *work)
{
	struct swapz_dm *ctx = container_of(work, struct swapz_dm, original_teardown_work);
	int error, storage_error;

#if defined(SWAPZ_ROUND102_CONTROLLER_TEST)
	/* Defense in depth for all callers: no external join, no close. */
	if ((ctx->original_retained_scope.identity || ctx->original_scope_file)
#if defined(SWAPZ_ROUND104_INTEGRATION_TEST)
	    && !ctx->original_scope_mm_revoked
#endif
	   ) {
		if (!ctx->original_teardown_error)
			ctx->original_teardown_error = -EBUSY;
		return;
	}
#endif
	/* Registry grace and candidate-release work were joined by drain.
	 * Fence and drop the cap first, finish only after decoder/storage close.
	 */
	error = swapz_round094_close_owner(ctx, &ctx->original_retired_cap, false);
	/* Preserve the target-side lifetime if deferred release has not joined. */
	if (error || atomic_read(&ctx->original_release_busy)) {
		ctx->original_teardown_error = error ? error : -EBUSY;
		return;
	}
	mutex_lock(&ctx->ordered_owner);
	storage_error = swapz_round094_close_storage(ctx);
	mutex_unlock(&ctx->ordered_owner);
	if (!error && !storage_error)
#if defined(SWAPZ_ROUND097_GATED_TARGET_TEST)
		error = swapz_round097_finish_owner(ctx);
#else
		error = swapz_round094_close_owner(ctx, &ctx->original_retired_cap, true);
#endif
	ctx->original_teardown_error = storage_error ? storage_error : error;
}
#endif

static bool swapz_round090_provider_lookup(struct block_device *bdev,
		sector_t sector, swapz_u8 codec, swapz_u32 length,
		struct swapz_mm_route *route)
{
	struct swapz_dm *ctx;
	unsigned long flags;
	u64 generation;
#if !defined(SWAPZ_ROUND094_TARGET_OWNER_TEST)
	u64 gc_epoch;
#endif
	bool found = false;

	*route = (struct swapz_mm_route){};
	/* No speculative capture, hashing or broker slot consumption when
	 * the live ordered claim is disabled. Host integration exercises
	 * the snapshot/retain helpers directly, never this live callback.
	 */
#if !defined(SWAPZ_ROUND098_SCOPED_TARGET_TEST)
	if (!swapz_round091_ordered_claim_permitted())
		return false;
#endif
	if (!bdev || !sector || sector % SWAPZ_SECTORS || !length ||
	    length > SWAPZ_MAX_COMPRESSED ||
	    (codec != SWAPZ_TICKET_LZ4 && codec != SWAPZ_TICKET_LZO1X))
		return false;

	/* Called under the MM provider's RCU read-side scope. */
	list_for_each_entry_rcu(ctx, &swapz_round090_targets, original_registry) {
		if (!dm_swapz_round090_route_live(ctx->target, bdev, sector))
			continue;
		if (!spin_trylock_irqsave(&ctx->queue_lock, flags))
			return false;
		if (
#if defined(SWAPZ_ROUND098_SCOPED_TARGET_TEST)
#if defined(SWAPZ_ROUND102_CONTROLLER_TEST)
		    !ctx->original_scope_capture_stopped &&
#endif
		    swapz_scope_route_ready_locked(ctx, bdev, sector) &&
#endif
		    ctx->accepting && !ctx->failed && ctx->original_cap.broker &&
		    ctx->original_cap.session == ctx->original_route.broker_session &&
		    ctx->original_cap.epoch == ctx->original_route.table_epoch &&
		    ctx->original_storage && ctx->original_route.registration_epoch &&
		    sector / SWAPZ_SECTORS < ctx->logical_pages &&
#if defined(SWAPZ_ROUND094_TARGET_OWNER_TEST)
		    /* A speculative retained ticket is not destination credit.
		     * Ordered claim remains hard-disabled in this trial.
		     */
		    swapz_round094_snapshot_next_locked(ctx, sector / SWAPZ_SECTORS,
						       &generation)) {
#else
		    swapz_round090_destination_credit(ctx, sector / SWAPZ_SECTORS,
						codec, length, &generation, &gc_epoch)) {
#endif
			*route = (struct swapz_mm_route){
				.broker = ctx->original_cap.broker,
				.target_session = ctx->original_route.broker_session,
				.table_epoch = ctx->original_route.table_epoch,
				.target_epoch = ctx->original_route.target_epoch,
				.logical_page = sector / SWAPZ_SECTORS,
				.dm_generation = generation,
			};
			found = true;
		}
		spin_unlock_irqrestore(&ctx->queue_lock, flags);
		break;
	}
	/* MM takes its own cap after callback return but before RCU unlock. */
	return found;
}

static bool swapz_round090_provider_eligible(struct block_device *bdev,
		sector_t sector, swapz_u8 codec, swapz_u32 length)
{
	struct swapz_mm_route route;

	return swapz_round090_provider_lookup(bdev, sector, codec, length, &route);
}

static const struct swapz_mm_route_provider swapz_round090_provider = {
	.eligible = swapz_round090_provider_eligible,
	.lookup = swapz_round090_provider_lookup,
};

/* Actual origin returned only within current core map/SRCU. Retain and
 * snapshot before acquiring any target lock. View bytes stay valid by ref.
 */
static void swapz_round090_candidate_get(struct dm_target *ti, struct bio *bio,
		struct swapz_ticket_ref *ref, struct swapz_ticket_view *view
#if defined(SWAPZ_SCOPED_TARGET_OBSERVATION)
		, struct swapz_bio_ref *entry
#endif
		)
{
	const struct bio *origin;

	/* Avoid even the selected-origin lookup/retain while claim is OFF. */
#if defined(SWAPZ_ROUND098_SCOPED_TARGET_TEST)
	{
		struct swapz_dm *ctx = ti->private;
		unsigned long flags;
		bool ready;

		if (!spin_trylock_irqsave(&ctx->queue_lock, flags))
			return;
		ready =
#if defined(SWAPZ_ROUND102_CONTROLLER_TEST)
			!ctx->original_scope_capture_stopped &&
#endif
			swapz_scope_route_ready_locked(ctx, bio->bi_bdev, bio->bi_iter.bi_sector);
		spin_unlock_irqrestore(&ctx->queue_lock, flags);
		if (!ready)
			return;
	}
#else
	if (!swapz_round091_ordered_claim_permitted())
		return;
#endif
	origin = dm_swapz_round090_selected_origin(ti, bio);
	if (!origin || swapz_mm_candidate_get(origin, ref))
		return;
	if (swapz_ticket_view(ref, view)) {
		WARN_ON_ONCE(swapz_ticket_put(ref));
		return;
	}
#if defined(SWAPZ_SCOPED_TARGET_OBSERVATION)
	if (swapz_trial_observation_active()) {
		struct swapz_observation_record producer = {};

		if (!swapz_mm_candidate_observation(origin, ref, &producer) ||
		    !swapz_scope_observation_bind(entry, &producer, &view->key))
			swapz_scope_observe_invalid();
	}
#endif
}

/* ROUND091_RETAIN_BEGIN */
static bool swapz_round091_retain_candidate_locked(struct swapz_dm *ctx,
		struct swapz_bio_ref *entry, struct swapz_ticket_ref *ref,
		const struct swapz_ticket_view *view)
{
	const struct swapz_ticket_key *key = &view->key;
	const struct swapz_round089_route *route = &ctx->original_route;
	bool selected;

	lockdep_assert_held(&ctx->queue_lock);
	if (!ref->broker || !ctx->accepting || ctx->failed ||
	    !list_empty(&entry->list) || !list_empty(&entry->preparation_list) ||
	    entry->prepared_page || entry->original_candidate.broker ||
	    !ctx->original_storage || !route->registration_epoch ||
	    ref->broker != ctx->original_cap.broker ||
	    ref->session != route->broker_session ||
	    ctx->original_cap.session != route->broker_session ||
	    ctx->original_cap.epoch != route->table_epoch ||
	    key->target_session != route->broker_session ||
	    key->table_epoch != route->table_epoch ||
	    key->target_epoch != route->target_epoch ||
	    key->logical_page != entry->bio->bi_iter.bi_sector / SWAPZ_SECTORS ||
	    !view->bytes || !key->length || key->length > SWAPZ_MAX_COMPRESSED ||
	    key->decoded_length != SWAPZ_BLOCK_BYTES ||
	    key->representation != SWAPZ_TICKET_ORIGINAL ||
	    (key->codec != SWAPZ_TICKET_LZ4 && key->codec != SWAPZ_TICKET_LZO1X) ||
	    key->version != 1 || key->dictionary ||
	    !key->dm_generation || key->dm_generation > U32_MAX)
		return false;
	/* Revalidate the actual selected clone/table while its core SRCU
	 * lifetime is still held by ->map. No broker operation in RCU.
	 */
	rcu_read_lock();
	selected = dm_swapz_round090_selected_origin(ctx->target, entry->bio) &&
		dm_swapz_round090_route_live(ctx->target, entry->bio->bi_bdev,
					   entry->bio->bi_iter.bi_sector);
	rcu_read_unlock();
	if (!selected)
		return false;
#if defined(SWAPZ_ROUND094_TARGET_OWNER_TEST)
	{
		u64 next_generation;

		if (!swapz_round094_snapshot_next_locked(ctx, key->logical_page,
							 &next_generation) ||
		    next_generation != key->dm_generation)
			return false;
	}
#endif
#if defined(SWAPZ_ROUND098_SCOPED_TARGET_TEST)
	if (!swapz_scope_key_matches_locked(ctx, entry->bio->bi_bdev,
		entry->bio->bi_iter.bi_sector, key, ctx->original_scope.identity))
		return false;
#endif
	if (atomic_cmpxchg_acquire(&ctx->original_release_busy, 0, 1))
		return false;
#if defined(SWAPZ_ROUND098_SCOPED_TARGET_TEST)
	entry->original_scope_identity = ctx->original_scope.identity;
#endif
	/* Transfer only the optional retained lease; the single canonical FIFO
	 * descriptor remains unclaimed. No broker operation under queue_lock.
	 */
	entry->original_candidate = *ref;
	entry->original_view = *view;
	entry->original_registration_epoch = route->registration_epoch;
	*ref = (struct swapz_ticket_ref){};
	return true;
}
/* ROUND091_RETAIN_END */
#endif

#if defined(SWAPZ_SCOPED_TARGET_OBSERVATION)
/* Only the retained local scope can select a diagnostic observation. An
 * unsupported shape overlapping it must lose evidence, not alter I/O.
 * queue_lock protects the borrowed mapper identity and scope lifetime.
 */
static bool swapz_scope_observation_selected_locked(const struct swapz_dm *ctx,
		const struct bio *bio)
{
	const struct swapz_mm_trial_scope *scope = &ctx->original_scope;
	sector_t sector = bio->bi_iter.bi_sector;

	lockdep_assert_held(&ctx->queue_lock);
	if (!scope->identity || scope->bdev != bio->bi_bdev ||
	    !scope->sector_count)
		return false;
	if (sector >= scope->first_sector)
		return sector - scope->first_sector < scope->sector_count;
	return bio_sectors(bio) > scope->first_sector - sector;
}

/* Early rejection is a separate terminal branch, not a candidate path.
 * Do not move its scope lock ahead of the real normal admission lookup.
 */
static void swapz_scope_observe_map_refusal(struct swapz_dm *ctx,
		const struct bio *bio)
{
	unsigned long flags;

	if (!swapz_trial_observation_active())
		return;
	spin_lock_irqsave(&ctx->queue_lock, flags);
	if (swapz_scope_observation_selected_locked(ctx, bio))
		swapz_scope_observe_invalid();
	spin_unlock_irqrestore(&ctx->queue_lock, flags);
}

/* No carrier transfer here. The frozen core helper itself rejects any
 * original with a carrier borrow, so an MM ACK cannot acquire a second
 * core ACK. Call only at irrevocable map admission under queue_lock.
 */
static void swapz_scope_observe_plain_accept_locked(struct swapz_dm *ctx,
		struct swapz_bio_ref *entry, bool rejected_candidate)
{
	struct bio *bio = entry->bio;
	u64 clone, descriptor, operation = 0, original = 0;
	u32 kind;

	lockdep_assert_held(&ctx->queue_lock);
	if (!swapz_trial_observation_active())
		return;
	if (entry->observation_operation || rejected_candidate) {
		swapz_scope_observe_invalid();
		entry->observation_operation = 0;
		return;
	}
	if (!swapz_scope_observation_selected_locked(ctx, bio))
		return;
	if (!swapz_scope_route_ready_locked(ctx, bio->bi_bdev,
			bio->bi_iter.bi_sector))
		goto incomplete;
#if defined(SWAPZ_ROUND104_INTEGRATION_TEST)
	/* v2 has one logical page per DISCARD witness. Never mint a clean
	 * record for a multi-page mutation or a scope crossing. */
	if (bio_op(bio) == REQ_OP_DISCARD && bio_sectors(bio) != SWAPZ_SECTORS)
		goto incomplete;

	/* The ordered execution path selects typed READ, after earlier writes. */
	if (bio_op(bio) == REQ_OP_READ) {
		entry->observation_read_selected = true;
		return;
	}
#endif
	/* Mint target tokens first; never leave core lineage installed
	 * just because a later target token allocation failed.
	 */
	clone = swapz_trial_observation_mint();
	descriptor = swapz_trial_observation_mint();
	if (!clone || !descriptor ||
	    !dm_swapz_trial_observation_origin(ctx->target, bio, &operation, &original))
		goto incomplete;
	entry->observation_clone = clone;
	entry->observation_descriptor = descriptor;
	entry->observation_original = original;
	entry->observation_operation = operation;
	/* v2 has no ordinary read kind. Whether a READ is typed cannot
	 * be known at map time: prior FIFO writes can change the map.
	 * Retain the real terminal correlation but never invent an ACCEPT.
	 */
	if (bio_op(bio) == REQ_OP_WRITE)
		kind = SWAPZ_OBS_ORDINARY_WRITE;
	else if (bio_op(bio) == REQ_OP_DISCARD)
		kind = SWAPZ_OBS_DISCARD_BIO;
	else
		goto incomplete;
	{
		const struct swapz_observation_record record = {
			.event = SWAPZ_OBS_ACCEPT, .operation = operation,
			.operation_kind = kind, .original = original,
			.clone = clone, .descriptor = descriptor,
			.logical = (u32)(bio->bi_iter.bi_sector / SWAPZ_SECTORS),
		};

#if defined(SWAPZ_ROUND104_INTEGRATION_TEST)
		if (kind == SWAPZ_OBS_ORDINARY_WRITE) {
			void *mapped;
			const u8 *input = swapz_map_single_bio_input(bio, &mapped);

			if (!input)
				goto incomplete;
			swapz_scope_observe_event(&record, input, SWAPZ_BLOCK_BYTES);
			kunmap_local(mapped);
		} else
#endif
			swapz_scope_observe_event(&record, NULL, 0);
	}
#if defined(SWAPZ_ROUND104_INTEGRATION_TEST)
	if (kind == SWAPZ_OBS_ORDINARY_WRITE) {
		entry->observation_plain_write = true;
		return; /* actual RAW/FUA path proves or invalidates it */
	}
	if (kind == SWAPZ_OBS_DISCARD_BIO)
		return; /* ordered discard witnesses the actual generation change */
#endif
	/* Ordinary lower/publish lineage and independent byte
	 * collection are not yet connected. Never certify a partial trace.
	 */
incomplete:
	swapz_scope_observe_invalid();
}
#endif

#if defined(SWAPZ_ROUND120_ORDINARY_FACTS_TEST) && defined(SWAPZ_ROUND121_ORDINARY_ORIGIN_TEST)
/* Unsupported requests overlapping the selected scope are evidence loss,
 * not I/O refusal. Missing scope cannot be filled from a BIO or content. */
static bool swapz_ordinary_target_selected_locked(const struct swapz_dm *ctx,
		const struct bio *bio)
{
	const struct swapz_mm_trial_scope *scope = &ctx->original_scope;
	sector_t sector = bio->bi_iter.bi_sector;

	lockdep_assert_held(&ctx->queue_lock);
	/* Unknown scope cannot silently exclude an unflagged native READ.
	 * This is only a loss-selection hint, never positive provenance. */
	if (!scope->identity || scope->bdev != bio->bi_bdev || !scope->sector_count)
		return bio_op(bio) == REQ_OP_READ || !!(bio->bi_opf & REQ_SWAP);
	if (sector >= scope->first_sector)
		return sector - scope->first_sector < scope->sector_count;
	return bio_sectors(bio) > scope->first_sector - sector;
}

static void swapz_ordinary_target_admit_locked(struct swapz_dm *ctx,
		struct swapz_bio_ref *entry, bool typed)
{
	struct bio *bio = entry->bio;
	struct swapz_ordinary_origin origin = {};

	lockdep_assert_held(&ctx->queue_lock);
	if (!swapz_ordinary_facts_active() || !swapz_ordinary_target_selected_locked(ctx, bio))
		return;
	if (typed || !swapz_ordinary_target_request(bio) ||
	    !swapz_ordinary_target_scope_locked(ctx, bio) ||
	    !dm_swapz_ordinary_origin_snapshot(ctx->target, bio, &origin) ||
	    !swapz_ordinary_target_origin_matches_locked(ctx, bio, &origin)) {
		swapz_ordinary_facts_invalidate();
		return;
	}
	entry->ordinary_operation.origin = origin;
}

static void swapz_ordinary_target_map_refusal(struct swapz_dm *ctx,
		const struct bio *bio)
{
	unsigned long flags;

	if (!swapz_ordinary_facts_active())
		return;
	spin_lock_irqsave(&ctx->queue_lock, flags);
	if (swapz_ordinary_target_selected_locked(ctx, bio))
		swapz_ordinary_facts_invalidate();
	spin_unlock_irqrestore(&ctx->queue_lock, flags);
}
#endif
static int swapz_map(struct dm_target *ti, struct bio *bio)
{
	struct swapz_dm *ctx = ti->private;
	struct swapz_bio_ref *entry;
	unsigned long flags;
	sector_t sector = bio->bi_iter.bi_sector;
	sector_t count = bio_sectors(bio);
	int submitter_lane = -1;
#if defined(SWAPZ_SCOPED_TARGET_OBSERVATION)
	int map_refusal = DM_MAPIO_SUBMITTED;
#endif
	bool ordered_owned = false, submitter_dispatch = false;
#if defined(SWAPZ_ROUND090_SELECTED_DM_COMPOSITION_TEST)
	struct swapz_ticket_ref original_candidate = {};
	struct swapz_ticket_view original_view = {};
	bool original_retained = false;
#endif
#if defined(SWAPZ_ROUND088_SELECTED_DM_CANDIDATE_TEST)
	/* No trusted carrier adapter in the frozen tree. A future core-owned
	 * retained candidate must be validated here, before taking queue_lock.
	 */
	const struct swapz_round088_candidate *candidate = NULL;
	const struct swapz_round089_route *candidate_route = NULL;
	bool core_matches;
#endif

	if (!READ_ONCE(ctx->accepting)) {
#if defined(SWAPZ_SCOPED_TARGET_OBSERVATION)
		map_refusal = READ_ONCE(ctx->failed) ? DM_MAPIO_KILL : DM_MAPIO_REQUEUE;
		goto map_entry;
#else
		return READ_ONCE(ctx->failed) ? DM_MAPIO_KILL : DM_MAPIO_REQUEUE;
#endif
	}
	if (bio_op(bio) == REQ_OP_READ || bio_op(bio) == REQ_OP_WRITE) {
		if ((bio_op(bio) == REQ_OP_WRITE && !count &&
		     (bio->bi_opf & REQ_PREFLUSH))) {
			/* empty flush represented as PREFLUSH|WRITE */
		} else if (sector % SWAPZ_SECTORS || count != SWAPZ_SECTORS ||
			   sector / SWAPZ_SECTORS >= ctx->logical_pages) {
#if defined(SWAPZ_SCOPED_TARGET_OBSERVATION)
			map_refusal = DM_MAPIO_KILL;
			goto map_entry;
#else
			return DM_MAPIO_KILL;
#endif
		}
	} else if (bio_op(bio) == REQ_OP_DISCARD) {
		if (sector % SWAPZ_SECTORS || count % SWAPZ_SECTORS ||
		    sector / SWAPZ_SECTORS >= ctx->logical_pages ||
		    count / SWAPZ_SECTORS >
				ctx->logical_pages - sector / SWAPZ_SECTORS) {
#if defined(SWAPZ_SCOPED_TARGET_OBSERVATION)
			map_refusal = DM_MAPIO_KILL;
			goto map_entry;
#else
			return DM_MAPIO_KILL;
#endif
		}
	} else {
		/* A REQ_OP_FLUSH upper BIO is invalid on Linux: blk-core
		 * rejects it before dm's ->map. The real empty-flush
		 * protocol is WRITE|PREFLUSH with zero sectors. */
#if defined(SWAPZ_SCOPED_TARGET_OBSERVATION)
		map_refusal = DM_MAPIO_KILL;
		goto map_entry;
#else
		return DM_MAPIO_KILL;
#endif
	}
#if defined(SWAPZ_ROUND043_DM_REAL_MAP_INGRESS_OBSERVATION_TEST) && \
    defined(SWAPZ_ROUND041_DM_TARGET_INTERVAL_MAP_NONAUTHORITY_TEST) && \
    defined(SWAPZ_ROUND033_DM_ORIGINAL_BIO_GPL_LINK_TEST) && \
    defined(SWAPZ_ROUND032_BIO_COPY_VIEW_CI_ONLY)
/* ROUND043_DM_REAL_MAP_CALLSITE_EXACT_START */
	/* Strictly observational: never use this error/value to influence
	 * admission, normal zswap-origin attribution, GC, I/O or upper ACK.
	 * The caller still owns the live BIO, before dm_per_bio_data init.
	 */
	if (bio_op(bio) == REQ_OP_WRITE &&
	    count == SWAPZ_SECTORS &&
	    bio->bi_iter.bi_size == SWAPZ_BLOCK_BYTES)
		(void)swapz_round043_dm_observe_real_map_v1(ti, ctx, bio);
/* ROUND043_DM_REAL_MAP_CALLSITE_EXACT_END */
#endif /* SWAPZ_ROUND043_DM_REAL_MAP_INGRESS_OBSERVATION_TEST */

#if defined(SWAPZ_ROUND046_DM_LIFETIME_NONAUTHORITY_TEST) && \
    defined(SWAPZ_ROUND043_DM_REAL_MAP_INGRESS_OBSERVATION_TEST) && \
    defined(SWAPZ_ROUND041_DM_TARGET_INTERVAL_MAP_NONAUTHORITY_TEST) && \
    defined(SWAPZ_ROUND033_DM_ORIGINAL_BIO_GPL_LINK_TEST) && \
    defined(SWAPZ_ROUND032_BIO_COPY_VIEW_CI_ONLY)
/* ROUND046_DM_LIFETIME_MAP_CALLSITE_EXACT_START */
	/* Source C only: synchronous observation, no return-value authority.
	 * NULL reports guarantee a refusal; normal BIO admission is unchanged.
	 */
	if (bio_op(bio) == REQ_OP_WRITE && count == SWAPZ_SECTORS &&
	    bio->bi_iter.bi_size == SWAPZ_BLOCK_BYTES)
		(void)swapz_round046_dm_lifetime_refuse(ti, ctx, bio, NULL, NULL);
/* ROUND046_DM_LIFETIME_MAP_CALLSITE_EXACT_END */
#endif /* SWAPZ_ROUND046_DM_LIFETIME_NONAUTHORITY_TEST */

#if defined(SWAPZ_ROUND050_DM_ONE_SHOT_NEGATIVE_TEST)
/* ROUND050_DM_ONE_SHOT_MAP_CALLSITE_START */
	/* Before per-BIO initialization; never inspect source or act on result. */
	if (bio_op(bio) == REQ_OP_WRITE && count == SWAPZ_SECTORS &&
	    bio->bi_iter.bi_size == SWAPZ_BLOCK_BYTES)
		(void)swapz_round050_dm_one_shot_refuse(ti, ctx, bio, NULL, NULL);
/* ROUND050_DM_ONE_SHOT_MAP_CALLSITE_END */
#endif /* SWAPZ_ROUND050_DM_ONE_SHOT_NEGATIVE_TEST */

#if defined(SWAPZ_SCOPED_TARGET_OBSERVATION)
/* Ordinary rejected BIOs never require a descriptor lookup. */
map_entry:
#endif
	entry = dm_per_bio_data(bio, sizeof(*entry));
#if defined(SWAPZ_ROUND120_ORDINARY_FACTS_TEST) && defined(SWAPZ_ROUND121_ORDINARY_ORIGIN_TEST)
	entry->ordinary_operation = (struct swapz_ordinary_target_operation){};
#endif
#if defined(SWAPZ_SCOPED_TARGET_OBSERVATION)
	/* Map may return KILL/REQUEUE before ordinary descriptor initialization.
	 * A later core callback must never see stale recorder tokens. */
	entry->observation_operation = 0;
	entry->observation_original = 0;
	entry->observation_clone = 0;
	entry->observation_descriptor = 0;
	entry->observation_extent = 0;
#if defined(SWAPZ_ROUND104_INTEGRATION_TEST)
	entry->observation_read_selected = false;
	entry->observation_plain_write = false;
	entry->observation_fallback = false;
	entry->observation_claim_lower_failed = false;
#endif
	if (map_refusal != DM_MAPIO_SUBMITTED) {
#if defined(SWAPZ_ROUND120_ORDINARY_FACTS_TEST) && defined(SWAPZ_ROUND121_ORDINARY_ORIGIN_TEST)
		swapz_ordinary_target_map_refusal(ctx, bio);
#endif
		swapz_scope_observe_map_refusal(ctx, bio);
		return map_refusal;
	}
#endif
	INIT_LIST_HEAD(&entry->list);
	INIT_LIST_HEAD(&entry->preparation_list);
	entry->prepared_page = NULL;
	entry->preparation_inline = false;
	entry->preparation_force_raw = false;
	entry->write_origin = SWAPZ_WRITE_ORIGIN_ORDINARY_OR_UNKNOWN;
	entry->origin_commit_counted = false;
#ifdef BIO_HAS_ZSWAP_STORED_WRITEBACK_ORIGIN
	if (bio_op(bio) == REQ_OP_WRITE && count == SWAPZ_SECTORS &&
	    bio->bi_iter.bi_size == SWAPZ_BLOCK_BYTES &&
	    bio_is_zswap_stored_writeback(bio))
		entry->write_origin = SWAPZ_WRITE_ORIGIN_ZSWAP_STORED_WRITEBACK;
#endif
	atomic_set(&entry->preparation_submitter_active, 0);
	entry->preparation_ctx = ctx;
	entry->admitted_ns = 0;
	entry->lane_admitted_ns = 0;
	entry->lane_owned_ns = 0;
	entry->published_ns = 0;
	entry->published_deferred = false;
	entry->ack_batch = NULL;
	entry->preparation_error = 0;
	if (ctx->async_prepare && bio_op(bio) == REQ_OP_WRITE && count)
		init_completion(&entry->preparation_snapshot_ready);
	entry->bio = bio;
#if defined(SWAPZ_ROUND090_SELECTED_DM_COMPOSITION_TEST)
	entry->original_candidate = (struct swapz_ticket_ref){};
	entry->original_view = (struct swapz_ticket_view){};
	entry->original_registration_epoch = 0;
	entry->original_claimed = false;
#if defined(SWAPZ_ROUND098_SCOPED_TARGET_TEST)
	entry->original_scope_identity = 0;
#endif
	if (bio_op(bio) == REQ_OP_WRITE && count == SWAPZ_SECTORS)
		swapz_round090_candidate_get(ti, bio, &original_candidate, &original_view
#if defined(SWAPZ_SCOPED_TARGET_OBSERVATION)
			, entry
#endif
			);
#endif
#if defined(SWAPZ_ROUND088_SELECTED_DM_CANDIDATE_TEST)
	core_matches = swapz_round089_core_matches(ti, bio, candidate);
#endif
#if defined(SWAPZ_ROUND063_ORIGINAL_DM_OWNER_TEST) && \
    defined(SWAPZ_ROUND056_PREERASE_SINGLE_OWNER_TEST) && \
    defined(SWAPZ_ROUND031_MM_BIO_SOURCE) && \
    defined(SWAPZ_ROUND025_SIDEBAND_CI_ONLY)
	/* The original staged Linux clone holds its own ref; this call takes
	 * one MORE independent reference for this accepted DM descriptor.
	 * It grants no slot/table mapped authority, lower compressed I/O or ACK.
	 */
	entry->round063_owned_original = NULL;
	if (bio_op(bio) == REQ_OP_WRITE && count == SWAPZ_SECTORS &&
	    (bio->bi_opf & REQ_SWAP) &&
	    bio->bi_iter.bi_size == SWAPZ_BLOCK_BYTES)
#if defined(SWAPZ_ROUND064_ORIGINAL_SLOT_TARGET_TEST) && \
    defined(SWAPZ_ROUND063_ORIGINAL_DM_OWNER_TEST) && \
    defined(SWAPZ_ROUND056_PREERASE_SINGLE_OWNER_TEST) && \
    defined(SWAPZ_ROUND032_BIO_COPY_VIEW_CI_ONLY) && \
    defined(SWAPZ_ROUND031_MM_BIO_SOURCE) && \
    defined(SWAPZ_ROUND028_SLOT_EPOCH_SOURCE) && \
    defined(SWAPZ_ROUND025_SIDEBAND_CI_ONLY) && defined(CONFIG_SWAP)
/* ROUND064_MAP_ACQUIRE_BEGIN */
		entry->round063_owned_original =
			swapz_round064_current_owner_get(ti, ctx, bio);
/* ROUND064_MAP_ACQUIRE_END */
#else
		entry->round063_owned_original =
			swapz_round063_original_dm_owner_get(bio);
#endif
#endif
	{
		unsigned int bio_segs = 0;
		bool bio_nonzero_off = false;
		bool bio_compound = false;

		if (count && (bio_op(bio) == REQ_OP_READ ||
			      bio_op(bio) == REQ_OP_WRITE)) {
			if (likely(count == SWAPZ_SECTORS && bio->bi_iter.bi_size == SWAPZ_BLOCK_BYTES)) {
				struct bio_vec bv = bio_iter_iovec(bio, bio->bi_iter);
				if (likely(bv.bv_len == SWAPZ_BLOCK_BYTES)) {
					bio_segs = 1;
					bio_nonzero_off = (bv.bv_offset != 0);
					if (bv.bv_page && PageCompound(bv.bv_page))
						bio_compound = true;
					goto segs_done;
				}
			}
			struct bio_vec vec;
			struct bvec_iter iter;

			bio_for_each_segment(vec, bio, iter) {
				bio_segs++;
				if (vec.bv_offset != 0)
					bio_nonzero_off = true;
				if (vec.bv_page && (PageCompound(vec.bv_page) ||
						    folio_test_large(page_folio(vec.bv_page))))
					bio_compound = true;
			}
		segs_done: ;
		}
		/*
		 * ID175 hint: only a plain task-context WRITE of a learned isolated
		 * stream with an idle lower lane tries to own the ordered domain.
		 * Never sleeps; the decision is re-proved under the owner mutex.
		 */
#if defined(SWAPZ_ROUND090_SELECTED_DM_COMPOSITION_TEST)
		if (original_candidate.broker) {
			/* Optional candidate owns no submitter-preparation lane. */
		} else
#endif
		if (bio_op(bio) == REQ_OP_WRITE && count && ctx->submitter_prepare &&
		    ctx->retain_ms && in_task() && !irqs_disabled() &&
		    !(bio->bi_opf & (REQ_PREFLUSH | REQ_FUA | REQ_NOWAIT)) &&
		    READ_ONCE(ctx->singleton_fast_close) &&
		    !atomic_read(&ctx->lower_write_active))
			ordered_owned = mutex_trylock(&ctx->ordered_owner);
		spin_lock_irqsave(&ctx->queue_lock, flags);
		/*
		 * Admission and shutdown share queue_lock: presuspend cannot finish
		 * draining while a previously admitted BIO is added after the drain.
		 */
		if (!ctx->accepting) {
#if defined(SWAPZ_ROUND120_ORDINARY_FACTS_TEST) && defined(SWAPZ_ROUND121_ORDINARY_ORIGIN_TEST)
			if (swapz_ordinary_facts_active() &&
			    swapz_ordinary_target_selected_locked(ctx, bio))
				swapz_ordinary_facts_invalidate();
#endif
#if defined(SWAPZ_SCOPED_TARGET_OBSERVATION)
			if (swapz_scope_observation_selected_locked(ctx, bio))
				swapz_scope_observe_invalid();
#endif
			spin_unlock_irqrestore(&ctx->queue_lock, flags);
			if (ordered_owned)
				mutex_unlock(&ctx->ordered_owner);
#if defined(SWAPZ_ROUND063_ORIGINAL_DM_OWNER_TEST) && \
    defined(SWAPZ_ROUND056_PREERASE_SINGLE_OWNER_TEST) && \
    defined(SWAPZ_ROUND031_MM_BIO_SOURCE) && \
    defined(SWAPZ_ROUND025_SIDEBAND_CI_ONLY)
			/* A rejected clone never transfers an owner into incoming. */
#if defined(SWAPZ_ROUND064_ORIGINAL_SLOT_TARGET_TEST) && \
    defined(SWAPZ_ROUND063_ORIGINAL_DM_OWNER_TEST) && \
    defined(SWAPZ_ROUND056_PREERASE_SINGLE_OWNER_TEST) && \
    defined(SWAPZ_ROUND032_BIO_COPY_VIEW_CI_ONLY) && \
    defined(SWAPZ_ROUND031_MM_BIO_SOURCE) && \
    defined(SWAPZ_ROUND028_SLOT_EPOCH_SOURCE) && \
    defined(SWAPZ_ROUND025_SIDEBAND_CI_ONLY) && defined(CONFIG_SWAP)
/* ROUND064_MAP_REJECT_BEGIN */
			swapz_round064_current_owner_put(entry);
/* ROUND064_MAP_REJECT_END */
#else
			swapz_round063_original_dm_owner_put(
				entry->round063_owned_original);
			entry->round063_owned_original = NULL;
#endif
#endif
#if defined(SWAPZ_ROUND090_SELECTED_DM_COMPOSITION_TEST)
#if defined(SWAPZ_SCOPED_TARGET_OBSERVATION)
			if (entry->observation_operation)
				swapz_scope_observe_invalid();
			entry->observation_operation = 0;
#endif
			if (original_candidate.broker)
				WARN_ON_ONCE(swapz_ticket_put(&original_candidate));
#endif
			return READ_ONCE(ctx->failed) ? DM_MAPIO_KILL : DM_MAPIO_REQUEUE;
		}
#if defined(SWAPZ_ROUND058_DM_INGRESS_LIFETIME_TEST)
		/* Guard is observation-only; never alter normal admission or ACK. */
		memset(&entry->round058_observation, 0,
		       sizeof(entry->round058_observation));
		if (bio_op(bio) == REQ_OP_WRITE && count == SWAPZ_SECTORS &&
		    (bio->bi_opf & REQ_SWAP))
			(void)swapz_round058_dm_ingress_refuse(ti, ctx, bio,
						&entry->round058_observation);
#endif /* SWAPZ_ROUND058_DM_INGRESS_LIFETIME_TEST */
		if (entry->write_origin == SWAPZ_WRITE_ORIGIN_ZSWAP_STORED_WRITEBACK)
			atomic64_inc(&ctx->verified_zswap_origin_admitted);
		if (count && (bio_op(bio) == REQ_OP_READ ||
			      bio_op(bio) == REQ_OP_WRITE)) {
			if (bio_segs > 1) {
				ctx->bio_segments_gt1++;
				if (bio_segs > ctx->bio_segments_max)
					ctx->bio_segments_max = bio_segs;
			} else if (bio_segs == 1 && ctx->bio_segments_max == 0) {
				ctx->bio_segments_max = 1;
			}
			if (bio_nonzero_off)
				ctx->bio_nonzero_offset++;
			if (bio_compound)
				ctx->bio_compound_folio_pages++;
		}
	}
	if (bio_op(bio) == REQ_OP_WRITE && count) {
		entry->admitted_ns = ktime_get_ns();
		entry->lane_admitted_ns = entry->admitted_ns;
	}
#if defined(SWAPZ_ROUND088_SELECTED_DM_CANDIDATE_TEST)
	/* No retained core candidate or claim adapter exists yet. Refusal
	 * preserves this single canonical FIFO link and ordinary preparation.
	 * The future successful claim must move ownership without failure
	 * immediately before the link, under this same queue_lock.
	 */
	(void)swapz_round088_try_claim_locked(ti, ctx, entry, candidate, NULL,
					     candidate_route, core_matches);
#endif
#if defined(SWAPZ_ROUND090_SELECTED_DM_COMPOSITION_TEST)
	original_retained = swapz_round091_retain_candidate_locked(ctx, entry,
					&original_candidate, &original_view);
#endif
#if defined(SWAPZ_ROUND094_TARGET_OWNER_TEST)
	/* Covers the submitter-owned fast path before it can unlink the head. */
	swapz_round094_invalidate_locked(ctx);
#endif
	list_add_tail(&entry->list, &ctx->incoming);
#if defined(SWAPZ_ROUND120_ORDINARY_FACTS_TEST) && defined(SWAPZ_ROUND121_ORDINARY_ORIGIN_TEST)
	swapz_ordinary_target_admit_locked(ctx, entry,
		original_retained || original_candidate.broker != NULL);
#endif
#if defined(SWAPZ_SCOPED_TARGET_OBSERVATION)
	if (original_retained)
		swapz_scope_observe_accept(entry);
	else
		swapz_scope_observe_plain_accept_locked(ctx, entry, original_candidate.broker != NULL);
#endif
#if defined(SWAPZ_ROUND052_DM_INTERNAL_ONE_SHOT_TEST)
/* ROUND052_DM_INTERNAL_MAP_ACCEPTED_START */
	/*
	 * The core-owned normal cloned BIO has just entered incoming under the
	 * queue lock. Synthetic tags prove only the test state transitions:
	 * no later async callback consumes this passive test-only receipt.
	 */
	memset(&entry->round052_ticket, 0, sizeof(entry->round052_ticket));
	if (bio_op(bio) == REQ_OP_WRITE && (bio->bi_opf & REQ_SWAP) &&
	    count == SWAPZ_SECTORS && bio->bi_iter.bi_size == SWAPZ_BLOCK_BYTES)
		(void)swapz_round052_internal_ticket_step(ti, ctx, bio,
			&entry->round052_ticket, SWAPZ_ROUND052_ACCEPT,
			1U, 1U, 0U, 1U, false, 0);
/* ROUND052_DM_INTERNAL_MAP_ACCEPTED_END */
#endif /* SWAPZ_ROUND052_DM_INTERNAL_ONE_SHOT_TEST */
#if defined(SWAPZ_ROUND053_DM_ACCEPTED_BIO_LIFECYCLE_TEST)
/* ROUND053_DM_ACCEPTED_LIFECYCLE_MAP_START */
	/*
	 * Synchronous test-only observation AFTER incoming admission under the
	 * queue lock. No worker/callback, fake table lease or external compressed
	 * STORED source is authorized by this passive receipt.
	 */
	memset(&entry->round053_receipt, 0, sizeof(entry->round053_receipt));
	if (bio_op(bio) == REQ_OP_WRITE && (bio->bi_opf & REQ_SWAP) &&
	    count == SWAPZ_SECTORS && bio->bi_iter.bi_size == SWAPZ_BLOCK_BYTES) {
		const struct swapz_round053_internal_observation observation = {
			.target = ti, .context = ctx, .upper_bio = bio,
			.target_relative_sector = bio->bi_iter.bi_sector,
			.map_generation = 1U, .gc_epoch = 1U,
			.extent_start_block = 0U, .extent_blocks = 1U,
			.synthetic_lease_token = 1U,
			.original_uncompressed_bytes = SWAPZ_BLOCK_BYTES,
			.synthetic_live_lease = true, .worker_owns_bio = true,
		};

		(void)swapz_round053_internal_receipt_step(
			&entry->round053_receipt, &observation,
			SWAPZ_ROUND053_ACCEPT, false, 0);
	}
/* ROUND053_DM_ACCEPTED_LIFECYCLE_MAP_END */
#endif /* SWAPZ_ROUND053_DM_ACCEPTED_BIO_LIFECYCLE_TEST */
#if defined(SWAPZ_ROUND090_SELECTED_DM_COMPOSITION_TEST)
	if (original_retained) {
		/* No producer owns this optional candidate. If ordered claim
		 * declines, ordinary full-page inline preparation is still safe.
		 */
		entry->preparation_inline = true;
	} else
#endif
	if (ctx->async_prepare && bio_op(bio) == REQ_OP_WRITE && count) {
		/*
		 * ID150: ordinary task-context submissions may prepare their already
		 * admitted descriptor immediately. Claiming is bounded/allocation-free;
		 * unavailable capacity, non-task contexts and FUA/PREFLUSH retain the
		 * established producer/ordered-owner path.
		 */
		/*
		 * flags were saved before queue_lock: a caller that entered ->map with
		 * IRQs disabled keeps the established path instead of running LZ4 and
		 * the kernel-FPU delta64 transform in its context.
		 */
		if (in_task() && !irqs_disabled_flags(flags) &&
		    !(bio->bi_opf & (REQ_PREFLUSH | REQ_FUA)))
			submitter_lane =
				swapz_claim_submitter_preparation_locked(ctx, entry);
		/*
		 * ID175: with the ordered domain owned and this descriptor the only
		 * accepted work, unlink it so no other owner can observe it.
		 */
		if (submitter_lane >= 0 && ordered_owned &&
		    list_is_singular(&ctx->incoming) &&
		    list_empty(&ctx->preparation_incoming) &&
		    !ctx->preparation_queued) {
			list_del_init(&entry->list);
			submitter_dispatch = true;
		}
		if (submitter_lane < 0) {
			/*
			 * A cold lone head belongs to the ordered worker first. A retained
			 * inline WRITE may leave one earned tail token alive after that
			 * worker goes idle; the next admitted companion can therefore wake
			 * the producer without reading worker-owned batch_count.
			 */
			list_add_tail(&entry->preparation_list,
				      &ctx->preparation_incoming);
			ctx->preparation_queued++;
			if (atomic_read(&ctx->lower_write_active) ||
			    (atomic_read(&ctx->preparation_tail_credit) &&
			     ctx->preparation_queued >=
					SWAPZ_PREPARATION_TAIL_WAKE_MIN))
				swapz_queue_preparation_workers(ctx);
		}
	}
	/*
	 * Urgent dependencies wake the ordered worker immediately. Retained
	 * writes also enter it immediately because their bounded wait begins
	 * only after preparation. With retention disabled, preserve the prior
	 * coalesce=0 behavior: queue one immediate finite worker instance and
	 * let additional writes join while that instance is pending/running.
	 *
	 * ID150: a submitter-owned descriptor is woken by its submitter after the
	 * release store instead. Waking the CPU-bound owner here would only let it
	 * preempt this task, find the head still submitter-active, defer and be
	 * woken again: two owner passes and context switches per WRITE.
	 */
	if (submitter_lane >= 0) {
		/* swapz_submitter_prepare_entry() owns the wake. */
	} else if (bio_op(bio) != REQ_OP_WRITE ||
	    (bio->bi_opf & (REQ_PREFLUSH | REQ_FUA)) ||
	    !bio_sectors(bio) || ctx->retain_ms) {
		swapz_note_accepted_lower_idle_wake(ctx);
		mod_delayed_work(ctx->workqueue, &ctx->worker, 0);
	} else
		queue_delayed_work(ctx->workqueue, &ctx->worker, 0);
	spin_unlock_irqrestore(&ctx->queue_lock, flags);
	if (ordered_owned && !submitter_dispatch)
		mutex_unlock(&ctx->ordered_owner);
#if defined(SWAPZ_ROUND090_SELECTED_DM_COMPOSITION_TEST)
	/* Stack lease only: descriptor may already have completed after unlock. */
	if (original_candidate.broker)
		WARN_ON_ONCE(swapz_ticket_put(&original_candidate));
#endif
	if (submitter_dispatch)
		swapz_submitter_dispatch(ctx, entry, (unsigned int)submitter_lane);
	else if (submitter_lane >= 0)
		swapz_submitter_prepare_entry(ctx, entry,
					     (unsigned int)submitter_lane);
	return DM_MAPIO_SUBMITTED;
}

#if defined(SWAPZ_ROUND102_CONTROLLER_TEST)
/* Sleepable serialized DM lifecycle callback. Stop optional new capture and
 * claim without closing ordinary BIO admission or the observation route.
 * The MM grace period must run outside queue_lock and ordered_owner.
 * A presuspend rollback cannot rearm this one-shot scope. */
static void swapz_scope_stop_capture(struct swapz_dm *ctx)
{
	unsigned long flags;
	u64 identity;
	int error;

	spin_lock_irqsave(&ctx->queue_lock, flags);
	identity = ctx->original_retained_scope.identity;
#if defined(SWAPZ_ROUND104_INTEGRATION_TEST)
	if (ctx->original_scope_mm_revoked)
		identity = 0; /* actual prior revoke, not an ESTALE normalization */
#endif
	if (identity)
		ctx->original_scope_capture_stopped = true;
	spin_unlock_irqrestore(&ctx->queue_lock, flags);
	if (!identity)
		return;
	error = swapz_trial_controller_stop_capture(identity);
	if (error) {
		if (!ctx->original_scope_stop_error)
			ctx->original_scope_stop_error = error;
		swapz_scope_observe_invalid();
	}
}

static void swapz_presuspend(struct dm_target *ti)
{
	swapz_scope_stop_capture(ti->private);
}

/* The target drain alone is not the external swap-area/upper BIO join.
 * Until a trusted controller proves that join and revokes the scope, never
 * recycle the optional owner or release the target carrying its identity. */
static bool swapz_scope_external_join_missing(const struct swapz_dm *ctx)
{
	return ctx->original_retained_scope.identity != 0 || ctx->original_scope_file != NULL;
}

#if defined(SWAPZ_ROUND104_INTEGRATION_TEST)
/* Called only after local ingress, registry grace, worker/candidate and
 * lower joins in drain. A normal suspend must preserve typed mappings:
 * do not discard live records merely to make the retirement gate pass.
 * If they remain, the owner must arrange a genuine final table retirement
 * outside this path. Keep the old identity/cap/file on every failed join. */
static bool swapz_scope_target_quiescent(const struct swapz_dm *ctx)
{
	return ctx->original_retained_scope.identity && ctx->original_scope_file &&
	       ctx->original_target_drained && !ctx->accepting && !ctx->failed &&
	       !ctx->original_listed && !ctx->original_route.registration_epoch &&
	       !ctx->original_snapshot_epoch && !ctx->original_release_ref.broker &&
	       !atomic_read(&ctx->original_release_busy) && !ctx->gc_recovery.active &&
	       !ctx->authority.gc_allocation && !ctx->authority.in_flight &&
	       !ctx->authority.batch_pending;
}

/* Only final, drained target retirement can supply this record. The
 * storage close proves all typed decoder/record pins and reservations
 * gone, and the drain proves accepted BIO/worker ownership joined. The
 * scoped logical map census is actual RAM authority, not expected workload.
 * A missing proof invalidates evidence without inventing a zero. */
static bool swapz_scope_terminal_census(struct swapz_dm *ctx,
		struct swapz_observation_record *terminal)
{
	u32 first = ctx->original_scope_first_logical;
	u32 count = ctx->original_scope_page_count;
	u32 index, maps = 0;
	bool clean;

	if (!first || !count || count > SWAPZ_ROUND094_GENERATION_PAGES ||
	    first >= ctx->logical_pages || count > ctx->logical_pages - first ||
	    !ctx->original_scope_final_retirement || !ctx->original_scope_mm_revoked ||
	    !swapz_scope_target_quiescent(ctx) ||
	    !swapz_round097_target_debt_free(ctx) ||
	    ctx->original_owner_session || ctx->original_owner_epoch ||
	    ctx->original_owner_closing || ctx->original_scope_stop_error ||
	    ctx->original_scope_finish_error)
		return false;

	/* All producers have joined. ordered_owner protects actual authority
	 * and the synchronous observation slots; no producer lock across I/O. */
	mutex_lock(&ctx->ordered_owner);
	for (index = first; index < first + count; ++index)
		maps += ctx->maps[index].valid != 0;
	clean = !maps && !ctx->authority.original &&
		!ctx->authority.in_flight && !ctx->authority.batch_pending &&
		!ctx->authority.gc_allocation && !ctx->gc_recovery.active &&
		!ctx->authority.abandoned_blocks && !ctx->observation_commit &&
		!ctx->observation_release_operation && !ctx->observation_release_descriptor &&
		!ctx->observation_read_operation && !ctx->observation_read_extent &&
		!ctx->submitter_dispatch_active && !ctx->batch_count &&
		!swapz_has_inflight(ctx) && !atomic_read(&ctx->lower_write_active) &&
		bio_list_empty(&ctx->deferred_upper_completions) &&
		!atomic_read(&ctx->completion_active) && bio_list_empty(&ctx->completion_bios);
	mutex_unlock(&ctx->ordered_owner);
	if (!clean)
		return false;
	/* Only after the actual zero-debt gates above. MM/old broker fields
	 * and flags are independently authorized by the built-in controller. */
	*terminal = (struct swapz_observation_record){ .event = SWAPZ_OBS_CLEANUP, .maps = maps };
	return true;
}

static int swapz_scope_finish_retained(struct swapz_dm *ctx, struct file **released_mapper)
{
	struct swapz_shared_storage_decoder *storage = ctx->original_gated_storage;
	struct swapz_observation_record terminal = {};
	const struct swapz_observation_record *witness = NULL;
	unsigned long flags;
	unsigned int index;
	int error;

	if (!released_mapper || !ctx->original_scope_final_retirement ||
	    !swapz_scope_target_quiescent(ctx))
		return -EBUSY;
	/* A partial final retirement may have revoked MM but still own live
	 * typed records. Never release the target cap until they are gone.
	 */
	if (storage) {
		if (!ctx->original_storage_ready ||
		    ctx->authority.original != &storage->storage.owner ||
		    storage->storage.pending_decoder)
			return -EBUSY;
		mutex_lock(&ctx->ordered_owner);
		for (index = 0; index < SWAPZ_SHARED_ORIGINAL_CAPACITY; ++index) {
			const struct swapz_shared_original_record *record =
				&storage->storage.owner.records[index];

			if (record->decoder || record->pins || storage->storage.owner.pins[index].id)
				break;
		}
		mutex_unlock(&ctx->ordered_owner);
		if (index != SWAPZ_SHARED_ORIGINAL_CAPACITY)
			return -EBUSY;
	} else if (!ctx->original_scope_mm_revoked) {
		return -EBUSY;
	}
	if (!ctx->original_scope_mm_revoked) {
		error = swapz_trial_controller_revoke_joined(&ctx->original_retained_scope);
		if (error)
			goto failure;
		spin_lock_irqsave(&ctx->queue_lock, flags);
		ctx->original_scope_mm_revoked = true;
		spin_unlock_irqrestore(&ctx->queue_lock, flags);
	}
	/* Release the target cap only after actual MM revoke. Never wait for
	 * old-owner retirement while holding the cap that prevents it. */
	swapz_round090_unpublish_target(ctx);
	queue_work(system_unbound_wq, &ctx->original_teardown_work);
	flush_work(&ctx->original_teardown_work);
	if (!swapz_round097_target_debt_free(ctx) || ctx->original_owner_session ||
	    ctx->original_owner_epoch || ctx->original_owner_closing) {
		error = ctx->original_teardown_error ? ctx->original_teardown_error : -EBUSY;
		goto failure;
	}
	if (swapz_scope_terminal_census(ctx, &terminal))
		witness = &terminal;
	error = swapz_trial_controller_finish(&ctx->original_retained_scope, witness);
	if (error)
		goto failure;
	spin_lock_irqsave(&ctx->queue_lock, flags);
	*released_mapper = ctx->original_scope_file;
	ctx->original_scope_file = NULL;
	ctx->original_retained_scope = (struct swapz_trial_retained_scope){};
	spin_unlock_irqrestore(&ctx->queue_lock, flags);
	/* The registered built-in caller puts this counted file only after
	 * dropping the registry lock; final fput is not proof of dtr. */
	return 0;
failure:
	if (error != -EBUSY) {
		if (!ctx->original_scope_finish_error)
			ctx->original_scope_finish_error = error;
		swapz_scope_observe_invalid();
	}
	return error;
}

/* Final table retirement is a separate lifecycle operation. The exact
 * selected area and original MM/core terminal join must precede even the
 * first typed map removal. The ordinary suspend path never calls this.
 * Retryable debt retains all outstanding ownership. A partial final
 * retirement cannot resume, including on failure after successful revoke.
 */
static int swapz_scope_retire_final(struct swapz_dm *ctx, struct file **released_mapper)
{
	unsigned long flags;
	int error;

	if (!swapz_scope_target_quiescent(ctx))
		return -EBUSY;
	if (ctx->original_scope_finish_error)
		return ctx->original_scope_finish_error;
	/* Registered preflight has completed exact MM detach. From here even
	 * a failed revoke is final retirement, never a resumable suspend. */
	spin_lock_irqsave(&ctx->queue_lock, flags);
	ctx->original_scope_final_retirement = true;
	spin_unlock_irqrestore(&ctx->queue_lock, flags);
	if (!ctx->original_scope_mm_revoked) {
		error = swapz_trial_controller_revoke_joined(&ctx->original_retained_scope);
		if (error)
			goto failure;
	}
	spin_lock_irqsave(&ctx->queue_lock, flags);
	ctx->original_scope_mm_revoked = true;
	spin_unlock_irqrestore(&ctx->queue_lock, flags);
	mutex_lock(&ctx->ordered_owner);
	error = swapz_round097_retire_target_records(ctx);
	mutex_unlock(&ctx->ordered_owner);
	if (!error)
		return swapz_scope_finish_retained(ctx, released_mapper);
failure:
	if (error != -EBUSY) {
		if (!ctx->original_scope_finish_error)
			ctx->original_scope_finish_error = error;
		swapz_scope_observe_invalid();
	}
	return error;
}

static int swapz_scope_validate_retire_controller(void *context,
		const struct swapz_trial_retained_scope *retained)
{
	struct dm_target *ti = context;
	struct swapz_dm *ctx;
	const struct swapz_trial_retained_scope *key;

	if (!ti || ti->type != &swapz_target || !ti->private || !retained)
		return -ESTALE;
	ctx = ti->private;
	key = &ctx->original_retained_scope;
	if (!key->identity || key->identity != retained->identity ||
	    key->session != retained->session || key->epoch != retained->epoch ||
	    key->target_epoch != retained->target_epoch ||
	    key->registration_epoch != retained->registration_epoch)
		return -ESTALE;
	if (ctx->original_scope_finish_error)
		return ctx->original_scope_finish_error;
	return swapz_scope_target_quiescent(ctx) ? 0 : -EBUSY;
}

static int swapz_scope_retire_controller(void *context,
		const struct swapz_trial_retained_scope *retained,
		struct file **released_mapper)
{
	struct dm_target *ti = context;
	int error = swapz_scope_validate_retire_controller(context, retained);

	return error ? error : swapz_scope_retire_final(ti->private, released_mapper);
}

static const struct swapz_trial_target_ops swapz_scope_target_ops = {
	.owner = THIS_MODULE,
	.query = swapz_scope_query_controller,
	.validate = swapz_scope_validate_controller,
	.install = swapz_scope_install_controller,
	.validate_retire = swapz_scope_validate_retire_controller,
	.retire = swapz_scope_retire_controller,
};
#endif
#endif

static void swapz_drain(struct dm_target *ti)
{
	struct swapz_dm *ctx = ti->private;
	unsigned long flags;

	/*
	 * Normal DM suspend reaches ->postsuspend only after DM core has blocked
	 * new I/O, crossed its SRCU barrier and waited for all preexisting target
	 * I/O to complete. Closing swapz admission here therefore cannot race an
	 * upper writer into the target while admission is false. The same helper
	 * remains valid for dtr(), where the mapped device is already being removed.
	 */
#if defined(SWAPZ_ROUND102_CONTROLLER_TEST)
	/* dtr may bypass presuspend; exact already-stopped is idempotent. */
	swapz_scope_stop_capture(ctx);
#endif
	spin_lock_irqsave(&ctx->queue_lock, flags);
	WRITE_ONCE(ctx->accepting, false);
#if defined(SWAPZ_ROUND094_TARGET_OWNER_TEST)
	ctx->original_target_drained = false;
#endif
#if defined(SWAPZ_ROUND088_SELECTED_DM_CANDIDATE_TEST)
	swapz_round089_revoke_route_locked(ctx);
#endif
#if defined(SWAPZ_ROUND094_TARGET_OWNER_TEST)
	ctx->original_snapshot_epoch = 0;
#endif
	spin_unlock_irqrestore(&ctx->queue_lock, flags);
#if defined(SWAPZ_ROUND090_SELECTED_DM_COMPOSITION_TEST)
	swapz_round090_unpublish_target(ctx);
#endif
	/* The callback takes queue_lock. Close admission first, then cancel
	 * outside that lock before waiting for any worker or freeing it. */
	hrtimer_cancel(&ctx->retention_timer);
	/*
	 * ID150: a submitter may still be finishing its owner wake and lane
	 * return after its upper BIO was already completed. Both are short,
	 * non-blocking tails; wait for every lane before draining or destroying
	 * the workqueues that wake targets.
	 */
	while (ctx->submitter_prepare &&
	       ((u64)atomic64_read_acquire(&ctx->submitter_lane_free_mask) !=
			ctx->submitter_lane_full_mask ||
		atomic_read(&ctx->submitter_preparation_active)))
		schedule_timeout_uninterruptible(1);
	/*
	 * flush_delayed_work() only waits for the last queued instance.
	 * This worker can chain itself after its 64-BIO quantum, so merely
	 * flushing that instance (or the workqueue once) is insufficient:
	 * the closed-admission drain must not return while accepted BIO ownership
	 * remains.
	 *
	 * The admission lock is now closed. Force the pending timer to fire,
	 * wait for it, then drain *all chained* worker executions before
	 * releasing the target. drain_workqueue() explicitly allows chaining
	 * by work already executing on the draining queue.
	 */
	mod_delayed_work(ctx->workqueue, &ctx->worker, 0);
	/* The ordered worker frees prepared slots in FIFO order, allowing
	 * even a full producer queue to drain. Do not destroy either queue
	 * until every admitted BIO has reached its sole completion owner. */
	if (ctx->preparation_workqueue)
		drain_workqueue(ctx->preparation_workqueue);
	flush_delayed_work(&ctx->worker);
	while (swapz_has_inflight(ctx)) {
		struct swapz_inflight_write *head = swapz_inflight_head_slot(ctx);

		if (!head)
			break;
		wait_for_completion(&head->lower_done);
		mod_delayed_work(ctx->workqueue, &ctx->worker, 0);
		flush_delayed_work(&ctx->worker);
	}
	drain_workqueue(ctx->workqueue);
	/* The ordered worker can queue a final producer invocation while it
	 * drains. Wait for that invocation to release even an empty-queue slot
	 * before checking the free mask. Admission and ordered work are now
	 * quiescent. Closed-admission producer wake publication is serialized
	 * by queue_lock and suppressed. */
	if (ctx->preparation_workqueue)
		drain_workqueue(ctx->preparation_workqueue);
	spin_lock_irqsave(&ctx->queue_lock, flags);
	if (!list_empty(&ctx->incoming) ||
	    !list_empty(&ctx->preparation_incoming) || ctx->preparation_queued ||
	    (u64)atomic64_read(&ctx->preparation_free_mask) !=
					SWAPZ_PREPARATION_FREE_MASK ||
	    (ctx->submitter_prepare &&
	     (u64)atomic64_read(&ctx->submitter_lane_free_mask) !=
					ctx->submitter_lane_full_mask) ||
	    atomic_read(&ctx->submitter_preparation_active) ||
	    atomic_read(&ctx->preparation_workers_active) ||
	    atomic_read(&ctx->preparation_ready_current) ||
	    atomic_read(&ctx->preparation_slots_in_use) ||
	    ctx->batch_count || swapz_has_inflight(ctx) ||
	    atomic_read(&ctx->completion_active) ||
	    !bio_list_empty(&ctx->completion_bios) ||
	    ctx->authority.batch_pending || ctx->authority.in_flight) {
		spin_unlock_irqrestore(&ctx->queue_lock, flags);
		/*
		 * swapz drain invariant: accepted BIOs remain after draining.
		 * Elect the stage-specific diagnostic first; the generic hook below
		 * cannot rewrite or duplicate the selected terminal error.
		 */
		swapz_fail_at(ctx, -EUCLEAN, "target", "integrity",
			      "drain-invariant");
		swapz_fail(ctx, -EUCLEAN);
	} else {
#if defined(SWAPZ_ROUND094_TARGET_OWNER_TEST)
		ctx->original_target_drained = true;
#endif
		spin_unlock_irqrestore(&ctx->queue_lock, flags);
	}
#if defined(SWAPZ_ROUND090_SELECTED_DM_COMPOSITION_TEST)
	flush_work(&ctx->original_release_work);
	WARN_ON_ONCE(atomic_read(&ctx->original_release_busy));
#if defined(SWAPZ_ROUND094_TARGET_OWNER_TEST)
	if (ctx->original_trial) {
#if defined(SWAPZ_ROUND102_CONTROLLER_TEST)
		if (swapz_scope_external_join_missing(ctx)) {
			/* Preserve scope ownership; no synthetic external join. */
#if !defined(SWAPZ_ROUND104_INTEGRATION_TEST)
			if (!ctx->original_teardown_error)
				ctx->original_teardown_error = ctx->original_scope_stop_error ?
					ctx->original_scope_stop_error : -EBUSY;
			swapz_scope_observe_invalid();
#endif
		} else
#endif
		{
			queue_work(system_unbound_wq, &ctx->original_teardown_work);
			flush_work(&ctx->original_teardown_work);
		}
	}
#endif
#endif
	/* Every admitted BIO was queued under the same lock before this drain. */
	if (!READ_ONCE(ctx->failed)) {
		int error = swapz_issue_flush(ctx);

		if (error)
			swapz_fail(ctx, error);
	}
/* Normal suspend preserves authority and retained ownership. Only the
	 * separately fenced registered final retirement may detach mapper files. */
}

static void swapz_resume(struct dm_target *ti)
{
	struct swapz_dm *ctx = ti->private;
	unsigned long flags;

#if defined(SWAPZ_ROUND104_INTEGRATION_TEST)
	/* A true final retirement, even if cleanup remains busy, is not a
	 * reversible suspend. The independently admitted caller must remove
	 * this retired table, not reopen its I/O.
	 */
	if (ctx->original_scope_final_retirement)
		return;
#endif
	/* ID178: a predecessor from before suspend is a stale generation. */
	atomic64_inc(&ctx->lane_profile_epoch);
	spin_lock_irqsave(&ctx->queue_lock, flags);
#if defined(SWAPZ_ROUND094_TARGET_OWNER_TEST)
	ctx->original_target_drained = false;
#endif
	if (!READ_ONCE(ctx->failed))
		WRITE_ONCE(ctx->accepting, true);
	spin_unlock_irqrestore(&ctx->queue_lock, flags);
#if defined(SWAPZ_ROUND090_SELECTED_DM_COMPOSITION_TEST)
#if defined(SWAPZ_ROUND094_TARGET_OWNER_TEST)
	if (ctx->original_trial && !READ_ONCE(ctx->failed)
#if defined(SWAPZ_ROUND102_CONTROLLER_TEST)
	    && !swapz_scope_external_join_missing(ctx)
#if defined(SWAPZ_ROUND104_INTEGRATION_TEST)
	    && !ctx->original_scope_used_session
#endif
#endif
	   ) {
		queue_work(system_unbound_wq, &ctx->original_setup_work);
		flush_work(&ctx->original_setup_work);
		if (ctx->original_setup_error && ctx->original_setup_error != -EALREADY)
			DMERR("guarded owner setup declined errno=%d", ctx->original_setup_error);
	}
#else
	swapz_round090_publish_target(ctx);
#endif
#endif
}

static void swapz_free(struct swapz_dm *ctx)
{
	swapz_u8 slot, prep_lane;

	if (!ctx)
		return;
	hrtimer_cancel(&ctx->retention_timer);
	if (ctx->workqueue) {
		/* The constructor-failure path has no accepted BIOs.
		 * The live teardown path already closed admission and drained
		 * every chained work item before arriving here. */
		cancel_delayed_work_sync(&ctx->worker);
		drain_workqueue(ctx->workqueue);
		destroy_workqueue(ctx->workqueue);
	}
	if (ctx->preparation_workqueue) {
		cancel_work_sync(&ctx->completion_work);
		for (prep_lane = 0; prep_lane < ctx->preparation_worker_count;
		     ++prep_lane)
			cancel_work_sync(&ctx->preparation_lanes[prep_lane].work);
		drain_workqueue(ctx->preparation_workqueue);
		destroy_workqueue(ctx->preparation_workqueue);
	}
	if (ctx->preparation_lanes) {
		for (prep_lane = 0; prep_lane < ctx->preparation_worker_count;
		     ++prep_lane) {
			kvfree(ctx->preparation_lanes[prep_lane].predictor_page);
			kvfree(ctx->preparation_lanes[prep_lane].delta64_candidate_page);
			kvfree(ctx->preparation_lanes[prep_lane].lz4_workmem);
		}
		kfree(ctx->preparation_lanes);
	}
	if (ctx->submitter_lanes) {
		for (prep_lane = 0; prep_lane < ctx->submitter_lane_count;
		     ++prep_lane) {
			kvfree(ctx->submitter_lanes[prep_lane].predictor_page);
			kvfree(ctx->submitter_lanes[prep_lane].delta64_candidate_page);
			kvfree(ctx->submitter_lanes[prep_lane].lz4_workmem);
		}
		kvfree(ctx->submitter_lanes);
	}
	vfree(ctx->preparation_pages);
	if (ctx->io_client)
		dm_io_client_destroy(ctx->io_client);
	if (ctx->backing)
		dm_put_device(ctx->target, ctx->backing);
	kvfree(ctx->maps);
	kvfree(ctx->live_records);
	kvfree(ctx->extent_classes);
	kvfree(ctx->extent_sequence_delta);
	kvfree(ctx->segment_sequence_base);
	kvfree(ctx->segment_backing_pages);
	vfree(ctx->batch_bytes);
	vfree(ctx->gc_bytes_store);
	kvfree(ctx->gc_scores);
	kvfree(ctx->gc_io_scores);
	kvfree(ctx->gc_min_live_blocks);
	kvfree(ctx->gc_segment_evictions);
	kvfree(ctx->segment_mapped_pages);
	kvfree(ctx->segment_program_counts);
	kvfree(ctx->segment_first_page);
	kvfree(ctx->segment_last_page);
	kvfree(ctx->page_prev_in_segment);
	kvfree(ctx->page_next_in_segment);
	kvfree(ctx->segment_trimmed);
	kvfree(ctx->segment_roles);
	vfree(ctx->input_page);
	kvfree(ctx->predictor_page);
	kvfree(ctx->delta64_candidate_page);
	vfree(ctx->read_page);
	vfree(ctx->read_compressed);
	vfree(ctx->engine.write_scratch);
	vfree(ctx->engine.read_scratch);
	vfree(ctx->engine.read_metadata_cache);
	vfree(ctx->engine.read_extent_cache);
	vfree(ctx->read_pages_store);
	vfree(ctx->read_coalesce_scratch);
	if (ctx->read_slots) {
		for (slot = 0; slot < SWAPZ_PARALLEL_READ_SLOTS; ++slot) {
			vfree(ctx->read_slots[slot].engine.read_scratch);
			vfree(ctx->read_slots[slot].read_compressed);
			kvfree(ctx->read_slots[slot].predictor_page);
		}
		kvfree(ctx->read_slots);
	}
	vfree(ctx->engine.bulk_scratch);
	kvfree(ctx->engine.bulk_txs);
	kvfree(ctx->lz4_workmem);
	kfree(ctx);
}

#if defined(SWAPZ_ROUND094_TARGET_OWNER_TEST)
/* ROUND096_TARGET_RELEASE_BEGIN */
/* Called only after serialized drain and all optional work joins. An EBUSY
 * alone does not prove a durable independent retry. Frozen R095 owner has
 * no such guarantee; the native call below therefore supplies false.
 * The explicit host boundary may model the future built-in contract.
 */
static bool swapz_round096_target_can_free(const struct swapz_dm *ctx,
		bool independent_retry)
{
#if defined(SWAPZ_ROUND097_GATED_TARGET_TEST)
	/* Real retry transfer clears the identity; a caller flag cannot
	 * substitute for it. Historical extraction below stays unchanged.
	 */
	(void)independent_retry;
	return
#if defined(SWAPZ_ROUND102_CONTROLLER_TEST)
	       !ctx->original_retained_scope.identity && !ctx->original_scope_file &&
#endif
	       (!ctx->original_trial || ctx->original_target_drained) &&
	       swapz_round097_target_debt_free(ctx) &&
	       !ctx->original_owner_session && !ctx->original_owner_epoch &&
	       !ctx->original_owner_closing;
#else
	if ((ctx->original_trial && !ctx->original_target_drained) ||
	    ctx->original_listed || ctx->original_route.registration_epoch ||
	    ctx->original_snapshot_epoch || ctx->original_storage ||
	    ctx->original_decoder_bridge || ctx->original_decode_scratch ||
	    ctx->original_decode_verified || ctx->original_storage_ready ||
	    ctx->original_bridge_ready || ctx->original_retired_cap.broker ||
	    ctx->original_cap.broker || ctx->original_release_ref.broker ||
	    atomic_read(&ctx->original_release_busy))
		return false;
	if (!ctx->original_owner_session && !ctx->original_owner_epoch &&
	    !ctx->original_owner_closing)
		return true;
	return independent_retry && ctx->original_owner_session &&
	       ctx->original_owner_epoch && ctx->original_owner_closing &&
	       ctx->original_teardown_error == -EBUSY;
#endif
}
/* ROUND096_TARGET_RELEASE_END */
#endif

static void swapz_dtr(struct dm_target *ti)
{
	struct swapz_dm *ctx = ti->private;

	if (!ctx)
		return;
	swapz_drain(ti);
#if defined(SWAPZ_ROUND104_INTEGRATION_TEST)
	/* dtr is too late to break a circular mapper reference; the actual
	 * pre-destruction registered caller must already have relinquished it.
	 * If the invariant is violated, preserve detached quarantine, never
	 * try a conflicting file detach under DM destruction locks. */
	if (swapz_scope_external_join_missing(ctx)) {
		if (!ctx->original_teardown_error)
			ctx->original_teardown_error = -EUCLEAN;
		swapz_scope_observe_invalid();
	}
#endif
#if defined(SWAPZ_ROUND097_GATED_TARGET_TEST)
	if (
#if defined(SWAPZ_ROUND102_CONTROLLER_TEST)
	    !swapz_scope_external_join_missing(ctx) &&
#endif
	    ctx->original_gated_storage && ctx->original_target_drained &&
	    !atomic_read(&ctx->original_release_busy)) {
		int error;

		mutex_lock(&ctx->ordered_owner);
		error = swapz_round097_retire_target_records(ctx);
		mutex_unlock(&ctx->ordered_owner);
		if (!error) {
			queue_work(system_unbound_wq, &ctx->original_teardown_work);
			flush_work(&ctx->original_teardown_work);
		} else
			ctx->original_teardown_error = error;
	}
#endif
#if defined(SWAPZ_ROUND094_TARGET_OWNER_TEST)
	/* The hard-disabled claim cannot publish a typed record. If close
	 * nevertheless fails, retain any still-owned optional allocations and
	 * context, rather than freeing callback/authority memory on an invariant
	 * violation. No new entrants after drain; report failure only.
	 */
	if (!swapz_round096_target_can_free(ctx, false)) {
		DMERR("guarded owner teardown quarantined errno=%d", ctx->original_teardown_error);
#if defined(SWAPZ_ROUND102_CONTROLLER_TEST)
		/* The registry and target work have been drained. A detached
		 * quarantine is not a reusable live table. Drop the table-owned
		 * device reference here, never dereference a destroyed target.
		 * No recovery entry is supplied without an external join. */
		if (ctx->backing) {
			dm_put_device(ti, ctx->backing);
			ctx->backing = NULL;
		}
		ctx->target = NULL;
#endif
		goto detach;
	}
#endif
	swapz_free(ctx);
#if defined(SWAPZ_ROUND094_TARGET_OWNER_TEST)
detach:
#endif
	/* Both ordinary destruction and guarded quarantine detach exactly once. */
	ti->private = NULL;
}

static u64 swapz_authority_metadata_ram_bytes(
	swapz_u32 logical_pages, swapz_u32 physical_blocks,
	swapz_u32 segment_count)
{
	/*
	 * Production geometry-scaled authority/index state:
	 *   logical page: map + exact segment prev/next links,
	 *   physical block: liveness + extent class + sequence delta,
	 *   segment: GC/accounting/role/sequence sidecars.
	 * A sparse Linux-swap bad-page translation map is conditional and added
	 * by the constructor after this common geometry-scaled total.
	 * Keep this formula beside the allocations and cache the result once.
	 */
	return (u64)logical_pages *
			(sizeof(struct swapz_map) + 2U * sizeof(swapz_u32)) +
	       (u64)physical_blocks *
			(sizeof(swapz_u16) + 2U * sizeof(swapz_u8)) +
	       (u64)segment_count *
			(8U * sizeof(swapz_u32) + sizeof(swapz_u16) +
			 2U * sizeof(swapz_u8));
}

static u64 swapz_read_payload_cache_ram_bytes(void)
{
	/* Lower payload residency only; no swapz authority is reconstructed here. */
	return (u64)SWAPZ_READ_METADATA_CACHE_ENTRIES * SWAPZ_BLOCK_BYTES +
	       (u64)SWAPZ_READ_EXTENT_CACHE_ENTRIES * SWAPZ_MAX_EXTENT_BYTES;
}

static int swapz_ctr(struct dm_target *ti, unsigned int argc, char **argv)
{
	struct swapz_dm *ctx;
	u64 logical, physical, total_blocks, device_bytes;
	bool is_nullb;
	u32 budget = 0, window = SWAPZ_MAX_RECORDS, verify = 0;
	u32 gc_policy = 2, flush_fail_nth = 0;
	u32 lower_bulk = 1, write_fail_nth = 0, retain = 0;
	u32 codec_fault_owner = SWAPZ_CODEC_FAULT_NONE, read_fail_nth = 0;
	swapz_u8 read_slot, prep_lane;
	int error;

	if (argc < 1 || argc > 11 || ti->len % SWAPZ_SECTORS) {
		ti->error = "Usage: <dedicated backing> [read_blocks 0..3] [window 1..64] [verify 0|1] [gc 0=count|1=bytes|2=io] [test_fail_flush_nth 0..64] [lower_bulk 0=off|1=adjacent|2=allow-padding] [test_fail_write_nth 0..65535] [retain_ms 0..4; null_blk qualification 0..64] [test_fail_codec_owner 0=off|1=submitter|2=background|3=inline] [test_fail_read_nth 0..65535]";
		return -EINVAL;
	}
	if (argc > 1 && (kstrtou32(argv[1], 10, &budget) || budget > 3))
		return -EINVAL;
	if (argc > 2 && (kstrtou32(argv[2], 10, &window) ||
			 window < 1 || window > SWAPZ_MAX_RECORDS))
		return -EINVAL;
	if (argc > 3 && (kstrtou32(argv[3], 10, &verify) || verify > 1U))
		return -EINVAL;
	if (argc > 4 && (kstrtou32(argv[4], 10, &gc_policy) ||
			 gc_policy > 2U))
		return -EINVAL;
	/* Fault injection is test-only and restricted by the same null_blk
	 * admission guard as all loaded swapz I/O. */
	if (argc > 5 && (kstrtou32(argv[5], 10, &flush_fail_nth) ||
			 flush_fail_nth > 64U))
		return -EINVAL;
	if (argc > 6 && (kstrtou32(argv[6], 10, &lower_bulk) ||
			 lower_bulk > 2U))
		return -EINVAL;
	/* Nth synchronous lower WRITE attempt, regardless of foreground/GC.
	 * It fails BEFORE dm_io, for isolated fail-closed protocol testing. */
	if (argc > 7 && (kstrtou32(argv[7], 10, &write_fail_nth) ||
			 write_fail_nth > 65535U))
		return -EINVAL;
	if (argc > 8 && (kstrtou32(argv[8], 10, &retain) ||
			 retain > SWAPZ_NULLBLK_TEST_MAX_RETAIN_MS))
		return -EINVAL;
	if (argc > 9 && (kstrtou32(argv[9], 10, &codec_fault_owner) ||
			 codec_fault_owner > SWAPZ_CODEC_FAULT_INLINE))
		return -EINVAL;
	if (argc > 10 && (kstrtou32(argv[10], 10, &read_fail_nth) ||
			  read_fail_nth > 65535U))
		return -EINVAL;
	if (!swapz_delta64_lz4_acceleration ||
	    swapz_delta64_lz4_acceleration > 4U) {
		ti->error = "delta64_lz4_acceleration must be in 1..4";
		return -EINVAL;
	}
	if (swapz_work_conserving_hand_records != 8U &&
	    swapz_work_conserving_hand_records != 16U &&
	    swapz_work_conserving_hand_records != 64U) {
		ti->error = "work_conserving_hand_records must be 8, 16 or 64";
		return -EINVAL;
	}
	if (swapz_work_conserving_hand_records !=
		    SWAPZ_WORK_CONSERVING_HAND_RECORDS &&
	    (!swapz_async_prepare || !retain)) {
		ti->error =
			"nondefault hand threshold requires async_prepare=1 retain_ms>0";
		return -EINVAL;
	}
	if (swapz_test_fail_constructor_stage >
		    SWAPZ_CONSTRUCTOR_FAIL_AFTER_PREPARATION_WORKQUEUE) {
		ti->error = "test_fail_constructor_stage must be in 0..8";
		return -EINVAL;
	}
	if (!swapz_async_prepare &&
	    swapz_test_fail_constructor_stage >=
		    SWAPZ_CONSTRUCTOR_FAIL_AFTER_PREPARATION_SCRATCH) {
		ti->error =
			"late constructor fault stages require async_prepare=1";
		return -EINVAL;
	}
	ctx = kzalloc(sizeof(*ctx), GFP_KERNEL);
	if (!ctx)
		return -ENOMEM;
	ti->private = ctx;
	ctx->target = ti;
	ctx->max_window = (swapz_u8)window;
	ctx->retained_burst_target =
		swapz_window_initial_burst_target(ctx->max_window);
	ctx->gc_cost_policy = gc_policy;
	ctx->retain_ms = retain;
	ctx->flush_meter.fail_nth = flush_fail_nth;
	ctx->write_fault_nth = write_fail_nth;
	ctx->read_fault_nth = read_fail_nth;
	ctx->codec_fault_owner = codec_fault_owner;
	ctx->engine.max_read_blocks_per_record = (swapz_u8)budget;
	ctx->engine.verify_after_write = verify;
	ctx->engine.bulk_enabled = lower_bulk;
	ctx->async_prepare = swapz_async_prepare;
	ctx->work_conserving_hand_records =
		(swapz_u8)swapz_work_conserving_hand_records;
	ctx->submitter_prepare = ctx->async_prepare && swapz_submitter_prepare;
	ctx->delta64_rescue_enabled = swapz_delta64_rescue_enabled;
	ctx->invalidate_cache_on_write_admit =
		swapz_invalidate_cache_on_write_admit;
	ctx->preparation_worker_count =
		ctx->async_prepare ? SWAPZ_DELTA64_PREPARATION_WORKERS : 0U;
	ctx->submitter_lane_count = ctx->submitter_prepare ?
		(swapz_u8)min_t(unsigned int, num_possible_cpus(),
			       SWAPZ_SUBMITTER_PREPARATION_LANES_MAX) : 0U;
	ctx->submitter_lane_full_mask = ctx->submitter_lane_count ?
		((1ULL << ctx->submitter_lane_count) - 1ULL) : 0ULL;
	ctx->delta64_lz4_acceleration =
		(swapz_u8)swapz_delta64_lz4_acceleration;
	spin_lock_init(&ctx->queue_lock);
#if defined(SWAPZ_ROUND090_SELECTED_DM_COMPOSITION_TEST)
	INIT_LIST_HEAD(&ctx->original_registry);
	INIT_WORK(&ctx->original_release_work, swapz_round090_release_work);
	INIT_WORK(&ctx->original_cap_release_work, swapz_round090_cap_release_work);
#if defined(SWAPZ_ROUND094_TARGET_OWNER_TEST)
	INIT_WORK(&ctx->original_setup_work, swapz_round094_setup_work);
	INIT_WORK(&ctx->original_teardown_work, swapz_round094_teardown_work);
#endif
	atomic_set(&ctx->original_release_busy, 0);
#endif
	mutex_init(&ctx->ordered_owner);
	INIT_LIST_HEAD(&ctx->incoming);
	INIT_LIST_HEAD(&ctx->preparation_incoming);
	INIT_DELAYED_WORK(&ctx->worker, swapz_worker);
	bio_list_init(&ctx->deferred_upper_completions);
	bio_list_init(&ctx->completion_bios);
	INIT_WORK(&ctx->completion_work, swapz_completion_work);
	atomic_set(&ctx->completion_active, 0);
	atomic64_set(&ctx->verified_zswap_origin_admitted, 0);
	atomic64_set(&ctx->foreground_committed_verified_zswap_writeback, 0);
	atomic64_set(&ctx->upper_write_completed_ok, 0);
	atomic64_set(&ctx->upper_write_completed_err, 0);
	atomic64_set(&ctx->ack_dwell_deferred_count, 0);
	atomic64_set(&ctx->ack_dwell_deferred_ns, 0);
	atomic64_set(&ctx->ack_dwell_immediate_count, 0);
	atomic64_set(&ctx->ack_dwell_immediate_ns, 0);
	for (read_slot = 0; read_slot < SWAPZ_LANE_DWELL_BINS; ++read_slot) {
		atomic64_set(&ctx->ack_dwell_deferred_bins[read_slot], 0);
		atomic64_set(&ctx->ack_dwell_immediate_bins[read_slot], 0);
	}
	atomic64_set(&ctx->endio_write_seen_ok, 0);
	atomic64_set(&ctx->endio_write_seen_err, 0);
	atomic64_set(&ctx->endio_write_forced_err, 0);
	atomic64_set(&ctx->codec_fault_calls, 0);
	atomic_set(&ctx->codec_fault_injected, 0);
	atomic64_set(&ctx->read_fault_calls, 0);
	atomic_set(&ctx->read_fault_injected, 0);
	atomic64_set(&ctx->preparation_free_mask,
		     (s64)SWAPZ_PREPARATION_FREE_MASK);
	atomic64_set(&ctx->submitter_lane_free_mask,
		     (s64)ctx->submitter_lane_full_mask);
	atomic_set(&ctx->submitter_preparation_active, 0);
	atomic_set(&ctx->submitter_preparation_active_max, 0);
	atomic64_set(&ctx->accepted_work_lower_idle_wake_ns, 0);
	/* Epoch zero is reserved as "not sampled"; first measurement epoch is 1. */
	atomic64_set(&ctx->lane_profile_epoch, 1);
	atomic_set(&ctx->lower_write_active, 0);
	atomic64_set(&ctx->sync_lower_write_started_ns, 0);
	atomic_set(&ctx->preparation_workers_active, 0);
	atomic_set(&ctx->preparation_workers_active_max, 0);
	atomic_set(&ctx->preparation_tail_credit, 0);
	atomic_set(&ctx->preparation_ready_current, 0);
	atomic_set(&ctx->preparation_ready_max, 0);
	atomic_set(&ctx->preparation_slots_in_use, 0);
	atomic_set(&ctx->preparation_slots_in_use_max, 0);
#if LINUX_VERSION_CODE >= KERNEL_VERSION(6, 13, 0)
	hrtimer_setup(&ctx->retention_timer, swapz_retention_wake,
		      CLOCK_MONOTONIC, HRTIMER_MODE_ABS);
#else
	hrtimer_init(&ctx->retention_timer, CLOCK_MONOTONIC, HRTIMER_MODE_ABS);
	ctx->retention_timer.function = swapz_retention_wake;
#endif

	error = dm_get_device(ti, argv[0], dm_table_get_mode(ti->table),
			      &ctx->backing);
	if (error) {
		ti->error = "Cannot open swapz dedicated backing device";
		goto fail;
	}
	if (!ctx->backing->bdev->bd_disk) {
		ti->error = "Backing device has no disk identity";
		error = -EINVAL;
		goto fail;
	}
	is_nullb = !strncmp(ctx->backing->bdev->bd_disk->disk_name, "nullb", 5);
	if (is_nullb) {
		const char *disk_suffix =
			ctx->backing->bdev->bd_disk->disk_name + 5;

		/*
		 * null_blk uses nullbN for indexed devices and the exact configfs
		 * item name for owned devices. Admit only the harness-created
		 * nullb-swapz-<16 lowercase hex digits> name as a second synthetic
		 * shape; do not turn an arbitrary nullb prefix into a bypass of
		 * real-partition/SWAPSPACE2 admission. The privileged harness also
		 * verifies actual null_blk driver, configfs and block identity.
		 */
		/* The token begins exactly after the full "-swapz-" delimiter. */
		const size_t owned_prefix_length = sizeof("-swapz-") - 1U;

		if (!strncmp(disk_suffix, "-swapz-", owned_prefix_length)) {
			const char *owned_token = disk_suffix + owned_prefix_length;
			unsigned int token_index;

			for (token_index = 0; token_index < 16; ++token_index) {
				char token_character = owned_token[token_index];

				if ((token_character < '0' || token_character > '9') &&
				    (token_character < 'a' || token_character > 'f')) {
					is_nullb = false;
					break;
				}
			}
			if (is_nullb && owned_token[16] != '\0')
				is_nullb = false;
		} else {
			if (!*disk_suffix)
				is_nullb = false;
			for (; *disk_suffix; ++disk_suffix)
				if (*disk_suffix < '0' || *disk_suffix > '9') {
					is_nullb = false;
					break;
			}
		}
	}
	/*
	 * Payload-only storage is necessary but not sufficient for real-device
	 * admission. The same built module is first qualified on owned RAM backing;
	 * only an evidence-validating loader may then set this immutable token.
	 */
	/*
	 * Only an actual Linux swap partition may serve as physical backing.
	 * A whole disk or other block device is not authorized merely because
	 * its first page contains a copied SWAPSPACE2 signature. Owned null_blk
	 * disks intentionally remain synthetic qualification fixtures.
	 */
	if (!is_nullb && !bdev_is_partition(ctx->backing->bdev)) {
		ti->error = "Physical backing must be an existing swap partition";
		error = -EINVAL;
		goto fail;
	}
	if (!is_nullb && !swapz_physical_ram_metadata_qualified) {
		ti->error =
			"Physical backing requires exact-source loaded RAM qualification";
		error = -EOPNOTSUPP;
		goto fail;
	}
	if (swapz_test_fail_constructor_stage && !is_nullb) {
		ti->error =
			"Constructor fault injection is restricted to null_blk";
		error = -EOPNOTSUPP;
		goto fail;
	}
	if (swapz_constructor_test_should_fail(
		    SWAPZ_CONSTRUCTOR_FAIL_AFTER_BACKING)) {
		error = -ENOMEM;
		goto fail;
	}
	if (ctx->work_conserving_hand_records != SWAPZ_WORK_CONSERVING_HAND_RECORDS &&
	    !is_nullb) {
		ti->error = "nondefault hand threshold is restricted to null_blk";
		error = -EOPNOTSUPP;
		goto fail;
	}
	if (!is_nullb && retain > SWAPZ_MAX_RETAIN_MS) {
		ti->error = "retain_ms above 4 is restricted to null_blk qualification";
		error = -EINVAL;
		goto fail;
	}
	if (bdev_is_zoned(ctx->backing->bdev) ||
	    bdev_read_only(ctx->backing->bdev) ||
	    bdev_logical_block_size(ctx->backing->bdev) > SWAPZ_BLOCK_BYTES ||
	    SWAPZ_BLOCK_BYTES % bdev_logical_block_size(ctx->backing->bdev)) {
		ti->error = "Unsupported zoned, read-only or unaligned swapz backing";
		error = -EINVAL;
		goto fail;
	}
	ctx->io_client = dm_io_client_create();
	if (IS_ERR(ctx->io_client)) {
		error = PTR_ERR(ctx->io_client);
		ctx->io_client = NULL;
		goto fail;
	}
	if (swapz_constructor_test_should_fail(
		    SWAPZ_CONSTRUCTOR_FAIL_AFTER_IO_CLIENT)) {
		error = -ENOMEM;
		goto fail;
	}
	device_bytes = (u64)bdev_nr_sectors(ctx->backing->bdev) << SECTOR_SHIFT;
	ctx->backing_device_bytes = device_bytes;
	if (is_nullb) {
		ctx->data_start_block = 0;
		ctx->physical_backing = false;
		if (swapz_allow_physical_backing) {
			bool swap_magic_present = false;

			/*
			 * Ordinary null_blk tests remain I/O-free and use the full
			 * device. A lifecycle rehearsal becomes header-backed only
			 * when block zero already contains a valid SWAPSPACE2 header.
			 * Keep that first page reserved exactly like a real partition.
			 * A malformed Linux swap header fails closed rather than
			 * silently falling back to unrestricted synthetic test mode.
			 */
			error = swapz_validate_linux_swap_header(
				ctx, device_bytes, &swap_magic_present);
			if (error && (error != -EPERM || swap_magic_present)) {
				ti->error =
					"Null_blk has an unreadable or invalid Linux swap header";
				goto fail;
			}
			if (!error) {
				if (flush_fail_nth || write_fail_nth ||
				    codec_fault_owner || read_fail_nth) {
					ti->error =
						"Fault injection is forbidden on header-backed storage";
					error = -EINVAL;
					goto fail;
				}
				ctx->data_start_block = 1U;
				ctx->physical_backing = true;
			} else {
				error = 0;
			}
		}
	} else {
		if (!swapz_physical_backing_arch_supported()) {
			ti->error = "Physical backing requires supported little-endian x86_64 or ARM64";
			error = -EOPNOTSUPP;
			goto fail;
		}
		if (!swapz_allow_physical_backing) {
			ti->error = "Physical backing requires allow_physical_backing=1";
			error = -EOPNOTSUPP;
			goto fail;
		}
		if (flush_fail_nth || write_fail_nth || codec_fault_owner ||
		    read_fail_nth) {
			ti->error = "Fault injection is forbidden on physical backing";
			error = -EINVAL;
			goto fail;
		}
		error = swapz_validate_linux_swap_header(
			ctx, device_bytes, NULL);
		if (error) {
			ti->error = "Physical backing requires a valid ordinary Linux swap header";
			goto fail;
		}
		ctx->data_start_block = 1U;
		ctx->physical_backing = true;
	}
	/* Bounded ordered-worker fan-out is fixed-on production infrastructure.
	 * ID63 independently controls only adjacent exact-range coalescing. */
	ctx->read_grouping_enabled = true;
	ctx->read_coalescing_enabled = swapz_read_coalesce;
	logical = div_u64(ti->len, SWAPZ_SECTORS);
	total_blocks = div_u64(bdev_nr_sectors(ctx->backing->bdev), SWAPZ_SECTORS);
	if (total_blocks <= ctx->data_start_block) {
		ti->error = "Backing has no usable SWAPZ data blocks";
		error = -EINVAL;
		goto fail;
	}
	if (ctx->physical_backing) {
		/* Header parsing already removed the protected page, partial tail,
		 * and every complete segment contaminated by a Linux bad page. */
		physical = ctx->backing_layout_blocks;
	} else {
		physical = total_blocks - ctx->data_start_block;
		physical = div_u64(physical, SWAPZ_SEGMENT_BLOCKS) *
			   SWAPZ_SEGMENT_BLOCKS;
	}
	if (!logical || logical > U32_MAX || physical > U32_MAX ||
	    physical < 3U * SWAPZ_SEGMENT_BLOCKS) {
		ti->error = "swapz requires at least three 1MiB physical segments";
		error = -EINVAL;
		goto fail;
	}
	/*
	 * Reject impossible capacity before any logical/physical-sized arrays.
	 * swapz_authority_init() rechecks the same policy after allocation, but
	 * that cannot protect the constructor from a doomed multi-gigabyte
	 * kvcalloc request.
	 */
	error = swapz_authority_validate_geometry(
		(u32)logical, (u32)physical, NULL);
	if (error) {
		ti->error =
			"Insufficient capacity for uncompressed pages plus swapz reserve";
		goto fail;
	}
	ctx->logical_pages = logical;
	ctx->physical_blocks = physical;
	ctx->segment_count = physical / SWAPZ_SEGMENT_BLOCKS;
	ctx->authority_metadata_ram_bytes = swapz_authority_metadata_ram_bytes(
		ctx->logical_pages, ctx->physical_blocks, ctx->segment_count);
	if (ctx->segment_backing_pages)
		ctx->authority_metadata_ram_bytes +=
			(u64)ctx->segment_count *
			sizeof(*ctx->segment_backing_pages);
	ctx->read_payload_cache_ram_bytes = swapz_read_payload_cache_ram_bytes();
	/*
	 * These capacity-sized authority indexes are fully initialized by the
	 * authority enable functions below. Allocate without an eager zero pass so
	 * large swap devices do not write the same RAM twice during construction.
	 * Sidecars with no authority initializer remain zero-allocated separately.
	 */
	ctx->gc_scores = kvmalloc_array(ctx->segment_count,
				  sizeof(*ctx->gc_scores), GFP_KERNEL);
	ctx->gc_io_scores = kvmalloc_array(ctx->segment_count,
				     sizeof(*ctx->gc_io_scores), GFP_KERNEL);
	ctx->gc_min_live_blocks = kvmalloc_array(ctx->segment_count,
					  sizeof(*ctx->gc_min_live_blocks),
					  GFP_KERNEL);
	ctx->gc_segment_evictions = kvcalloc(ctx->segment_count,
					    sizeof(*ctx->gc_segment_evictions),
					    GFP_KERNEL);
	ctx->segment_mapped_pages = kvmalloc_array(ctx->segment_count,
					    sizeof(*ctx->segment_mapped_pages),
					    GFP_KERNEL);
	ctx->segment_program_counts = kvmalloc_array(ctx->segment_count,
					      sizeof(*ctx->segment_program_counts),
					      GFP_KERNEL);
	ctx->segment_first_page = kvmalloc_array(ctx->segment_count,
					   sizeof(*ctx->segment_first_page),
					   GFP_KERNEL);
	ctx->segment_last_page = kvmalloc_array(ctx->segment_count,
					  sizeof(*ctx->segment_last_page),
					  GFP_KERNEL);
	ctx->page_prev_in_segment = kvmalloc_array(logical,
					     sizeof(*ctx->page_prev_in_segment),
					     GFP_KERNEL);
	ctx->page_next_in_segment = kvmalloc_array(logical,
					     sizeof(*ctx->page_next_in_segment),
					     GFP_KERNEL);
	ctx->segment_trimmed = kvcalloc(ctx->segment_count,
					sizeof(*ctx->segment_trimmed), GFP_KERNEL);
	ctx->segment_roles = kvmalloc_array(ctx->segment_count,
				     sizeof(*ctx->segment_roles), GFP_KERNEL);
	ctx->maps = kvmalloc_array(logical, sizeof(*ctx->maps), GFP_KERNEL);
	ctx->live_records = kvmalloc_array(physical, sizeof(*ctx->live_records), GFP_KERNEL);
	ctx->extent_classes = kvmalloc_array(physical, sizeof(*ctx->extent_classes), GFP_KERNEL);
	ctx->extent_sequence_delta = kvmalloc_array(physical,
						      sizeof(*ctx->extent_sequence_delta),
						      GFP_KERNEL);
	ctx->segment_sequence_base = kvmalloc_array(
		ctx->segment_count, sizeof(*ctx->segment_sequence_base), GFP_KERNEL);
	if (!ctx->maps || !ctx->live_records || !ctx->extent_classes ||
	    !ctx->extent_sequence_delta || !ctx->segment_sequence_base ||
	    !ctx->gc_scores || !ctx->gc_io_scores ||
	    !ctx->gc_min_live_blocks ||
	    !ctx->gc_segment_evictions || !ctx->segment_mapped_pages ||
	    !ctx->segment_program_counts || !ctx->segment_first_page ||
	    !ctx->segment_last_page || !ctx->page_prev_in_segment ||
	    !ctx->page_next_in_segment || !ctx->segment_trimmed ||
	    !ctx->segment_roles) {
		error = -ENOMEM;
		goto fail;
	}
	error = swapz_authority_init(&ctx->authority, ctx->maps,
				  ctx->live_records, ctx->extent_classes,
				  (u32)logical, (u32)physical);
	if (error) {
		ti->error = "Insufficient capacity for uncompressed pages plus swapz reserve";
		goto fail;
	}
	error = swapz_enable_extent_sequence_index(
		&ctx->authority, ctx->extent_sequence_delta,
		ctx->segment_sequence_base, ctx->segment_count);
	if (error) {
		ti->error = "Cannot initialize compact extent sequence index";
		goto fail;
	}
	/* Production allocator exchanges ownership of one GC reserve segment
	 * and one fully evacuated foreground victim every completed cycle. */
	ctx->authority.reuse_dead_segments = 1;
	error = swapz_enable_segment_rotation(&ctx->authority,
					  ctx->segment_roles, ctx->segment_count);
	if (error) {
		ti->error = "Cannot initialize rotating GC reserve roles";
		goto fail;
	}
	ctx->gc_reserve_segments_initial =
		ctx->segment_count -
		(ctx->physical_blocks - ctx->authority.reserve_blocks) /
			SWAPZ_SEGMENT_BLOCKS;
	ctx->gc_reserve_segments_current = ctx->gc_reserve_segments_initial;
	error = swapz_enable_segment_mapping_counts(&ctx->authority,
						ctx->segment_mapped_pages,
						ctx->segment_count);
	if (error) {
		ti->error = "Cannot initialize exact segment mapping counts";
		goto fail;
	}
	error = swapz_enable_segment_program_counts(&ctx->authority,
						 ctx->segment_program_counts,
						 ctx->segment_count);
	if (error) {
		ti->error = "Cannot initialize logical segment-open accounting";
		goto fail;
	}
	error = swapz_enable_segment_page_lists(&ctx->authority,
					      ctx->segment_first_page,
					      ctx->segment_last_page,
					      ctx->page_prev_in_segment,
					      ctx->page_next_in_segment,
					      ctx->segment_count,
					      ctx->logical_pages);
	if (error) {
		ti->error = "Cannot initialize exact segment page lists";
		goto fail;
	}
	error = swapz_enable_segment_gc_accounting(&ctx->authority,
					      ctx->gc_scores,
					      ctx->gc_io_scores,
					      ctx->gc_min_live_blocks,
					      ctx->segment_count);
	if (error) {
		ti->error = "Cannot initialize incremental GC victim accounting";
		goto fail;
	}
	ctx->authority.dead_segment_recycle = swapz_discard_dead_segment;
	ctx->authority.dead_segment_recycle_opaque = ctx;
	if (swapz_constructor_test_should_fail(
		    SWAPZ_CONSTRUCTOR_FAIL_AFTER_AUTHORITY)) {
		error = -ENOMEM;
		goto fail;
	}
	ctx->batch_bytes = vzalloc(SWAPZ_BATCH_BYTES);
	ctx->gc_bytes_store = vzalloc(SWAPZ_BATCH_BYTES);
	ctx->input_page = vzalloc(SWAPZ_BLOCK_BYTES);
	if (ctx->delta64_rescue_enabled) {
		ctx->predictor_page = kvmalloc(SWAPZ_BLOCK_BYTES, GFP_KERNEL);
		ctx->delta64_candidate_page = kvmalloc(SWAPZ_BLOCK_BYTES, GFP_KERNEL);
	}
	ctx->read_page = vzalloc(SWAPZ_BLOCK_BYTES);
	ctx->read_compressed = vzalloc(SWAPZ_BLOCK_BYTES);
	ctx->engine.write_scratch = vzalloc(SWAPZ_MAX_EXTENT_BYTES);
	ctx->engine.read_scratch = vzalloc(SWAPZ_MAX_EXTENT_BYTES);
	ctx->engine.read_metadata_cache =
		vzalloc(SWAPZ_READ_METADATA_CACHE_ENTRIES * SWAPZ_BLOCK_BYTES);
	ctx->engine.read_extent_cache =
		vzalloc(SWAPZ_READ_EXTENT_CACHE_ENTRIES * SWAPZ_MAX_EXTENT_BYTES);
	if (ctx->read_grouping_enabled) {
		ctx->read_slots = kvcalloc(SWAPZ_PARALLEL_READ_SLOTS,
					   sizeof(*ctx->read_slots), GFP_KERNEL);
		ctx->read_pages_store =
			vzalloc((size_t)SWAPZ_MAX_RECORDS * SWAPZ_BLOCK_BYTES);
		ctx->read_coalesce_scratch =
			vzalloc(2U * SWAPZ_MAX_EXTENT_BYTES);
	}
	ctx->engine.bulk_scratch = vzalloc(SWAPZ_BULK_BLOCKS * SWAPZ_BLOCK_BYTES);
	ctx->engine.bulk_txs = kvcalloc(SWAPZ_MAX_RECORDS,
				       sizeof(*ctx->engine.bulk_txs),
				       GFP_KERNEL);
	ctx->lz4_workmem = kvmalloc(LZ4_MEM_COMPRESS, GFP_KERNEL);
	if (!ctx->batch_bytes || !ctx->gc_bytes_store ||
	    !ctx->gc_scores || !ctx->gc_io_scores || !ctx->input_page ||
	    (ctx->delta64_rescue_enabled &&
	     (!ctx->predictor_page || !ctx->delta64_candidate_page)) ||
	    !ctx->read_page || !ctx->read_compressed ||
	    !ctx->engine.write_scratch || !ctx->engine.read_scratch ||
	    !ctx->engine.read_metadata_cache || !ctx->engine.read_extent_cache ||
	    (ctx->read_grouping_enabled &&
	     (!ctx->read_slots || !ctx->read_pages_store ||
	      !ctx->read_coalesce_scratch)) ||
	    !ctx->engine.bulk_scratch || !ctx->engine.bulk_txs ||
	    !ctx->lz4_workmem) {
		error = -ENOMEM;
		goto fail;
	}
	if (swapz_constructor_test_should_fail(
		    SWAPZ_CONSTRUCTOR_FAIL_AFTER_CORE_SCRATCH)) {
		error = -ENOMEM;
		goto fail;
	}
	ctx->engine.authority = &ctx->authority;
	ctx->engine.io.opaque = ctx;
	ctx->engine.io.write_extent = swapz_lower_write;
	ctx->engine.io.write_run = swapz_lower_write_run;
	ctx->engine.io.write_sealed = swapz_lane_gap_sync_sealed;
	ctx->engine.io.write_published = swapz_lane_gap_sync_published;
	ctx->engine.io.read_blocks = swapz_lower_read;
	for (read_slot = 0; ctx->read_grouping_enabled &&
	     read_slot < SWAPZ_PARALLEL_READ_SLOTS; ++read_slot) {
		struct swapz_read_slot *slot = &ctx->read_slots[read_slot];

		slot->ctx = ctx;
		init_completion(&slot->lower_done);
		slot->engine.authority = &ctx->authority;
		slot->engine.io.opaque = slot;
		slot->engine.io.read_blocks = swapz_parallel_lower_read;
		slot->engine.max_read_blocks_per_record = (swapz_u8)budget;
		slot->engine.read_scratch = vzalloc(SWAPZ_MAX_EXTENT_BYTES);
		slot->read_compressed = vzalloc(SWAPZ_BLOCK_BYTES);
		if (ctx->delta64_rescue_enabled)
			slot->predictor_page = kvmalloc(SWAPZ_BLOCK_BYTES, GFP_KERNEL);
		if (!slot->engine.read_scratch || !slot->read_compressed ||
		    (ctx->delta64_rescue_enabled && !slot->predictor_page)) {
			error = -ENOMEM;
			goto fail;
		}
	}
	if (swapz_constructor_test_should_fail(
		    SWAPZ_CONSTRUCTOR_FAIL_AFTER_READ_SLOTS)) {
		error = -ENOMEM;
		goto fail;
	}
	ctx->inflight_write.run.bytes = ctx->engine.bulk_scratch;
	ctx->inflight_write.run.txs = ctx->engine.bulk_txs;
	ctx->inflight_write.ctx = ctx;
	init_completion(&ctx->inflight_write.lower_done);
	ctx->workqueue = alloc_workqueue(
				"swapz", WQ_MEM_RECLAIM, 1);
	if (!ctx->workqueue) {
		error = -ENOMEM;
		goto fail;
	}
	if (swapz_constructor_test_should_fail(
		    SWAPZ_CONSTRUCTOR_FAIL_AFTER_WORKQUEUE)) {
		error = -ENOMEM;
		goto fail;
	}
	if (ctx->async_prepare) {
		/* Prepared payload capacity stays globally bounded at 64 pages.
		 * Production uses one preparation lane; planner/authority publication
		 * remains ordered and singular. */
		ctx->preparation_pages = vzalloc(SWAPZ_MAX_RECORDS *
					       sizeof(*ctx->preparation_pages));
		if (ctx->preparation_pages) {
			swapz_u8 prepared_slot;

			for (prepared_slot = 0; prepared_slot < SWAPZ_MAX_RECORDS;
			     ++prepared_slot)
				init_completion(
					&ctx->preparation_pages[prepared_slot].result_ready);
		}
		ctx->preparation_lanes = kcalloc(ctx->preparation_worker_count,
					       sizeof(*ctx->preparation_lanes),
					       GFP_KERNEL);
		if (ctx->submitter_prepare)
			ctx->submitter_lanes =
				kvcalloc(ctx->submitter_lane_count,
					 sizeof(*ctx->submitter_lanes), GFP_KERNEL);
		if (!ctx->preparation_pages || !ctx->preparation_lanes ||
		    (ctx->submitter_prepare && !ctx->submitter_lanes)) {
			error = -ENOMEM;
			goto fail;
		}
		for (prep_lane = 0; prep_lane < ctx->preparation_worker_count;
		     ++prep_lane) {
			struct swapz_preparation_lane *lane =
				&ctx->preparation_lanes[prep_lane];

			lane->ctx = ctx;
			INIT_WORK(&lane->work, swapz_preparation_worker);
			if (ctx->delta64_rescue_enabled) {
				lane->predictor_page =
					kvmalloc(SWAPZ_BLOCK_BYTES, GFP_KERNEL);
				lane->delta64_candidate_page =
					kvmalloc(SWAPZ_BLOCK_BYTES, GFP_KERNEL);
			}
			lane->lz4_workmem = kvmalloc(LZ4_MEM_COMPRESS, GFP_KERNEL);
			if ((ctx->delta64_rescue_enabled &&
			     (!lane->predictor_page || !lane->delta64_candidate_page)) ||
			    !lane->lz4_workmem) {
				error = -ENOMEM;
				goto fail;
			}
		}
		for (prep_lane = 0; prep_lane < ctx->submitter_lane_count;
		     ++prep_lane) {
			struct swapz_submitter_lane *lane =
				&ctx->submitter_lanes[prep_lane];

			if (ctx->delta64_rescue_enabled) {
				lane->predictor_page =
					kvmalloc(SWAPZ_BLOCK_BYTES, GFP_KERNEL);
				lane->delta64_candidate_page =
					kvmalloc(SWAPZ_BLOCK_BYTES, GFP_KERNEL);
			}
			lane->lz4_workmem = kvmalloc(LZ4_MEM_COMPRESS, GFP_KERNEL);
			if ((ctx->delta64_rescue_enabled &&
			     (!lane->predictor_page || !lane->delta64_candidate_page)) ||
			    !lane->lz4_workmem) {
				error = -ENOMEM;
				goto fail;
			}
		}
		if (swapz_constructor_test_should_fail(
			    SWAPZ_CONSTRUCTOR_FAIL_AFTER_PREPARATION_SCRATCH)) {
			error = -ENOMEM;
			goto fail;
		}
		ctx->preparation_workqueue = alloc_workqueue(
					"swapz-lz4", WQ_MEM_RECLAIM | WQ_UNBOUND,
					ctx->preparation_worker_count);
		if (!ctx->preparation_workqueue) {
			error = -ENOMEM;
			goto fail;
		}
		if (swapz_constructor_test_should_fail(
			    SWAPZ_CONSTRUCTOR_FAIL_AFTER_PREPARATION_WORKQUEUE)) {
			error = -ENOMEM;
			goto fail;
		}
	}
#if defined(SWAPZ_ROUND094_TARGET_OWNER_TEST)
	/* Explicit compile-only trial; never bind physical backing. */
	ctx->original_trial = is_nullb && !ctx->physical_backing;
#endif
	ti->per_io_data_size = sizeof(struct swapz_bio_ref);
	ti->num_flush_bios = 1;
	ti->flush_supported = true;
	ti->num_discard_bios = 1;
	ti->discards_supported = true;
	ti->limit_swap_bios = true;
	error = dm_set_target_max_io_len(ti, SWAPZ_SECTORS);
	if (error)
		goto fail;
	WRITE_ONCE(ctx->accepting, true);
	DMINFO("swapz alpha %s logical_pages=%u physical_blocks=%u data_start=%u physical=%u swap_last_page=%u swap_bad_pages=%u skipped_segments=%u window=%u read_cap=%u authority_metadata_ram=%llu read_payload_cache_ram=%llu LIVE GC EXPERIMENTAL",
	       SWAPZ_ALPHA_VERSION, ctx->logical_pages, ctx->physical_blocks,
	       ctx->data_start_block, ctx->physical_backing ? 1U : 0U,
	       ctx->backing_last_page, ctx->backing_bad_pages,
	       ctx->backing_skipped_segments, ctx->max_window,
	       (unsigned int)budget, ctx->authority_metadata_ram_bytes,
	       ctx->read_payload_cache_ram_bytes);
	return 0;
fail:
	swapz_free(ctx);
	ti->private = NULL;
	return error;
}

static int swapz_iterate_devices(struct dm_target *ti,
			      iterate_devices_callout_fn fn, void *data)
{
	struct swapz_dm *ctx = ti->private;

	/*
	 * Report the exact allocated contiguous range when no holes exist.
	 * With Linux bad-page holes, report each contiguous clean run instead
	 * of claiming the excluded sectors as lower-device dependencies. Neither
	 * the reserved first page nor the incomplete tail belongs to any run.
	 */
	if (ctx->segment_backing_pages) {
		const sector_t sectors_per_segment =
			(sector_t)SWAPZ_SEGMENT_BLOCKS * SWAPZ_SECTORS;
		swapz_u32 segment = 0;

		while (segment < ctx->segment_count) {
			const swapz_u32 start_segment = segment;
			const sector_t start_sector =
				(sector_t)ctx->segment_backing_pages[start_segment] *
				SWAPZ_SECTORS;
			int error;

			++segment;
			while (segment < ctx->segment_count &&
			       (sector_t)ctx->segment_backing_pages[segment] ==
				(sector_t)ctx->segment_backing_pages[segment - 1U] +
				SWAPZ_SEGMENT_BLOCKS)
				++segment;
			error = fn(ti, ctx->backing, start_sector,
				   (sector_t)(segment - start_segment) *
				   sectors_per_segment, data);
			if (error)
				return error;
		}
		return 0;
	}

	return fn(ti, ctx->backing, swapz_backing_data_sector(ctx, 0),
		  (sector_t)ctx->physical_blocks * SWAPZ_SECTORS, data);
}

static void swapz_io_hints(struct dm_target *ti, struct queue_limits *limits)
{
	(void)ti;
	limits->logical_block_size = SWAPZ_BLOCK_BYTES;
	limits->physical_block_size = max(limits->physical_block_size,
					  (unsigned int)SWAPZ_BLOCK_BYTES);
	limits->io_min = SWAPZ_BLOCK_BYTES;
	limits->discard_granularity = SWAPZ_BLOCK_BYTES;
	limits->max_hw_discard_sectors = UINT_MAX;
	limits->max_discard_sectors = UINT_MAX;
}

static void swapz_gc_victim_distribution(const struct swapz_dm *ctx,
					  swapz_u32 *distinct,
					  swapz_u32 *minimum,
					  swapz_u32 *maximum)
{
	swapz_u32 segment;
	swapz_u32 seen = 0, min_count = U32_MAX, max_count = 0;

	if (!ctx->gc_role_rotations) {
		*distinct = 0;
		*minimum = 0;
		*maximum = 0;
		return;
	}
	for (segment = 0; segment < ctx->segment_count; ++segment) {
		swapz_u32 count = ctx->gc_segment_evictions[segment];

		if (!count)
			continue;
		seen++;
		min_count = min(min_count, count);
		max_count = max(max_count, count);
	}
	*distinct = seen;
	*minimum = seen ? min_count : 0;
	*maximum = max_count;
}

static void swapz_segment_program_distribution(const struct swapz_dm *ctx,
					      swapz_u32 *minimum,
					      u64 *sum,
					      swapz_u32 *maximum)
{
	swapz_u32 segment, min_count = U32_MAX, max_count = 0;
	u64 total = 0;

	for (segment = 0; segment < ctx->segment_count; ++segment) {
		swapz_u32 count = ctx->segment_program_counts[segment];

		min_count = min(min_count, count);
		max_count = max(max_count, count);
		total += count;
	}
	*minimum = min_count == U32_MAX ? 0 : min_count;
	*sum = total;
	*maximum = max_count;
}

static void swapz_status(struct dm_target *ti, status_type_t type,
		       unsigned int flags, char *result, unsigned int maxlen)
{
	struct swapz_dm *ctx = ti->private;
	swapz_u32 gc_distinct_victims, gc_victim_min_evictions;
	swapz_u32 gc_victim_max_evictions;
	swapz_u32 segment_program_min, segment_program_max;
	u64 segment_program_sum;
	u64 engine_publish_auth_wall_ns;
	struct swapz_preparation_totals *snapshots;
	struct swapz_preparation_totals *prep, *submitter;
	unsigned int sz = 0;

	(void)flags;
	switch (type) {
	case STATUSTYPE_INFO:
		/* Keep the large per-lane counters off the kernel status stack. */
		snapshots = kcalloc(2, sizeof(*snapshots), GFP_NOIO);
		if (!snapshots) {
			DMEMIT("status_snapshot_error=%d", -ENOMEM);
			break;
		}
		prep = &snapshots[0];
		submitter = &snapshots[1];
		swapz_preparation_totals_snapshot(ctx, prep);
		swapz_submitter_totals_snapshot(ctx, submitter);
		swapz_gc_victim_distribution(ctx, &gc_distinct_victims,
					     &gc_victim_min_evictions,
					     &gc_victim_max_evictions);
		swapz_segment_program_distribution(ctx, &segment_program_min,
						   &segment_program_sum,
						   &segment_program_max);
		engine_publish_auth_wall_ns =
			ctx->engine_publish_wall_ns >= ctx->engine_publish_crc_wall_ns ?
			ctx->engine_publish_wall_ns - ctx->engine_publish_crc_wall_ns : 0;
		DMEMIT(
			   "version=%s mode=alpha-live-gc logical_write=%llu logical_read=%llu "
			   "physical_write=%llu physical_write_reqs=%llu physical_read=%llu "
			   "physical_read_reqs=%llu compressed=%llu raw=%llu zero_elided=%llu "
			   "discarded=%llu lz4_acceleration=%u delta64_lz4_acceleration=%u "
			   "lz4_attempts=%llu lz4_accepted_bytes=%llu lz4_size_le256=%llu "
			   "lz4_size_257_1024=%llu lz4_size_1025_2048=%llu lz4_size_2049_3072=%llu "
			   "lz4_size_3073_3568=%llu lz4_raw_fallback=%llu windows=%llu "
			   "reordered=%llu cursor=%u authority_metadata_ram=%llu "
			   "read_payload_cache_ram=%llu",
		       SWAPZ_ALPHA_VERSION,
		       ctx->logical_write_bytes,
		       ctx->logical_read_bytes,
		       ctx->physical_write_bytes,
		       ctx->physical_write_reqs,
		       ctx->physical_read_bytes,
		       ctx->physical_read_reqs,
		       ctx->compressed_pages,
		       ctx->raw_pages,
		       ctx->zero_elided_pages,
		       ctx->discard_pages,
		       SWAPZ_LZ4_ORDINARY_ACCELERATION_DEFAULT,
		       ctx->delta64_lz4_acceleration,
		       ctx->lz4_attempts + prep->lz4_attempts + submitter->lz4_attempts,
		       ctx->lz4_accepted_bytes + prep->lz4_accepted_bytes + submitter->lz4_accepted_bytes,
		       ctx->lz4_size_bins[0] + prep->lz4_size_bins[0] + submitter->lz4_size_bins[0],
		       ctx->lz4_size_bins[1] + prep->lz4_size_bins[1] + submitter->lz4_size_bins[1],
		       ctx->lz4_size_bins[2] + prep->lz4_size_bins[2] + submitter->lz4_size_bins[2],
		       ctx->lz4_size_bins[3] + prep->lz4_size_bins[3] + submitter->lz4_size_bins[3],
		       ctx->lz4_size_bins[4] + prep->lz4_size_bins[4] + submitter->lz4_size_bins[4],
		       ctx->lz4_size_bins[5] + prep->lz4_size_bins[5] + submitter->lz4_size_bins[5],
		       ctx->windows,
		       ctx->reordered_records,
		       ctx->authority.next_block,
		       ctx->authority_metadata_ram_bytes,
		       ctx->read_payload_cache_ram_bytes);
		DMEMIT(" verified_zswap_origin_admitted=%llu"
		       " foreground_committed_verified_zswap_writeback=%llu",
		       (u64)atomic64_read(&ctx->verified_zswap_origin_admitted),
		       (u64)atomic64_read(
			       &ctx->foreground_committed_verified_zswap_writeback));
#ifdef BIO_HAS_ZSWAP_STORED_WRITEBACK_ORIGIN
		DMEMIT(" origin_carrier_compiled=1");
#else
		DMEMIT(" origin_carrier_compiled=0");
#endif
		/*
		 * Bounded, advisory liveness snapshot for a physical PSI refusal.
		 * No ordered_owner acquisition, no I/O, and no failure/timeout policy
		 * change. An executing workqueue callback may be sleeping rather than
		 * CPU-runnable; report running/queued, never infer task state.
		 * Synchronous and detached asynchronous WRITEs have distinct start
		 * clocks. A completed callback awaiting publication is not lower I/O.
		 */
		{
			u64 now_ns = ktime_get_ns();
			u64 started_ns =
				(u64)atomic64_read(&ctx->sync_lower_write_started_ns);
			u64 async_started_ns = 0;
			u64 lower_write_age_ms = 0;
			unsigned int worker_state = work_busy(&ctx->worker.work);
			unsigned long queue_flags;
			bool queued_incoming;

			if (READ_ONCE(ctx->inflight_write.active) &&
			    !completion_done(&ctx->inflight_write.lower_done))
				async_started_ns =
					READ_ONCE(ctx->inflight_write.lower_start_ns);
			if (async_started_ns &&
			    (!started_ns || async_started_ns < started_ns))
				started_ns = async_started_ns;
			if (started_ns && now_ns >= started_ns)
				lower_write_age_ms =
					div_u64(now_ns - started_ns, NSEC_PER_MSEC);
			spin_lock_irqsave(&ctx->queue_lock, queue_flags);
			queued_incoming = !list_empty(&ctx->incoming);
			spin_unlock_irqrestore(&ctx->queue_lock, queue_flags);
			DMEMIT(" lower_write_inflight=%u lower_write_age_ms=%llu "
			       "ordered_worker_running=%u ordered_worker_queued=%u "
			       "ordered_queue_pending=%u",
			       started_ns != 0, lower_write_age_ms,
			       !!(worker_state & WORK_BUSY_RUNNING),
			       !!(worker_state & WORK_BUSY_PENDING) ||
				       delayed_work_pending(&ctx->worker),
			       queued_incoming);
		}
		DMEMIT(
			   " reserve=%u gc_reserve_segments_initial=%u "
			   "gc_reserve_segments_current=%u gc_destination_advances=%llu "
			   "gc_roll_forwards=%llu gc_victims=%llu gc_role_rotations=%llu "
			   "gc_distinct_victims=%u gc_victim_min_evictions=%u "
			   "gc_victim_max_evictions=%u last_gc_victim=%u last_gc_destination=%u "
			   "gc_pages=%llu gc_read=%llu gc_write=%llu gc_policy=%u "
			   "gc_selected_bytes=%llu gc_selected_pages=%llu "
			   "gc_selected_io_estimate=%llu gc_no_headroom_skips=%llu "
			   "gc_choose_wall_ns=%llu gc_choose_calls=%llu gc_choose_map_entries=%llu "
			   "gc_choose_segment_entries=%llu gc_relocation_map_entries=%llu "
			   "gc_read_reqs=%llu gc_write_reqs=%llu dead_segment_reuses=%u",
		       ctx->authority.reserve_blocks,
		       READ_ONCE(ctx->gc_reserve_segments_initial),
		       READ_ONCE(ctx->gc_reserve_segments_current),
		       READ_ONCE(ctx->gc_destination_advances),
		       READ_ONCE(ctx->gc_roll_forwards),
		       ctx->gc_victims,
		       ctx->gc_role_rotations,
		       gc_distinct_victims,
		       gc_victim_min_evictions,
		       gc_victim_max_evictions,
		       ctx->last_gc_victim,
		       ctx->last_gc_destination,
		       ctx->gc_pages,
		       ctx->gc_read_bytes,
		       ctx->gc_write_bytes,
		       ctx->gc_cost_policy,
		       ctx->gc_selected_live_bytes,
		       ctx->gc_selected_live_records,
		       ctx->gc_selected_io_cost,
		       ctx->gc_no_headroom_skips,
		       ctx->gc_choose_wall_ns,
		       ctx->gc_choose_calls,
		       ctx->gc_choose_map_entries,
		       ctx->gc_choose_segment_entries,
		       ctx->gc_relocation_map_entries,
		       ctx->gc_read_reqs,
		       ctx->gc_write_reqs,
		       ctx->authority.recycled_dead_segments);
		DMEMIT(
			   " segment_discards_eligible=%llu segment_discards_issued=%llu "
			   "segment_discards_completed=%llu segment_discards_unsupported=%llu "
			   "segment_discards_failed=%llu segment_discard_sectors=%llu "
			   "segment_discard_wall_ns=%llu "
			   "segment_discards_skipped_already_trimmed=%llu "
			   "alignment_hole_blocks_foreground=%llu alignment_hole_blocks_gc=%llu "
			   "segment_tail_waste_blocks_foreground=%llu "
			   "segment_tail_waste_blocks_gc=%llu run_splits_by_hole=%u "
			   "alloc_probe_segments=%llu alloc_probe_full_scans=%llu "
			   "alloc_probe_wall_ns=%llu segment_program_min=%u "
			   "segment_program_sum=%llu segment_program_max=%u "
			   "segment_program_segments=%u write_verify_blocks=%u verify=%u "
			   "write_submitted=%llu write_submitted_reqs=%llu",
		       ctx->segment_discards_eligible,
		       ctx->segment_discards_issued,
		       ctx->segment_discards_completed,
		       ctx->segment_discards_unsupported,
		       ctx->segment_discards_failed,
		       ctx->segment_discard_sectors,
		       ctx->segment_discard_wall_ns,
		       ctx->segment_discards_skipped_already_trimmed,
		       ctx->authority.alignment_hole_blocks_foreground,
		       ctx->authority.alignment_hole_blocks_gc,
		       ctx->authority.segment_tail_waste_blocks_foreground,
		       ctx->authority.segment_tail_waste_blocks_gc,
		       ctx->engine.run_splits_by_hole,
		       ctx->authority.alloc_probe_segments,
		       ctx->authority.alloc_probe_full_scans,
		       ctx->authority.alloc_probe_wall_ns,
		       segment_program_min,
		       segment_program_sum,
		       segment_program_max,
		       ctx->segment_count,
		       ctx->engine.write_verify_read_blocks,
		       ctx->engine.verify_after_write,
		       ctx->lower_write_submitted_bytes,
		       ctx->lower_write_submitted_reqs);
		DMEMIT(
			   " read_submitted=%llu read_submitted_reqs=%llu read_fault_nth=%u "
			   "read_fault_calls=%lld read_fault_injected=%d write_fault_nth=%u "
			   "write_fault_calls=%llu write_fault_injected=%llu "
			   "codec_fault_owner=%u codec_fault_calls=%lld codec_fault_injected=%d "
			   "flush_calls=%llu flush_ok=%llu flush_err=%llu flush_injected=%llu "
			   "flush_fault_nth=%u "
			   "packed_placement=%u logical_open_balance=%u bulk_mode=%u bulk_io=%u "
			   "bulk_extents=%u bulk_padding=%u bulk_mixed_io=%u bulk_raw_only_io=%u "
			   "bulk_raw_entries=%u worker_requeues=%llu one_page_windows=%llu "
			   "window_records=%llu win1=%llu win2=%llu",
		       ctx->lower_read_submitted_bytes,
		       ctx->lower_read_submitted_reqs,
		       ctx->read_fault_nth,
		       atomic64_read(&ctx->read_fault_calls),
		       atomic_read(&ctx->read_fault_injected),
		       ctx->write_fault_nth,
		       ctx->write_fault_calls,
		       ctx->write_fault_injected,
		       ctx->codec_fault_owner,
		       atomic64_read(&ctx->codec_fault_calls),
		       atomic_read(&ctx->codec_fault_injected),
		       ctx->flush_meter.attempts,
		       ctx->flush_meter.successes,
		       ctx->flush_meter.failures,
		       ctx->flush_meter.injected,
		       ctx->flush_meter.fail_nth,
		       1U,
		       0U,
		       ctx->engine.bulk_enabled,
		       ctx->engine.bulk_writes,
		       ctx->engine.bulk_extents,
		       ctx->engine.bulk_padding_blocks,
		       ctx->engine.bulk_mixed_runs,
		       ctx->engine.bulk_raw_only_runs,
		       ctx->engine.bulk_raw_entries,
		       ctx->worker_requeues,
		       ctx->one_page_windows,
		       ctx->window_records_total,
		       ctx->window_bins[0],
		       ctx->window_bins[1]);
		DMEMIT(
			   " win3_4=%llu win5_8=%llu win9_16=%llu win17_64=%llu close_unknown=%llu "
			   "close_full=%llu close_duplicate=%llu close_zero=%llu close_fua=%llu "
			   "close_raw=%llu close_read_conflict=%llu close_read_unrelated=%llu "
			   "close_discard=%llu close_preflush=%llu close_quantum=%llu "
			   "close_idle=%llu close_shutdown=%llu close_other=%llu win1_unknown=%llu "
			   "win1_full=%llu win1_duplicate=%llu win1_zero=%llu win1_fua=%llu "
			   "win1_raw=%llu",
		       ctx->window_bins[2],
		       ctx->window_bins[3],
		       ctx->window_bins[4],
		       ctx->window_bins[5],
		       ctx->window_close_reasons[SWAPZ_CLOSE_UNKNOWN],
		       ctx->window_close_reasons[SWAPZ_CLOSE_FULL],
		       ctx->window_close_reasons[SWAPZ_CLOSE_DUPLICATE],
		       ctx->window_close_reasons[SWAPZ_CLOSE_ZERO],
		       ctx->window_close_reasons[SWAPZ_CLOSE_FUA],
		       ctx->window_close_reasons[SWAPZ_CLOSE_RAW],
		       ctx->window_close_reasons[SWAPZ_CLOSE_READ_CONFLICT],
		       ctx->window_close_reasons[SWAPZ_CLOSE_READ_UNRELATED],
		       ctx->window_close_reasons[SWAPZ_CLOSE_DISCARD],
		       ctx->window_close_reasons[SWAPZ_CLOSE_PREFLUSH],
		       ctx->window_close_reasons[SWAPZ_CLOSE_QUANTUM],
		       ctx->window_close_reasons[SWAPZ_CLOSE_IDLE],
		       ctx->window_close_reasons[SWAPZ_CLOSE_SHUTDOWN],
		       ctx->window_close_reasons[SWAPZ_CLOSE_OTHER],
		       ctx->one_page_close_reasons[SWAPZ_CLOSE_UNKNOWN],
		       ctx->one_page_close_reasons[SWAPZ_CLOSE_FULL],
		       ctx->one_page_close_reasons[SWAPZ_CLOSE_DUPLICATE],
		       ctx->one_page_close_reasons[SWAPZ_CLOSE_ZERO],
		       ctx->one_page_close_reasons[SWAPZ_CLOSE_FUA],
		       ctx->one_page_close_reasons[SWAPZ_CLOSE_RAW]);
		DMEMIT(
			   " win1_read_conflict=%llu win1_read_unrelated=%llu win1_discard=%llu "
			   "win1_preflush=%llu win1_quantum=%llu win1_idle=%llu win1_shutdown=%llu "
			   "win1_other=%llu win1_deadline=%llu win1_pack_ready=%llu "
			   "win1_pack_tail_target=%llu win1_pack_read_bypass=%llu "
			   "win1_pack_wave_interrupted=%llu single_tail_deferrals=%llu "
			   "single_tail_companions=%llu win1_deadline_deferred_tail=%llu "
			   "win1_idle_deferred_tail=%llu single_tail_other_clears=%llu "
			   "single_tail_comp_age_le250us=%llu single_tail_comp_age_251_500us=%llu "
			   "single_tail_comp_age_501_1000us=%llu single_tail_comp_age_gt1000us=%llu "
			   "single_tail_comp_age_1001_1250us=%llu "
			   "single_tail_comp_age_1251_1500us=%llu",
		       ctx->one_page_close_reasons[SWAPZ_CLOSE_READ_CONFLICT],
		       ctx->one_page_close_reasons[SWAPZ_CLOSE_READ_UNRELATED],
		       ctx->one_page_close_reasons[SWAPZ_CLOSE_DISCARD],
		       ctx->one_page_close_reasons[SWAPZ_CLOSE_PREFLUSH],
		       ctx->one_page_close_reasons[SWAPZ_CLOSE_QUANTUM],
		       ctx->one_page_close_reasons[SWAPZ_CLOSE_IDLE],
		       ctx->one_page_close_reasons[SWAPZ_CLOSE_SHUTDOWN],
		       ctx->one_page_close_reasons[SWAPZ_CLOSE_OTHER],
		       ctx->one_page_close_reasons[SWAPZ_CLOSE_DEADLINE],
		       ctx->one_page_close_reasons[SWAPZ_CLOSE_PACK_READY],
		       ctx->win1_pack_tail_target,
		       ctx->win1_pack_read_bypass,
		       ctx->win1_pack_wave_interrupted,
		       ctx->single_tail_deferrals,
		       ctx->single_tail_companions,
		       ctx->win1_deadline_deferred_tail,
		       ctx->win1_idle_deferred_tail,
		       ctx->single_tail_other_clears,
		       ctx->single_tail_companion_age_le250us,
		       ctx->single_tail_companion_age_251_500us,
		       ctx->single_tail_companion_age_501_1000us,
		       ctx->single_tail_companion_age_gt1000us,
		       ctx->single_tail_companion_age_1001_1250us,
		       ctx->single_tail_companion_age_1251_1500us);
		DMEMIT(
			   " single_tail_comp_age_1501_1750us=%llu "
			   "single_tail_comp_age_gt1750us=%llu "
			   "single_tail_deadline_age_le250us=%llu "
			   "single_tail_deadline_age_251_500us=%llu "
			   "single_tail_deadline_age_501_1000us=%llu "
			   "single_tail_deadline_age_gt1000us=%llu "
			   "single_tail_comp_after_lower_done=%llu "
			   "single_tail_comp_after_read_bypass=%llu "
			   "single_tail_comp_after_both=%llu "
			   "single_tail_deadline_after_lower_done=%llu "
			   "single_tail_deadline_after_read_bypass=%llu "
			   "single_tail_deadline_after_both=%llu window_gc_pressure=%llu "
			   "age_le100us=%llu age_101_1000us=%llu age_gt1000us=%llu age_sum_ns=%llu "
			   "age_max_ns=%llu retain_ms=%u retain_passes=%llu retain_timer_arms=%llu "
			   "retain_timer_arm_skips=%llu async_prepare=%u delta64_prepare_workers=%u",
		       ctx->single_tail_companion_age_1501_1750us,
		       ctx->single_tail_companion_age_gt1750us,
		       ctx->single_tail_deadline_age_le250us,
		       ctx->single_tail_deadline_age_251_500us,
		       ctx->single_tail_deadline_age_501_1000us,
		       ctx->single_tail_deadline_age_gt1000us,
		       ctx->single_tail_companion_after_lower_done,
		       ctx->single_tail_companion_after_read_bypass,
		       ctx->single_tail_companion_after_both,
		       ctx->single_tail_deadline_after_lower_done,
		       ctx->single_tail_deadline_after_read_bypass,
		       ctx->single_tail_deadline_after_both,
		       ctx->window_gc_pressure,
		       ctx->window_age_le_100us,
		       ctx->window_age_101_1000us,
		       ctx->window_age_gt_1000us,
		       ctx->window_age_sum_ns,
		       ctx->window_age_max_ns,
		       ctx->retain_ms,
		       ctx->retain_worker_passes,
		       ctx->retain_timer_arms,
		       ctx->retain_timer_arm_skips,
		       ctx->async_prepare,
		       ctx->preparation_worker_count);
		DMEMIT(
			   " delta64_prepare_active_max=%u delta64_prepare_pages=%llu "
			   "write_pipeline_depth=%u pipeline_active_max=%u "
			   "delta64_prepare_parallel_starts=%llu guard_inflight_zero_shrink=%u "
			   "prep_lower_write_overlap_starts=%llu prep_lower_write_overlap_ns=%llu "
			   "prep_lower_read_overlap_starts=%llu prep_lower_read_overlap_ns=%llu "
			   "prep_wave_kicks=%llu prep_lower_write_samples=%llu "
			   "prep_lower_write_start_queued=%llu prep_lower_write_start_nonempty=%llu "
			   "prep_lower_write_end_queued=%llu prep_lower_write_end_nonempty=%llu "
			   "pipeline_async_runs=%llu pipeline_completed_runs=%llu "
			   "pipeline_collected_pages=%llu pipeline_read_bypass_skips=%llu "
			   "pipeline_finalize_waits=%llu pipeline_finalize_wait_wall_ns=%llu "
			   "k1_ready_wait_windows=%llu k1_ready_wait_records=%llu",
		       (unsigned int)atomic_read(&ctx->preparation_workers_active_max),
		       prep->prepared_pages,
		       SWAPZ_WRITE_PIPELINE_DEPTH,
		       ctx->pipeline_active_max,
		       0ULL,
		       0U,
		       prep->prepared_during_lower_write,
		       prep->lower_write_overlap_ns,
		       0ULL,
		       0ULL,
		       ctx->preparation_wave_kicks,
		       ctx->prep_lower_write_samples,
		       ctx->prep_lower_write_start_queued,
		       ctx->prep_lower_write_start_nonempty,
		       ctx->prep_lower_write_end_queued,
		       ctx->prep_lower_write_end_nonempty,
		       ctx->pipeline_async_runs,
		       ctx->pipeline_completed_runs,
		       ctx->pipeline_collected_pages,
		       ctx->pipeline_read_bypass_skips,
		       ctx->pipeline_finalize_waits,
		       ctx->pipeline_finalize_wait_wall_ns,
		       ctx->k1_ready_wait_windows,
		       ctx->k1_ready_wait_records);
		DMEMIT(
			   " k1_ready_wait_wall_ns=%llu k1_ready_wait_max_records=%llu "
			   "k1_ready_wait_pack_ready=%llu k1_ready_wait_full=%llu "
			   "k1_ready_wait_deadline=%llu k1_ready_wait_fence=%llu "
			   "k1_ready_wait_other=%llu pipeline_active_wall_ns=%llu "
			   "pipeline_post_lower_wall_ns=%llu prep_producer_head_claims=%llu "
			   "prep_producer_tail_claims=%llu prep_ordered_inline=%llu "
			   "prep_ordered_handoffs=%llu prep_ordered_waits=%llu "
			   "prep_wait_wall_ns=%llu lz4_wall_ns=%llu decode_wall_ns=%llu "
			   "ordered_lz4_wall_ns=%llu prep_lz4_wall_ns=%llu write_copy_wall_ns=%llu "
			   "write_copy_bytes=%llu ordered_write_copy_wall_ns=%llu "
			   "prep_write_copy_wall_ns=%llu direct_lz4_input_pages=%llu",
		       ctx->k1_ready_wait_wall_ns,
		       ctx->k1_ready_wait_max_records,
		       ctx->k1_ready_wait_pack_ready,
		       ctx->k1_ready_wait_full,
		       ctx->k1_ready_wait_deadline,
		       ctx->k1_ready_wait_fence,
		       ctx->k1_ready_wait_other,
		       ctx->pipeline_active_wall_ns,
		       ctx->pipeline_post_lower_wall_ns,
		       ctx->preparation_producer_head_claims,
		       ctx->preparation_producer_tail_claims,
		       ctx->preparation_ordered_inline,
		       ctx->preparation_ordered_handoffs,
		       ctx->preparation_ordered_waits,
		       ctx->preparation_ordered_wait_wall_ns,
		       ctx->lz4_wall_ns + prep->lz4_wall_ns + submitter->lz4_wall_ns,
		       ctx->decode_wall_ns,
		       ctx->lz4_wall_ns,
		       prep->lz4_wall_ns,
		       prep->copy_wall_ns + submitter->copy_wall_ns +
			       ctx->ordered_write_copy_wall_ns,
		       prep->copy_bytes + submitter->copy_bytes +
			       ctx->ordered_write_copy_bytes,
		       ctx->ordered_write_copy_wall_ns,
		       prep->copy_wall_ns,
		       ctx->ordered_direct_lz4_pages);
		DMEMIT(
			   " mapped_snapshot_input_pages=%llu read_copy_wall_ns=%llu "
			   "read_copy_bytes=%llu window_sort_wall_ns=%llu "
			   "window_commit_wall_ns=%llu window_commit_nonio_wall_ns=%llu "
			   "engine_plan_wall_ns=%llu engine_pack_wall_ns=%llu "
			   "engine_publish_wall_ns=%llu engine_publish_crc_wall_ns=%llu "
			   "engine_publish_auth_wall_ns=%llu engine_prehashed_records=%u "
			   "batch_snapshot_crc_wall_ns=%llu batch_pause_crc_wall_ns=%llu "
			   "batch_resume_crc_wall_ns=%llu prep_crc_wall_ns=%llu "
			   "ordered_crc_wall_ns=%llu read_engine_nonio_wall_ns=%llu "
			   "lower_read_wall_ns=%llu lower_write_wall_ns=%llu "
			   "ordered_worker_wall_ns=%llu prep_worker_wall_ns=%llu "
			   "ordered_worker_cpu_ns=%llu prep_worker_cpu_ns=%llu",
		       prep->mapped_snapshot_pages + submitter->mapped_snapshot_pages,
		       ctx->read_copy_wall_ns,
		       ctx->read_copy_bytes,
		       ctx->window_sort_wall_ns,
		       ctx->window_commit_wall_ns,
		       ctx->window_commit_nonio_wall_ns,
		       ctx->engine_plan_wall_ns,
		       ctx->engine_pack_wall_ns,
		       ctx->engine_publish_wall_ns,
		       ctx->engine_publish_crc_wall_ns,
		       engine_publish_auth_wall_ns,
		       ctx->engine.prehashed_records,
		       ctx->authority.batch_snapshot_crc_wall_ns,
		       ctx->authority.batch_pause_crc_wall_ns,
		       ctx->authority.batch_resume_crc_wall_ns,
		       prep->crc_wall_ns,
		       ctx->ordered_crc_wall_ns,
		       ctx->read_engine_nonio_wall_ns,
		       ctx->lower_read_wall_ns,
		       ctx->lower_write_wall_ns,
		       ctx->ordered_worker_wall_ns,
		       prep->worker_wall_ns,
		       ctx->ordered_worker_cpu_ns,
		       prep->worker_cpu_ns);
		DMEMIT(
			   " read_worker_cpu_ns=%llu write_wait_le1ms=%llu write_wait_1to4ms=%llu "
			   "write_wait_gt4ms=%llu gc_wall_ns=%llu close_deadline=%llu "
			   "deadline_before_bio=%llu deadline_after_read=%llu "
			   "deadline_worker_with_local=%llu deadline_worker_empty=%llu "
			   "retained_read_bypasses=%llu close_pack_ready=%llu "
			   "pack_close_tail_target=%llu pack_close_tail_target_le4=%llu "
			   "pack_close_tail_target_2=%llu pack_close_tail_target_3=%llu "
			   "pack_close_tail_target_4=%llu pack_close_burst_target=%llu "
			   "pack_close_service_dry=%llu pack_close_burst_admission=%llu "
			   "pack_close_burst_worker=%llu pack_close_burst_target_le4=%llu "
			   "pack_close_burst_target_5_8=%llu pack_close_burst_target_9_16=%llu",
		       ctx->read_worker_cpu_ns,
		       ctx->write_wait_le_1ms,
		       ctx->write_wait_1_to_4ms,
		       ctx->write_wait_gt_4ms,
		       ctx->gc_wall_ns,
		       ctx->window_close_reasons[SWAPZ_CLOSE_DEADLINE],
		       ctx->deadline_before_bio,
		       ctx->deadline_after_read,
		       ctx->deadline_worker_with_local,
		       ctx->deadline_worker_empty,
		       ctx->retained_read_bypasses,
		       ctx->window_close_reasons[SWAPZ_CLOSE_PACK_READY],
		       ctx->pack_close_tail_target,
		       ctx->pack_close_tail_target_le4,
		       ctx->pack_close_tail_target_2,
		       ctx->pack_close_tail_target_3,
		       ctx->pack_close_tail_target_4,
		       ctx->pack_close_burst_target,
		       ctx->pack_close_service_dry,
		       ctx->pack_close_burst_admission,
		       ctx->pack_close_burst_worker,
		       ctx->pack_close_burst_target_le4,
		       ctx->pack_close_burst_target_5_8,
		       ctx->pack_close_burst_target_9_16);
		DMEMIT(
			   " pack_close_burst_target_17_64=%llu pack_close_burst_count_le4=%llu "
			   "pack_close_burst_count_5_8=%llu pack_close_burst_count_9_16=%llu "
			   "pack_close_burst_count_17_64=%llu pack_close_burst_overshoot=%llu "
			   "pack_tail_samples=%llu pack_tail_zero_inflight=%llu "
			   "pack_tail_zero_idle=%llu pack_tail_one_inflight=%llu "
			   "pack_tail_one_idle=%llu pack_tail_many_inflight=%llu "
			   "pack_tail_many_idle=%llu burst_target_grows=%llu "
			   "burst_target_shrinks=%llu burst_shrink_inflight_zero_skips=%llu "
			   "burst_shrink_after_inflight_zero=%llu "
			   "burst_shrink_after_read_bypass=%llu burst_shrink_other=%llu "
			   "burst_shrink_target_le8=%llu burst_shrink_target_9_32=%llu "
			   "burst_shrink_target_gt32=%llu packed_early_commits=%llu "
			   "single_pack_deferrals=%llu",
		       ctx->pack_close_burst_target_17_64,
		       ctx->pack_close_burst_count_le4,
		       ctx->pack_close_burst_count_5_8,
		       ctx->pack_close_burst_count_9_16,
		       ctx->pack_close_burst_count_17_64,
		       ctx->pack_close_burst_overshoot,
		       ctx->pack_tail_samples,
		       ctx->pack_tail_zero_inflight,
		       ctx->pack_tail_zero_idle,
		       ctx->pack_tail_one_inflight,
		       ctx->pack_tail_one_idle,
		       ctx->pack_tail_many_inflight,
		       ctx->pack_tail_many_idle,
		       ctx->burst_target_grows,
		       ctx->burst_target_shrinks,
		       0ULL,
		       /* retired ID64 compatibility token */
		       0ULL,
		       /* completion-aware zero-tail makes this impossible */
		       ctx->burst_shrink_after_read_bypass,
		       ctx->burst_shrink_other,
		       ctx->burst_shrink_target_le8,
		       ctx->burst_shrink_target_9_32,
		       ctx->burst_shrink_target_gt32,
		       ctx->packed_early_commits,
		       ctx->single_pack_deferrals);
		DMEMIT(
			   " accepted_burst_extensions=%llu accepted_burst_tail_flushes=%llu "
			   "accepted_burst_read_caps=%llu retained_burst_target=%u "
			   "read_meta_reqs=%u read_payload_reqs=%u read_payload_blocks=%u "
			   "read_meta_cache_hits=%u read_meta_lru_hits=%u "
			   "read_meta_set_lookups=%llu read_meta_set_hits=%llu "
			   "read_meta_set_probes=%llu read_meta_set_replacements=%llu "
			   "read_meta_primary_hits=%llu read_meta_secondary_hits=%llu "
			   "read_meta_copy_bytes=%llu read_full_extent_reqs=%u "
			   "read_full_cache_hits=%u read_two_block_skips=%u "
			   "read_grouping_enabled=%u read_coalescing_enabled=%u "
			   "parallel_reads_enabled=%u parallel_read_pairs=%llu "
			   "parallel_read_same_extent_pairs=%llu",
		       ctx->accepted_burst_extensions,
		       ctx->accepted_burst_tail_flushes,
		       ctx->accepted_burst_read_caps,
		       ctx->retained_burst_target,
		       ctx->engine.read_metadata_requests,
		       ctx->engine.read_payload_requests,
		       ctx->engine.read_payload_blocks,
		       ctx->engine.read_metadata_cache_hits,
		       ctx->engine.read_metadata_lru_hits,
		       ctx->engine.read_metadata_set_lookups,
		       ctx->engine.read_metadata_set_hits,
		       ctx->engine.read_metadata_set_probes,
		       ctx->engine.read_metadata_set_replacements,
		       ctx->engine.read_metadata_primary_hits,
		       ctx->engine.read_metadata_secondary_hits,
		       ctx->engine.read_metadata_copy_bytes,
		       ctx->engine.read_full_extent_requests,
		       ctx->engine.read_full_extent_cache_hits,
		       ctx->engine.read_two_block_skips,
		       ctx->read_grouping_enabled,
		       ctx->read_coalescing_enabled,
		       1U,
		       ctx->parallel_read_pairs,
		       ctx->parallel_read_same_extent_pairs);
		DMEMIT(
			   " parallel_read_async_batches=%llu parallel_read_async_slots=%llu "
			   "parallel_read_distinct_extent_pairs=%llu "
			   "parallel_read_adjacent_extent_pairs=%llu "
			   "parallel_read_adjacent_extent_blocks=%llu "
			   "parallel_read_adjacent_chain_3plus=%llu "
			   "parallel_read_adjacent_chain_extent_max=%llu "
			   "parallel_read_adjacent_chain_blocks_max=%llu "
			   "parallel_read_coalesced_pairs=%llu "
			   "parallel_read_coalesced_reqs_saved=%llu "
			   "parallel_read_coalesced_blocks=%llu "
			   "parallel_read_coalesce_extra_blocks=%llu "
			   "parallel_read_coalesce_skip_cached=%llu "
			   "parallel_read_coalesce_skip_noncontig_slot=%llu "
			   "parallel_read_coalesce_skip_gap=%llu "
			   "parallel_read_coalesce_skip_other=%llu failed=%u error=%d",
		       ctx->parallel_read_async_batches,
		       ctx->parallel_read_async_slots,
		       ctx->parallel_read_distinct_extent_pairs,
		       ctx->parallel_read_adjacent_extent_pairs,
		       ctx->parallel_read_adjacent_extent_blocks,
		       ctx->parallel_read_adjacent_chain_3plus,
		       ctx->parallel_read_adjacent_chain_extent_max,
		       ctx->parallel_read_adjacent_chain_blocks_max,
		       ctx->parallel_read_coalesced_pairs,
		       ctx->parallel_read_coalesced_reqs_saved,
		       ctx->parallel_read_coalesced_blocks,
		       ctx->parallel_read_coalesce_extra_blocks,
		       ctx->parallel_read_coalesce_skip_cached,
		       ctx->parallel_read_coalesce_skip_noncontig_slot,
		       ctx->parallel_read_coalesce_skip_gap,
		       ctx->parallel_read_coalesce_skip_other,
		       READ_ONCE(ctx->failed),
		       READ_ONCE(ctx->last_error));
		/* Retired compatibility token: the read-bypass detach override is gone. */
		DMEMIT(" k1_allow_after_read_bypass=0 "
		       "read_coalesce_max_blocks=%u "
		       "invalidate_cache_on_write_admit=%u "
		       "bio_segments_gt1=%llu bio_segments_max=%u "
		       "bio_nonzero_offset=%llu bio_compound_folio_pages=%llu "
		       "bio_copy_fallback_pages=%llu",
		       SWAPZ_READ_COALESCE_MAX_BLOCKS,
		       ctx->invalidate_cache_on_write_admit,
		       ctx->bio_segments_gt1, ctx->bio_segments_max,
		       ctx->bio_nonzero_offset, ctx->bio_compound_folio_pages,
		       ctx->ordered_copy_fallback_pages +
			       prep->copy_fallback_pages +
			       submitter->copy_fallback_pages);
		DMEMIT(" work_conserving_hand_records=%u "
		       "work_conserving_hand_closes=%llu "
		       "work_conserving_dry_closes=%llu "
		       "work_conserving_raw_not_ready=%llu "
		       "work_conserving_compressed_ready=%llu "
		       "work_conserving_raw_ready=%llu "
		       "prep_late_results_discarded=%llu "
		       "prep_ready_current=%d prep_ready_max=%d "
		       "prep_slots_in_use=%d prep_slots_in_use_max=%d "
		       "prep_ordered_raw=%llu "
		       "accepted_work_lower_idle_events=%llu "
		       "accepted_work_lower_idle_ns=%llu "
		       "accepted_work_lower_idle_undersized_batch_ns=%llu "
		       "accepted_work_lower_idle_worker_unscheduled_ns=%llu "
		       "accepted_work_lower_idle_preparing_head_ns=%llu "
		       "accepted_work_lower_idle_no_ready_work_ns=%llu "
		       "accepted_work_lower_idle_post_lower_ns=%llu "
		       "lower_write_service_ewma_ns=%llu idle_bound_closes=%llu "
		       "lower_write_block_service_ewma_ns=%llu "
		       "ordered_lz4_page_ewma_ns=%llu "
		       "deferred_upper_completion_bios=%llu "
		       "deferred_upper_completion_wall_ns=%llu",
		       ctx->work_conserving_hand_records,
		       ctx->work_conserving_hand_closes,
		       ctx->work_conserving_dry_closes,
		       ctx->work_conserving_raw_not_ready,
		       ctx->work_conserving_compressed_ready,
		       ctx->work_conserving_raw_ready,
		       prep->late_results_discarded,
		       atomic_read(&ctx->preparation_ready_current),
		       atomic_read(&ctx->preparation_ready_max),
		       atomic_read(&ctx->preparation_slots_in_use),
		       atomic_read(&ctx->preparation_slots_in_use_max),
		       ctx->preparation_ordered_raw,
		       ctx->accepted_work_lower_idle_events,
		       ctx->accepted_work_lower_idle_ns,
		       ctx->accepted_work_lower_idle_undersized_batch_ns,
		       ctx->accepted_work_lower_idle_worker_unscheduled_ns,
		       ctx->accepted_work_lower_idle_preparing_head_ns,
		       ctx->accepted_work_lower_idle_no_ready_work_ns,
		       ctx->accepted_work_lower_idle_post_lower_ns,
		       ctx->lower_write_service_ewma_ns,
		       ctx->idle_bound_closes,
		       ctx->lower_write_block_service_ewma_ns,
		       ctx->ordered_lz4_page_ewma_ns,
		       ctx->deferred_upper_completion_bios,
		       ctx->deferred_upper_completion_wall_ns);
		/* ID178: raw cumulative diagnostics, never read by policy. */
		DMEMIT(" lane_runs_submitted=%llu lane_gap_runs=%llu lane_gap_wall_ns=%llu"
		       " lane_gap_completion_wake_ns=%llu lane_gap_publication_ns=%llu lane_gap_no_work_ns=%llu"
		       " lane_gap_admitted_unowned_ns=%llu lane_gap_staged_held_ns=%llu lane_gap_seal_ns=%llu"
		       " lane_gap_foreign_runs=%llu lane_gap_foreign_ns=%llu lane_gap_unpaired_runs=%llu"
		       " lane_gap_invalid=%llu lane_gap_owner_read_ns=%llu lane_gap_owner_reads=%llu"
		       " lane_successor_admitted_by_completion_0=%llu lane_successor_admitted_by_completion_1=%llu lane_successor_admitted_by_completion_2_3=%llu"
		       " lane_successor_admitted_by_completion_4_7=%llu lane_successor_admitted_by_completion_8_15=%llu lane_successor_admitted_by_completion_16_plus=%llu"
		       " lane_successor_owned_by_completion_0=%llu lane_successor_owned_by_completion_1=%llu lane_successor_owned_by_completion_2_3=%llu"
		       " lane_successor_owned_by_completion_4_7=%llu lane_successor_owned_by_completion_8_15=%llu lane_successor_owned_by_completion_16_plus=%llu"
		       " ack_dwell_deferred_count=%llu ack_dwell_deferred_ns=%llu ack_dwell_deferred_le_1us=%llu"
		       " ack_dwell_deferred_le_4us=%llu ack_dwell_deferred_le_16us=%llu ack_dwell_deferred_le_64us=%llu"
		       " ack_dwell_deferred_le_256us=%llu ack_dwell_deferred_le_1ms=%llu ack_dwell_deferred_gt_1ms=%llu"
		       " ack_dwell_immediate_count=%llu ack_dwell_immediate_ns=%llu ack_dwell_immediate_le_1us=%llu"
		       " ack_dwell_immediate_le_4us=%llu ack_dwell_immediate_le_16us=%llu ack_dwell_immediate_le_64us=%llu"
		       " ack_dwell_immediate_le_256us=%llu ack_dwell_immediate_le_1ms=%llu ack_dwell_immediate_gt_1ms=%llu",
		       ctx->lane_runs_submitted,
		       ctx->lane_gap_runs,
		       ctx->lane_gap_wall_ns,
		       ctx->lane_gap_completion_wake_ns,
		       ctx->lane_gap_publication_ns,
		       ctx->lane_gap_no_work_ns,
		       ctx->lane_gap_admitted_unowned_ns,
		       ctx->lane_gap_staged_held_ns,
		       ctx->lane_gap_seal_ns,
		       ctx->lane_gap_foreign_runs,
		       ctx->lane_gap_foreign_ns,
		       ctx->lane_gap_unpaired_runs,
		       ctx->lane_gap_invalid,
		       ctx->lane_gap_owner_read_ns,
		       ctx->lane_gap_owner_reads,
		       ctx->lane_gap_successor_admitted_by_completion[0],
		       ctx->lane_gap_successor_admitted_by_completion[1],
		       ctx->lane_gap_successor_admitted_by_completion[2],
		       ctx->lane_gap_successor_admitted_by_completion[3],
		       ctx->lane_gap_successor_admitted_by_completion[4],
		       ctx->lane_gap_successor_admitted_by_completion[5],
		       ctx->lane_gap_successor_owned_by_completion[0],
		       ctx->lane_gap_successor_owned_by_completion[1],
		       ctx->lane_gap_successor_owned_by_completion[2],
		       ctx->lane_gap_successor_owned_by_completion[3],
		       ctx->lane_gap_successor_owned_by_completion[4],
		       ctx->lane_gap_successor_owned_by_completion[5],
		       (u64)atomic64_read(&ctx->ack_dwell_deferred_count),
		       (u64)atomic64_read(&ctx->ack_dwell_deferred_ns),
		       (u64)atomic64_read(&ctx->ack_dwell_deferred_bins[0]),
		       (u64)atomic64_read(&ctx->ack_dwell_deferred_bins[1]),
		       (u64)atomic64_read(&ctx->ack_dwell_deferred_bins[2]),
		       (u64)atomic64_read(&ctx->ack_dwell_deferred_bins[3]),
		       (u64)atomic64_read(&ctx->ack_dwell_deferred_bins[4]),
		       (u64)atomic64_read(&ctx->ack_dwell_deferred_bins[5]),
		       (u64)atomic64_read(&ctx->ack_dwell_deferred_bins[6]),
		       (u64)atomic64_read(&ctx->ack_dwell_immediate_count),
		       (u64)atomic64_read(&ctx->ack_dwell_immediate_ns),
		       (u64)atomic64_read(&ctx->ack_dwell_immediate_bins[0]),
		       (u64)atomic64_read(&ctx->ack_dwell_immediate_bins[1]),
		       (u64)atomic64_read(&ctx->ack_dwell_immediate_bins[2]),
		       (u64)atomic64_read(&ctx->ack_dwell_immediate_bins[3]),
		       (u64)atomic64_read(&ctx->ack_dwell_immediate_bins[4]),
		       (u64)atomic64_read(&ctx->ack_dwell_immediate_bins[5]),
		       (u64)atomic64_read(&ctx->ack_dwell_immediate_bins[6]));
		DMEMIT(" submitter_prepare=%u submitter_prepare_lanes=%u "
		       "submitter_prepare_claims=%llu "
		       "submitter_prepare_lane_misses=%llu "
		       "submitter_prepare_page_misses=%llu "
		       "submitter_prepare_active=%u "
		       "submitter_prepare_active_max=%u "
		       "submitter_owner_deferrals=%llu "
		       "submitter_prepare_pages=%llu "
		       "submitter_prepare_wall_ns=%llu "
		       "submitter_prepare_cpu_ns=%llu "
		       "submitter_lz4_wall_ns=%llu "
		       "submitter_copy_wall_ns=%llu "
		       "submitter_copy_bytes=%llu "
		       "submitter_crc_wall_ns=%llu "
		       "submitter_dispatches=%llu "
		       "submitter_dispatch_declines=%llu",
		       ctx->submitter_prepare ? 1U : 0U,
		       (unsigned int)ctx->submitter_lane_count,
		       ctx->submitter_preparation_claims,
		       ctx->submitter_preparation_lane_misses,
		       ctx->submitter_preparation_page_misses,
		       (unsigned int)atomic_read(&ctx->submitter_preparation_active),
		       (unsigned int)atomic_read(&ctx->submitter_preparation_active_max),
		       ctx->submitter_owner_deferrals,
		       submitter->prepared_pages,
		       submitter->worker_wall_ns,
		       submitter->worker_cpu_ns,
		       submitter->lz4_wall_ns,
		       submitter->copy_wall_ns,
		       submitter->copy_bytes,
		       submitter->crc_wall_ns,
		       ctx->submitter_dispatches,
		       ctx->submitter_dispatch_declines);
		DMEMIT(" write_admit_worker_samples=%llu "
		       "write_admit_worker_wall_ns=%llu "
		       "sync4_windows=%llu sync4_wall_ns=%llu "
		       "sync4_lower_write_ns=%llu sync4_nonio_ns=%llu "
		       "sync4_reissue_samples=%llu sync4_reissue_gap_ns=%llu",
		       ctx->write_admit_worker_samples,
		       ctx->write_admit_worker_wall_ns,
		       ctx->sync4_windows, ctx->sync4_wall_ns,
		       ctx->sync4_lower_write_ns, ctx->sync4_nonio_ns,
		       ctx->sync4_reissue_samples, ctx->sync4_reissue_gap_ns);
		/* These independent single-writer values are diagnostic while busy;
		 * qualification snapshots only at drained measurement boundaries. */
		DMEMIT(" delta64_rescue=%u delta64_eligible=%llu "
		       "delta64_classifier_pass=%llu "
		       "delta64_attempts=%llu delta64_adopted=%llu "
		       "delta64_direct_adopted=%llu delta64_first_lz4_skipped=%llu "
		       "delta64_raw_rescues=%llu delta64_lz4_rescues=%llu "
		       "delta64_pack_eligible=%llu delta64_pack_attempts=%llu "
		       "delta64_pack_cliff_crossings=%llu delta64_pack_adopted=%llu "
		       "delta64_score_0_7=%llu delta64_score_8_15=%llu "
		       "delta64_score_16_23=%llu delta64_score_ge24=%llu "
		       "delta64_payload_bytes_saved=%llu "
		       "delta64_raw_payload_bytes_saved=%llu "
		       "delta64_lz4_payload_bytes_saved=%llu "
		       "delta64_transform_calls=%llu "
		       "delta64_transform_wall_ns=%llu delta64_wall_ns=%llu",
		       ctx->delta64_rescue_enabled,
		       READ_ONCE(ctx->ordered_delta64.eligible) +
			prep->delta64.eligible + submitter->delta64.eligible,
		       READ_ONCE(ctx->ordered_delta64.classifier_pass) +
			prep->delta64.classifier_pass + submitter->delta64.classifier_pass,
		       READ_ONCE(ctx->ordered_delta64.attempts) +
			prep->delta64.attempts + submitter->delta64.attempts,
		       READ_ONCE(ctx->ordered_delta64.adopted) +
			prep->delta64.adopted + submitter->delta64.adopted,
		       READ_ONCE(ctx->ordered_delta64.direct_adopted) +
			prep->delta64.direct_adopted + submitter->delta64.direct_adopted,
		       READ_ONCE(ctx->ordered_delta64.first_lz4_skipped) +
			prep->delta64.first_lz4_skipped + submitter->delta64.first_lz4_skipped,
		       READ_ONCE(ctx->ordered_delta64.raw_rescues) +
			prep->delta64.raw_rescues + submitter->delta64.raw_rescues,
		       READ_ONCE(ctx->ordered_delta64.lz4_rescues) +
			prep->delta64.lz4_rescues + submitter->delta64.lz4_rescues,
		       READ_ONCE(ctx->ordered_delta64.pack_eligible) +
			prep->delta64.pack_eligible + submitter->delta64.pack_eligible,
		       READ_ONCE(ctx->ordered_delta64.pack_attempts) +
			prep->delta64.pack_attempts + submitter->delta64.pack_attempts,
		       READ_ONCE(ctx->ordered_delta64.pack_cliff_crossings) +
			prep->delta64.pack_cliff_crossings + submitter->delta64.pack_cliff_crossings,
		       READ_ONCE(ctx->ordered_delta64.pack_adopted) +
			prep->delta64.pack_adopted + submitter->delta64.pack_adopted,
		       READ_ONCE(ctx->ordered_delta64.score_0_7) +
			prep->delta64.score_0_7 + submitter->delta64.score_0_7,
		       READ_ONCE(ctx->ordered_delta64.score_8_15) +
			prep->delta64.score_8_15 + submitter->delta64.score_8_15,
		       READ_ONCE(ctx->ordered_delta64.score_16_23) +
			prep->delta64.score_16_23 + submitter->delta64.score_16_23,
		       READ_ONCE(ctx->ordered_delta64.score_ge24) +
			prep->delta64.score_ge24 + submitter->delta64.score_ge24,
		       READ_ONCE(ctx->ordered_delta64.payload_bytes_saved) +
			prep->delta64.payload_bytes_saved + submitter->delta64.payload_bytes_saved,
		       READ_ONCE(ctx->ordered_delta64.raw_payload_bytes_saved) +
			prep->delta64.raw_payload_bytes_saved + submitter->delta64.raw_payload_bytes_saved,
		       READ_ONCE(ctx->ordered_delta64.lz4_payload_bytes_saved) +
			prep->delta64.lz4_payload_bytes_saved + submitter->delta64.lz4_payload_bytes_saved,
		       READ_ONCE(ctx->ordered_delta64.transform_calls) +
			prep->delta64.transform_calls + submitter->delta64.transform_calls,
		       READ_ONCE(ctx->ordered_delta64.transform_wall_ns) +
			prep->delta64.transform_wall_ns + submitter->delta64.transform_wall_ns,
		       READ_ONCE(ctx->ordered_delta64.wall_ns) +
			prep->delta64.wall_ns + submitter->delta64.wall_ns);
		DMEMIT(" completion_offloaded_batches=%llu completion_active=%d",
		       READ_ONCE(ctx->completion_offloaded_batches),
		       atomic_read(&ctx->completion_active));
		DMEMIT(" upper_write_completed_ok=%llu upper_write_completed_err=%llu"
		       " endio_write_seen_ok=%llu endio_write_seen_err=%llu"
		       " endio_write_forced_err=%llu",
		       (u64)atomic64_read(&ctx->upper_write_completed_ok),
		       (u64)atomic64_read(&ctx->upper_write_completed_err),
		       (u64)atomic64_read(&ctx->endio_write_seen_ok),
		       (u64)atomic64_read(&ctx->endio_write_seen_err),
		       (u64)atomic64_read(&ctx->endio_write_forced_err));
		kfree(snapshots);
		break;
	case STATUSTYPE_TABLE:
		DMEMIT("%s %u %u %u %u %u %u %u %u", ctx->backing->name,
		       ctx->engine.max_read_blocks_per_record,
		       ctx->max_window, ctx->engine.verify_after_write,
		       ctx->gc_cost_policy, ctx->flush_meter.fail_nth,
		       ctx->engine.bulk_enabled, ctx->write_fault_nth,
		       ctx->retain_ms);
		break;
	case STATUSTYPE_IMA:
	default:
		break;
	}
}

static int swapz_message(struct dm_target *ti, unsigned int argc, char **argv,
			 char *result, unsigned int maxlen)
{
	struct swapz_dm *ctx = ti->private;
	unsigned int sz = 0;

	/*
	 * Measurement-only epoch boundary. This changes no scheduling, mapping,
	 * representation or cumulative counter. It only prevents a completed
	 * warmup sync4 window from becoming the predecessor of the first timed
	 * sync4 sample. A concurrent caller can at worst suppress one passive
	 * reissue sample; correctness state is untouched.
	 */
	if (argc != 1U || strcmp(argv[0], "profile_epoch"))
		return -EINVAL;
	WRITE_ONCE(ctx->sync4_last_done_ns, 0);
	/*
	 * Increment first: stale finalizers retain their captured generation and
	 * cannot republish an old predecessor into the new measurement epoch.
	 */
	atomic64_inc(&ctx->lane_profile_epoch);
	WRITE_ONCE(ctx->lane_prev_valid, false);
	DMEMIT("profile_epoch=1");
	/* DM core exports the reply buffer only for message return value 1. */
	return 1;
}

static struct target_type swapz_target = {
	.name = "swapz",
	.version = {3, 0, 0},
	.features = DM_TARGET_SINGLETON | DM_TARGET_ALWAYS_WRITEABLE,
	.module = THIS_MODULE,
	.ctr = swapz_ctr,
	.dtr = swapz_dtr,
	.map = swapz_map,
	.end_io = swapz_end_io,
	/*
	 * DM core blocks new I/O and waits for all preexisting target I/O before
	 * ->postsuspend. Drain there rather than closing admission in ->presuspend
	 * and guessing when the core suspension barrier has completed.
	 */
#if defined(SWAPZ_ROUND102_CONTROLLER_TEST)
	.presuspend = swapz_presuspend,
#endif
	.postsuspend = swapz_drain,
	.resume = swapz_resume,
	.iterate_devices = swapz_iterate_devices,
	.io_hints = swapz_io_hints,
	.status = swapz_status,
	.message = swapz_message,
};

static int __init swapz_dm_init(void)
{
	int error;

	error = swapz_predictor_init();
	if (error)
		return error;
#if defined(SWAPZ_ROUND097_GATED_TARGET_TEST)
	error = swapz_original_decoder_shared_gate_init(&swapz_round097_decoder_gate);
	if (error)
		return error;
#endif
#if defined(SWAPZ_ROUND090_SELECTED_DM_COMPOSITION_TEST)
	error = swapz_mm_register_provider(&swapz_round090_provider);
	if (error)
		return error;
#endif
	error = dm_register_target(&swapz_target);
#if defined(SWAPZ_ROUND104_INTEGRATION_TEST)
	if (!error) {
		error = swapz_trial_target_register(&swapz_scope_target_ops);
		if (error)
			dm_unregister_target(&swapz_target);
	}
#endif
#if defined(SWAPZ_ROUND090_SELECTED_DM_COMPOSITION_TEST)
	if (error)
		WARN_ON_ONCE(swapz_mm_unregister_provider(&swapz_round090_provider));
#endif
	return error;
}

static void __exit swapz_dm_exit(void)
{
#if defined(SWAPZ_ROUND104_INTEGRATION_TEST)
	/* Synchronous withdrawal precedes target/module destruction. */
	WARN_ON_ONCE(swapz_trial_target_unregister(&swapz_scope_target_ops));
#endif
#if defined(SWAPZ_ROUND090_SELECTED_DM_COMPOSITION_TEST)
	WARN_ON_ONCE(swapz_mm_unregister_provider(&swapz_round090_provider));
#endif
	dm_unregister_target(&swapz_target);
}

module_init(swapz_dm_init);
module_exit(swapz_dm_exit);
MODULE_LICENSE("GPL");
MODULE_AUTHOR("swapz main developer");
MODULE_DESCRIPTION("swapz size-aware 4/8/16KiB volatile swap target; experimental live GC");
MODULE_ALIAS("dm-swapz");
MODULE_VERSION(SWAPZ_ALPHA_VERSION);
