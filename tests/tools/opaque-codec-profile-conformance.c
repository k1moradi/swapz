/* SPDX-License-Identifier: GPL-2.0-only */
/* Offline profile conformance: exact pinned LZO objects; host LZ4/ZSTD. */
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <dlfcn.h>
#include <lz4.h>
#include <lz4frame.h>
#include <zstd.h>
#include <zdict.h>
#include <openssl/evp.h>
#include <linux/lzo.h>
#define PAGE 4096u
#define CAP 3568u
#define BUF 8192u
/* Test-only namespace, never numeric casts from product tags. */
enum codec { RAW_LZ4=101, LZO_V0=102, ZSTD_FRAME=103 };
enum result { OK, BAD_META, BAD_SIZE, BAD_CRC, BAD_FRAME, BAD_DIGEST };
struct profile { unsigned name_space, tag, version, bitstream, framing, dictionary, generation; };
static const struct profile profiles[]={{1,1,1,0,1,0,7},{2,2,1,0,2,0,8},{1,2,1,0,3,0,9}};
static const enum codec codecs[]={RAW_LZ4,LZO_V0,ZSTD_FRAME};
struct record { struct profile p; unsigned slot, generation; size_t length, logical; uint32_t crc; unsigned char sha[32], data[BUF]; };
static const char *scenario="init";
static unsigned assertions, negatives, accepted, splits, cross_abi, boundary[3][2], boundary_prefix[3][2], boundary_tail[3][2];
static void check(int yes,const char *why) { ++assertions; if(!yes){fprintf(stderr,"FIRST_ERROR scenario=%s invariant=%s\n",scenario,why);exit(1);} }
static uint32_t crc32c(const unsigned char *p,size_t n) { uint32_t c=UINT32_MAX; for(size_t i=0;i<n;++i){c^=p[i];for(unsigned j=0;j<8;++j)c=(c>>1)^((c&1u)?UINT32_C(0x82f63b78):0u);}return ~c; }
static void digest(const unsigned char *p,unsigned char out[32]) {unsigned n=0;check(EVP_Digest(p,PAGE,out,&n,EVP_sha256(),NULL)==1&&n==32,"sha256");}
static int equal_profile(struct profile a,struct profile b){return a.name_space==b.name_space&&a.tag==b.tag&&a.version==b.version&&a.bitstream==b.bitstream&&a.framing==b.framing&&a.dictionary==b.dictionary&&a.generation==b.generation;}
static int resolve(struct profile p,enum codec *c){for(unsigned i=0;i<3;++i)if(equal_profile(p,profiles[i])){*c=codecs[i];return 1;}return 0;}
static size_t encode(enum codec c,const unsigned char *p,size_t n,unsigned char *out){
    if(c==RAW_LZ4){int r=LZ4_compress_default((const char *)p,(char *)out,(int)n,(int)BUF);check(r>0,"lz4_encode");return (size_t)r;}
    if(c==LZO_V0){unsigned short work[8192];size_t len=BUF;check(lzo1x_1_compress_safe(p,n,out,&len,work)==LZO_E_OK,"pinned_lzo_encode");return len;}
    size_t len=ZSTD_compress(out,BUF,p,n,3);check(!ZSTD_isError(len),"zstd_encode");return len;
}
static int decode(enum codec c,const unsigned char *p,size_t n,unsigned char *out){
    if(c==RAW_LZ4)return LZ4_decompress_safe((const char *)p,(char *)out,(int)n,(int)PAGE)==(int)PAGE;
    if(c==LZO_V0){size_t len=PAGE;return n>=3&&!(n>=5&&p[0]==17)&&lzo1x_decompress_safe(p,n,out,&len)==LZO_E_OK&&len==PAGE;}
    static const unsigned char magic[]={0x28,0xb5,0x2f,0xfd};
    return n>=4&&!memcmp(p,magic,4)&&ZSTD_getDictID_fromFrame(p,n)==0&&ZSTD_findFrameCompressedSize(p,n)==n&&ZSTD_decompress(out,PAGE,p,n)==PAGE;
}
static enum result restore(const struct record *r,struct profile lease,unsigned char *out){
    enum codec c; unsigned char scratch[PAGE],sha[32];
    if(r->slot!=5||r->generation!=6||!equal_profile(r->p,lease)||!resolve(lease,&c))return BAD_META;
    if(!r->length||r->length>CAP||r->logical!=PAGE)return BAD_SIZE;
    if(crc32c(r->data,r->length)!=r->crc)return BAD_CRC;
    if(!decode(c,r->data,r->length,scratch))return BAD_FRAME;
    digest(scratch,sha);if(memcmp(sha,r->sha,32))return BAD_DIGEST;
    memcpy(out,scratch,PAGE);return OK;
}
/* Host-only typed dispatch: a typed error must not reach ordinary fallback. */
static enum result typed_read(int typed,const struct record *r,struct profile lease,unsigned char *out,unsigned *ordinary_calls)
{
    if(typed)return restore(r,lease,out);
    ++*ordinary_calls;
    return BAD_META;
}
static void seal(struct record *r){r->crc=crc32c(r->data,r->length);}
static void reject(const struct record *r,struct profile lease,enum result wanted){unsigned char out[PAGE],sentinel[PAGE];memset(out,0xa5,PAGE);memset(sentinel,0xa5,PAGE);unsigned ordinary_calls=0;check(typed_read(1,r,lease,out,&ordinary_calls)==wanted,"exact_refusal");check(!ordinary_calls&&!memcmp(out,sentinel,PAGE),"unchanged_output_no_fallback");++negatives;}
static void accept(const struct record *r,const unsigned char *page){unsigned char out[PAGE];check(restore(r,r->p,out)==OK&&!memcmp(out,page,PAGE),"byte_exact");++accepted;}
static struct record make_record(unsigned i,const unsigned char *page){struct record r={.p=profiles[i],.slot=5,.generation=6,.logical=PAGE};digest(page,r.sha);r.length=encode(codecs[i],page,PAGE,r.data);seal(&r);return r;}
static void noise(unsigned char *page,unsigned seed){uint32_t s=UINT32_C(0xdeadbeef)+seed;for(size_t i=0;i<PAGE;++i){s^=s<<13;s^=s>>17;s^=s<<5;page[i]=(unsigned char)s;}}
static void exact_boundaries(void)
{
    /* Fixed real codec witnesses found by the bounded prefix/tail probe. */
    static const unsigned prefix[3][2]={{3531,3532},{3300,3300},{3528,3528}};
    static const unsigned tail[3][2]={{0,0},{83,84},{7,8}};
    unsigned char page[PAGE],random[PAGE],scratch[PAGE];
    noise(random,0);
    scenario="exact_encoded_boundaries";
    for(unsigned c=0;c<3;++c) for(unsigned b=0;b<2;++b){
        memcpy(page,random,prefix[c][b]);
        memset(page+prefix[c][b],0,PAGE-prefix[c][b]);
        memcpy(page+PAGE-tail[c][b],random+PAGE-tail[c][b],tail[c][b]);
        struct record r=make_record(c,page);
        check(r.length==CAP+b,"real_encoded_boundary_length");
        boundary[c][b]=(unsigned)r.length;
        boundary_prefix[c][b]=prefix[c][b];
        boundary_tail[c][b]=tail[c][b];
        check(decode(codecs[c],r.data,r.length,scratch)&&!memcmp(scratch,page,PAGE),"valid_real_boundary_stream");
        if(b)reject(&r,r.p,BAD_SIZE);else accept(&r,page);
    }
}
static void stream_splits(const struct record *r,const unsigned char *page){scenario="zstd_split_consumption";
    ZSTD_DCtx *ctx=ZSTD_createDCtx();check(ctx!=NULL,"stream_context");
    for(size_t split=1;split<r->length;++split){unsigned char out[PAGE];ZSTD_outBuffer dest={out,PAGE,0};size_t ret=ZSTD_DCtx_reset(ctx,ZSTD_reset_session_and_parameters);check(!ZSTD_isError(ret),"reset");check(!ZSTD_isError(ZSTD_DCtx_setParameter(ctx,ZSTD_d_windowLogMax,18)),"window_cap");
        for(unsigned part=0;part<2;++part){ZSTD_inBuffer src={r->data+(part?split:0),part?r->length-split:split,0};while(src.pos<src.size){size_t prior_in=src.pos,prior_out=dest.pos;ret=ZSTD_decompressStream(ctx,&dest,&src);check(!ZSTD_isError(ret),"stream_decode");check(src.pos>prior_in||dest.pos>prior_out,"stream_progress");check(ret!=0||(part==1&&src.pos==src.size),"terminal_only_at_full_input");}check(src.pos==src.size,"segment_consumed");}
        check(ret==0&&dest.pos==PAGE&&!memcmp(out,page,PAGE),"complete_frame_exact_page");++splits;}
    check(!ZSTD_isError(ZSTD_freeDCtx(ctx)),"free_stream");}
