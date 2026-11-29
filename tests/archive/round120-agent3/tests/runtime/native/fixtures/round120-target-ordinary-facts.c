/* SPDX-License-Identifier: GPL-2.0-only */
/* Actual extracted R120 target helpers; serial host dependency model only.
 * No native kernel, BIO submission, real page data or recorder implementation. */
#include <assert.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

typedef uint64_t u64, sector_t;
typedef uint32_t u32, swapz_u32;
typedef unsigned int blk_status_t;
#define SWAPZ_BLOCK_BYTES 4096U
#define SWAPZ_SECTORS 8U
#define SWAPZ_MAP_ORIGINAL 0x40U
#define MAX_SWAPFILES 32U
#define REQ_OP_READ 0U
#define REQ_OP_WRITE 1U
#define REQ_SWAP (1U << 1)
#define REQ_PREFLUSH (1U << 2)
#define REQ_FUA (1U << 3)
#define REQ_NOWAIT (1U << 4)
#define REQ_POLLED (1U << 5)
#define REQ_ATOMIC (1U << 6)

/* Literal R120 common declaration (host aliases for Linux integer types). */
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
bool swapz_ordinary_facts_active(void);
u64 swapz_ordinary_facts_mint(void);
bool swapz_ordinary_facts_append(const struct swapz_ordinary_fact *fact,
                                const void *page, size_t length);
void swapz_ordinary_facts_invalidate(void);

struct block_device { unsigned int placeholder; };
struct bio {
    struct block_device *bi_bdev;
    struct { sector_t bi_sector; u32 bi_size; } bi_iter;
    u32 bi_opf, op;
    blk_status_t bi_status;
    void *bi_swapz_original;
};
struct swapz_mm_trial_scope {
    struct block_device *bdev;
    u64 identity, session, table_epoch, target_epoch, area_epoch;
    sector_t first_sector, sector_count;
    u32 swap_type;
};
struct swapz_round089_route { u64 broker_session, table_epoch, target_epoch, registration_epoch; };
struct swapz_trial_retained_scope { u64 identity, session, epoch, target_epoch, registration_epoch; };
struct swapz_map {
    u32 generation, start_block, state, payload_length, extent_blocks;
    bool valid, raw, shared_extent;
};
struct dm_target { unsigned int placeholder; };
struct swapz_dm {
    struct dm_target *target;
    bool queue_lock, ordered_owner, original_trial, accepting, failed, original_scope_capture_stopped;
    void *original_scope_file;
    struct swapz_mm_trial_scope original_scope;
    struct swapz_round089_route original_route;
    struct swapz_trial_retained_scope original_retained_scope;
    u64 logical_pages, physical_blocks;
    struct swapz_map *maps;
    struct { uint16_t *live_records; } authority;
};
#include "actual-operation.h"
struct swapz_bio_ref {
    struct swapz_ordinary_target_operation ordinary_operation;
    struct bio *bio;
};
static unsigned int checks, invalidations, mints, appends, attempts, core_checks, rcu_depth;
static bool active, mint_ok, append_ok, exact_origin, accepted_clone, route_live;
static struct bio original;
static struct swapz_ordinary_fact recorded[2];
#define CHECK(condition) do { ++checks; assert(condition); } while (0)
#define lockdep_assert_held(lock) CHECK(*(lock))
#define spin_lock_irqsave(lock, flags) do { CHECK(!*(lock)); *(lock)=true; (flags)=0; } while (0)
#define spin_unlock_irqrestore(lock, flags) do { CHECK(*(lock)); *(lock)=false; (void)(flags); } while (0)
#define rcu_access_pointer(value) (value)
static void rcu_read_lock(void) { ++rcu_depth; }
static void rcu_read_unlock(void) { CHECK(rcu_depth==1); --rcu_depth; }
static sector_t bio_sectors(const struct bio *bio) { return bio->bi_iter.bi_size / 512U; }
static u32 bio_op(const struct bio *bio) { return bio->op; }
static const struct bio *dm_swapz_round090_selected_origin(struct dm_target *target, struct bio *bio)
{
    CHECK(target && bio && rcu_depth==1);
    ++core_checks;
    return exact_origin ? &original : NULL;
}
static bool dm_swapz_round091_accepted_clone_matches(struct dm_target *target, struct bio *bio)
{
    CHECK(target && bio && rcu_depth==1);
    ++core_checks;
    return accepted_clone;
}
static bool dm_swapz_round090_route_live(struct dm_target *target, struct block_device *bdev, sector_t sector)
{
    CHECK(target && bdev && sector && rcu_depth==1);
    ++core_checks;
    return route_live;
}
bool swapz_ordinary_facts_active(void) { return active; }
u64 swapz_ordinary_facts_mint(void) { ++mints; return active && mint_ok ? 100U : 0U; }
bool swapz_ordinary_facts_append(const struct swapz_ordinary_fact *fact, const void *page, size_t length)
{
    ++attempts;
    CHECK(fact && !page && !length && !rcu_depth);
    if (!active || !append_ok)
        return false;
    CHECK(appends < 2);
    recorded[appends++] = *fact;
    return true;
}
void swapz_ordinary_facts_invalidate(void) { if (active) ++invalidations; }
#include "actual-functions.h"

