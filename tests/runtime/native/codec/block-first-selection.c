// SPDX-License-Identifier: GPL-2.0-only
/* Offline existing-codec selection experiment. No kernel IO or policy change.
 * Single serialized owner; all buffers fixed, disjoint, and reused. Host LZ4
 * and production predictor/route/planner/authority, not kernel FPU timing.
 */
#define _POSIX_C_SOURCE 200809L
#include <inttypes.h>
#include <limits.h>
#include <lz4.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include "predictor-route.h"
#define CHECK(x) do { if (!(x)) { fprintf(stderr,"line=%d cohort=%u window=%u cap=%u cursor=%u policy=%u FAIL %s\n",__LINE__,cohort,window,cap,cursor,policy,#x); exit(EXIT_FAILURE); } } while (0)
#define PHYSICAL 2048U
#define LOGICAL 512U
#define SEGMENTS (PHYSICAL / SWAPZ_SEGMENT_BLOCKS)
#define FIRST_SLOT 256U
#define WIDTH 16U
#define PAGES 96U
#define COHORTS 8U
#define GUARD 16U
#define RAW SWAPZ_BLOCK_BYTES
#define DEFAULT 0U
#define BOUNDED 1U
#define ORACLE 2U
#define RAW_ONLY 3U
#define SELECTED 4U
static unsigned cohort,window,cap,cursor,policy;
static uint32_t random_state=UINT32_C(0x145a6006);
static swapz_u8 corpus[COHORTS][PAGES][RAW], base_page[RAW];
static struct swapz_authority authority;
static struct swapz_map maps[LOGICAL];
static swapz_u16 live[PHYSICAL];
static swapz_u8 classes[PHYSICAL],sequence_delta[PHYSICAL],roles[SEGMENTS];
static swapz_u32 sequence_base[SEGMENTS];
static struct swapz_engine engine;
static swapz_u8 disk[PHYSICAL*RAW],write_scratch[SWAPZ_MAX_EXTENT_BYTES],read_scratch[SWAPZ_MAX_EXTENT_BYTES];
static swapz_u8 bulk_scratch[SWAPZ_BULK_BLOCKS*RAW];
static struct swapz_tx bulk_transactions[SWAPZ_MAX_RECORDS];
static swapz_u8 transformed[RAW],transform_scratch[RAW],candidate[RAW],readback[RAW];
static swapz_u8 decoded[RAW+2*GUARD],restored[RAW+2*GUARD];
static void *workspace;
static unsigned writes,write_requests,reads,read_requests;
struct record { swapz_u16 length; swapz_u8 encoding,attempts,score,tried; swapz_u8 bytes[RAW]; uint64_t encode_ns; };
struct measurement { unsigned n,compressed,raw,zero,m,tail,capacity,requests,cold,scan,read_requests,extent[5],payload; uint64_t decode_ns[WIDTH],encode_ns[WIDTH]; unsigned chosen[5]; uint64_t planner_ns,write_ns; unsigned overwrite_blocks,overwrite_tail,overwrite_capacity; };
static struct record records[4][WIDTH], bounded_baseline[WIDTH];
static struct measurement results[5];
static uint64_t now_ns(void) { struct timespec t; CHECK(clock_gettime(CLOCK_THREAD_CPUTIME_ID,&t)==0); return (uint64_t)t.tv_sec*UINT64_C(1000000000)+(uint64_t)t.tv_nsec; }
static uint32_t next_random(void) { random_state^=random_state<<13; random_state^=random_state>>17; random_state^=random_state<<5; return random_state; }
static void random_bytes(swapz_u8 *p) { for(unsigned i=0;i<RAW;++i)p[i]=(swapz_u8)next_random(); }
static void put64(swapz_u8 *p,uint64_t v) { for(unsigned i=0;i<8;++i)p[i]=(swapz_u8)(v>>(i*8U)); }
static void generate(void) {
 for(unsigned i=0;i<PAGES;++i) {
  if(!(i%4U))random_bytes(base_page);
  memcpy(corpus[0][i],base_page,RAW);
  for(unsigned j=0;j<24;++j){unsigned offset=next_random()%RAW;corpus[0][i][offset]=(swapz_u8)next_random();}
  for(unsigned j=0;j<RAW/8;++j)put64(corpus[1][i]+8*j,((uint64_t)(next_random()&0xffffffU)<<40)|((uint64_t)(i/4U)<<8)|(i%4U));
  random_bytes(corpus[2][i]);
  if(i%4U==1U)memcpy(corpus[3][i],corpus[0][i],RAW);
  else if(i%4U==2U)memcpy(corpus[3][i],corpus[1][i],RAW);
  else if(i%4U==3U)memcpy(corpus[3][i],corpus[2][i],RAW);
  if(i%4U)memset(corpus[4][i],(int)(1U+i/4U),RAW);
  for(unsigned j=0;j<RAW/8;++j)put64(corpus[5][i]+8*j,UINT64_C(0x1234567800000000)+((uint64_t)i<<20)+j*(1U+i%7U));
  random_bytes(corpus[6][i]); memset(corpus[6][i]+(i%8U)*256U,0,RAW-(i%8U)*256U);
  random_bytes(corpus[7][i]); memset(corpus[7][i]+2480U,0,RAW-2480U);
 }
}
static unsigned encode(const swapz_u8 *source,swapz_u8 *out,unsigned encoding) {
 const swapz_u8 *input=source;
 if(encoding==SWAPZ_ENCODING_DELTA64){CHECK(swapz_predict_delta64(source,transformed)==0);input=transformed;}
 if(encoding==SWAPZ_ENCODING_DELTA64_SHUF8){CHECK(swapz_predict_delta64_shuf8(source,transform_scratch,transformed)==0);input=transformed;}
 return (unsigned)LZ4_compress_fast_extState(workspace,(const char *)input,(char *)out,RAW,SWAPZ_MAX_COMPRESSED,
    encoding==SWAPZ_ENCODING_LZ4?SWAPZ_LZ4_ORDINARY_ACCELERATION_DEFAULT:SWAPZ_LZ4_DELTA64_ACCELERATION_DEFAULT);
}
static void adopt(struct record *r,unsigned length,unsigned encoding,const swapz_u8 *bytes) {
 CHECK(length<=RAW); r->length=(swapz_u16)length;r->encoding=(swapz_u8)encoding; if(length)memcpy(r->bytes,bytes,length);
}
static unsigned attempt(struct record *r,const swapz_u8 *source,unsigned encoding,swapz_u8 *out) {
 ++r->attempts;r->tried|=(swapz_u8)(1U<<encoding);return encode(source,out,encoding);
}
/* Mirrors dm-target's successful host codec control flow, including direct
 * adoption, score thresholds and strict packing-cliff route. No error/FPU
 * simulation or production telemetry claim. */
