/* SPDX-License-Identifier: GPL-2.0-only */
/* Extracted target C with literal frozen core interface and serial test doubles.
 * Not a native kernel, actual core owner, BIO execution or recorder proof. */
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
#define SWAPZ_ROUND120_ORDINARY_FACTS_TEST
#define SWAPZ_ROUND121_ORDINARY_ORIGIN_TEST
#define SWAPZ_ORDINARY_FACTS_HOST_TEST
#include "native-ordinary-origin.h"

enum swapz_ordinary_fact_stage {
    SWAPZ_ORD_FACT_STORED = 1, SWAPZ_ORD_FACT_EVICT_SELECTED,
    SWAPZ_ORD_FACT_MAP_PUBLISHED, SWAPZ_ORD_FACT_WRITE_COMPLETE,
    SWAPZ_ORD_FACT_READ_COMPLETE
};
struct swapz_ordinary_fact {
    u64 area_epoch, target, slot, store, cookie, operation, map_generation;
    u32 swap_type, generation, stage, status, logical_bytes;
};
struct block_device { unsigned int unused; };
struct bio {
    struct block_device *bi_bdev;
    struct { sector_t bi_sector; u32 bi_size; } bi_iter;
    u32 bi_opf, op;
    blk_status_t bi_status;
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
struct dm_target { unsigned int unused; };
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
static unsigned checks, invalidations, appends, append_attempts, snapshots, notes, note_attempts;
static bool active, snapshot_ok, append_ok, note_ok, copied;
static struct swapz_ordinary_origin core_origin;
static struct swapz_ordinary_fact recorded;
static struct swapz_dm *owner;
static struct bio *expected_clone;
#define CHECK(condition) do { ++checks; assert(condition); } while (0)
#define lockdep_assert_held(lock) CHECK(*(lock))
#define spin_lock_irqsave(lock, flags) do { CHECK(!*(lock)); *(lock)=true; (flags)=0; } while (0)
#define spin_unlock_irqrestore(lock, flags) do { CHECK(*(lock)); *(lock)=false; (void)(flags); } while (0)
static sector_t bio_sectors(const struct bio *bio) { return bio->bi_iter.bi_size / 512U; }
static u32 bio_op(const struct bio *bio) { return bio->op; }
static bool swapz_ordinary_facts_active(void) { return active; }
static void swapz_ordinary_facts_invalidate(void) { if (active) ++invalidations; }
static bool swapz_ordinary_facts_append(const struct swapz_ordinary_fact *fact, const void *page, size_t length)
{
    ++append_attempts;
    CHECK(owner->ordered_owner && !owner->queue_lock && !page && !length);
    CHECK(fact->stage == SWAPZ_ORD_FACT_MAP_PUBLISHED && !fact->store && !fact->cookie && !fact->generation && !fact->status);
    CHECK(fact->area_epoch == 7 && fact->target == 8 && fact->slot == 1 && fact->swap_type == 2);
    CHECK(fact->logical_bytes == 4096 && fact->operation == core_origin.operation && fact->map_generation == 19);
    if (!append_ok) return false;
    CHECK(appends == 0);
    ++appends;
    recorded = *fact;
    return true;
}
bool dm_swapz_ordinary_origin_snapshot(struct dm_target *target, struct bio *clone, struct swapz_ordinary_origin *origin)
{
    ++snapshots;
    CHECK(owner->queue_lock && target == owner->target && clone == expected_clone);
    *origin = snapshot_ok ? core_origin : (struct swapz_ordinary_origin){0};
    return snapshot_ok;
}
bool dm_swapz_ordinary_map_note(struct dm_target *target, struct bio *clone, const struct swapz_ordinary_origin *origin, u64 generation)
{
    ++note_attempts;
    CHECK(owner->ordered_owner && !owner->queue_lock && target == owner->target && clone == expected_clone);
    CHECK(origin->operation == core_origin.operation && origin->scope_identity == 3 && origin->session == 4);
    CHECK(origin->table_epoch == 5 && origin->registration_epoch == 9 && origin->area_epoch == 7);
    CHECK(origin->target == 8 && origin->slot == 1 && origin->swap_type == 2 && generation == 19);
    CHECK(origin->operation_kind == core_origin.operation_kind);
    if (origin->operation_kind == SWAPZ_ORD_ORIGIN_WRITE)
        CHECK(appends == 1 && recorded.map_generation == generation);
    else CHECK(copied && appends == 0);
    if (!note_ok) return false;
    CHECK(notes == 0);
    ++notes;
    return true;
}
#include "actual-functions.h"

int main(int argc, char **argv)
{
    const char *mode = argc == 2 ? argv[1] : "write-raw";
#define MODE(name) (!strcmp(mode, name))
    struct block_device device = {0}, wrong_device = {0};
    struct dm_target target = {0};
    struct bio bio = {.bi_bdev=&device,.bi_iter={8,4096},.bi_opf=REQ_SWAP,.op=REQ_OP_WRITE};
    struct swapz_map maps[17] = {0};
    uint16_t live_records[4] = {0,1,0,0};
    struct swapz_dm ctx = {.target=&target,.ordered_owner=true,.original_trial=true,.accepting=true,
        .original_scope_file=&device,.original_scope={&device,3,4,5,8,7,8,128,2},
        .original_route={4,5,8,9},.original_retained_scope={3,4,5,8,9},
        .logical_pages=17,.physical_blocks=4,.maps=maps,.authority={live_records}};
    struct swapz_bio_ref entry = {.bio=&bio};
    owner=&ctx; expected_clone=&bio;
    active=snapshot_ok=append_ok=note_ok=true;
    core_origin=(struct swapz_ordinary_origin){3,4,5,9,7,8,1,100,2,SWAPZ_ORD_ORIGIN_WRITE};
    maps[1]=(struct swapz_map){.generation=19,.start_block=1,.payload_length=4096,.extent_blocks=1,.valid=true,.raw=true};
    bool read = !strncmp(mode,"read-",5), typed=false, singleton=true, no_boundary=false, duplicate=false;
    bool reject_admit=false, inert=false, map_refusal=false, reject_boundary=false, reject_end=false;
    unsigned expected_appends=0, expected_attempts=0, expected_notes=0, expected_note_attempts=0;
    blk_status_t status=0;
    int copy_error=0;
    u32 logical=1;
    if (read) { bio.op=REQ_OP_READ; bio.bi_opf=0; core_origin.operation_kind=SWAPZ_ORD_ORIGIN_READ; }
    if (MODE("inactive")) { active=false; inert=true; }
    else if (MODE("outside")) { bio.bi_iter.bi_sector=136; inert=true; }
    else if (MODE("read-arbitrary") || MODE("read-flagged-arbitrary")) {
        if (MODE("read-flagged-arbitrary")) bio.bi_opf=REQ_SWAP;
        snapshot_ok=false; reject_admit=true;
    }
    else if (MODE("read-flagged-proven")) { bio.bi_opf=REQ_SWAP; }
    else if (MODE("read-no-scope")) { ctx.original_scope.identity=0; reject_admit=true; }
    else if (MODE("read-wrong-device")) { bio.bi_bdev=&wrong_device; reject_admit=true; }
    else if (MODE("read-map-refusal")) { map_refusal=true; reject_admit=true; }
    else if (MODE("read-wrong-direction")) { core_origin.operation_kind=SWAPZ_ORD_ORIGIN_WRITE; reject_admit=true; }
    else if (MODE("read-forbidden-flags")) { bio.bi_opf=REQ_FUA; reject_admit=true; }
    else if (MODE("write-no-swap")) { bio.bi_opf=0; reject_admit=true; }
    else if (MODE("read-stale-direction") || MODE("read-stale-snapshot") ||
             MODE("write-lost-swap-flag") || MODE("read-stale-flags")) { reject_boundary=true; }
    else if (MODE("typed")) { typed=true; reject_admit=true; }
    else if (MODE("multi-page")) { bio.bi_iter.bi_size=8192; reject_admit=true; }
    else if (MODE("split") || MODE("read-split")) { snapshot_ok=false; reject_admit=true; }
    else if (MODE("fua")) { bio.bi_opf|=REQ_FUA; reject_admit=true; }
    else if (MODE("wrong-device")) { bio.bi_bdev=&wrong_device; reject_admit=true; }
    else if (MODE("no-scope")) { ctx.original_scope.identity=0; reject_admit=true; }
    else if (MODE("bad-range")) { ctx.original_scope.sector_count=136; reject_admit=true; }
    else if (MODE("scope-mismatch")) { core_origin.scope_identity++; reject_admit=true; }
    else if (MODE("session-mismatch")) { core_origin.session++; reject_admit=true; }
    else if (MODE("table-mismatch")) { core_origin.table_epoch++; reject_admit=true; }
    else if (MODE("registration-mismatch")) { core_origin.registration_epoch++; reject_admit=true; }
    else if (MODE("area-mismatch")) { core_origin.area_epoch++; reject_admit=true; }
    else if (MODE("target-mismatch")) { core_origin.target++; reject_admit=true; }
    else if (MODE("type-mismatch")) { core_origin.swap_type++; reject_admit=true; }
    else if (MODE("slot-mismatch")) { core_origin.slot++; reject_admit=true; }
    else if (MODE("kind-mismatch")) { core_origin.operation_kind=SWAPZ_ORD_ORIGIN_READ; reject_admit=true; }
    else if (MODE("zero-operation")) { core_origin.operation=0; reject_admit=true; }
    else if (MODE("clone-status")) { bio.bi_status=1; reject_admit=true; }
    else if (MODE("map-refusal")) { map_refusal=true; reject_admit=true; }
    else if (MODE("write-multi")) { singleton=false; reject_boundary=true; }
    else if (MODE("write-wrong-slot")) { logical=2; reject_boundary=true; }
    else if (MODE("write-shared") || MODE("read-shared")) { maps[1].shared_extent=true; reject_boundary=true; }
    else if (MODE("write-zero") || MODE("read-zero")) { maps[1].valid=false; reject_boundary=true; }
    else if (MODE("write-typed") || MODE("read-typed")) { maps[1].state=SWAPZ_MAP_ORIGINAL; reject_boundary=true; }
    else if (MODE("write-zero-generation")) { maps[1].generation=0; reject_boundary=true; }
    else if (MODE("write-invalid-extent")) { maps[1].start_block=4; reject_boundary=true; }
    else if (MODE("write-live-count")) { live_records[1]=2; reject_boundary=true; }
    else if (MODE("write-append-failed")) { append_ok=false; reject_boundary=true; expected_attempts=1; }
    else if (MODE("write-note-failed")) { note_ok=false; reject_boundary=true; expected_appends=expected_attempts=expected_note_attempts=1; }
    else if (MODE("read-note-failed")) { note_ok=false; reject_boundary=true; expected_note_attempts=1; }
    else if (MODE("read-copy-error")) { copy_error=-5; reject_boundary=true; }
    else if (MODE("write-clone-only") || MODE("read-clone-only")) { no_boundary=true; reject_end=true; }
    else if (MODE("write-end-error") || MODE("read-end-error")) { status=1; reject_end=true; }
    else if (MODE("write-duplicate") || MODE("read-duplicate")) { duplicate=true; reject_end=true; }
    else if (MODE("write-stale-scope") || MODE("write-stale-token") || MODE("read-stale-generation") || MODE("read-stale-token")) { reject_boundary=true; }
    else if (MODE("write-packed") || MODE("read-packed")) { maps[1].raw=false; maps[1].payload_length=200; }
    else { CHECK(MODE("write-raw") || MODE("read-raw")); }
    u32 original_flags=bio.bi_opf;
    if (map_refusal) swapz_ordinary_target_map_refusal(&ctx,&bio);
    else {
        ctx.queue_lock=true;
        swapz_ordinary_target_admit_locked(&ctx,&entry,typed);
        ctx.queue_lock=false;
    }
    if (reject_admit || inert) {
        CHECK(!entry.ordinary_operation.origin.operation && !appends && !notes);
        CHECK(invalidations == (reject_admit ? 1U : 0U));
        if (inert) CHECK(!snapshots);
    } else {
        CHECK(entry.ordinary_operation.origin.operation == 100 && !entry.ordinary_operation.map_generation);
        CHECK(!invalidations && snapshots == 1);
        if (MODE("write-stale-scope")) ctx.original_scope.area_epoch++;
        if (MODE("read-stale-direction")) core_origin.operation_kind=SWAPZ_ORD_ORIGIN_WRITE;
        if (MODE("read-stale-snapshot")) snapshot_ok=false;
        if (MODE("write-lost-swap-flag")) bio.bi_opf=0;
        if (MODE("read-stale-flags")) bio.bi_opf=REQ_NOWAIT;
        if (MODE("write-stale-token") || MODE("read-stale-token")) core_origin.operation++;
        if (!no_boundary) {
            if (read) {
                u64 generation=swapz_ordinary_target_read_generation(&ctx,&entry,logical);
                if (MODE("read-stale-generation")) maps[1].generation++;
                copied=copy_error==0;
                swapz_ordinary_target_read_note(&ctx,&entry,logical,generation,copy_error);
                if (duplicate) swapz_ordinary_target_read_note(&ctx,&entry,logical,generation,copy_error);
            } else {
                swapz_ordinary_target_publish(&ctx,&entry,logical,singleton);
                if (duplicate) swapz_ordinary_target_publish(&ctx,&entry,logical,singleton);
            }
            if (!reject_boundary) {
                expected_notes=expected_note_attempts=1;
                if (!read) expected_appends=expected_attempts=1;
                CHECK(entry.ordinary_operation.map_generation == (duplicate ? 0U : 19U));
            } else CHECK(!entry.ordinary_operation.origin.operation);
        }
        unsigned before_appends=appends, before_notes=notes, before_snapshots=snapshots;
        swapz_ordinary_target_endio(&entry,&bio,status);
        unsigned before_invalidations=invalidations;
        swapz_ordinary_target_endio(&entry,&bio,status);
        CHECK(invalidations == before_invalidations && appends == before_appends && notes == before_notes && snapshots == before_snapshots);
        CHECK(!entry.ordinary_operation.origin.operation);
        CHECK(appends == expected_appends && append_attempts == expected_attempts);
        CHECK(notes == expected_notes && note_attempts == expected_note_attempts);
        CHECK(invalidations == ((reject_boundary || reject_end) ? 1U : 0U));
    }
    CHECK(!ctx.queue_lock && bio.bi_status == (MODE("clone-status") ? 1U : 0U));
    if (!MODE("write-lost-swap-flag") && !MODE("read-stale-flags"))
        CHECK(bio.bi_opf == original_flags);
    printf("R122_A3_HOST_ONLY mode=%s checks=%u AUTH=0\n",mode,checks);
    return 0;
}