static void verify_fact(const struct swapz_ordinary_fact *fact, u32 stage)
{
    CHECK(fact->area_epoch==7 && fact->target==8 && fact->slot==1 && fact->swap_type==2);
    CHECK(fact->operation==100 && fact->map_generation==19 && fact->stage==stage);
    CHECK(!fact->store && !fact->cookie && !fact->generation && !fact->status);
    CHECK(fact->logical_bytes==SWAPZ_BLOCK_BYTES);
}

int main(int argc, char **argv)
{
    const char *mode=argc==2 ? argv[1] : "valid-raw";
    struct block_device device={0}, wrong_device={0};
    struct dm_target target={0};
    struct bio bio={.bi_bdev=&device,.bi_iter={8,4096},.bi_opf=REQ_SWAP,.op=REQ_OP_WRITE};
    struct swapz_map maps[17]={0};
    uint16_t live_records[4]={0,1,0,0};
    struct swapz_dm ctx={.target=&target,.ordered_owner=true,.original_trial=true,.accepting=true,
        .original_scope_file=&device,.original_scope={&device,3,4,5,8,7,8,128,2},
        .original_route={4,5,8,9},.original_retained_scope={3,4,5,8,9},
        .logical_pages=17,.physical_blocks=4,.maps=maps,.authority={live_records}};
    struct swapz_bio_ref entry={.bio=&bio};
    bool typed=false, singleton=true, skip_publish=false, fail_admit=false, fail_publish=false, fail_end=false;
    bool inert=false, failed_append=false, duplicate=false, stop=false, map_refusal=false;
    u32 logical=1;
    blk_status_t completion_status=0;
    active=mint_ok=append_ok=exact_origin=accepted_clone=route_live=true;
    original=bio;
    maps[1]=(struct swapz_map){.generation=19,.start_block=1,.payload_length=4096,.extent_blocks=1,.valid=true,.raw=true};
#define MODE(name) (!strcmp(mode,name))
    if (MODE("inactive")) { active=false; inert=true; }
    else if (MODE("outside")) { bio.bi_iter.bi_sector=136; inert=true; }
    else if (MODE("read")) { bio.op=REQ_OP_READ; fail_admit=true; }
    else if (MODE("typed")) { typed=true; fail_admit=true; }
    else if (MODE("carrier")) { original.bi_swapz_original=&device; fail_admit=true; }
    else if (MODE("multi-page")) { bio.bi_iter.bi_size=8192; fail_admit=true; }
    else if (MODE("split")) { exact_origin=false; fail_admit=true; }
    else if (MODE("fua")) { bio.bi_opf|=REQ_FUA; fail_admit=true; }
    else if (MODE("no-swap")) { bio.bi_opf=0; fail_admit=true; }
    else if (MODE("wrong-device")) { bio.bi_bdev=&wrong_device; fail_admit=true; }
    else if (MODE("no-scope")) { ctx.original_scope.identity=0; fail_admit=true; }
    else if (MODE("bad-range")) { ctx.original_scope.sector_count=136; fail_admit=true; }
    else if (MODE("stale-registration")) { ctx.original_route.registration_epoch++; fail_admit=true; }
    else if (MODE("stale-owner")) { ctx.original_retained_scope.session++; fail_admit=true; }
    else if (MODE("stale-target")) { ctx.original_retained_scope.target_epoch++; fail_admit=true; }
    else if (MODE("bad-origin-status")) { original.bi_status=1; fail_admit=true; }
    else if (MODE("bad-clone-status")) { bio.bi_status=1; fail_admit=true; }
    else if (MODE("no-live-route")) { route_live=false; fail_admit=true; }
    else if (MODE("zero-mint")) { mint_ok=false; fail_admit=true; }
    else if (MODE("refused-map")) { map_refusal=true; fail_admit=true; }
    else if (MODE("multi-run")) { singleton=false; fail_publish=true; }
    else if (MODE("wrong-slot")) { logical=2; fail_publish=true; }
    else if (MODE("shared-map")) { maps[1].shared_extent=true; fail_publish=true; }
    else if (MODE("typed-map")) { maps[1].state=SWAPZ_MAP_ORIGINAL; fail_publish=true; }
    else if (MODE("zero-map")) { maps[1].valid=false; fail_publish=true; }
    else if (MODE("zero-generation")) { maps[1].generation=0; fail_publish=true; }
    else if (MODE("out-of-extent")) { maps[1].start_block=4; fail_publish=true; }
    else if (MODE("wrong-live-count")) { live_records[1]=2; fail_publish=true; }
    else if (MODE("bad-raw-length")) { maps[1].payload_length=4095; fail_publish=true; }
    else if (MODE("publish-refusal")) { append_ok=false; failed_append=true; fail_publish=true; }
    else if (MODE("stale-before-publish") || MODE("split-before-publish")) { fail_publish=true; }
    else if (MODE("completion-error")) { completion_status=1; fail_end=true; }
    else if (MODE("early-endio")) { skip_publish=true; fail_end=true; }
    else if (MODE("stale-before-endio") || MODE("endio-refusal")) { fail_end=true; }
    else if (MODE("duplicate-publish")) { duplicate=true; fail_end=true; }
    else if (MODE("stopped-before-publish")) { stop=true; fail_publish=true; }
    else if (MODE("valid-packed")) { maps[1].raw=false; maps[1].payload_length=200; }
    else { CHECK(MODE("valid-raw")); }

    if (map_refusal)
        swapz_ordinary_target_map_refusal(&ctx,&bio);
    else {
        ctx.queue_lock=true;
        swapz_ordinary_target_admit_locked(&ctx,&entry,typed);
        ctx.queue_lock=false;
    }
    if (inert || fail_admit) {
        CHECK(!entry.ordinary_operation.fact.operation && !appends && !attempts);
        CHECK(invalidations==(fail_admit ? 1U : 0U));
        if (inert) CHECK(!mints && !core_checks);
    } else {
        CHECK(entry.ordinary_operation.fact.operation==100 && !entry.ordinary_operation.fact.map_generation);
        CHECK(mints==1 && !appends && !invalidations);
        if (MODE("stale-before-publish")) ctx.original_scope.area_epoch++;
        if (MODE("split-before-publish")) accepted_clone=false;
        if (stop) active=false;
        if (!skip_publish) swapz_ordinary_target_publish(&ctx,&entry,logical,singleton);
        if (fail_publish) {
            CHECK(!entry.ordinary_operation.fact.operation && !appends);
            CHECK(invalidations==(stop ? 0U : 1U));
            CHECK(attempts==(failed_append ? 1U : 0U));
        } else if (!skip_publish) {
            CHECK(appends==1 && entry.ordinary_operation.fact.map_generation==19);
            verify_fact(&recorded[0],SWAPZ_ORD_FACT_MAP_PUBLISHED);
        }
        if (MODE("stale-before-endio")) ctx.original_route.registration_epoch++;
        if (MODE("endio-refusal")) append_ok=false;
        if (duplicate) swapz_ordinary_target_publish(&ctx,&entry,logical,singleton);
        swapz_ordinary_target_endio(&ctx,&entry,&bio,completion_status);
        CHECK(!entry.ordinary_operation.fact.operation);
        if (!fail_publish && !fail_end) {
            CHECK(appends==2 && attempts==2 && !invalidations);
            verify_fact(&recorded[1],SWAPZ_ORD_FACT_WRITE_COMPLETE);
        } else if (fail_end) {
            CHECK(appends==(skip_publish ? 0U : 1U) && invalidations==1);
        }
        unsigned int before=attempts;
        swapz_ordinary_target_endio(&ctx,&entry,&bio,completion_status);
        CHECK(attempts==before);
    }
    CHECK(!ctx.queue_lock && !rcu_depth && bio.bi_status==(MODE("bad-clone-status") ? 1U : 0U));
    CHECK(!entry.ordinary_operation.fact.operation);
    printf("R120_A3_HOST_ONLY mode=%s checks=%u AUTH=0\n",mode,checks);
    return 0;
}
