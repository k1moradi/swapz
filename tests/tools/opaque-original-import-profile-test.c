/* SPDX-License-Identifier: GPL-2.0-only */
/* Actual dormant import header, pinned original LZO and isolated host codecs. */
#define SWAPZ_ZSWAP_IMPORT_HOST_TEST
#define SWAPZ_ZSWAP_IMPORT_ORIGINAL_LZO_HOST_TEST
#include "zswap-import-codec.h"
#include <openssl/evp.h>
#include <zstd.h>
#include <stdio.h>
#include <stdlib.h>

#define BUFFER_BYTES 8192U
static unsigned assertions, accepted, refused;
static const char *scenario;

static void check(int condition, const char *invariant)
{
    ++assertions;
    if (!condition) {
        fprintf(stderr, "FIRST_ERROR scenario=%s invariant=%s\n", scenario, invariant);
        exit(EXIT_FAILURE);
    }
}

static swapz_u32 independent_crc(const swapz_u8 *bytes, swapz_u32 length)
{
    swapz_u32 crc = UINT32_MAX;
    for (swapz_u32 index = 0; index < length; ++index) {
        crc ^= bytes[index];
        for (unsigned bit = 0; bit < 8; ++bit)
            crc = (crc >> 1) ^ ((crc & 1U) ? UINT32_C(0x82f63b78) : 0U);
    }
    return ~crc;
}

static void seal(struct swapz_zswap_import_record *record,
                 struct swapz_zswap_import_read_authority *authority,
                 const swapz_u8 *payload, size_t length)
{
    check(length <= BUFFER_BYTES, "fixture_payload_bounds");
    record->compressed_length = (swapz_u32)length;
    record->compressed_crc32c = independent_crc(payload, record->compressed_length);
    check(record->compressed_crc32c == swapz_crc32c_bytes(payload,
          record->compressed_length), "actual_crc_matches_independent");
    authority->actual_lower_read_bytes = record->compressed_length;
}

static void invoke(const struct swapz_zswap_import_record *record,
                   const struct swapz_zswap_import_read_authority *authority,
                   const swapz_u8 *payload, swapz_u32 capacity,
                   const swapz_u8 *original, int expected)
{
    swapz_u8 scratch[SWAPZ_BLOCK_BYTES], output[SWAPZ_BLOCK_BYTES];
    swapz_u8 sentinel[SWAPZ_BLOCK_BYTES];
    memset(scratch, 0x3c, sizeof(scratch));
    memset(output, 0xa5, sizeof(output));
    memset(sentinel, 0xa5, sizeof(sentinel));
    const int actual = swapz_zswap_import_decode(record, authority, payload,
            capacity, scratch, sizeof(scratch), output, sizeof(output), original);
    if (actual != expected) {
        fprintf(stderr, "FIRST_ERROR scenario=%s expected=%d actual=%d\n",
                scenario, expected, actual);
        exit(EXIT_FAILURE);
    }
    check(actual == expected, "exact_status");
    if (expected == 0) {
        check(original && !memcmp(output, original, sizeof(output)), "exact_page");
        ++accepted;
    } else {
        check(!memcmp(output, sentinel, sizeof(output)), "output_unchanged");
        ++refused;
    }
}

static void init_record(struct swapz_zswap_import_record *record,
                        struct swapz_zswap_import_read_authority *authority,
                        const swapz_u8 *page)
{
    *record = (struct swapz_zswap_import_record){
        .logical_page = 1, .generation = 2, .stored_entry_identity = 3,
        .store_generation = 4, .gc_epoch = 5,
        .decoded_length = SWAPZ_BLOCK_BYTES,
        .representation = SWAPZ_ZSWAP_IMPORT_REPRESENTATION,
        .codec = SWAPZ_ZSWAP_IMPORT_LZO1X_CODEC,
        .version = SWAPZ_ZSWAP_IMPORT_LZO1X_VERSION,
        .stored_eviction = 1, .immutable_owned_copy = 1,
    };
    *authority = (struct swapz_zswap_import_read_authority){
        .logical_page = 1, .generation = 2, .stored_entry_identity = 3,
        .store_generation = 4, .gc_epoch = 5,
        .mapping_published_after_durable_write = 1,
        .foreground_write_committed_once = 1, .upper_write_ack_count = 1,
        .current_owned_ram_session = 1,
    };
    unsigned digest_length = 0;
    check(EVP_Digest(page, SWAPZ_BLOCK_BYTES, record->original_sha256,
          &digest_length, EVP_sha256(), NULL) == 1 && digest_length == 32U,
          "independent_store_digest");
}

static size_t compress_lzo(const swapz_u8 *page, size_t bytes,
                           swapz_u8 *payload, int rle)
{
    unsigned short workspace[8192];
    size_t length = BUFFER_BYTES;
    const int result = rle ? lzorle1x_1_compress_safe(page, bytes, payload, &length, workspace)
                           : lzo1x_1_compress_safe(page, bytes, payload, &length, workspace);
    check(result == LZO_E_OK && length <= BUFFER_BYTES, "pinned_encode");
    return length;
}

