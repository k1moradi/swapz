#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Qualify exact current DM fragmented-BIO copy and optional RAW source ownership.

The copy and prepared-reference bodies are extracted without modifications from
src/kernel/dm-target.c. Host BIO lifetime, locks, scheduler, and a future
block-first decision are deliberately synthetic: the decision never reaches a
production kernel or modifies admission policy. GCC/Clang sanitizers and a
production-source mutant prove early malformed-iterator refusal.
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[3]
TARGET = ROOT / "src/kernel/dm-target.c"


def extract_function(source: str, signature: str) -> str:
    assert source.count(signature) == 1, signature
    start = source.index(signature)
    opening = source.index("{", start)
    depth = 1
    for end in range(opening + 1, len(source)):
        if source[end] == "{":
            depth += 1
        elif source[end] == "}":
            depth -= 1
            if depth == 0:
                return source[start:end + 1]
    raise AssertionError(f"unterminated function: {signature}")


def compose_source(mutant: bool) -> str:
    dm_source = TARGET.read_text(encoding="utf-8")
    copier = extract_function(dm_source, "static int swapz_copy_bio(struct bio *bio,")
    put = extract_function(dm_source, "static void swapz_prepared_put(struct swapz_dm *ctx,")
    release = extract_function(dm_source, "static void swapz_release_prepared(struct bio *bio)")
    accept = extract_function(dm_source, "static int swapz_accept_write(struct swapz_dm *ctx, struct bio *bio)")
    flush = extract_function(dm_source, "static int swapz_flush_window(struct swapz_dm *ctx)")
    process = extract_function(dm_source, "static void swapz_process(struct swapz_dm *ctx, struct bio *bio)")

    # The proof needs the existing ordinary admission and hard-ordering domains;
    # refuse source drift rather than running a fixture detached from its caller.
    for anchor in (
        "ctx->batch[ctx->batch_count] = (struct swapz_pending_bio)",
        "swapz_release_prepared(bio);",
        "swapz_flush_window(ctx);",
        "ctx->batch_bytes +",
    ):
        assert anchor in accept, anchor
    assert "swapz_engine_write_window_batched_read_cap(" in flush
    assert "swapz_complete(bio, 0);" in flush
    assert flush.index("swapz_engine_write_window_batched_read_cap(") < flush.index("swapz_complete(bio, 0);")
    assert "if (bio->bi_opf & REQ_PREFLUSH)" in process
    assert "(bio->bi_opf & (REQ_PREFLUSH | REQ_FUA))" in process
    assert "if (ctx->batch_count &&" in process
    assert "Validate the complete fragmented iterator before modifying" in copier
    assert copier.index("if (offset != SWAPZ_BLOCK_BYTES)") < copier.index("void *mapped = kmap_local_page(vec.bv_page);")

    if mutant:
        # Restore just the old malformed-tail mutation ordering, not a mock.
        preflight = '''\t/*
\t * Validate the complete fragmented iterator before modifying either
\t * destination. A malformed tail must not leave an upper READ BIO or a
\t * candidate RAW staging buffer partially overwritten. This extra pass
\t * is confined to the uncommon non-single-vector path above.
\t */
\tbio_for_each_segment(vec, bio, iter) {
\t\tif (vec.bv_len > SWAPZ_BLOCK_BYTES - offset)
\t\t\treturn -EINVAL;
\t\toffset += vec.bv_len;
\t}
\tif (offset != SWAPZ_BLOCK_BYTES)
\t\treturn -EINVAL;

\toffset = 0;
'''
        assert copier.count(preflight) == 1
        copier = copier.replace(preflight, "", 1)
        copier = copier.replace("void *mapped = kmap_local_page(vec.bv_page);",
                                "void *mapped;\n\n"
                                "\t\tif (vec.bv_len > SWAPZ_BLOCK_BYTES - offset)\n"
                                "\t\t\treturn -EINVAL;\n"
                                "\t\tmapped = kmap_local_page(vec.bv_page);", 1)
        copier = copier.replace("\treturn 0;\n}",
                                "\treturn offset == SWAPZ_BLOCK_BYTES ? 0 : -EINVAL;\n}", 1)
    return PREFIX + "\n" + put + "\n" + release + "\n" + copier + "\n" + MAIN


