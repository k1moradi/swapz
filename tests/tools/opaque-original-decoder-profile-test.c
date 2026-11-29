/* SPDX-License-Identifier: GPL-2.0-only */
/* Actual dormant decoders, exact original Linux LZO, host-only leases. */
#include "zswap-original-decode.h"
#include <openssl/evp.h>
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

struct fixture {
    struct swapz_zswap_import_record import;
    struct swapz_zswap_import_read_authority authority;
    struct swapz_original_decode_record original;
};

static void initialize(struct fixture *fixture, const swapz_u8 *page, swapz_u8 codec)
{
    *fixture = (struct fixture){
        .import = { .logical_page = 1, .generation = 2, .stored_entry_identity = 3,
            .store_generation = 4, .gc_epoch = 5, .decoded_length = SWAPZ_BLOCK_BYTES,
            .representation = SWAPZ_ZSWAP_IMPORT_REPRESENTATION, .codec = codec,
            .version = SWAPZ_ZSWAP_IMPORT_VERSION, .stored_eviction = 1,
            .immutable_owned_copy = 1 },
        .authority = { .logical_page = 1, .generation = 2, .stored_entry_identity = 3,
            .store_generation = 4, .gc_epoch = 5, .mapping_published_after_durable_write = 1,
            .foreground_write_committed_once = 1, .upper_write_ack_count = 1,
            .current_owned_ram_session = 1 },
        .original = { .representation = SWAPZ_ZSWAP_IMPORT_REPRESENTATION,
            .codec = codec, .version = SWAPZ_ZSWAP_IMPORT_VERSION,
            .decoded_length = SWAPZ_BLOCK_BYTES },
    };
    unsigned digest_length = 0;
    check(EVP_Digest(page, SWAPZ_BLOCK_BYTES, fixture->import.original_sha256,
          &digest_length, EVP_sha256(), NULL) == 1 && digest_length == 32U,
          "independent_store_digest");
    memcpy(fixture->original.original_sha256, fixture->import.original_sha256, 32U);
}

static void seal(struct fixture *fixture, const swapz_u8 *payload, size_t length)
{
    check(length <= BUFFER_BYTES, "fixture_payload_bounds");
    fixture->import.compressed_length = (swapz_u32)length;
    fixture->import.compressed_crc32c = independent_crc(payload, (swapz_u32)length);
    check(fixture->import.compressed_crc32c == swapz_crc32c_bytes(payload, (swapz_u32)length),
          "actual_crc_matches_independent");
    fixture->authority.actual_lower_read_bytes = (swapz_u32)length;
    fixture->original.compressed_length = (swapz_u32)length;
    fixture->original.compressed_crc32c = fixture->import.compressed_crc32c;
}

/* The two APIs intentionally differ for short output and some metadata errors. */
static void verify_result(int actual, int expected, const char *path,
                          const swapz_u8 *output, const swapz_u8 *page)
{
    if (actual != expected) {
        fprintf(stderr, "FIRST_ERROR scenario=%s path=%s expected=%d actual=%d\n",
                scenario, path, expected, actual);
        exit(EXIT_FAILURE);
    }
    check(actual == expected, "exact_status");
    if (expected == 0) {
        check(memcmp(output, page, SWAPZ_BLOCK_BYTES) == 0, "exact_page");
        ++accepted;
    } else {
        swapz_u8 sentinel[SWAPZ_BLOCK_BYTES];
        memset(sentinel, 0xa5, sizeof(sentinel));
        check(memcmp(output, sentinel, sizeof(sentinel)) == 0, "output_unchanged");
        ++refused;
    }
}

