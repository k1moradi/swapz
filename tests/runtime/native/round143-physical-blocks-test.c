// SPDX-License-Identifier: GPL-2.0-only
/*
 * Round 143 offline source-bound physical-block qualification.
 * Links the exact production engine/authority/codec C against a bounded RAM
 * lower device. Compressed payload lengths are synthetic; this does not run
 * a physical-device or compression-ratio experiment (see docs/testing_standards.md).
 * the compressor, emulate a physical device, or alter format policy.
 */
#include <errno.h>
#include <inttypes.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "engine.h"

#define PHYSICAL_BLOCKS 2048U
#define LOGICAL_PAGES 512U
#define SEGMENT_COUNT (PHYSICAL_BLOCKS / SWAPZ_SEGMENT_BLOCKS)
#define RANDOM_BATCHES 128U

static struct swapz_authority authority;
static struct swapz_map maps[LOGICAL_PAGES];
static swapz_u16 live_records[PHYSICAL_BLOCKS];
static swapz_u8 extent_classes[PHYSICAL_BLOCKS];
static swapz_u8 extent_sequence_delta[PHYSICAL_BLOCKS];
static swapz_u32 segment_sequence_base[SEGMENT_COUNT];
static swapz_u8 segment_roles[SEGMENT_COUNT];
static swapz_u8 write_scratch[SWAPZ_MAX_EXTENT_BYTES];
static swapz_u8 read_scratch[SWAPZ_MAX_EXTENT_BYTES];
static swapz_u8 bulk_scratch[SWAPZ_BULK_BLOCKS * SWAPZ_BLOCK_BYTES];
static struct swapz_tx bulk_transactions[SWAPZ_MAX_RECORDS];
static swapz_u8 compressed_data[SWAPZ_MAX_RECORDS][SWAPZ_MAX_COMPRESSED];
static swapz_u8 raw_data[LOGICAL_PAGES][SWAPZ_BLOCK_BYTES];
static struct swapz_engine engine;

struct memory_lower {
    swapz_u8 *bytes;
    swapz_u32 write_calls;
    swapz_u32 write_blocks;
};

static struct memory_lower lower;

static int lower_write_extent(void *opaque, swapz_u32 start,
                              swapz_u8 blocks, const swapz_u8 *bytes,
                              swapz_u8 *completed)
{
    struct memory_lower *disk = opaque;
    if (!disk || !completed || !bytes || start >= PHYSICAL_BLOCKS ||
        (swapz_u32)blocks > PHYSICAL_BLOCKS - start)
        return -ERANGE;
    memcpy(disk->bytes + (size_t)start * SWAPZ_BLOCK_BYTES, bytes,
           (size_t)blocks * SWAPZ_BLOCK_BYTES);
    disk->write_calls++;
    disk->write_blocks += blocks;
    *completed = blocks;
    return 0;
}

static int lower_write_run(void *opaque, swapz_u32 start,
                           swapz_u16 blocks, const swapz_u8 *bytes,
                           swapz_u16 *completed)
{
    struct memory_lower *disk = opaque;
    if (!disk || !completed || !bytes || !blocks ||
        start >= PHYSICAL_BLOCKS ||
        (swapz_u32)blocks > PHYSICAL_BLOCKS - start)
        return -ERANGE;
    memcpy(disk->bytes + (size_t)start * SWAPZ_BLOCK_BYTES, bytes,
           (size_t)blocks * SWAPZ_BLOCK_BYTES);
    disk->write_calls++;
    disk->write_blocks += blocks;
    *completed = blocks;
    return 0;
}

static int reset_state(void)
{
    int error;
    memset(&authority, 0, sizeof(authority));
    memset(&engine, 0, sizeof(engine));
    memset(segment_roles, 0, sizeof(segment_roles));
    lower.write_calls = 0;
    lower.write_blocks = 0;

    error = swapz_authority_init(&authority, maps, live_records,
                                 extent_classes, LOGICAL_PAGES,
                                 PHYSICAL_BLOCKS);
    if (error)
        return error;
    error = swapz_enable_extent_sequence_index(
        &authority, extent_sequence_delta, segment_sequence_base,
        SEGMENT_COUNT);
    if (error)
        return error;
    authority.reuse_dead_segments = 1;
    error = swapz_enable_segment_rotation(&authority, segment_roles,
                                          SEGMENT_COUNT);
    if (error)
        return error;

    engine.authority = &authority;
    engine.io.opaque = &lower;
    engine.io.write_extent = lower_write_extent;
    engine.io.write_run = lower_write_run;
    engine.write_scratch = write_scratch;
    engine.read_scratch = read_scratch;
    engine.bulk_scratch = bulk_scratch;
    engine.bulk_txs = bulk_transactions;
    engine.bulk_enabled = 2;
    return 0;
}