static void verify_lzo(const swapz_u8 *payload, size_t length, const swapz_u8 *page)
{
    swapz_u8 decoded[SWAPZ_BLOCK_BYTES];
    size_t bytes = sizeof(decoded);
    check(lzo1x_decompress_safe(payload, length, decoded, &bytes) == LZO_E_OK &&
          bytes == sizeof(decoded) && !memcmp(decoded, page, bytes), "real_decoder_witness");
}

int main(void)
{
    static_assert(SWAPZ_ZSWAP_IMPORT_ACTIVE == 0U);
    static_assert(SWAPZ_ZSWAP_IMPORT_LZO1X_VERSION == 1U);
    swapz_u8 page[SWAPZ_BLOCK_BYTES], noise[SWAPZ_BLOCK_BYTES], payload[BUFFER_BYTES];
    struct swapz_zswap_import_record record, bad;
    struct swapz_zswap_import_read_authority authority, bad_authority;
    scenario = "crc_known_vector";
    check(swapz_crc32c_bytes("123456789", 9U) == UINT32_C(0xe3069283), "crc_vector");
    memset(page, 0, sizeof(page));
    scenario = "real_rle_v1_refusal";
    init_record(&record, &authority, page);
    size_t length = compress_lzo(page, sizeof(page), payload, 1);
    check(length >= 5U && payload[0] == 17U && payload[1] == 1U, "versioned_rle_prefix");
    verify_lzo(payload, length, page);
    seal(&record, &authority, payload, length);
    invoke(&record, &authority, payload, sizeof(payload), page, -EOPNOTSUPP);
    bad = record;
    bad.compressed_crc32c ^= 1U;
    invoke(&bad, &authority, payload, sizeof(payload), page, -EBADMSG);
    bad_authority = authority;
    ++bad_authority.generation;
    invoke(&record, &bad_authority, payload, sizeof(payload), page, -ESTALE);
    scenario = "unversioned_v0_and_prefixed_v0";
    length = compress_lzo(page, sizeof(page), payload, 0);
    check(payload[0] != 17U, "original_unversioned_prefix");
    seal(&record, &authority, payload, length);
    invoke(&record, &authority, payload, sizeof(payload), page, 0);
    memmove(payload + 2, payload, length);
    payload[0] = 17U;
    payload[1] = 0U;
    length += 2;
    verify_lzo(payload, length, page);
    seal(&record, &authority, payload, length);
    invoke(&record, &authority, payload, sizeof(payload), page, -EOPNOTSUPP);
    payload[1] = 255U;
    seal(&record, &authority, payload, length);
    invoke(&record, &authority, payload, sizeof(payload), page, -EOPNOTSUPP);
    scenario = "real_boundary";
    uint32_t state = UINT32_C(0xdeadbeef);
    for (size_t index = 0; index < sizeof(noise); ++index) {
        state ^= state << 13; state ^= state >> 17; state ^= state << 5;
        noise[index] = (swapz_u8)state;
    }
    for (unsigned boundary = 0; boundary < 2U; ++boundary) {
        const size_t tail = 83U + boundary;
        memcpy(page, noise, 3300U);
        memset(page + 3300U, 0, sizeof(page) - 3300U);
        memcpy(page + sizeof(page) - tail, noise + sizeof(page) - tail, tail);
        init_record(&record, &authority, page);
        length = compress_lzo(page, sizeof(page), payload, 0);
        check(length == SWAPZ_MAX_COMPRESSED + boundary, "genuine_boundary_length");
        verify_lzo(payload, length, page);
        seal(&record, &authority, payload, length);
        invoke(&record, &authority, payload, sizeof(payload), page, boundary ? -EMSGSIZE : 0);
    }
    scenario = "original_v0_integrity";
    for (size_t index = 0; index < sizeof(page); ++index)
        page[index] = (swapz_u8)(index % 97U);
    init_record(&record, &authority, page);
    length = compress_lzo(page, sizeof(page), payload, 0);
    seal(&record, &authority, payload, length);
    invoke(&record, &authority, payload, sizeof(payload), page, 0);
#define BAD_RECORD(member, value, error) do { \
    bad = record; bad.member = (value); \
    invoke(&bad, &authority, payload, sizeof(payload), page, (error)); \
} while (0)
#define BAD_AUTHORITY(member, value, error) do { \
    bad_authority = authority; bad_authority.member = (value); \
    invoke(&record, &bad_authority, payload, sizeof(payload), page, (error)); \
} while (0)
    BAD_RECORD(representation, 0U, -EOPNOTSUPP);
    BAD_RECORD(codec, 255U, -EOPNOTSUPP);
    BAD_RECORD(version, 0U, -EOPNOTSUPP);
    BAD_RECORD(version, 2U, -EOPNOTSUPP);
    BAD_RECORD(dictionary_id, 1U, -EOPNOTSUPP);
    BAD_RECORD(stored_eviction, 0U, -EOPNOTSUPP);
    BAD_RECORD(immutable_owned_copy, 0U, -EOPNOTSUPP);
    BAD_RECORD(compressed_length, 0U, -EMSGSIZE);
    BAD_RECORD(compressed_length, 4096U, -EMSGSIZE);
    BAD_RECORD(decoded_length, 4095U, -EMSGSIZE);
    BAD_AUTHORITY(logical_page, 0U, -ESTALE);
    BAD_AUTHORITY(generation, 3U, -ESTALE);
    BAD_AUTHORITY(stored_entry_identity, 4U, -ESTALE);
    BAD_AUTHORITY(store_generation, 5U, -ESTALE);
    BAD_AUTHORITY(gc_epoch, 6U, -ESTALE);
    BAD_AUTHORITY(mapping_published_after_durable_write, 0U, -ESTALE);
    BAD_AUTHORITY(foreground_write_committed_once, 0U, -ESTALE);
    BAD_AUTHORITY(upper_write_ack_count, 2U, -ESTALE);
    BAD_AUTHORITY(current_owned_ram_session, 0U, -ESTALE);
    BAD_AUTHORITY(teardown_started, 1U, -ESTALE);
    BAD_AUTHORITY(upper_read_ack_count, 1U, -ESTALE);
    BAD_AUTHORITY(actual_lower_read_bytes, record.compressed_length - 1U, -EIO);
    BAD_AUTHORITY(lower_read_error, -ENOSPC, -EIO);
    BAD_RECORD(compressed_crc32c, record.compressed_crc32c ^ 1U, -EBADMSG);
    bad = record;
    bad.original_sha256[0] ^= 1U;
    invoke(&bad, &authority, payload, sizeof(payload), page, -EBADMSG);
    memcpy(noise, page, sizeof(page)); noise[0] ^= 1U;
    invoke(&record, &authority, payload, sizeof(payload), noise, -EBADMSG);
    invoke(&record, &authority, payload, record.compressed_length - 1U, page, -EMSGSIZE);
    scenario = "trailing_truncated_short_output";
    payload[length] = 0U;
    seal(&record, &authority, payload, length + 1U);
    size_t decoded_length = sizeof(noise);
    check(lzo1x_decompress_safe(payload, length + 1U, noise, &decoded_length) ==
          LZO_E_INPUT_NOT_CONSUMED, "pinned_full_consumption");
    invoke(&record, &authority, payload, sizeof(payload), page, -EBADMSG);
    seal(&record, &authority, payload, length - 1U);
    invoke(&record, &authority, payload, sizeof(payload), page, -EBADMSG);
    length = compress_lzo(page, sizeof(page) - 1U, payload, 0);
    seal(&record, &authority, payload, length);
    invoke(&record, &authority, payload, sizeof(payload), page, -EBADMSG);
    scenario = "raw_lz4_and_wrong_namespace";
    const int lz4_length = LZ4_compress_default((const char *)page, (char *)payload,
                                               (int)sizeof(page), (int)sizeof(payload));
    check(lz4_length > 0, "lz4_encode");
    record.codec = SWAPZ_ZSWAP_IMPORT_LZ4_CODEC;
    record.version = SWAPZ_ZSWAP_IMPORT_VERSION;
    seal(&record, &authority, payload, (size_t)lz4_length);
    invoke(&record, &authority, payload, sizeof(payload), page, 0);
    scenario = "direct_zstd_tag_two_not_import_lzo";
    length = ZSTD_compress(payload, sizeof(payload), page, sizeof(page), 3);
    check(!ZSTD_isError(length) && ZSTD_decompress(noise, sizeof(noise), payload, length) ==
          sizeof(page) && !memcmp(page, noise, sizeof(page)), "genuine_zstd_witness");
    record.codec = SWAPZ_ZSWAP_IMPORT_LZO1X_CODEC;
    record.version = SWAPZ_ZSWAP_IMPORT_LZO1X_VERSION;
    seal(&record, &authority, payload, length);
    bad = record; bad.representation = 0U;
    invoke(&bad, &authority, payload, sizeof(payload), page, -EOPNOTSUPP);
    invoke(&record, &authority, payload, sizeof(payload), page, -EBADMSG);
    printf("{\"status\":\"PASS_OFFLINE\",\"assertions\":%u,\"accepted\":%u,\"refused\":%u,\"boundary_lengths\":[3568,3569],\"lz4\":\"%s\",\"zstd\":\"%s\"}\n",
           assertions, accepted, refused, LZ4_versionString(), ZSTD_versionString());
    return EXIT_SUCCESS;
}