static void default_route(const swapz_u8 *source,struct record *r) {
 unsigned baseline,alternative=0;struct swapz_delta64_route route;
 memset(r,0,sizeof(*r));r->score=(swapz_u8)swapz_predict_delta64_sample_score(source);
 const int high=r->score>=SWAPZ_PREDICTOR_PRODUCTION_THRESHOLD;
 if(high){alternative=attempt(r,source,SWAPZ_ENCODING_DELTA64_SHUF8,candidate);
  if(alternative && alternative<=SWAPZ_PREDICTOR_RESCUE_MIN_LENGTH){
   if(alternative<=64 && swapz_page_is_zero(source))return;
   adopt(r,alternative,SWAPZ_ENCODING_DELTA64_SHUF8,candidate);return;
  }}
 baseline=attempt(r,source,SWAPZ_ENCODING_LZ4,r->bytes);
 if(baseline && baseline<=64 && swapz_page_is_zero(source))return;
 r->length=(swapz_u16)baseline;
 if(!baseline)adopt(r,RAW,SWAPZ_ENCODING_LZ4,source);
 if(high){if(swapz_delta64_route_init((int)baseline,&route)&&swapz_delta64_candidate_adoptable(&route,(int)baseline,(int)alternative))adopt(r,alternative,SWAPZ_ENCODING_DELTA64_SHUF8,candidate);}
 else if(r->score>=SWAPZ_PREDICTOR_PACK_THRESHOLD && baseline && baseline<=SWAPZ_PREDICTOR_RESCUE_MIN_LENGTH && swapz_delta64_route_init((int)baseline,&route) && r->score>=route.threshold){
  alternative=attempt(r,source,SWAPZ_ENCODING_DELTA64_SHUF8,candidate);
  if(swapz_delta64_candidate_adoptable(&route,(int)baseline,(int)alternative))adopt(r,alternative,SWAPZ_ENCODING_DELTA64_SHUF8,candidate);
 }
}
static void select_page(const swapz_u8 *source,struct record *r,unsigned which,unsigned count,struct record *preserved) {
 uint64_t start=now_ns();
 if(which==RAW_ONLY){memset(r,0,sizeof(*r));if(!swapz_page_is_zero(source))adopt(r,RAW,SWAPZ_ENCODING_LZ4,source);}
 else if(which==ORACLE){memset(r,0,sizeof(*r));if(!swapz_page_is_zero(source)){
  adopt(r,RAW,SWAPZ_ENCODING_LZ4,source);
  for(unsigned e=0;e<=SWAPZ_ENCODING_DELTA64_SHUF8;++e){unsigned size=attempt(r,source,e,candidate);if(size && size<r->length)adopt(r,size,e,candidate);}
 }} else {
  default_route(source,r);
  if(preserved)*preserved=*r; /* retain exact default payload before probing */
  /* At most one extra compression attempt. Only potentially useful lengths
   * in a multi-page window; recover low-score RAW and missed packing cliffs.
   * The final decision is a separate strict window-level RAM placement test. */
  if(which==BOUNDED && count>1 && r->length>=1024U){
   unsigned e=!(r->tried&(1U<<SWAPZ_ENCODING_DELTA64_SHUF8))?SWAPZ_ENCODING_DELTA64_SHUF8:
      (!(r->tried&(1U<<SWAPZ_ENCODING_LZ4))?SWAPZ_ENCODING_LZ4:SWAPZ_ENCODING_DELTA64);
   CHECK(!(r->tried&(1U<<e)));unsigned size=attempt(r,source,e,candidate);
   if(size && size<r->length)adopt(r,size,e,candidate);
  }
 }
 r->encode_ns=now_ns()-start;CHECK(r->attempts<=3);
}
static int write_run(void *opaque,swapz_u32 start,swapz_u16 blocks,const swapz_u8 *bytes,swapz_u16 *completed) {
 (void)opaque;CHECK(blocks && start<PHYSICAL && blocks<=PHYSICAL-start && start/SWAPZ_SEGMENT_BLOCKS==(start+blocks-1U)/SWAPZ_SEGMENT_BLOCKS);
 memcpy(disk+(size_t)start*RAW,bytes,(size_t)blocks*RAW);writes+=blocks;++write_requests;*completed=blocks;return 0;
}
static int write_extent(void *opaque,swapz_u32 start,swapz_u8 blocks,const swapz_u8 *bytes,swapz_u8 *completed) {
 swapz_u16 done=0;int error=write_run(opaque,start,blocks,bytes,&done);*completed=(swapz_u8)done;return error;
}
static int read_lower(void *opaque,swapz_u32 start,swapz_u8 blocks,swapz_u8 *bytes) {
 (void)opaque;CHECK(blocks && start<PHYSICAL && blocks<=PHYSICAL-start);
 memcpy(bytes,disk+(size_t)start*RAW,(size_t)blocks*RAW);reads+=blocks;++read_requests;return 0;
}
static void write_pages(struct swapz_compressed_page *pages,unsigned count) {
 swapz_u8 committed=0;if(!count)return;
 swapz_engine_invalidate_read_cache(&engine);
 CHECK(swapz_engine_write_window_batched_read_cap(&engine,pages,(swapz_u8)count,&committed,(swapz_u8)cap)==0 && committed==count);
 CHECK(!authority.in_flight&&!authority.batch_pending);
}
static void fresh(void) {
 CHECK(swapz_authority_init(&authority,maps,live,classes,LOGICAL,PHYSICAL)==0);
 CHECK(swapz_enable_extent_sequence_index(&authority,sequence_delta,sequence_base,SEGMENTS)==0);
 authority.reuse_dead_segments=1;CHECK(swapz_enable_segment_rotation(&authority,roles,SEGMENTS)==0);
 memset(&engine,0,sizeof(engine));engine.authority=&authority;engine.io.write_extent=write_extent;engine.io.write_run=write_run;engine.io.read_blocks=read_lower;
 engine.write_scratch=write_scratch;engine.read_scratch=read_scratch;engine.bulk_scratch=bulk_scratch;engine.bulk_txs=bulk_transactions;engine.bulk_enabled=1;
 for(unsigned offset=0;offset<cursor;){struct swapz_compressed_page prefix[SWAPZ_MAX_RECORDS];unsigned count=cursor-offset;if(count>SWAPZ_MAX_RECORDS)count=SWAPZ_MAX_RECORDS;
  for(unsigned i=0;i<count;++i)prefix[i]=(struct swapz_compressed_page){.logical_page=offset+i,.payload=base_page,.length=RAW,.raw=1};
  write_pages(prefix,count);offset+=count;
 }
 CHECK(authority.next_block==cursor);writes=write_requests=reads=read_requests=0;
}
/* Match production stable largest-plus-best-fit pairing, RAW tail. */
static unsigned order_pages(const struct record *r,unsigned count,struct swapz_compressed_page *ordered) {
 unsigned used[WIDTH]={0},position=0;
 for(;;){int largest=-1,partner=-1;
  for(unsigned i=0;i<count;++i)if(!used[i]&&r[i].length&&r[i].length<RAW&&(largest<0||r[i].length>r[largest].length))largest=(int)i;
  if(largest<0)break;
  used[largest]=1;ordered[position++]=(struct swapz_compressed_page){.logical_page=FIRST_SLOT+(unsigned)largest,.payload=r[largest].bytes,.length=r[largest].length,.encoding=r[largest].encoding};
  for(unsigned i=0;i<count;++i)if(!used[i]&&r[i].length&&r[i].length<RAW&&(unsigned)r[i].length+r[largest].length<=RAW&&(partner<0||r[i].length>r[partner].length))partner=(int)i;
  if(partner>=0){used[partner]=1;ordered[position++]=(struct swapz_compressed_page){.logical_page=FIRST_SLOT+(unsigned)partner,.payload=r[partner].bytes,.length=r[partner].length,.encoding=r[partner].encoding};}
 }
 for(unsigned i=0;i<count;++i)if(!used[i]&&r[i].length){CHECK(r[i].length==RAW);ordered[position++]=(struct swapz_compressed_page){.logical_page=FIRST_SLOT+i,.payload=r[i].bytes,.length=RAW,.raw=1};}
 return position;
}
static uint64_t verify(const struct record *r,unsigned index,unsigned generation) {
 const struct swapz_map *map=&maps[FIRST_SLOT+index];const swapz_u8 *source=corpus[cohort][window+index];
 CHECK(map->generation==generation);
 if(!r->length){CHECK(!map->valid&&swapz_page_is_zero(source));return 0;}
 CHECK(map->valid&&map->payload_length==r->length&&map->raw==(r->length==RAW));
 if(map->raw){CHECK(read_lower(NULL,map->start_block,1,readback)==0);CHECK(swapz_verify_raw(&authority,FIRST_SLOT+index,readback)==0);}
 else {swapz_u16 length=0;CHECK(swapz_engine_read_page(&engine,FIRST_SLOT+index,readback,sizeof(readback),&length)==0&&length==r->length&&swapz_map_encoding(map)==r->encoding);}
 CHECK(memcmp(readback,r->bytes,r->length)==0);
 memset(decoded,0xa5,sizeof(decoded));memset(restored,0xa5,sizeof(restored));uint64_t start=now_ns();
 if(map->raw)memcpy(restored+GUARD,readback,RAW);
 else {CHECK(LZ4_decompress_safe((const char *)readback,(char *)decoded+GUARD,r->length,RAW)==RAW);
  if(r->encoding==SWAPZ_ENCODING_DELTA64)swapz_unpredict_delta64(decoded+GUARD,restored+GUARD);
  else if(r->encoding==SWAPZ_ENCODING_DELTA64_SHUF8)swapz_unpredict_delta64_shuf8(decoded+GUARD,transform_scratch,restored+GUARD);
  else memcpy(restored+GUARD,decoded+GUARD,RAW);
 }
 uint64_t elapsed=now_ns()-start;CHECK(memcmp(source,restored+GUARD,RAW)==0);
 for(unsigned i=0;i<GUARD;++i)CHECK(decoded[i]==0xa5&&restored[i]==0xa5&&decoded[RAW+GUARD+i]==0xa5&&restored[RAW+GUARD+i]==0xa5);
 return elapsed;
}
static void measure(const struct record *r,unsigned count,struct measurement *m) {
 struct swapz_compressed_page ordered[WIDTH];unsigned seen[PHYSICAL]={0};memset(m,0,sizeof(*m));fresh();
 for(unsigned i=0;i<count;++i){m->encode_ns[i]=r[i].encode_ns;m->payload+=r[i].length;
  if(!r[i].length){++m->zero;++m->chosen[4];CHECK(swapz_discard_page(&authority,FIRST_SLOT+i)==0);}
  else {++m->n;if(r[i].length==RAW){++m->raw;++m->chosen[3];}else {++m->compressed;++m->chosen[r[i].encoding];}}
 }
 const uint64_t submitted_before=engine.submitted_blocks, completed_before=engine.completed_blocks;
 uint64_t start=now_ns();
 unsigned ordered_count=order_pages(r,count,ordered);CHECK(ordered_count==m->n);
 if(m->compressed){swapz_u8 plan[WIDTH],take[WIDTH],extents=0;CHECK(swapz_engine_plan_bounded(ordered,(swapz_u8)m->compressed,(swapz_u8)cap,plan,take,&extents)==0);unsigned planned=0;for(unsigned i=0;i<extents;++i)planned+=plan[i];CHECK(planned<=m->compressed);}
 m->planner_ns=now_ns()-start;start=now_ns();write_pages(ordered,ordered_count);m->write_ns=now_ns()-start;
 for(unsigned i=0;i<count;++i)if(r[i].length){const struct swapz_map *map=&maps[FIRST_SLOT+i];CHECK(map->extent_blocks==1||map->extent_blocks==2||map->extent_blocks==4);CHECK(map->start_block>=cursor&&map->start_block<PHYSICAL);if(!seen[map->start_block]++){m->m+=map->extent_blocks;++m->extent[map->extent_blocks];}}
 m->tail=(unsigned)authority.alignment_hole_blocks_foreground;m->capacity=authority.next_block-cursor;m->requests=write_requests;
 CHECK(m->m==writes&&m->capacity==writes+m->tail&&engine.completed_blocks-completed_before==writes&&engine.submitted_blocks-submitted_before==writes&&m->m<=m->n);
 for(unsigned i=0;i<count;++i){swapz_engine_invalidate_read_cache(&engine);m->decode_ns[i]=verify(r+i,i,1);}m->cold=reads;
 reads=read_requests=0;swapz_engine_invalidate_read_cache(&engine);for(unsigned i=0;i<count;++i)(void)verify(r+i,i,1);m->scan=reads;m->read_requests=read_requests;
 /* Re-write identical content via COW, verify generations and zero invalidation. */
 if(count>1){
  unsigned old_blocks[WIDTH],old_cursor=authority.next_block,old_writes=writes,old_tail=(unsigned)authority.alignment_hole_blocks_foreground;
  for(unsigned i=0;i<count;++i)old_blocks[i]=maps[FIRST_SLOT+i].start_block;
  write_pages(ordered,ordered_count);for(unsigned i=0;i<count;++i){if(!r[i].length)CHECK(swapz_discard_page(&authority,FIRST_SLOT+i)==0);else CHECK(maps[FIRST_SLOT+i].start_block!=old_blocks[i]&&!live[old_blocks[i]]);(void)verify(r+i,i,2);}
  m->overwrite_blocks=writes-old_writes;m->overwrite_tail=(unsigned)authority.alignment_hole_blocks_foreground-old_tail;m->overwrite_capacity=authority.next_block-old_cursor;CHECK(m->overwrite_capacity==m->overwrite_blocks+m->overwrite_tail);
 }
}
static void emit(unsigned count,unsigned selected) {
 for(policy=0;policy<5;++policy){const struct measurement *m=&results[policy];const struct record *r=records[policy==SELECTED?selected:policy];
  printf("%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u",cohort,window,count,cap,cursor,policy,selected,m->n,m->compressed,m->raw,m->zero,m->m,m->tail,m->capacity,m->requests,m->cold,m->scan,m->read_requests,m->extent[1],m->extent[2],m->extent[4],m->payload,m->chosen[0],m->chosen[1],m->chosen[2]);
  printf(",%"PRIu64",%"PRIu64",%u,%u,%u",m->planner_ns,m->write_ns,m->overwrite_blocks,m->overwrite_tail,m->overwrite_capacity);
  for(unsigned i=0;i<count;++i)printf(",%u:%u:%u:%"PRIu64":%"PRIu64,r[i].length,r[i].score,policy==SELECTED?records[BOUNDED][i].attempts:r[i].attempts,m->encode_ns[i],m->decode_ns[i]);
  putchar('\n');
 }
}
int main(int argc,char **argv) {
 generate();
 if(argc==2&&!strcmp(argv[1],"--corpus")){CHECK(fwrite(corpus,1,sizeof(corpus),stdout)==sizeof(corpus));return 0;}
 if(argc==2&&!strcmp(argv[1],"--round144")){CHECK(fread(corpus,1,5U*PAGES*RAW,stdin)==5U*PAGES*RAW&&fgetc(stdin)==EOF);}else CHECK(argc==1);CHECK(swapz_predictor_init()==0);workspace=malloc((size_t)LZ4_sizeofState());CHECK(workspace);
 fprintf(stderr,"LZ4=%s backend=%s codec_scratch_bytes=%zu retained_records_bytes=%zu\n",LZ4_versionString(),swapz_predictor_transform_backend_name(),sizeof(transformed)+sizeof(transform_scratch)+sizeof(candidate)+sizeof(readback)+sizeof(decoded)+sizeof(restored)+(size_t)LZ4_sizeofState(),sizeof(records)+sizeof(bounded_baseline));
 puts("cohort,window,count,cap,cursor,policy,selected,N,compressed,raw,zero,M,tail,C,write_requests,cold_reads,scan_reads,scan_requests,class1,class2,class4,payload,lz4,delta,shuf8,planner_ns,write_ns,overwrite_blocks,overwrite_tail,overwrite_C,page_length:score:attempts:encode_ns:decode_ns...");
 for(cohort=0;cohort<COHORTS;++cohort)for(unsigned profile=0;profile<4;++profile){cap=profile&1U?3:1;cursor=profile&2U?255:0;
  for(unsigned width_index=0;width_index<3;++width_index){const unsigned count=width_index==0?1:width_index==1?(cohort==7U?3U:4U):WIDTH;const unsigned limit=count==1?4:PAGES;
   for(window=0;window<limit;window+=count){for(unsigned p=0;p<4;++p){policy=(window/count+cohort)%2?3-p:p;
    for(unsigned i=0;i<count;++i)select_page(corpus[cohort][window+i],&records[policy][i],policy,count,policy==BOUNDED?bounded_baseline+i:NULL);
    measure(records[policy],count,&results[policy]);
   }
   const struct measurement *a=&results[DEFAULT],*b=&results[BOUNDED],*raw=&results[RAW_ONLY];
   CHECK(raw->n==a->n&&raw->n==b->n&&raw->n==results[ORACLE].n&&raw->m==raw->n&&raw->capacity==raw->n);
   for(unsigned i=0;i<count;++i){const struct record *saved=bounded_baseline+i,*baseline=records[DEFAULT]+i;CHECK(saved->length==baseline->length&&saved->encoding==baseline->encoding&&memcmp(saved->bytes,baseline->bytes,saved->length)==0);}
   unsigned selected=DEFAULT;
   if(b->m<a->m&&b->capacity<a->capacity&&b->m<raw->m&&b->capacity<raw->capacity&&b->m-b->raw<b->compressed)selected=BOUNDED;
   else if(a->compressed && !(a->m<raw->m&&a->capacity<raw->capacity&&a->m-a->raw<a->compressed))selected=RAW_ONLY;
   policy=SELECTED;measure(selected==DEFAULT?bounded_baseline:records[selected],count,&results[SELECTED]);
   for(unsigned i=0;i<count;++i)results[SELECTED].encode_ns[i]=records[BOUNDED][i].encode_ns+(selected==RAW_ONLY?records[RAW_ONLY][i].encode_ns:0); /* charge attempted work and RAW recopy */
   CHECK(results[SELECTED].m==results[selected].m&&results[SELECTED].capacity==results[selected].capacity);
   CHECK(results[SELECTED].capacity<=a->capacity);
   if(results[SELECTED].compressed)CHECK(results[SELECTED].m<raw->m&&results[SELECTED].capacity<raw->capacity&&results[SELECTED].m-results[SELECTED].raw<results[SELECTED].compressed);
   if(count==1)CHECK(selected!=BOUNDED);
   emit(count,selected);
  }}
 }
 free(workspace);fprintf(stderr,"PASS: matched RAM placements, COW generation and guarded decode\n");return 0;
}