static int plan_blocks(const struct swapz_compressed_page *pages,
                       swapz_u8 count, swapz_u32 *blocks_out,
                       swapz_u8 *extent_count_out)
{
    swapz_u8 classes[SWAPZ_MAX_RECORDS];
    swapz_u8 takes[SWAPZ_MAX_RECORDS];
    swapz_u8 extent_count = 0;
    swapz_u8 index;
    swapz_u32 blocks = 0;
    int error = swapz_engine_plan_bounded(pages, count, 0, classes, takes,
                                          &extent_count);
    if (error)
        return error;
    for (index = 0; index < extent_count; ++index) {
        if (classes[index] != 1U && classes[index] != 2U &&
            classes[index] != 4U)
            return -EUCLEAN;
        blocks += classes[index];
    }
    *blocks_out = blocks;
    *extent_count_out = extent_count;
    return 0;
}

static int observed_extent_blocks(const swapz_u32 *logical_pages,
                                  swapz_u8 count, swapz_u32 *blocks_out,
                                  swapz_u8 *extent_count_out)
{
    swapz_u8 index;
    swapz_u32 blocks = 0;
    swapz_u8 extents = 0;
    for (index = 0; index < count; ++index) {
        const struct swapz_map *map = &maps[logical_pages[index]];
        swapz_u8 earlier;
        int seen = 0;
        if (!map->valid)
            return -EUCLEAN;
        for (earlier = 0; earlier < index; ++earlier)
            if (maps[logical_pages[earlier]].start_block == map->start_block)
                seen = 1;
        if (!seen) {
            blocks += map->extent_blocks;
            extents++;
        }
    }
    *blocks_out = blocks;
    *extent_count_out = extents;
    return 0;
}

static int run_compressed(const swapz_u16 *lengths, swapz_u8 count,
                          swapz_u32 logical_base, swapz_u32 *planned_blocks,
                          swapz_u32 *allocated_blocks, swapz_u8 *planned_extents,
                          swapz_u8 *allocated_extents)
{
    struct swapz_compressed_page pages[SWAPZ_MAX_RECORDS];
    swapz_u32 logical[SWAPZ_MAX_RECORDS];
    swapz_u8 committed = 0;
    swapz_u8 index;
    int error;

    if (!count || count > SWAPZ_MAX_RECORDS ||
        logical_base + count > LOGICAL_PAGES)
        return -EINVAL;
    error = reset_state();
    if (error)
        return error;
    for (index = 0; index < count; ++index) {
        if (!lengths[index] || lengths[index] > SWAPZ_MAX_COMPRESSED)
            return -EINVAL;
        memset(compressed_data[index], (int)(0x31U + index),
               sizeof(compressed_data[index]));
        logical[index] = logical_base + index;
        pages[index] = (struct swapz_compressed_page) {
            .logical_page = logical[index],
            .payload = compressed_data[index],
            .length = lengths[index],
            .encoding = SWAPZ_ENCODING_LZ4,
            .raw = 0,
        };
    }
    error = plan_blocks(pages, count, planned_blocks, planned_extents);
    if (error)
        return error;
    if (*planned_blocks > count)
        return -EUCLEAN;
    error = swapz_engine_write_window_batched(&engine, pages, count,
                                               &committed);
    if (error)
        return error;
    if (committed != count || lower.write_blocks != *planned_blocks ||
        engine.submitted_blocks != *planned_blocks ||
        engine.completed_blocks != *planned_blocks)
        return -EUCLEAN;
    error = observed_extent_blocks(logical, count, allocated_blocks,
                                   allocated_extents);
    if (error)
        return error;
    if (*allocated_blocks != *planned_blocks ||
        authority.alignment_hole_blocks_foreground != 0 ||
        authority.next_block != *planned_blocks)
        return -EUCLEAN;
    return 0;
}

