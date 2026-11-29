/* SPDX-License-Identifier: GPL-2.0-only */
/* Offline host-only SHA256/codec costs; corpus identical to R125. */
#define _POSIX_C_SOURCE 200809L
#include <lz4.h>
#include <zstd.h>
#include <openssl/evp.h>
#include <nmmintrin.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <inttypes.h>

enum { PAGE=4096, CAP=3568, BUF=8192, N=32, SAMPLES=9, REPS=48, ROUTES=9 };
struct record { size_t length; uint32_t crc; unsigned char codec, digest[32], reserved[51]; };
struct input { unsigned char page[PAGE], encoded[2][BUF], digest[32]; size_t length[2]; uint32_t crc[2], raw_crc; };
static struct input inputs[N];
static unsigned char scratch[PAGE], staged[BUF], output[PAGE], dedicated_output[PAGE], hash[32];
static struct record metadata;
static ZSTD_CCtx *encoder;
static ZSTD_DCtx *shared_decoder, *dedicated_decoder;
static EVP_MD_CTX *sha;
static void *lz4_workspace;
static volatile uint32_t sink;
static uint32_t next_random(uint32_t *s) { *s^=*s<<13; *s^=*s>>17; *s^=*s<<5; return *s; }
static uint32_t crc(const unsigned char *p,size_t n) {
    uint64_t v=UINT32_MAX;
    while(n>=8){uint64_t w;memcpy(&w,p,8);v=_mm_crc32_u64(v,w);p+=8;n-=8;}
    while(n--)v=_mm_crc32_u8((uint32_t)v,*p++);
    return ~(uint32_t)v;
}
static void digest(const unsigned char *p,size_t n,unsigned char *out) {
    unsigned int length=0;
    if(EVP_DigestInit_ex(sha,EVP_sha256(),NULL)!=1||EVP_DigestUpdate(sha,p,n)!=1||EVP_DigestFinal_ex(sha,out,&length)!=1||length!=32)abort();
}
static int matches(const unsigned char *p,const unsigned char *expected) { digest(p,PAGE,hash); return memcmp(hash,expected,32)==0; }
static size_t encode(unsigned codec,const unsigned char *p,unsigned char *out) {
    if(!codec){int n=LZ4_compress_fast_extState(lz4_workspace,(const char *)p,(char *)out,PAGE,BUF,1);if(n<=0)abort();return (size_t)n;}
    size_t n=ZSTD_compressCCtx(encoder,out,BUF,p,PAGE,1);if(ZSTD_isError(n))abort();return n;
}
static void decode(unsigned codec,const unsigned char *p,size_t n,unsigned char *out,ZSTD_DCtx *ctx) {
    if(!codec){if(LZ4_decompress_safe((const char *)p,(char *)out,(int)n,PAGE)!=PAGE)abort();}
    else if(ZSTD_decompressDCtx(ctx,out,PAGE,p,n)!=PAGE)abort();
}
static void seal(size_t n,unsigned codec,const unsigned char *expected) {
    metadata=(struct record){.length=n,.crc=crc(staged,n),.codec=(unsigned char)codec};memcpy(metadata.digest,expected,32);
    __asm__ volatile("" : : "g"(&metadata),"g"(staged) : "memory");sink^=metadata.crc;
}
static __attribute__((noinline)) void operation(const struct input *in,unsigned original,unsigned route) {
    unsigned other=1u-original;size_t n=in->length[original],alt=in->length[other];
    switch(route){
    case 0: digest(in->page,PAGE,hash);break; /* common store digest, once */
    case 1: memcpy(staged,in->encoded[original],n);seal(n,original,in->digest);if(metadata.crc!=in->crc[original])abort();break;
    case 2: case 3: {unsigned char *out=route==2?output:dedicated_output;ZSTD_DCtx *ctx=route==2?shared_decoder:dedicated_decoder;if(crc(in->encoded[original],n)!=in->crc[original])abort();decode(original,in->encoded[original],n,out,ctx);if(!matches(out,in->digest))abort();break;}
    case 4: case 5: /* conservative transcode, or eager plaintext verification */
        if(crc(in->encoded[original],n)!=in->crc[original])abort();
        decode(original,in->encoded[original],n,scratch,shared_decoder);
        if(route==5&&!matches(scratch,in->digest))abort();
        n=encode(other,scratch,staged);if(n!=alt)abort();if(n>CAP){memcpy(staged,scratch,PAGE);n=PAGE;}seal(n,alt>CAP?2u:other,in->digest);break;
    case 6: if(alt>CAP){if(crc(in->page,PAGE)!=in->raw_crc)abort();memcpy(output,in->page,PAGE);}else{if(crc(in->encoded[other],alt)!=in->crc[other])abort();decode(other,in->encoded[other],alt,output,shared_decoder);}if(!matches(output,in->digest))abort();break;
    case 7: if(crc(in->encoded[original],n)!=in->crc[original])abort();decode(original,in->encoded[original],n,scratch,shared_decoder);memcpy(staged,scratch,PAGE);seal(PAGE,2,in->digest);break;
    case 8: if(crc(in->page,PAGE)!=in->raw_crc)abort();memcpy(output,in->page,PAGE);if(!matches(output,in->digest))abort();break;
    default:abort();
    }
    __asm__ volatile("" : : "g"(staged),"g"(output),"g"(dedicated_output),"g"(hash) : "memory");sink^=hash[0];
}
static uint64_t now(void){struct timespec t;if(clock_gettime(CLOCK_MONOTONIC_RAW,&t))abort();return (uint64_t)t.tv_sec*UINT64_C(1000000000)+(uint64_t)t.tv_nsec;}
int main(int argc,char **argv){
    int check=argc==2&&strcmp(argv[1],"--check")==0;if(argc!=1&&!check)return 2;
    encoder=ZSTD_createCCtx();shared_decoder=ZSTD_createDCtx();dedicated_decoder=ZSTD_createDCtx();sha=EVP_MD_CTX_new();lz4_workspace=malloc((size_t)LZ4_sizeofState());
    if(!encoder||!shared_decoder||!dedicated_decoder||!sha||!lz4_workspace)return 3;
    static const unsigned char abc[32]={0xba,0x78,0x16,0xbf,0x8f,0x01,0xcf,0xea,0x41,0x41,0x40,0xde,0x5d,0xae,0x22,0x23,0xb0,0x03,0x61,0xa3,0x96,0x17,0x7a,0x9c,0xb4,0x10,0xff,0x61,0xf2,0x00,0x15,0xad};
    digest((const unsigned char *)"abc",3,hash);if(memcmp(hash,abc,32)||crc((const unsigned char *)"123456789",9)!=UINT32_C(0xe3069283))abort();
    printf("versions,%s,%s,%s\n",LZ4_versionString(),ZSTD_versionString(),OpenSSL_version(OPENSSL_VERSION));
    uint32_t seed=UINT32_C(0x12345678);unsigned checks=0,negatives=0;
    for(unsigned pattern=0;pattern<5;++pattern){
        for(unsigned i=0;i<N;++i){struct input *in=&inputs[i];
            for(size_t j=0;j<PAGE;++j){unsigned char noise=(unsigned char)next_random(&seed);in->page[j]=pattern==0?0:pattern==1?(unsigned char)((j+i)%97u):pattern==2&&j>=PAGE/2?(unsigned char)((j+i)%17u):pattern==3&&j>=3400u+i*3u?(unsigned char)(j%17u):noise;}
            digest(in->page,PAGE,in->digest);in->raw_crc=crc(in->page,PAGE);
            memcpy(output,in->page,PAGE);output[i]^=1u;if(matches(output,in->digest))abort();++negatives;
            for(unsigned c=0;c<2;++c){in->length[c]=encode(c,in->page,in->encoded[c]);in->crc[c]=crc(in->encoded[c],in->length[c]);decode(c,in->encoded[c],in->length[c],output,shared_decoder);if(memcmp(output,in->page,PAGE)||!matches(output,in->digest))abort();++checks;}
        }
        for(unsigned c=0;c<2;++c){unsigned ids[N],eligible=0;printf("sizes,%u,%u",pattern,c);for(unsigned i=0;i<N;++i){printf(",%zu",inputs[i].length[c]);if(inputs[i].length[c]<=CAP)ids[eligible++]=i;}puts("");
            unsigned count=eligible;if(!count){count=N;for(unsigned i=0;i<N;++i)ids[i]=i;}printf("selection,%u,%u,%u,%u\n",pattern,c,eligible,count);
            for(unsigned i=0;i<count;++i){const struct input *in=&inputs[ids[i]];for(unsigned route=0;route<ROUTES;++route){if(!eligible&&route>=1&&route<=3)continue;operation(in,c,route);
                if(route==0&&memcmp(hash,in->digest,32))abort();
                if(route==1&&(metadata.length!=in->length[c]||memcmp(staged,in->encoded[c],metadata.length)))abort();
                if(route==2||route==3||route==6||route==8){if(memcmp(route==3?dedicated_output:output,in->page,PAGE))abort();}
                if(route==4||route==5){size_t alt=in->length[1u-c];const unsigned char *expected=alt>CAP?in->page:in->encoded[1u-c];size_t n=alt>CAP?PAGE:alt;if(metadata.length!=n||memcmp(staged,expected,n))abort();}
                if(route==7&&(metadata.length!=PAGE||memcmp(staged,in->page,PAGE)))abort();
                if((route==1||route==4||route==5||route==7)&&memcmp(metadata.digest,in->digest,32))abort();
                ++checks;
            }}
            if(!check){uint64_t times[ROUTES][SAMPLES]={{0}};
                for(unsigned sample=0;sample<SAMPLES;++sample)for(unsigned step=0;step<ROUTES;++step){unsigned route=(sample+(sample%2u?ROUTES-step:step))%ROUTES;if(!eligible&&route>=1&&route<=3)continue;
                    for(unsigned i=0;i<count;++i)operation(&inputs[ids[i]],c,route);
                    uint64_t start=now();for(unsigned rep=0;rep<REPS;++rep)for(unsigned i=0;i<count;++i)operation(&inputs[ids[i]],c,route);times[route][sample]=now()-start;
                }
                for(unsigned route=0;route<ROUTES;++route){if(!eligible&&route>=1&&route<=3)continue;printf("samples,%u,%u,%u,%u",pattern,c,route,count*REPS);for(unsigned sample=0;sample<SAMPLES;++sample)printf(",%" PRIu64,times[route][sample]);puts("");}
            }
        }
    }
    printf("PASS,%u,negative,%u,record,%zu,encoder,%zu,shared_decoder,%zu,dedicated_decoder,%zu,lz4,%d,scratch,%zu,dedicated_output,%zu,corpus,%zu,sink,%" PRIu32 "\n",checks,negatives,sizeof(metadata),ZSTD_sizeof_CCtx(encoder),ZSTD_sizeof_DCtx(shared_decoder),ZSTD_sizeof_DCtx(dedicated_decoder),LZ4_sizeofState(),sizeof(scratch)+sizeof(staged)+sizeof(output)+sizeof(hash),sizeof(dedicated_output),sizeof(inputs),sink);
    ZSTD_freeCCtx(encoder);ZSTD_freeDCtx(shared_decoder);ZSTD_freeDCtx(dedicated_decoder);EVP_MD_CTX_free(sha);free(lz4_workspace);return 0;
}
