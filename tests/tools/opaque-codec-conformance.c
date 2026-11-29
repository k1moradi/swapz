/* SPDX-License-Identifier: GPL-2.0-only */
/* Host library conformance only. No kernel interfaces or device I/O. */
#include <lz4.h>
#include <zstd.h>
#include <openssl/evp.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define PAGE_BYTES 4096u
#define MAX_COMPRESSED 3568u
#define BUFFER_BYTES 8192u
#define DIGEST_BYTES 32u
#define SENTINEL 0xa5u
/* Host-only profile tags; not product or kernel enum values. */
enum codec { HOST_LZ4 = 101, HOST_ZSTD = 102 };
enum verdict { OK, METADATA, SIZE, CRC, DECODE, DIGEST, RECEIPT };
struct profile { unsigned codec, version, framing, dictionary, lease; };
struct identity { unsigned boot, target, table, type, slot, incarnation, store, map, epoch; };
struct record {
    struct profile profile;
    struct identity identity;
    size_t length, logical_length;
    uint32_t crc;
    unsigned char digest[DIGEST_BYTES];
    unsigned char payload[BUFFER_BYTES];
};
struct owner { int source, typed, map, ack; };
static unsigned long assertions, accepted, size_refused, mutations, codec_valid_changes;
static unsigned long mutation_crc_refused, mutation_decode_refused, mutation_digest_refused;
static unsigned long truncations, negative_cases, transitions;
static const char *scenario;
static const struct identity expected = {1, 2, 3, 4, 5, 6, 7, 8, 9};
static const struct profile profiles[] = {{HOST_LZ4,1,1,0,11},{HOST_ZSTD,1,2,0,12}};