static int run_raw_baseline(swapz_u8 count, swapz_u32 logical_base,
                            swapz_u32 *allocated_blocks,
                            swapz_u8 *allocated_extents)
{
    struct swapz_compressed_page pages[SWAPZ_MAX_RECORDS];
    swapz_u32 logical[SWAPZ_MAX_RECORDS];
    swapz_u8 committed = 0;
    swapz_u8 index;
    int error;

    if (!count || count > SWAPZ_MAX_RECORDS ||
        logical_base + count > LOGICAL_PAGES)
        return -EINVAL;
    error = reset_state();
    if (error)
        return error;
    for (index = 0; index < count; ++index) {
        logical[index] = logical_base + index;
        memset(raw_data[logical[index]], (int)(0xa0U + index),
               SWAPZ_BLOCK_BYTES);
        pages[index] = (struct swapz_compressed_page) {
            .logical_page = logical[index],
            .payload = raw_data[logical[index]],
            .length = SWAPZ_BLOCK_BYTES,
            .raw = 1,
        };
    }
    error = swapz_engine_write_window_batched(&engine, pages, count,
                                               &committed);
    if (error)
        return error;
    if (committed != count || lower.write_blocks != count ||
        engine.submitted_blocks != count || engine.completed_blocks != count)
        return -EUCLEAN;
    error = observed_extent_blocks(logical, count, allocated_blocks,
                                   allocated_extents);
    if (error)
        return error;
    if (*allocated_blocks != count ||
        authority.alignment_hole_blocks_foreground != 0 ||
        authority.next_block != count)
        return -EUCLEAN;
    return 0;
}

static uint32_t random_state = 0x143c0ffeU;
static uint32_t next_random(void)
{
    random_state ^= random_state << 13;
    random_state ^= random_state >> 17;
    random_state ^= random_state << 5;
    return random_state;
}

static int test_boundary_cases(void)
{
    static const struct {
        const char *name;
        swapz_u16 lengths[4];
        swapz_u8 count;
        swapz_u32 expected_blocks;
    } cases[] = {
        { "one_2k", { 2000, 0, 0, 0 }, 1, 1 },
        { "two_1p8k", { 1800, 1800, 0, 0 }, 2, 1 },
        { "three_2p5k", { 2500, 2500, 2500, 0 }, 3, 2 },
        { "three_3p5k", { 3500, 3500, 3500, 0 }, 3, 3 },
        { "four_mixed_3p5_3p5_1k_1k", { 3500, 3500, 1000, 1000 }, 4, 3 },
        { "four_mixed_2k_2k_1k_1k", { 2000, 2000, 1000, 1000 }, 4, 2 },
    };
    size_t case_index;
    for (case_index = 0; case_index < sizeof(cases) / sizeof(cases[0]);
         ++case_index) {
        swapz_u32 planned = 0, compressed_blocks = 0, raw_blocks = 0;
        swapz_u8 planned_extents = 0, compressed_extents = 0;
        swapz_u8 raw_extents = 0;
        int error = run_compressed(cases[case_index].lengths,
                                   cases[case_index].count, 0, &planned,
                                   &compressed_blocks, &planned_extents,
                                   &compressed_extents);
        if (error || planned != cases[case_index].expected_blocks) {
            fprintf(stderr, "FAIL case=%s error=%d planned=%u expected=%u\n",
                    cases[case_index].name, error, planned,
                    cases[case_index].expected_blocks);
            return 1;
        }
        error = run_raw_baseline(cases[case_index].count, 0,
                                 &raw_blocks, &raw_extents);
        if (error || raw_blocks != cases[case_index].count) {
            fprintf(stderr, "FAIL raw_baseline case=%s error=%d blocks=%u\n",
                    cases[case_index].name, error, raw_blocks);
            return 1;
        }
        printf("BOUNDARY {\"case\":\"%s\",\"N_raw\":%u,"
               "\"M_planned\":%u,\"M_allocated\":%u,"
               "\"compressed_extents\":%u,\"raw_extents\":%u,"
               "\"saved_blocks\":%d}\n",
               cases[case_index].name, cases[case_index].count, planned,
               compressed_blocks, compressed_extents, raw_extents,
               (int)raw_blocks - (int)compressed_blocks);
    }
    return 0;
}