static void framing(const unsigned char *page,const struct record *z){scenario="zstd_framing";struct record r=*z;unsigned char scratch[PAGE],other[BUF];
    /* Two genuine frames that collectively decode to the same full page. */
    size_t first=encode(ZSTD_FRAME,page,PAGE/2u,r.data),second=encode(ZSTD_FRAME,page+PAGE/2u,PAGE/2u,other);memcpy(r.data+first,other,second);r.length=first+second;seal(&r);check(ZSTD_decompress(scratch,PAGE,r.data,r.length)==PAGE&&!memcmp(scratch,page,PAGE),"valid_concat_witness");reject(&r,r.p,BAD_FRAME);
    static const unsigned char skip[]={0x50,0x2a,0x4d,0x18,0,0,0,0};
    r=*z;memmove(r.data+sizeof(skip),r.data,r.length);memcpy(r.data,skip,sizeof(skip));r.length+=sizeof(skip);seal(&r);check(ZSTD_decompress(scratch,PAGE,r.data,r.length)==PAGE&&!memcmp(scratch,page,PAGE),"valid_skip_prefix");reject(&r,r.p,BAD_FRAME);
    r=*z;memcpy(r.data+r.length,skip,sizeof(skip));r.length+=sizeof(skip);seal(&r);check(ZSTD_decompress(scratch,PAGE,r.data,r.length)==PAGE&&!memcmp(scratch,page,PAGE),"valid_skip_suffix");reject(&r,r.p,BAD_FRAME);
    unsigned char samples[128*256],dict[2048];size_t sizes[128];for(unsigned j=0;j<128;++j){sizes[j]=256;for(unsigned k=0;k<256;++k)samples[j*256u+k]=(unsigned char)((k+j%7u)%97u);samples[j*256u+j%256u]=(unsigned char)j;}
    size_t dict_len=ZDICT_trainFromBuffer(dict,sizeof(dict),samples,sizes,128);check(!ZDICT_isError(dict_len)&&ZSTD_getDictID_fromDict(dict,dict_len)!=0,"trained_dictionary");ZSTD_CCtx *cc=ZSTD_createCCtx();ZSTD_DCtx *dc=ZSTD_createDCtx();check(cc&&dc,"dict_contexts");r=*z;r.length=ZSTD_compress_usingDict(cc,r.data,BUF,page,PAGE,dict,dict_len,3);check(!ZSTD_isError(r.length)&&ZSTD_getDictID_fromFrame(r.data,r.length)!=0,"actual_dict_id");seal(&r);check(ZSTD_decompress_usingDict(dc,scratch,PAGE,r.data,r.length,dict,dict_len)==PAGE&&!memcmp(scratch,page,PAGE),"valid_dictionary_witness");reject(&r,r.p,BAD_FRAME);check(!ZSTD_isError(ZSTD_freeCCtx(cc))&&!ZSTD_isError(ZSTD_freeDCtx(dc)),"free_dict_contexts");}