static void invoke(const struct fixture *fixture,
                   const struct swapz_zswap_import_decoder_lease *lease,
                   const swapz_u8 *payload, swapz_u32 capacity, const swapz_u8 *page,
                   int import_status, int owner_status, int narrow_status, int wide_status)
{
    swapz_u8 scratch[SWAPZ_BLOCK_BYTES], output[SWAPZ_BLOCK_BYTES];
    memset(output, 0xa5, sizeof(output));
    int result = swapz_zswap_import_decode(&fixture->import, &fixture->authority,
        payload, capacity, scratch, sizeof(scratch), output, sizeof(output), page);
    verify_result(result, import_status, "import", output, page);
    memset(output, 0xa5, sizeof(output));
    result = swapz_zswap_import_decoder_owner_decode(lease, &fixture->import,
        &fixture->authority, payload, capacity, scratch, sizeof(scratch), output, sizeof(output), page);
    verify_result(result, owner_status, "owner_import", output, page);
    const swapz_u32 ceilings[] = {SWAPZ_ORIGINAL_DECODE_M3568, SWAPZ_ORIGINAL_DECODE_M4095};
    const int expected[] = {narrow_status, wide_status};
    for (unsigned index = 0; index < 2U; ++index) {
        memset(output, 0xa5, sizeof(output));
        result = swapz_original_decode(lease, &fixture->original, ceilings[index],
            payload, capacity, scratch, sizeof(scratch), output, sizeof(output));
        verify_result(result, expected[index], index ? "original_M4095" : "original_M3568", output, page);
    }
}

static size_t compress_lzo(const swapz_u8 *page, size_t bytes, swapz_u8 *payload, int rle)
{
    unsigned short workspace[8192];
    size_t length = BUFFER_BYTES;
    int result = rle ? lzorle1x_1_compress_safe(page, bytes, payload, &length, workspace)
                     : lzo1x_1_compress_safe(page, bytes, payload, &length, workspace);
    check(result == LZO_E_OK && length <= BUFFER_BYTES, "pinned_encode");
    return length;
}

static void verify_lzo(const swapz_u8 *payload, size_t length, const swapz_u8 *page)
{
    swapz_u8 decoded[SWAPZ_BLOCK_BYTES];
    size_t bytes = sizeof(decoded);
    check(lzo1x_decompress_safe(payload, length, decoded, &bytes) == LZO_E_OK &&
          bytes == sizeof(decoded) && memcmp(decoded, page, bytes) == 0, "real_decoder_witness");
}