static int fill_raw_prefix(swapz_u32 count)
{
    swapz_u32 base = 0;
    while (base < count) {
        struct swapz_compressed_page pages[SWAPZ_MAX_RECORDS];
        swapz_u32 logical[SWAPZ_MAX_RECORDS];
        swapz_u8 batch_count = (swapz_u8)((count - base) > SWAPZ_MAX_RECORDS ?
                                          SWAPZ_MAX_RECORDS : count - base);
        swapz_u8 committed = 0;
        swapz_u8 index;
        int error;
        for (index = 0; index < batch_count; ++index) {
            logical[index] = base + index;
            memset(raw_data[logical[index]], (int)(logical[index] & 0xffU),
                   SWAPZ_BLOCK_BYTES);
            pages[index] = (struct swapz_compressed_page) {
                .logical_page = logical[index],
                .payload = raw_data[logical[index]],
                .length = SWAPZ_BLOCK_BYTES,
                .raw = 1,
            };
        }
        error = swapz_engine_write_window_batched(&engine, pages,
                                                   batch_count, &committed);
        if (error || committed != batch_count)
            return error ? error : -EUCLEAN;
        base += batch_count;
    }
    return 0;
}

static int test_segment_edge_capacity_cost(void)
{
    const swapz_u32 prefix_pages = SWAPZ_SEGMENT_BLOCKS - 1U;
    const swapz_u16 lengths[3] = { 2500, 2500, 2500 };
    swapz_u32 planned = 0, allocated = 0, raw_allocated = 0;
    swapz_u8 planned_extents = 0, allocated_extents = 0, raw_extents = 0;
    swapz_u32 start_cursor, start_writes;
    swapz_u8 committed = 0;
    struct swapz_compressed_page compressed[3];
    struct swapz_compressed_page raw[3];
    swapz_u8 index;
    int error;

    error = reset_state();
    if (error)
        return error;
    error = fill_raw_prefix(prefix_pages);
    if (error)
        return error;
    if (authority.next_block != prefix_pages ||
        authority.open_segment != 0 ||
        authority.alignment_hole_blocks_foreground != 0)
        return -EUCLEAN;
    start_cursor = authority.next_block;
    start_writes = lower.write_blocks;
    for (index = 0; index < 3; ++index) {
        memset(compressed_data[index], 0x61 + index,
               sizeof(compressed_data[index]));
        compressed[index] = (struct swapz_compressed_page) {
            .logical_page = prefix_pages + index,
            .payload = compressed_data[index],
            .length = lengths[index],
            .encoding = SWAPZ_ENCODING_LZ4,
        };
    }
    error = plan_blocks(compressed, 3, &planned, &planned_extents);
    if (error || planned != 2)
        return error ? error : -EUCLEAN;
    error = swapz_engine_write_window_batched(&engine, compressed, 3,
                                               &committed);
    if (error || committed != 3)
        return error ? error : -EUCLEAN;
    error = observed_extent_blocks((swapz_u32[]){ prefix_pages,
                                                   prefix_pages + 1U,
                                                   prefix_pages + 2U },
                                   3, &allocated, &allocated_extents);
    if (error)
        return error;
    if (allocated != 2 || lower.write_blocks - start_writes != 2 ||
        authority.alignment_hole_blocks_foreground != 1 ||
        authority.segment_tail_waste_blocks_foreground != 1 ||
        authority.next_block - start_cursor != 3 ||
        maps[prefix_pages].start_block != SWAPZ_SEGMENT_BLOCKS ||
        maps[prefix_pages].extent_blocks != 2)
        return -EUCLEAN;
    printf("SEGMENT_EDGE {\"prefix_raw_pages\":%u,\"N_raw\":3,"
           "\"M_extent_blocks\":%u,\"allocator_cursor_delta\":%u,"
           "\"tail_hole_blocks\":%llu,\"lower_write_blocks\":%u}\n",
           prefix_pages, allocated, authority.next_block - start_cursor,
           authority.alignment_hole_blocks_foreground,
           lower.write_blocks - start_writes);

    error = reset_state();
    if (error)
        return error;
    error = fill_raw_prefix(prefix_pages);
    if (error)
        return error;
    start_cursor = authority.next_block;
    start_writes = lower.write_blocks;
    for (index = 0; index < 3; ++index) {
        raw[index] = (struct swapz_compressed_page) {
            .logical_page = prefix_pages + index,
            .payload = raw_data[prefix_pages + index],
            .length = SWAPZ_BLOCK_BYTES,
            .raw = 1,
        };
    }
    error = swapz_engine_write_window_batched(&engine, raw, 3, &committed);
    if (error || committed != 3)
        return error ? error : -EUCLEAN;
    error = observed_extent_blocks((swapz_u32[]){ prefix_pages,
                                                   prefix_pages + 1U,
                                                   prefix_pages + 2U },
                                   3, &raw_allocated, &raw_extents);
    if (error)
        return error;
    if (raw_allocated != 3 || lower.write_blocks - start_writes != 3 ||
        authority.alignment_hole_blocks_foreground != 0 ||
        authority.next_block - start_cursor != 3)
        return -EUCLEAN;
    printf("SEGMENT_EDGE_RAW {\"N_raw\":3,\"M_extent_blocks\":%u,"
           "\"allocator_cursor_delta\":%u,\"tail_hole_blocks\":%llu,"
           "\"lower_write_blocks\":%u,\"raw_extents\":%u}\n",
           raw_allocated, authority.next_block - start_cursor,
           authority.alignment_hole_blocks_foreground,
           lower.write_blocks - start_writes, raw_extents);
    return 0;
}