PREFIX = r'''
#include <assert.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <errno.h>
#include <time.h>
#define SWAPZ_BLOCK_BYTES 4096U
#define SWAPZ_PREPARATION_EMPTY 0
#define REQ_FUA 1U
#define REQ_PREFLUSH 2U
#define READ_ONCE(value) (value)
#define WRITE_ONCE(value, next) ((value) = (next))
#define likely(value) (value)

typedef uint8_t u8;
struct fake_page { u8 bytes[SWAPZ_BLOCK_BYTES + 128U]; };
struct bio_vec { struct fake_page *bv_page; size_t bv_offset, bv_len; };
struct bvec_iter { size_t bi_size; unsigned index; };
struct swapz_dm;
struct swapz_prepared_page { int state, refs; u8 raw_bytes[SWAPZ_BLOCK_BYTES]; };
struct swapz_bio_ref {
    struct swapz_dm *preparation_ctx;
    struct swapz_prepared_page *prepared_page;
};
struct bio {
    struct bvec_iter bi_iter;
    struct bio_vec vecs[4];
    unsigned nvec, bi_opf, acknowledgements;
    bool active;
    struct swapz_bio_ref reference;
    uint32_t logical;
};
struct swapz_dm {
    struct swapz_prepared_page *preparation_pages;
    int preparation_slots_in_use;
    uint64_t preparation_free_mask;
};
static unsigned map_calls, unmap_calls;
static int *late_failure_target;
static void *kmap_local_page(struct fake_page *page)
{
    assert(page);
    ++map_calls;
    if (late_failure_target) {
        *late_failure_target = -EILSEQ;
        late_failure_target = NULL;
    }
    return page->bytes;
}
static void kunmap_local(void *mapped) { assert(mapped); ++unmap_calls; }
#define bio_iter_iovec(bio, iterator) ((bio)->vecs[(iterator).index])
#define bio_for_each_segment(vector, bio, iterator) \
    for ((iterator) = (bio)->bi_iter; (iterator).index < (bio)->nvec && \
         (((vector) = (bio)->vecs[(iterator).index]), true); ++(iterator).index)
static bool refcount_dec_and_test(int *refs)
{
    assert(*refs > 0);
    return --*refs == 0;
}
static void atomic_dec(int *value) { assert(*value > 0); --*value; }
static void atomic_set(int *value, int next) { *value = next; }
static void swapz_preparation_release_slot(uint64_t *mask, unsigned slot)
{
    assert(slot < 64U);
    *mask |= UINT64_C(1) << slot;
}
static void *dm_per_bio_data(struct bio *bio, size_t size)
{
    assert(size == sizeof(bio->reference));
    assert(!bio->acknowledgements);
    return &bio->reference;
}
'''


