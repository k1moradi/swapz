/* SPDX-License-Identifier: GPL-2.0-only */
/* Rootless host benchmark, not a kernel or storage qualification. */
#define _POSIX_C_SOURCE 200809L
#include <lz4.h>
#include <zstd.h>
#include <nmmintrin.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <inttypes.h>
#include <assert.h>

enum { PAGE = 4096, CAP = 3568, BUF = 8192, N = 32, SAMPLES = 9, REPS = 24, ROUTES = 7 };
struct record { size_t length; uint32_t crc; unsigned char tag[84]; };
struct input { unsigned char page[PAGE], encoded[2][BUF]; size_t length[2]; uint32_t crc[2], raw_crc; };
static struct input inputs[N];
static unsigned char scratch[PAGE], staged[BUF], output[PAGE];
static struct record metadata;
static ZSTD_CCtx *encoder;
static ZSTD_DCtx *decoder;
static void *lz4_workspace;
static volatile uint32_t sink;
static uint32_t random_next(uint32_t *state) { *state ^= *state << 13; *state ^= *state >> 17; *state ^= *state << 5; return *state; }
static uint32_t crc(const unsigned char *bytes, size_t length) {
    uint64_t value = UINT32_MAX;
    while (length >= 8) { uint64_t word; memcpy(&word, bytes, 8); value = _mm_crc32_u64(value, word); bytes += 8; length -= 8; }
    while (length--) value = _mm_crc32_u8((uint32_t)value, *bytes++);
    return ~(uint32_t)value;
}
static size_t encode(unsigned codec, const unsigned char *page, unsigned char *destination) {
    if (!codec) { int n = LZ4_compress_fast_extState(lz4_workspace, (const char *)page, (char *)destination, PAGE, BUF, 1); if (n <= 0) abort(); return (size_t)n; }
    size_t n = ZSTD_compressCCtx(encoder, destination, BUF, page, PAGE, 1); if (ZSTD_isError(n)) abort(); return n;
}
static void decode(unsigned codec, const unsigned char *source, size_t length, unsigned char *destination) {
    if (!codec) { if (LZ4_decompress_safe((const char *)source, (char *)destination, (int)length, PAGE) != PAGE) abort(); }
    else if (ZSTD_decompressDCtx(decoder, destination, PAGE, source, length) != PAGE) abort();
}
static void seal(size_t length, unsigned codec) {
    metadata = (struct record){.length = length, .crc = crc(staged, length), .tag = {(unsigned char)codec}};
    /* Compiler barrier makes the whole copy/descriptor observable. */
    __asm__ volatile("" : : "g"(&metadata), "g"(staged) : "memory");
    sink ^= metadata.crc;
}
static __attribute__((noinline)) void operation(const struct input *in, unsigned original, unsigned route) {
    unsigned other = 1u - original;
    size_t length = in->length[original], alt = in->length[other];
    switch (route) {
    case 0: if (encode(original, in->page, staged) != length) abort(); break;
    case 1: memcpy(staged, in->encoded[original], length); seal(length, original); break;
    case 2: if (crc(in->encoded[original], length) != in->crc[original]) abort(); decode(original, in->encoded[original], length, output); break;
    case 3: decode(original, in->encoded[original], length, scratch); { size_t n = encode(other, scratch, staged); if (n != alt) abort(); if (n > CAP) { memcpy(staged, scratch, PAGE); n = PAGE; } seal(n, alt > CAP ? 2u : other); } break;
    case 4: if (alt > CAP) { if (crc(in->page, PAGE) != in->raw_crc) abort(); memcpy(output, in->page, PAGE); } else { if (crc(in->encoded[other], alt) != in->crc[other]) abort(); decode(other, in->encoded[other], alt, output); } break;
    case 5: decode(original, in->encoded[original], length, scratch); memcpy(staged, scratch, PAGE); seal(PAGE, 2); break;
    case 6: if (crc(in->page, PAGE) != in->raw_crc) abort(); memcpy(output, in->page, PAGE); break;
    default: abort();
    }
    __asm__ volatile("" : : "g"(staged), "g"(output) : "memory");
    sink ^= (uint32_t)(route == 0 ? staged[0] : output[0]);
}
static uint64_t now(void) { struct timespec t; if (clock_gettime(CLOCK_MONOTONIC_RAW, &t)) abort(); return (uint64_t)t.tv_sec * UINT64_C(1000000000) + (uint64_t)t.tv_nsec; }
int main(int argc, char **argv) {
    int correctness_only = argc == 2 && strcmp(argv[1], "--check") == 0;
    if (argc != 1 && !correctness_only) return 2;
    encoder = ZSTD_createCCtx(); decoder = ZSTD_createDCtx(); lz4_workspace = malloc((size_t)LZ4_sizeofState());
    if (!encoder || !decoder || !lz4_workspace) return 3;
    if (crc((const unsigned char *)"123456789", 9) != UINT32_C(0xe3069283)) abort();
    printf("versions,%s,%s,record,%zu,lz4_workspace,%d,inputs,%zu,scratch,%zu\n", LZ4_versionString(), ZSTD_versionString(), sizeof(metadata), LZ4_sizeofState(), sizeof(inputs), sizeof(scratch)+sizeof(staged)+sizeof(output));
    unsigned checked=0; uint32_t seed=UINT32_C(0x12345678);
    for (unsigned pattern=0; pattern<5; ++pattern) {
        for (unsigned index=0; index<N; ++index) {
            struct input *in=&inputs[index];
            for (size_t j=0; j<PAGE; ++j) {
                unsigned char noise=(unsigned char)random_next(&seed);
                in->page[j]=pattern==0?0:pattern==1?(unsigned char)((j+index)%97u):pattern==2&&j>=PAGE/2?(unsigned char)((j+index)%17u):pattern==3&&j>=3400u+index*3u?(unsigned char)(j%17u):noise;
            }
            in->raw_crc=crc(in->page,PAGE);
            for (unsigned codec=0; codec<2; ++codec) { in->length[codec]=encode(codec,in->page,in->encoded[codec]); in->crc[codec]=crc(in->encoded[codec],in->length[codec]); decode(codec,in->encoded[codec],in->length[codec],output); if (memcmp(output,in->page,PAGE)) abort(); ++checked; }
        }
        for (unsigned original=0; original<2; ++original) {
            unsigned eligible=0; size_t sum=0, alt_sum=0; unsigned ids[N];
            printf("sizes,%u,%u",pattern,original);
            for(unsigned i=0;i<N;++i) { printf(",%zu",inputs[i].length[original]); if(inputs[i].length[original]<=CAP) ids[eligible++]=i; }
            puts("");
            /* Use identical selected pages for every route. Ineligible-only corpus runs common/normal/RAW, never opaque. */
            unsigned count=eligible; if(!count){count=N;for(unsigned i=0;i<N;++i)ids[i]=i;}
            for(unsigned i=0;i<count;++i){const struct input *in=&inputs[ids[i]];sum+=in->length[original];alt_sum+=in->length[1u-original]>CAP?PAGE:in->length[1u-original];
                for(unsigned route=0;route<ROUTES;++route){if(!eligible&&(route==1||route==2))continue;operation(in,original,route);if(route==0||route==1){if(memcmp(staged,in->encoded[original],in->length[original]))abort();}if(route==2||route==4||route==6){if(memcmp(output,in->page,PAGE))abort();}if(route==3){const unsigned char *expected=in->length[1u-original]>CAP?in->page:in->encoded[1u-original];size_t n=in->length[1u-original]>CAP?PAGE:in->length[1u-original];if(metadata.length!=n||memcmp(staged,expected,n)||metadata.crc!=crc(expected,n))abort();}if(route==5&&(metadata.length!=PAGE||memcmp(staged,in->page,PAGE)))abort();++checked;}
            }
            printf("selection,%u,%u,%u,%u,%zu,%zu\n",pattern,original,eligible,count,sum,alt_sum);
            if(correctness_only)continue;
            for(unsigned sample=0;sample<SAMPLES;++sample){
                /* Cyclic route rotation with alternating direction. Untimed warmup per stage. */
                for(unsigned step=0;step<ROUTES;++step){unsigned route=(sample+(sample%2u?ROUTES-step:step))%ROUTES;if(!eligible&&(route==1||route==2))continue;
                    for(unsigned i=0;i<count;++i)operation(&inputs[ids[i]],original,route);
                    uint64_t start=now();for(unsigned repeat=0;repeat<REPS;++repeat)for(unsigned i=0;i<count;++i)operation(&inputs[ids[i]],original,route);uint64_t elapsed=now()-start;
                    printf("sample,%u,%u,%u,%u,%u,%" PRIu64 "\n",pattern,original,route,sample,count*REPS,elapsed);
                }
            }
        }
    }
    printf("PASS,%u,zstd_encoder,%zu,zstd_decoder,%zu,sink,%" PRIu32 "\n",checked,ZSTD_sizeof_CCtx(encoder),ZSTD_sizeof_DCtx(decoder),sink);
    ZSTD_freeCCtx(encoder); ZSTD_freeDCtx(decoder); free(lz4_workspace); return 0;
}