static int test_randomized_batches(void)
{
    static const swapz_u16 lengths[] = {
        1, 64, 256, 512, 900, 1024, 1500, 1800,
        2000, 2500, 3000, 3276, 3277, 3400, 3500, 3568
    };
    swapz_u32 strict_savings = 0, neutral = 0;
    swapz_u32 batch_index;
    for (batch_index = 0; batch_index < RANDOM_BATCHES; ++batch_index) {
        swapz_u16 batch_lengths[16];
        swapz_u8 count = (swapz_u8)(1U + next_random() % 16U);
        swapz_u32 planned = 0, allocated = 0, raw_allocated = 0;
        swapz_u8 planned_extents = 0, allocated_extents = 0, raw_extents = 0;
        swapz_u8 index;
        int error;
        for (index = 0; index < count; ++index)
            batch_lengths[index] = lengths[next_random() %
                (sizeof(lengths) / sizeof(lengths[0]))];
        error = run_compressed(batch_lengths, count, 0, &planned,
                               &allocated, &planned_extents,
                               &allocated_extents);
        if (error || planned > count || allocated != planned) {
            fprintf(stderr, "FAIL random_compressed batch=%u count=%u error=%d"
                    " planned=%u allocated=%u\n", batch_index, count,
                    error, planned, allocated);
            return 1;
        }
        error = run_raw_baseline(count, 0, &raw_allocated, &raw_extents);
        if (error || raw_allocated != count) {
            fprintf(stderr, "FAIL random_raw batch=%u count=%u error=%d"
                    " allocated=%u\n", batch_index, count, error,
                    raw_allocated);
            return 1;
        }
        if (planned < count)
            strict_savings++;
        else
            neutral++;
    }
    printf("RANDOMIZED {\"seed\":%u,\"batches\":%u,"
           "\"strict_savings_batches\":%u,\"neutral_batches\":%u,"
           "\"invalid_or_expanding_batches\":0}\n",
           0x143c0ffeU, RANDOM_BATCHES, strict_savings, neutral);
    return 0;
}

int main(void)
{
    int error;
    lower.bytes = calloc(PHYSICAL_BLOCKS, SWAPZ_BLOCK_BYTES);
    if (!lower.bytes)
        return 2;
    error = test_boundary_cases();
    if (!error)
        error = test_segment_edge_capacity_cost();
    if (!error)
        error = test_randomized_batches();
    free(lower.bytes);
    if (error) {
        fprintf(stderr, "ROUND143_PHYSICAL_BLOCK_TEST_FAIL=%d\n", error);
        return 1;
    }
    printf("ROUND143_PHYSICAL_BLOCK_TEST_PASS\n");
    return 0;
}