MAIN = r'''
#define MAX_WINDOW 3U
struct optional_window {
    struct bio *bios[MAX_WINDOW];
    uint32_t logical[MAX_WINDOW];
    u8 batch_bytes[MAX_WINDOW][SWAPZ_BLOCK_BYTES];
    u8 input_page[SWAPZ_BLOCK_BYTES];
    unsigned count, committed_prefix, copy_calls, copied_bytes, lower_writes;
    bool submitted;
    int terminal_error;
    uint32_t committed_generation;
    u8 committed_value;
};
/* TEST-ONLY optional source check; the production gate remains disabled.
 * First validate the complete window, then use the real production copier.
 * No extra per-page allocation, slot pin or lower I/O is permitted. */
static int snapshot_optional_raw(struct optional_window *window)
{
    if (window->submitted)
        return -EALREADY;
    if (window->committed_prefix)
        return -ENOSPC; /* Never replay an already published prefix. */
    if (window->terminal_error)
        return window->terminal_error;
    for (unsigned index = 0; index < window->count; ++index) {
        struct bio *bio = window->bios[index];
        size_t length = 0;
        if (!bio || !bio->active || bio->acknowledgements)
            return -ESTALE;
        if (bio->bi_opf & (REQ_FUA | REQ_PREFLUSH))
            return -EOPNOTSUPP;
        if (bio->bi_iter.bi_size != SWAPZ_BLOCK_BYTES ||
            !bio->nvec || bio->nvec > 4U)
            return -EINVAL;
        for (unsigned candidate = 0; candidate < index; ++candidate)
            if (window->logical[candidate] == window->logical[index])
                return -EEXIST;
        for (unsigned segment = 0; segment < bio->nvec; ++segment) {
            struct bio_vec vec = bio->vecs[segment];
            if (!vec.bv_page || vec.bv_offset > 128U ||
                vec.bv_len > SWAPZ_BLOCK_BYTES - length ||
                vec.bv_len > sizeof(vec.bv_page->bytes) - vec.bv_offset)
                return -EINVAL;
            length += vec.bv_len;
        }
        if (length != SWAPZ_BLOCK_BYTES)
            return -EINVAL;
    }
    for (unsigned index = 0; index < window->count; ++index) {
        int error = swapz_copy_bio(window->bios[index], window->input_page, false);
        if (error)
            return error;
        if (window->terminal_error)
            return window->terminal_error;
        memcpy(window->batch_bytes[index], window->input_page, SWAPZ_BLOCK_BYTES);
        ++window->copy_calls;
        window->copied_bytes += 2U * SWAPZ_BLOCK_BYTES;
    }
    return 0;
}
static void init_page(struct fake_page *page, u8 seed)
{
    for (size_t index = 0; index < sizeof(page->bytes); ++index)
        page->bytes[index] = (u8)(seed + (u8)(index % 127U));
}
static void init_bio(struct bio *bio, struct fake_page *page, uint32_t logical)
{
    memset(bio, 0, sizeof(*bio));
    bio->bi_iter.bi_size = SWAPZ_BLOCK_BYTES;
    bio->vecs[0] = (struct bio_vec) { .bv_page = page, .bv_len = SWAPZ_BLOCK_BYTES };
    bio->nvec = 1;
    bio->active = true;
    bio->logical = logical;
}
static void init_window(struct optional_window *window, struct bio *bio)
{
    memset(window, 0, sizeof(*window));
    window->count = 1;
    window->bios[0] = bio;
    window->logical[0] = bio->logical;
    window->committed_generation = 87;
    window->committed_value = 0xb5;
    memset(window->batch_bytes, 0xc3, sizeof(window->batch_bytes));
    memset(window->input_page, 0xc3, sizeof(window->input_page));
}
static void assert_unchanged(const struct optional_window *window)
{
    for (unsigned index = 0; index < window->count; ++index)
        for (unsigned byte = 0; byte < SWAPZ_BLOCK_BYTES; ++byte)
            assert(window->batch_bytes[index][byte] == 0xc3);
    assert(window->copy_calls == 0 && window->copied_bytes == 0);
    assert(window->lower_writes == 0 && window->committed_generation == 87);
    assert(window->committed_value == 0xb5);
}
static void check_fragmented_copy_and_failure_atomicity(void)
{
    struct fake_page pages[3];
    struct bio fragmented;
    u8 output[SWAPZ_BLOCK_BYTES], restore[SWAPZ_BLOCK_BYTES];
    init_page(&pages[0], 0x11); init_page(&pages[1], 0x71); init_page(&pages[2], 0x35);
    init_bio(&fragmented, &pages[0], 1);
    fragmented.nvec = 3;
    fragmented.vecs[0] = (struct bio_vec) {&pages[0], 16, 1024};
    fragmented.vecs[1] = (struct bio_vec) {&pages[1], 64, 1536};
    fragmented.vecs[2] = (struct bio_vec) {&pages[2], 32, 1536};
    assert(!swapz_copy_bio(&fragmented, output, false));
    assert(!memcmp(output, pages[0].bytes + 16, 1024));
    assert(!memcmp(output + 1024, pages[1].bytes + 64, 1536));
    assert(!memcmp(output + 2560, pages[2].bytes + 32, 1536));
    memset(restore, 0x69, sizeof(restore));
    assert(!swapz_copy_bio(&fragmented, restore, true));
    assert(!memcmp(pages[0].bytes + 16, restore, 1024));
    assert(!memcmp(pages[1].bytes + 64, restore + 1024, 1536));
    assert(!memcmp(pages[2].bytes + 32, restore + 2560, 1536));

    /* Malformed tail must be rejected before destination mutation. */
    fragmented.nvec = 2;
    fragmented.vecs[0].bv_len = 1536;
    fragmented.vecs[1].bv_len = 3000;
    memset(output, 0xaf, sizeof(output));
    assert(swapz_copy_bio(&fragmented, output, false) == -EINVAL);
    for (unsigned index = 0; index < sizeof(output); ++index)
        assert(output[index] == 0xaf); /* Kills original body mutant. */
    fragmented.vecs[1].bv_len = 1024;
    assert(swapz_copy_bio(&fragmented, output, false) == -EINVAL);
    for (unsigned index = 0; index < sizeof(output); ++index)
        assert(output[index] == 0xaf);

    /* Invalid READ output is just as failure-atomic. */
    u8 page_before[sizeof(pages[0].bytes)];
    memcpy(page_before, pages[0].bytes, sizeof(page_before));
    assert(swapz_copy_bio(&fragmented, restore, true) == -EINVAL);
    assert(!memcmp(pages[0].bytes, page_before, sizeof(page_before)));
}
static void check_reused_preparation_and_byte_identity(void)
{
    struct fake_page pages[2];
    struct bio bio;
    struct swapz_prepared_page prepared[1] = {};
    struct swapz_dm owner = { .preparation_pages = prepared, .preparation_slots_in_use = 1 };
    struct optional_window window;
    init_page(&pages[0], 0x15); init_page(&pages[1], 0x38);
    init_bio(&bio, &pages[0], 9);
    bio.nvec = 2;
    bio.vecs[0] = (struct bio_vec) {&pages[0], 16, 2048};
    bio.vecs[1] = (struct bio_vec) {&pages[1], 48, 2048};
    prepared[0].refs = 1;
    memcpy(prepared[0].raw_bytes, pages[0].bytes, SWAPZ_BLOCK_BYTES);
    bio.reference.preparation_ctx = &owner;
    bio.reference.prepared_page = &prepared[0];
    swapz_release_prepared(&bio); /* Actual production consumer release. */
    assert(bio.reference.prepared_page == NULL);
    assert(owner.preparation_slots_in_use == 0 && owner.preparation_free_mask == 1U);
    memset(prepared[0].raw_bytes, 0xec, sizeof(prepared[0].raw_bytes));
    prepared[0].refs = 1; /* A younger producer legally reuses this slot. */
    init_window(&window, &bio);
    assert(snapshot_optional_raw(&window) == 0);
    assert(window.copy_calls == 1 && window.copied_bytes == 8192);
    assert(!memcmp(window.batch_bytes[0], pages[0].bytes + 16, 2048));
    assert(!memcmp(window.batch_bytes[0] + 2048, pages[1].bytes + 48, 2048));
    assert(window.lower_writes == 0 && window.committed_generation == 87);
    for (unsigned i = 0; i < SWAPZ_BLOCK_BYTES; ++i)
        assert(prepared[0].raw_bytes[i] == 0xec);
    assert(!bio.acknowledgements);
    bio.acknowledgements = 1; bio.active = false;
    assert(snapshot_optional_raw(&window) == -ESTALE);
}
static void check_retained_producer_reference(void)
{
    struct swapz_prepared_page prepared[1] = {};
    struct fake_page page;
    struct bio bio;
    struct swapz_dm owner = { .preparation_pages = prepared, .preparation_slots_in_use = 1 };
    init_page(&page, 0x45); init_bio(&bio, &page, 3);
    bio.reference.preparation_ctx = &owner;
    bio.reference.prepared_page = &prepared[0];
    prepared[0].refs = 2; /* RAW_SELECTED: producer still writing. */
    swapz_release_prepared(&bio);
    assert(prepared[0].refs == 1 && owner.preparation_slots_in_use == 1);
    assert(owner.preparation_free_mask == 0);
    swapz_prepared_put(&owner, &prepared[0]);
    assert(prepared[0].refs == 0 && owner.preparation_slots_in_use == 0);
    assert(owner.preparation_free_mask == 1U);
}
static void check_refusal_fences_and_prefix(void)
{
    struct fake_page page;
    struct bio bio, follower;
    struct optional_window window;
    init_page(&page, 0x47); init_bio(&bio, &page, 13);
    init_bio(&follower, &page, 15);
    init_window(&window, &bio);
    bio.bi_opf = REQ_FUA;
    assert(snapshot_optional_raw(&window) == -EOPNOTSUPP);
    assert_unchanged(&window);
    bio.bi_opf = REQ_PREFLUSH;
    assert(snapshot_optional_raw(&window) == -EOPNOTSUPP);
    assert_unchanged(&window);
    bio.bi_opf = 0;
    window.count = 2; window.bios[1] = &follower; window.logical[1] = bio.logical;
    assert(snapshot_optional_raw(&window) == -EEXIST);
    assert_unchanged(&window);
    window.logical[1] = follower.logical;
    window.committed_prefix = 1;
    assert(snapshot_optional_raw(&window) == -ENOSPC);
    assert_unchanged(&window);
    window.committed_prefix = 0;
    follower.active = false;
    assert(snapshot_optional_raw(&window) == -ESTALE);
    assert_unchanged(&window);
    follower.active = true;
    follower.vecs[0].bv_len = 2000; /* Partial second record: preflight all first. */
    assert(snapshot_optional_raw(&window) == -EINVAL);
    assert_unchanged(&window);
    follower.vecs[0].bv_len = SWAPZ_BLOCK_BYTES;
    assert(snapshot_optional_raw(&window) == 0);
    assert(window.copy_calls == 2 && window.copied_bytes == 16384);
    assert(!memcmp(window.batch_bytes[0], page.bytes, SWAPZ_BLOCK_BYTES));
    assert(!memcmp(window.batch_bytes[1], page.bytes, SWAPZ_BLOCK_BYTES));
    window.submitted = true;
    assert(snapshot_optional_raw(&window) == -EALREADY);
}
static void check_late_terminal_failure(void)
{
    struct fake_page page;
    struct bio bio;
    struct optional_window window;
    init_page(&page, 0x17); init_bio(&bio, &page, 21);
    init_window(&window, &bio);
    window.terminal_error = -EILSEQ;
    assert(snapshot_optional_raw(&window) == -EILSEQ);
    assert_unchanged(&window);
    window.terminal_error = 0;
    late_failure_target = &window.terminal_error;
    assert(snapshot_optional_raw(&window) == -EILSEQ);
    assert_unchanged(&window);
    late_failure_target = NULL;
    assert(map_calls == unmap_calls);
}
static void benchmark_fragmented_recopy(void)
{
    struct fake_page pages[3];
    struct bio bio;
    u8 output[SWAPZ_BLOCK_BYTES];
    volatile u8 checksum = 0;
    const unsigned repetitions = 100000U;
    init_page(&pages[0], 0x11);
    init_page(&pages[1], 0x37);
    init_page(&pages[2], 0x63);
    init_bio(&bio, &pages[0], 31);
    bio.nvec = 3;
    bio.vecs[0] = (struct bio_vec) {&pages[0], 16, 1024};
    bio.vecs[1] = (struct bio_vec) {&pages[1], 64, 1536};
    bio.vecs[2] = (struct bio_vec) {&pages[2], 32, 1536};
    const clock_t start = clock();
    for (unsigned repetition = 0; repetition < repetitions; ++repetition) {
        assert(!swapz_copy_bio(&bio, output, false));
        checksum = (u8)(checksum ^ output[repetition % SWAPZ_BLOCK_BYTES]);
    }
    const clock_t duration = clock() - start;
    const double cpu_ns_per_copy = (double)duration * 1.0e9 /
                                   (double)CLOCKS_PER_SEC / (double)repetitions;
    printf("ROUND147_FRAGMENTED_RECOPY_CPU_NS_PER_4K=%.1f iterations=%u "
           "iterator_segments=3 checksum=%u\n",
           cpu_ns_per_copy, repetitions, (unsigned)checksum);
    fflush(stdout);
}
int main(void)
{
    const clock_t start = clock();
    benchmark_fragmented_recopy();
    check_fragmented_copy_and_failure_atomicity();
    check_reused_preparation_and_byte_identity();
    check_retained_producer_reference();
    check_refusal_fences_and_prefix();
    check_late_terminal_failure();
    assert(map_calls == unmap_calls);
    const clock_t duration = clock() - start;
    printf("ROUND147_EXACT_COPY_PREPARED_LIFETIME_REFUSAL_PASS "
           "map_calls=%u cpu_ticks=%ld retained_extra_bytes=0 "
           "scratch_reused_bytes=%u copy_bytes_per_RAW=8192\n",
           map_calls, (long)duration, SWAPZ_BLOCK_BYTES);
    return 0;
}
'''