int main(void){unsigned char page[PAGE],scratch[PAGE];scenario="crc_vector";check(crc32c((const unsigned char *)"123456789",9)==UINT32_C(0xe3069283),"crc_vector");exact_boundaries();for(size_t i=0;i<PAGE;++i)page[i]=(unsigned char)(i%97u);
    struct record records[3];for(unsigned c=0;c<3;++c){scenario="mixed_profile";records[c]=make_record(c,page);struct record r=records[c];memset(r.data,0,BUF);memcpy(r.data,records[c].data,r.length);check(!memcmp(r.data,records[c].data,r.length),"opaque_byte_preservation");accept(&r,page);struct record bad=r;bad.length=0;reject(&bad,r.p,BAD_SIZE);bad.length=PAGE;reject(&bad,r.p,BAD_SIZE);bad=r;bad.logical=PAGE-1;reject(&bad,r.p,BAD_SIZE);bad=r;++bad.generation;reject(&bad,r.p,BAD_META);bad=r;++bad.p.generation;reject(&bad,r.p,BAD_META);bad=r;bad.p.tag=99;reject(&bad,bad.p,BAD_META);bad=r;++bad.p.version;reject(&bad,r.p,BAD_META);bad=r;++bad.p.bitstream;reject(&bad,r.p,BAD_META);bad=r;bad.p.name_space=99;reject(&bad,bad.p,BAD_META);bad=r;++bad.p.dictionary;reject(&bad,r.p,BAD_META);bad=r;++bad.p.framing;reject(&bad,r.p,BAD_META);bad=r;++bad.slot;reject(&bad,r.p,BAD_META);reject(&r,profiles[(c+1u)%3u],BAD_META);bad=r;bad.data[0]^=1;reject(&bad,r.p,BAD_CRC);bad=r;bad.sha[0]^=1;reject(&bad,r.p,BAD_DIGEST);bad=r;--bad.length;seal(&bad);reject(&bad,r.p,BAD_FRAME);bad=r;bad.data[bad.length++]=0;seal(&bad);reject(&bad,r.p,BAD_FRAME);bad=r;bad.p=profiles[(c+1u)%3u];reject(&bad,bad.p,BAD_FRAME);bad=r;bad.length=encode(codecs[c],page,PAGE-1u,bad.data);seal(&bad);reject(&bad,bad.p,BAD_FRAME);}
    scenario="lzo_exact_consumption_and_version";struct record r=records[1];r.data[r.length++]=0;size_t n=PAGE;check(lzo1x_decompress_safe(r.data,r.length,scratch,&n)==LZO_E_INPUT_NOT_CONSUMED,"pinned_lzo_trailing_status");unsigned short work[8192];r=records[1];r.length=BUF;check(lzorle1x_1_compress_safe(page,PAGE,r.data,&r.length,work)==LZO_E_OK&&r.data[0]==17&&r.data[1]==1,"actual_lzo_rle_v1");n=PAGE;check(lzo1x_decompress_safe(r.data,r.length,scratch,&n)==LZO_E_OK&&n==PAGE&&!memcmp(scratch,page,PAGE),"valid_rle_witness");seal(&r);reject(&r,r.p,BAD_FRAME);
    scenario="pinned_lzo_to_host_lzo";void *lib=dlopen("liblzo2.so.2",RTLD_NOW|RTLD_LOCAL);check(lib!=NULL,"lzo_runtime");typedef int (*host_decode)(const unsigned char *,size_t,unsigned char *,size_t *,void *);void *sym=dlsym(lib,"lzo1x_decompress_safe");check(sym!=NULL,"host_lzo_symbol");host_decode fn;static_assert(sizeof(fn)==sizeof(sym));memcpy(&fn,&sym,sizeof(fn));n=PAGE;check(fn(records[1].data,records[1].length,scratch,&n,NULL)==0&&n==PAGE&&!memcmp(scratch,page,PAGE),"cross_abi_pinned_to_host");++cross_abi;check(dlclose(lib)==0,"close_runtime");
    scenario="lz4_frame_not_raw";r=records[0];r.length=LZ4F_compressFrame(r.data,BUF,page,PAGE,NULL);check(!LZ4F_isError(r.length),"actual_lz4_frame");seal(&r);reject(&r,r.p,BAD_FRAME);
    framing(page,&records[2]);stream_splits(&records[2],page);
    printf("{\"status\":\"PASS_OFFLINE\",\"assertions\":%u,\"positive\":%u,\"negative\":%u,\"zstd_split_positions\":%u,\"lzo_cross_abi\":%u,\"exact_lengths\":[",assertions,accepted,negatives,splits,cross_abi);for(unsigned i=0;i<3;++i)printf("%s[%u,%u]",i?",":"",boundary[i][0],boundary[i][1]);printf("],\"noise_prefix\":[");for(unsigned i=0;i<3;++i)printf("%s[%u,%u]",i?",":"",boundary_prefix[i][0],boundary_prefix[i][1]);printf("],\"noise_tail\":[");for(unsigned i=0;i<3;++i)printf("%s[%u,%u]",i?",":"",boundary_tail[i][0],boundary_tail[i][1]);printf("],\"lz4\":\"%s\",\"zstd\":\"%s\"}\n",LZ4_versionString(),ZSTD_versionString());return 0;}
