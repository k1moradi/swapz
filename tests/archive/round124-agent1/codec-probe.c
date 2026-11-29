/* SPDX-License-Identifier: GPL-2.0-only */
/* Isolated user-space codec probe; no kernel, device or policy changes. */
#include <lz4.h>
#include <zstd.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#define PAGE_BYTES 4096
#define OPAQUE_LIMIT 3568
#define BUFFER_BYTES 8192

static uint32_t next_random(uint32_t *state)
{
    *state ^= *state << 13;
    *state ^= *state >> 17;
    *state ^= *state << 5;
    return *state;
}

int main(void)
{
    unsigned char page[PAGE_BYTES], encoded[BUFFER_BYTES], opaque[BUFFER_BYTES];
    unsigned char decoded[PAGE_BYTES];
    unsigned int checked = 0, eligible = 0;
    uint32_t state = 0x12345678u;
    for (unsigned int pattern = 0; pattern < 4; ++pattern) {
        for (size_t index = 0; index < sizeof(page); ++index) {
            const unsigned char noise = (unsigned char)next_random(&state);
            page[index] = pattern == 0 ? 0 : pattern == 1 ? (unsigned char)(index % 97u) :
                pattern == 2 && index >= PAGE_BYTES / 2 ? (unsigned char)(index % 17u) : noise;
        }
        for (unsigned int codec = 0; codec < 2; ++codec) {
            size_t length;
            if (codec == 0) {
                const int result = LZ4_compress_default((const char *)page, (char *)encoded,
                    PAGE_BYTES, BUFFER_BYTES);
                if (result <= 0) return 1;
                length = (size_t)result;
            } else {
                length = ZSTD_compress(encoded, sizeof(encoded), page, sizeof(page), 1);
                if (ZSTD_isError(length)) return 2;
            }
            if (length > sizeof(opaque)) return 3;
            memcpy(opaque, encoded, length);
            if (memcmp(opaque, encoded, length) != 0) return 4;
            if (codec == 0) {
                if (LZ4_decompress_safe((const char *)opaque, (char *)decoded,
                        (int)length, PAGE_BYTES) != PAGE_BYTES) return 5;
            } else {
                if (ZSTD_decompress(decoded, sizeof(decoded), opaque, length) != sizeof(decoded)) return 6;
            }
            if (memcmp(page, decoded, sizeof(page)) != 0) return 7;
            if (length <= OPAQUE_LIMIT) ++eligible;
            ++checked;
            printf("pattern=%u codec=%s bytes=%zu eligible=%s\n", pattern,
                   codec == 0 ? "LZ4" : "ZSTD", length, length <= OPAQUE_LIMIT ? "yes" : "no");
        }
    }
    printf("PASS roundtrips=%u eligible=%u LZ4=%s ZSTD=%s\n", checked, eligible,
           LZ4_versionString(), ZSTD_versionString());
    return checked == 8 && eligible == 6 ? 0 : 8;
}