def main() -> None:
    for compiler in ("gcc", "clang"):
        assert shutil.which(compiler), f"missing compiler: {compiler}"
    with tempfile.TemporaryDirectory(prefix="round147-raw-snapshot-") as temporary:
        work = Path(temporary)
        for compiler in ("gcc", "clang"):
            for mutant in (False, True):
                suffix = "old-copy-mutant" if mutant else "baseline"
                source = work / f"{compiler}-{suffix}.c"
                executable = work / f"{compiler}-{suffix}"
                source.write_text(compose_source(mutant), encoding="utf-8")
                command = [compiler, "-std=gnu11", "-O1", "-g", "-Wall", "-Wextra",
                           "-Wconversion", "-Wshadow", "-Werror",
                           "-fsanitize=address,undefined", "-fno-sanitize-recover=all",
                           "-fno-omit-frame-pointer", str(source), "-o", str(executable)]
                compiled = subprocess.run(command, capture_output=True, text=True, timeout=90)
                if compiled.returncode:
                    raise AssertionError(f"{compiler}/{suffix} compile:\n{compiled.stderr}")
                outcome = subprocess.run(
                    [str(executable)], capture_output=True, text=True, timeout=90,
                    env={**os.environ, "ASAN_OPTIONS": "halt_on_error=1:detect_leaks=1",
                         "UBSAN_OPTIONS": "halt_on_error=1:print_stacktrace=1"},
                )
                if mutant:
                    if outcome.returncode != -6 or "Assertion" not in outcome.stderr:
                        raise AssertionError(f"{compiler}/{suffix} expected mutation rejection: "
                                             f"{outcome.returncode}\n{outcome.stdout}\n{outcome.stderr}")
                    benchmark = next((line for line in outcome.stdout.splitlines()
                                      if "FRAGMENTED_RECOPY_CPU_NS_PER_4K" in line), "")
                    if benchmark:
                        print(f"ROUND147_{compiler.upper()}_LEGACY_{benchmark}")
                    print(f"ROUND147_{compiler.upper()}_OLD_PARTIAL_MUTATION_KILLED")
                else:
                    if outcome.returncode or "ROUND147_EXACT_COPY_PREPARED_LIFETIME_REFUSAL_PASS" not in outcome.stdout:
                        raise AssertionError(f"{compiler} failed: {outcome.returncode}\n"
                                             f"{outcome.stdout}\n{outcome.stderr}")
                    print(f"ROUND147_{compiler.upper()}_{outcome.stdout.strip()}")


if __name__ == "__main__":
    main()