static void check(int condition, const char *invariant)
{
    ++assertions;
    if (!condition) {
        fprintf(stderr, "FIRST_ERROR scenario=%s invariant=%s\n", scenario, invariant);
        exit(EXIT_FAILURE);
    }
}
static uint32_t crc32c(const unsigned char *data, size_t length)
{
    uint32_t crc = UINT32_MAX;
    for (size_t i = 0; i < length; ++i) {
        crc ^= data[i];
        for (unsigned bit = 0; bit < 8; ++bit)
            crc = (crc >> 1) ^ ((crc & 1u) ? UINT32_C(0x82f63b78) : 0u);
    }
    return ~crc;
}
static void sha256(const unsigned char *page, unsigned char *digest)
{
    unsigned length = 0;
    check(EVP_Digest(page, PAGE_BYTES, digest, &length, EVP_sha256(), NULL) == 1 &&
          length == DIGEST_BYTES, "sha256");
}
static int same_profile(struct profile a, struct profile b)
{
    return a.codec == b.codec && a.version == b.version && a.framing == b.framing &&
           a.dictionary == b.dictionary && a.lease == b.lease;
}
static int same_identity(struct identity a, struct identity b)
{
    return a.boot == b.boot && a.target == b.target && a.table == b.table &&
           a.type == b.type && a.slot == b.slot && a.incarnation == b.incarnation &&
           a.store == b.store && a.map == b.map && a.epoch == b.epoch;
}
static enum verdict metadata(const struct record *r, struct profile lease)
{
    if (!same_identity(r->identity, expected) || !same_profile(r->profile, lease) ||
        (!same_profile(lease, profiles[0]) && !same_profile(lease, profiles[1]))) return METADATA;
    if (r->length == 0 || r->length > MAX_COMPRESSED || r->logical_length != PAGE_BYTES) return SIZE;
    return OK;
}
static enum verdict restore(const struct record *r, struct profile lease, unsigned char *output)
{
    unsigned char scratch[PAGE_BYTES], digest[DIGEST_BYTES];
    enum verdict status = metadata(r, lease);
    if (status != OK) return status;
    if (crc32c(r->payload, r->length) != r->crc) return CRC;
    if (lease.codec == HOST_LZ4) {
        if (LZ4_decompress_safe((const char *)r->payload, (char *)scratch,
                               (int)r->length, (int)PAGE_BYTES) != (int)PAGE_BYTES) return DECODE;
    } else {
        /* Exactly one standard, dictionary-free frame; no skippable or concatenated frames. */
        static const unsigned char magic[] = {0x28, 0xb5, 0x2f, 0xfd};
        if (r->length < sizeof(magic) || memcmp(r->payload, magic, sizeof(magic)) ||
            ZSTD_getDictID_fromFrame(r->payload, r->length) != 0 ||
            ZSTD_findFrameCompressedSize(r->payload, r->length) != r->length ||
            ZSTD_decompress(scratch, sizeof(scratch), r->payload, r->length) != PAGE_BYTES) return DECODE;
    }
    sha256(scratch, digest);
    if (memcmp(digest, r->digest, sizeof(digest))) return DIGEST;
    memcpy(output, scratch, sizeof(scratch));
    return OK;
}
/* A typed error is terminal; ordinary routing is only available for non-typed records. */
static enum verdict route_read(int typed, const struct record *r, struct profile lease,
                               unsigned char *output, unsigned *ordinary_calls)
{
    if (typed) return restore(r, lease, output);
    ++*ordinary_calls;
    return METADATA;
}
static void negative(const struct record *r, struct profile lease, enum verdict wanted)
{
    unsigned char output[PAGE_BYTES], untouched[PAGE_BYTES];
    unsigned ordinary_calls = 0;
    memset(output, SENTINEL, sizeof(output));
    memset(untouched, SENTINEL, sizeof(untouched));
    check(route_read(1, r, lease, output, &ordinary_calls) == wanted, "exact_refusal");
    check(!ordinary_calls && !memcmp(output, untouched, sizeof(output)), "no_fallback_or_partial_output");
    ++negative_cases;
}
static enum verdict publish(struct owner *owner, int full, int ordered, int certain, int atomic)
{
    if (!owner->source || owner->typed || owner->map || owner->ack ||
        !full || !ordered || !certain || !atomic) return RECEIPT;
    /* Model-only linearization point, not native locking or concurrent execution. */
    *owner = (struct owner){0,1,1,1};
    return OK;
}
static void ownership(void)
{
    scenario = "ownership";
    for (unsigned mask = 0; mask < 16; ++mask) {
        struct owner owner = {1,0,0,0};
        enum verdict status = publish(&owner, !!(mask & 1u), !!(mask & 2u),
                                      !!(mask & 4u), !!(mask & 8u));
        if (mask == 15) {
            check(status == OK && !owner.source && owner.typed && owner.map && owner.ack == 1, "single_commit");
            check(publish(&owner, 1, 1, 1, 1) == RECEIPT && owner.ack == 1, "duplicate_commit");
        } else check(status == RECEIPT && owner.source && !owner.typed && !owner.map && !owner.ack, "retain_source");
        ++transitions;
    }
}
static uint32_t random_word(uint32_t *state)
{
    *state ^= *state << 13; *state ^= *state >> 17; *state ^= *state << 5;
    return *state;
}
static void fill(unsigned char *page, unsigned pattern)
{
    uint32_t state = UINT32_C(0x12345678) + pattern;
    for (size_t i = 0; i < PAGE_BYTES; ++i) {
        unsigned char noise = (unsigned char)random_word(&state);
        page[i] = pattern == 0 ? 0 : pattern == 1 ? (unsigned char)(i % 97u) :
                  pattern == 2 && i >= PAGE_BYTES / 2u ? (unsigned char)(i % 17u) : noise;
    }
}
static struct record encode(const unsigned char *page, struct profile profile)
{
    struct record r = {.profile=profile, .identity=expected, .logical_length=PAGE_BYTES};
    sha256(page, r.digest); /* independent original plaintext oracle, before compression */
    if (profile.codec == HOST_LZ4) {
        int length = LZ4_compress_default((const char *)page, (char *)r.payload,
                                          (int)PAGE_BYTES, (int)sizeof(r.payload));
        check(length > 0, "lz4_encode"); r.length = (size_t)length;
    } else {
        r.length = ZSTD_compress(r.payload, sizeof(r.payload), page, PAGE_BYTES, 3);
        check(!ZSTD_isError(r.length), "zstd_encode");
    }
    check(r.length <= sizeof(r.payload), "encoded_bound");
    r.crc = crc32c(r.payload, r.length);
    return r;
}
static void adversarial(const struct record *r, const unsigned char *page)
{
    struct record bad = *r;
    unsigned char output[PAGE_BYTES], untouched[PAGE_BYTES];
    memset(untouched, SENTINEL, sizeof(untouched));
    scenario = "metadata";
    const size_t lengths[] = {0, MAX_COMPRESSED, MAX_COMPRESSED+1u, 4095, 4096, 4097};
    for (size_t i = 0; i < sizeof(lengths)/sizeof(lengths[0]); ++i) {
        bad = *r; bad.length = lengths[i];
        if (bad.length == MAX_COMPRESSED) check(metadata(&bad, r->profile) == OK, "inclusive_cap_metadata_only");
        else negative(&bad, r->profile, SIZE);
    }
    bad = *r; bad.logical_length = 4095; negative(&bad, r->profile, SIZE);
    bad.logical_length = 4097; negative(&bad, r->profile, SIZE);
    bad = *r; bad.profile.codec = 999; negative(&bad, bad.profile, METADATA);
    bad = *r; ++bad.profile.version; negative(&bad, r->profile, METADATA);
    bad = *r; ++bad.profile.framing; negative(&bad, r->profile, METADATA);
    bad = *r; ++bad.profile.dictionary; negative(&bad, r->profile, METADATA);
    bad = *r; ++bad.profile.lease; negative(&bad, r->profile, METADATA);
    bad = *r; ++bad.identity.boot; negative(&bad, r->profile, METADATA);
    bad = *r; ++bad.identity.target; negative(&bad, r->profile, METADATA);
    bad = *r; ++bad.identity.table; negative(&bad, r->profile, METADATA);
    bad = *r; ++bad.identity.type; negative(&bad, r->profile, METADATA);
    bad = *r; ++bad.identity.slot; negative(&bad, r->profile, METADATA);
    bad = *r; ++bad.identity.incarnation; negative(&bad, r->profile, METADATA);
    bad = *r; ++bad.identity.store; negative(&bad, r->profile, METADATA);
    bad = *r; ++bad.identity.map; negative(&bad, r->profile, METADATA);
    bad = *r; ++bad.identity.epoch; negative(&bad, r->profile, METADATA);
    const struct profile wrong = profiles[r->profile.codec == HOST_LZ4 ? 1 : 0];
    negative(r, wrong, METADATA);
    bad = *r; bad.profile = wrong; negative(&bad, wrong, DECODE);
    bad = *r; bad.digest[0] ^= 1; negative(&bad, r->profile, DIGEST);
    scenario = "truncation";
    for (size_t length = 1; length < r->length; ++length) {
        bad = *r; bad.length = length; bad.crc = crc32c(bad.payload, length);
        memset(output, SENTINEL, sizeof(output));
        enum verdict status = restore(&bad, r->profile, output);
        check(status != OK && !memcmp(output, untouched, sizeof(output)), "truncated_refusal");
        ++truncations;
    }
    bad = *r; bad.payload[bad.length++] = 0; bad.crc = crc32c(bad.payload, bad.length);
    negative(&bad, r->profile, DECODE);
    scenario = "single_bit_corruption";
    for (size_t i = 0; i < r->length; ++i) for (unsigned bit = 0; bit < 8; ++bit) {
        bad = *r; bad.payload[i] ^= (unsigned char)(1u << bit);
        memset(output, SENTINEL, sizeof(output));
        check(restore(&bad, r->profile, output) == CRC && !memcmp(output, untouched, sizeof(output)), "original_crc_refusal");
        ++mutation_crc_refused;
        /* Re-seal compressed CRC only; independent store-time SHA remains untouched. */
        bad.crc = crc32c(bad.payload, bad.length);
        enum verdict status = restore(&bad, r->profile, output);
        if (status == OK) {
            check(!memcmp(output, page, PAGE_BYTES), "accepted_mutation_exact_original");
            ++codec_valid_changes;
        } else {
            check((status == DECODE || status == DIGEST) && !memcmp(output, untouched, sizeof(output)), "mutation_no_partial_output");
            if (status == DECODE) ++mutation_decode_refused; else ++mutation_digest_refused;
        }
        ++mutations;
    }
}
int main(void)
{
    scenario = "known_integrity_vectors";
    static const unsigned char vector[] = "123456789";
    check(crc32c(vector, sizeof(vector)-1u) == UINT32_C(0xe3069283), "crc32c_vector");
    unsigned char page[PAGE_BYTES], output[PAGE_BYTES], digest[DIGEST_BYTES];
    memset(page, 0, sizeof(page)); sha256(page, digest);
    static const unsigned char zero_sha[DIGEST_BYTES] = {0xad,0x7f,0xac,0xb2,0x58,0x6f,0xc6,0xe9,0x66,0xc0,0x04,0xd7,0xd1,0xd1,0x6b,0x02,0x4f,0x58,0x05,0xff,0x7c,0xb4,0x7c,0x7a,0x85,0xda,0xbd,0x8b,0x48,0x89,0x2c,0xa7};
    check(!memcmp(digest, zero_sha, DIGEST_BYTES), "sha256_zero_page_vector");
    ownership();
    size_t sizes[4][2];
    for (unsigned pattern = 0; pattern < 4; ++pattern) {
        fill(page, pattern);
        struct record records[2];
        for (unsigned c = 0; c < 2; ++c) {
            scenario = "encode"; records[c] = encode(page, profiles[c]); sizes[pattern][c] = records[c].length;
        }
        for (unsigned c = 0; c < 2; ++c) {
            scenario = "mixed_records_transport";
            const struct record *r = &records[c];
            if (r->length > MAX_COMPRESSED) { negative(r, profiles[c], SIZE); ++size_refused; continue; }
            struct record moved = *r;
            memset(moved.payload, 0, sizeof(moved.payload));
            memcpy(moved.payload, r->payload, r->length);
            check(!memcmp(moved.payload, r->payload, r->length), "unchanged_payload");
            for (size_t i = r->length; i < PAGE_BYTES; ++i) check(moved.payload[i] == 0, "zero_padding");
            unsigned ordinary_calls = 0;
            check(route_read(1, &moved, profiles[c], output, &ordinary_calls) == OK &&
                  !ordinary_calls && !memcmp(output, page, PAGE_BYTES), "verified_page");
            ++accepted; adversarial(&moved, page);
        }
    }
    printf("{\"status\":\"PASS_HOST_ONLY\",\"lz4\":\"%s\",\"zstd\":\"%s\",\"assertions\":%lu,\"accepted\":%lu,\"size_refused\":%lu,\"negative_cases\":%lu,\"truncations\":%lu,\"mutations\":%lu,\"crc_refused\":%lu,\"decode_refused\":%lu,\"digest_refused\":%lu,\"exact_original_after_reseal\":%lu,\"ownership_transitions\":%lu,\"lengths\":[", LZ4_versionString(), ZSTD_versionString(), assertions, accepted, size_refused, negative_cases, truncations, mutations, mutation_crc_refused, mutation_decode_refused, mutation_digest_refused, codec_valid_changes, transitions);
    for (unsigned i = 0; i < 4; ++i) printf("%s[%zu,%zu]", i ? "," : "", sizes[i][0], sizes[i][1]);
    puts("]}");
    return EXIT_SUCCESS;
}