int main(void)
{
    static_assert(SWAPZ_ZSWAP_IMPORT_ACTIVE == 0U);
    static_assert(SWAPZ_ZSWAP_IMPORT_LZO1X_VERSION == 1U);
    struct swapz_zswap_import_decoder_owner lzo_owner, lz4_owner;
    struct swapz_zswap_import_decoder_lease lzo_lease = {0}, lz4_lease = {0}, empty_lease = {0};
    swapz_u8 page[SWAPZ_BLOCK_BYTES], noise[SWAPZ_BLOCK_BYTES], payload[BUFFER_BYTES];
    struct fixture fixture, bad;
    scenario = "owner_and_crc_setup";
    check(swapz_crc32c_bytes("123456789", 9U) == UINT32_C(0xe3069283), "crc_vector");
    check(swapz_zswap_import_decoder_owner_init(&lzo_owner, SWAPZ_ZSWAP_IMPORT_LZO1X_CODEC, 1U) == 0, "lzo_owner_init");
    check(swapz_zswap_import_decoder_owner_init(&lz4_owner, SWAPZ_ZSWAP_IMPORT_LZ4_CODEC, 1U) == 0, "lz4_owner_init");
    check(swapz_zswap_import_decoder_owner_get(&lzo_owner, &lzo_lease) == 0, "lzo_lease");
    check(swapz_zswap_import_decoder_owner_get(&lz4_owner, &lz4_lease) == 0, "lz4_lease");
    memset(page, 0, sizeof(page));
    initialize(&fixture, page, SWAPZ_ZSWAP_IMPORT_LZO1X_CODEC);
    scenario = "real_rle_v1_both_paths";
    size_t length = compress_lzo(page, sizeof(page), payload, 1);
    check(length >= 5U && payload[0] == 17U && payload[1] == 1U, "real_rle_prefix");
    verify_lzo(payload, length, page);
    seal(&fixture, payload, length);
    invoke(&fixture, &lzo_lease, payload, sizeof(payload), page, -EOPNOTSUPP, -EOPNOTSUPP, -EOPNOTSUPP, -EOPNOTSUPP);
    scenario = "prefix_error_precedence";
    bad = fixture;
    bad.import.compressed_crc32c ^= 1U; bad.original.compressed_crc32c ^= 1U;
    invoke(&bad, &lzo_lease, payload, sizeof(payload), page, -EBADMSG, -EBADMSG, -EBADMSG, -EBADMSG);
    bad = fixture; ++bad.authority.generation;
    invoke(&bad, &lz4_lease, payload, sizeof(payload), page, -ESTALE, -EOPNOTSUPP, -ESTALE, -ESTALE);
    invoke(&fixture, &empty_lease, payload, sizeof(payload), page, -EOPNOTSUPP, -EINVAL, -ESTALE, -ESTALE);
    invoke(&fixture, &lzo_lease, payload, (swapz_u32)length - 1U, page, -EMSGSIZE, -EMSGSIZE, -EMSGSIZE, -EMSGSIZE);
    scenario = "unversioned_v0";
    length = compress_lzo(page, sizeof(page), payload, 0);
    check(payload[0] != 17U, "unversioned_prefix");
    seal(&fixture, payload, length);
    invoke(&fixture, &lzo_lease, payload, sizeof(payload), page, 0, 0, 0, 0);
    scenario = "explicit_v0_and_unknown_prefix";
    memmove(payload + 2, payload, length); payload[0] = 17U; payload[1] = 0U; length += 2U;
    verify_lzo(payload, length, page);
    seal(&fixture, payload, length);
    invoke(&fixture, &lzo_lease, payload, sizeof(payload), page, -EOPNOTSUPP, -EOPNOTSUPP, -EOPNOTSUPP, -EOPNOTSUPP);
    payload[1] = 255U; seal(&fixture, payload, length);
    invoke(&fixture, &lzo_lease, payload, sizeof(payload), page, -EOPNOTSUPP, -EOPNOTSUPP, -EOPNOTSUPP, -EOPNOTSUPP);
    scenario = "real_3568_3569_both_ceilings";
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
        initialize(&fixture, page, SWAPZ_ZSWAP_IMPORT_LZO1X_CODEC);
        length = compress_lzo(page, sizeof(page), payload, 0);
        check(length == SWAPZ_MAX_COMPRESSED + boundary, "genuine_boundary_length");
        verify_lzo(payload, length, page); seal(&fixture, payload, length);
        const int narrow = boundary ? -EMSGSIZE : 0;
        invoke(&fixture, &lzo_lease, payload, sizeof(payload), page, narrow, narrow, narrow, 0);
    }
    scenario = "integrity_and_profile";
    for (size_t index = 0; index < sizeof(page); ++index) page[index] = (swapz_u8)(index % 97U);
    initialize(&fixture, page, SWAPZ_ZSWAP_IMPORT_LZO1X_CODEC);
    length = compress_lzo(page, sizeof(page), payload, 0); seal(&fixture, payload, length);
    invoke(&fixture, &lzo_lease, payload, sizeof(payload), page, 0, 0, 0, 0);
    bad = fixture; bad.import.original_sha256[0] ^= 1U; bad.original.original_sha256[0] ^= 1U;
    invoke(&bad, &lzo_lease, payload, sizeof(payload), page, -EBADMSG, -EBADMSG, -EBADMSG, -EBADMSG);
    bad = fixture; bad.import.version = 2U; bad.original.version = 2U;
    invoke(&bad, &lzo_lease, payload, sizeof(payload), page, -EOPNOTSUPP, -EOPNOTSUPP, -EOPNOTSUPP, -EOPNOTSUPP);
    bad = fixture; bad.import.dictionary_id = 1U; bad.original.dictionary_id = 1U;
    invoke(&bad, &lzo_lease, payload, sizeof(payload), page, -EOPNOTSUPP, -EOPNOTSUPP, -EOPNOTSUPP, -EOPNOTSUPP);
    bad = fixture; bad.import.representation = 0U; bad.original.representation = 0U;
    invoke(&bad, &lzo_lease, payload, sizeof(payload), page, -EOPNOTSUPP, -EOPNOTSUPP, -EOPNOTSUPP, -EOPNOTSUPP);
    bad = fixture; bad.import.compressed_length = 0U; bad.original.compressed_length = 0U;
    invoke(&bad, &lzo_lease, payload, sizeof(payload), page, -EMSGSIZE, -EMSGSIZE, -EMSGSIZE, -EMSGSIZE);
    bad.import.compressed_length = 4096U; bad.original.compressed_length = 4096U;
    invoke(&bad, &lzo_lease, payload, sizeof(payload), page, -EMSGSIZE, -EMSGSIZE, -EMSGSIZE, -EMSGSIZE);
    scenario = "trailing_truncated_short_output";
    payload[length] = 0U; seal(&fixture, payload, length + 1U);
    size_t decoded_length = sizeof(noise);
    check(lzo1x_decompress_safe(payload, length + 1U, noise, &decoded_length) == LZO_E_INPUT_NOT_CONSUMED, "full_consumption");
    invoke(&fixture, &lzo_lease, payload, sizeof(payload), page, -EBADMSG, -EBADMSG, -EBADMSG, -EBADMSG);
    seal(&fixture, payload, length - 1U);
    invoke(&fixture, &lzo_lease, payload, sizeof(payload), page, -EBADMSG, -EBADMSG, -EBADMSG, -EBADMSG);
    length = compress_lzo(page, sizeof(page) - 1U, payload, 0); seal(&fixture, payload, length);
    invoke(&fixture, &lzo_lease, payload, sizeof(payload), page, -EBADMSG, -EBADMSG, -EMSGSIZE, -EMSGSIZE);
    scenario = "short_unversioned_eof";
    payload[0] = 17U; payload[1] = 0U; payload[2] = 0U; seal(&fixture, payload, 3U);
    invoke(&fixture, &lzo_lease, payload, sizeof(payload), page, -EBADMSG, -EBADMSG, -EMSGSIZE, -EMSGSIZE);
    scenario = "raw_lz4_unchanged";
    initialize(&fixture, page, SWAPZ_ZSWAP_IMPORT_LZ4_CODEC);
    int lz4_length = LZ4_compress_default((const char *)page, (char *)payload, (int)sizeof(page), (int)sizeof(payload));
    check(lz4_length > 0, "lz4_encode"); seal(&fixture, payload, (size_t)lz4_length);
    invoke(&fixture, &lz4_lease, payload, sizeof(payload), page, 0, 0, 0, 0);
    invoke(&fixture, &lzo_lease, payload, sizeof(payload), page, 0, -EOPNOTSUPP, -ESTALE, -ESTALE);
    bad = fixture; bad.import.compressed_crc32c ^= 1U; bad.original.compressed_crc32c ^= 1U;
    invoke(&bad, &lz4_lease, payload, sizeof(payload), page, -EBADMSG, -EBADMSG, -EBADMSG, -EBADMSG);
    scenario = "lease_cleanup";
    check(swapz_zswap_import_decoder_owner_put(&lzo_lease) == 0, "lzo_put");
    check(swapz_zswap_import_decoder_owner_put(&lz4_lease) == 0, "lz4_put");
    check(swapz_zswap_import_decoder_owner_close_and_drain(&lzo_owner) == 0, "lzo_close");
    check(swapz_zswap_import_decoder_owner_close_and_drain(&lz4_owner) == 0, "lz4_close");
    check(pthread_cond_destroy(&lzo_owner.drained) == 0 && pthread_mutex_destroy(&lzo_owner.lock) == 0, "lzo_host_cleanup");
    check(pthread_cond_destroy(&lz4_owner.drained) == 0 && pthread_mutex_destroy(&lz4_owner.lock) == 0, "lz4_host_cleanup");
    printf("{\"status\":\"PASS_OFFLINE\",\"assertions\":%u,\"accepted\":%u,\"refused\":%u,\"lz4\":\"%s\"}\n",
           assertions, accepted, refused, LZ4_versionString());
    return EXIT_SUCCESS;
}
