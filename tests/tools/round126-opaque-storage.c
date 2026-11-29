/* SPDX-License-Identifier: GPL-2.0-only */
/* Disabled standalone storage increment. No production caller, decoder or I/O.
 * One external serialized owner; no callbacks, allocation, waits or locks here.
 * All input/output spans are disjoint from pool and each other, valid for call.
 * Identity and lease values are supplied by an independent modeled owner;
 * they are NOT authentication or actual provider references. */
#ifdef __KERNEL__
#error "opaque storage increment is host-only and must not enter Kbuild"
#endif
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define PAGE_BYTES 4096U
#define MAX_COMPRESSED 3568U
#define RECORDS 4U
#define LOGICAL 2U
#define PINS 4U
#define OPAQUE_ACTIVE 0U
#define OPAQUE_ORIGINAL 0x5aU
_Static_assert(OPAQUE_ACTIVE == 0U, "host fixture must remain disabled");

/* Private fixture namespaces; never cast direct tag 2 to original tag 2. */
enum codec_namespace { ORIGINAL = 1, DIRECT = 2 };
enum framing { RAW_LZ4 = 1, RAW_LZO1X = 2, ZSTD_FRAME = 3 };
enum phase { FREE, RESERVED, ISSUED, RECEIPT, LIVE, RETIRED, QUARANTINE };
struct descriptor {
    uint64_t scope, slot, store, source, operation, generation, gc_epoch;
    uint64_t pool, provider, dictionary, lease;
    uint32_t logical, length, decoded, crc, representation;
    uint32_t codec_namespace, codec, version, framing;
    uint8_t digest[32]; /* Independent store-time plaintext SHA, not derived here. */
};
struct record {
    struct descriptor desc;
    uint64_t token, predecessor;
    unsigned readers;
    enum phase phase;
    int first_error;
    bool source_held, gc;
    uint8_t image[PAGE_BYTES];
};
struct pin { uint64_t token, record; };
struct mapping { uint64_t record, generation, store; };
struct storage {
    struct record records[RECORDS];
    struct pin pins[PINS];
    struct mapping maps[LOGICAL];
    uint64_t scope, slots[LOGICAL], sequence, last_operation;
    bool closing;
};
struct receipt {
    uint64_t token, generation, scope;
    unsigned block, bytes;
    int error;
    bool definite, ordered;
};

/* Fresh caller-provisioned storage only; scope never reused across lifetimes. */
static int init(struct storage *s, uint64_t scope, uint64_t first, uint64_t second)
{
    if (!s) return -ENOMEM;
    if (!scope || !first || !second || first == second) return -EINVAL;
    memset(s, 0, sizeof(*s));
    s->scope = scope; s->slots[0] = first; s->slots[1] = second;
    return 0;
}

static uint32_t crc32c(const uint8_t *bytes, size_t length)
{
    uint32_t crc = UINT32_MAX;
    for (size_t index = 0; index < length; ++index) {
        crc ^= bytes[index];
        for (unsigned bit = 0; bit < 8; ++bit)
            crc = (crc >> 1) ^ ((crc & 1U) ? UINT32_C(0x82f63b78) : 0U);
    }
    return ~crc;
}

static bool same_descriptor(const struct descriptor *a, const struct descriptor *b)
{
    return a->scope == b->scope && a->slot == b->slot && a->store == b->store &&
        a->source == b->source && a->operation == b->operation &&
        a->generation == b->generation && a->gc_epoch == b->gc_epoch && a->pool == b->pool &&
        a->provider == b->provider && a->dictionary == b->dictionary && a->lease == b->lease &&
        a->logical == b->logical && a->length == b->length && a->decoded == b->decoded &&
        a->crc == b->crc && a->representation == b->representation &&
        a->codec_namespace == b->codec_namespace && a->codec == b->codec &&
        a->version == b->version && a->framing == b->framing &&
        !memcmp(a->digest, b->digest, sizeof(a->digest));
}

static int validate(const struct storage *s, const struct descriptor *d)
{
    if (!d->length || d->length > MAX_COMPRESSED || d->decoded != PAGE_BYTES ||
        d->representation != OPAQUE_ORIGINAL || d->logical >= LOGICAL)
        return -EINVAL;
    if (!d->scope || d->scope != s->scope || !d->slot || d->slot != s->slots[d->logical] ||
        !d->store || !d->source || !d->operation || !d->generation || !d->gc_epoch)
        return -ESTALE;
    if (!d->pool || !d->provider || !d->lease || d->dictionary || d->version != 1U ||
        !((d->codec_namespace == ORIGINAL && d->codec == 1U && d->framing == RAW_LZ4) ||
          (d->codec_namespace == ORIGINAL && d->codec == 2U && d->framing == RAW_LZO1X) ||
          (d->codec_namespace == DIRECT && d->codec == 2U && d->framing == ZSTD_FRAME)))
        return -EOPNOTSUPP;
    /* Storage carries the digest verbatim; only MM may verify plaintext. */
    uint8_t present = 0;
    for (size_t i = 0; i < sizeof(d->digest); ++i) present |= d->digest[i];
    return present ? 0 : -ENODATA;
}

static struct record *find(struct storage *s, uint64_t token)
{
    if (token)
        for (unsigned i = 0; i < RECORDS; ++i)
            if (s->records[i].phase != FREE && s->records[i].token == token)
                return &s->records[i];
    return NULL;
}

static unsigned block(const struct storage *s, const struct record *r)
{
    /* Fixture data blocks 1..4: never the protected header block 0. */
    return (unsigned)(r - s->records) + 1U;
}

static void reap(struct record *r)
{
    if (r && r->phase == RETIRED && !r->readers && !r->source_held)
        memset(r, 0, sizeof(*r));
}

static int stage(struct storage *s, const struct descriptor *d, const uint8_t *bytes,
                 size_t capacity, struct record *old, uint64_t *token)
{
    struct record *r = NULL;
    int error = validate(s, d);
    if (error) return error;
    if (s->closing) return -ESHUTDOWN;
    if (capacity < d->length) return -EMSGSIZE;
    if (s->sequence == UINT64_MAX) return -EOVERFLOW;
    struct mapping *m = &s->maps[d->logical];
    if (m->generation == UINT64_MAX || d->generation != m->generation + 1U ||
        (old ? m->record != old->token : m->record || d->store <= m->store ||
         d->operation <= s->last_operation || d->gc_epoch != 1U)) return -ESTALE;
    for (unsigned i = 0; i < RECORDS; ++i) {
        struct record *candidate = &s->records[i];
        if (candidate->phase == FREE && !r) r = candidate;
        if (candidate->phase != FREE && candidate->phase != LIVE &&
            candidate->phase != RETIRED && candidate->desc.logical == d->logical)
            return -EBUSY;
    }
    if (!r) return -ENOSPC;
    r->desc = *d;
    r->token = ++s->sequence;
    r->phase = RESERVED;
    r->gc = old != NULL;
    r->source_held = !old;
    if (old) { r->predecessor = old->token; ++old->readers; }
    else s->last_operation = d->operation;
    memcpy(r->image, bytes, d->length);
    memset(r->image + d->length, 0, PAGE_BYTES - d->length);
    *token = r->token;
    return 0;
}

static int reserve(struct storage *s, const struct descriptor *d,
                   const struct descriptor *expected, const uint8_t *bytes,
                   size_t capacity, uint64_t *token)
{
    if (!s || !d || !expected || !bytes || !token) return -EINVAL;
    if (!same_descriptor(d, expected)) return -ESTALE;
    int error = validate(s, d);
    if (error) return error;
    if (capacity < d->length) return -EMSGSIZE;
    if (crc32c(bytes, d->length) != d->crc) return -EBADMSG;
    return stage(s, d, bytes, capacity, NULL, token);
}

static int cancel(struct storage *s, uint64_t token)
{
    struct record *r = find(s, token);
    if (!r || r->phase != RESERVED) return -ESTALE;
    struct record *old = find(s, r->predecessor);
    if (old) { --old->readers; reap(old); }
    /* Cancellation returns credit, not the caller's original source lease. */
    memset(r, 0, sizeof(*r));
    return 0;
}

static int issue(struct storage *s, uint64_t token, const uint8_t **image, unsigned *where)
{
    struct record *r = find(s, token);
    if (!r || r->phase != RESERVED) return -ESTALE;
    if (s->closing) return -ESHUTDOWN;
    r->phase = ISSUED;
    *image = r->image; /* Borrow until receipt; immutable, no lower submission. */
    *where = block(s, r);
    return 0;
}

static int finish(struct storage *s, const struct receipt *receipt)
{
    struct record *r = find(s, receipt->token);
    if (!r || r->phase != ISSUED || receipt->scope != s->scope || receipt->generation != r->desc.generation ||
        receipt->block != block(s, r)) return -ESTALE;
    int error = receipt->error < 0 ? receipt->error :
        (receipt->error || !receipt->definite || !receipt->ordered ||
         receipt->bytes != PAGE_BYTES ? -EIO : 0);
    r->first_error = error;
    r->phase = error ? QUARANTINE : RECEIPT;
    /* No reuse or cleanup of issued uncertain/failed extents in this increment.
     * In particular keep the GC predecessor reference on quarantine. */
    return error;
}

static int publish(struct storage *s, uint64_t token)
{
    struct record *r = find(s, token);
    if (!r) return -ESTALE;
    if (r->phase == QUARANTINE) return r->first_error;
    if (r->phase != RECEIPT) return -ESTALE;
    struct mapping *m = &s->maps[r->desc.logical];
    struct record *old = find(s, r->predecessor);
    if (m->record != r->predecessor || m->generation == UINT64_MAX ||
        r->desc.generation != m->generation + 1U ||
        (r->gc && (!old || old->phase != LIVE || !old->readers))) {
        r->first_error = -ESTALE; r->phase = QUARANTINE; return -ESTALE;
    }
    /* Only staged fixture map publication. NOT native slot publication. */
    m->record = token; m->generation = r->desc.generation; m->store = r->desc.store;
    r->phase = LIVE;
    if (old) { old->phase = RETIRED; --old->readers; reap(old); }
    return 0;
}

/* Explicit modeled native commit confirmation; storage never ACKs or frees MM. */
static int source_release(struct storage *s, uint64_t token, bool native_committed)
{
    struct record *r = find(s, token);
    if (!r || r->phase != LIVE || !r->source_held || !native_committed) return -ESTALE;
    r->source_held = false;
    return 0;
}

static int pin_current(struct storage *s, unsigned logical, uint64_t *token)
{
    if (logical >= LOGICAL || s->closing) return -EINVAL;
    struct record *r = find(s, s->maps[logical].record);
    if (!r || r->phase != LIVE || r->source_held) return -ESTALE;
    if (s->sequence == UINT64_MAX) return -EOVERFLOW;
    for (unsigned i = 0; i < PINS; ++i)
        if (!s->pins[i].token) {
            s->pins[i] = (struct pin){++s->sequence, r->token};
            ++r->readers; *token = s->pins[i].token; return 0;
        }
    return -ENOSPC;
}

static struct pin *find_pin(struct storage *s, uint64_t token)
{
    if (token)
        for (unsigned i = 0; i < PINS; ++i)
            if (s->pins[i].token == token) return &s->pins[i];
    return NULL;
}

static int put(struct storage *s, uint64_t token)
{
    struct pin *p = find_pin(s, token);
    if (!p) return -ESTALE;
    struct record *r = find(s, p->record);
    if (!r || !r->readers) return -ESTALE;
    *p = (struct pin){0}; --r->readers; reap(r); return 0;
}

static int verify_read(struct storage *s, uint64_t pin, const struct receipt *receipt,
                       const uint8_t *lower, size_t capacity, struct record **verified)
{
    struct pin *p = find_pin(s, pin);
    struct record *r = p ? find(s, p->record) : NULL;
    if (!r || (r->phase != LIVE && r->phase != RETIRED) || receipt->token != pin ||
        receipt->scope != s->scope || receipt->generation != r->desc.generation || receipt->block != block(s, r)) return -ESTALE;
    struct record *current = find(s, s->maps[r->desc.logical].record);
    if (!current || current->desc.store != r->desc.store ||
        current->desc.source != r->desc.source) return -ESTALE;
    if (receipt->error < 0) return receipt->error;
    if (receipt->error || !receipt->definite || receipt->bytes != PAGE_BYTES) return -EIO;
    if (capacity < PAGE_BYTES) return -EMSGSIZE;
    if (crc32c(lower, r->desc.length) != r->desc.crc) return -EBADMSG;
    for (size_t i = r->desc.length; i < PAGE_BYTES; ++i)
        if (lower[i]) return -EBADMSG;
    *verified = r; return 0;
}

static int read_bytes(struct storage *s, uint64_t pin, const struct receipt *receipt,
                      const uint8_t *lower, size_t capacity, uint8_t *out, size_t out_capacity,
                      struct descriptor *snapshot)
{
    struct record *r = NULL;
    int error = verify_read(s, pin, receipt, lower, capacity, &r);
    if (error) return error;
    if (out_capacity < r->desc.length) return -EMSGSIZE;
    memcpy(out, lower, r->desc.length); *snapshot = r->desc; return 0;
}

static int relocate(struct storage *s, uint64_t pin, const struct receipt *receipt,
                    const uint8_t *lower, size_t capacity, uint64_t *token)
{
    struct pin *p = find_pin(s, pin);
    struct record *old = p ? find(s, p->record) : NULL;
    if (!old || old->phase != LIVE || old->source_held || old->desc.generation == UINT64_MAX ||
        old->desc.gc_epoch == UINT64_MAX)
        return -ESTALE;
    /* Validate exact old lower bytes before taking a new credit. The caller's
     * existing pin remains owned, and stage retains an independent GC debt. */
    struct record *verified = NULL;
    int error = verify_read(s, pin, receipt, lower, capacity, &verified);
    if (error) return error;
    if (verified != old) return -ESTALE;
    struct descriptor d = old->desc; ++d.generation; ++d.gc_epoch;
    return stage(s, &d, lower, capacity, old, token);
}

static int retire(struct storage *s, unsigned logical, uint64_t token)
{
    if (logical >= LOGICAL || s->maps[logical].record != token) return -ESTALE;
    struct record *r = find(s, token);
    if (!r || r->phase != LIVE || r->source_held) return -EBUSY;
    for (unsigned i = 0; i < RECORDS; ++i)
        if (s->records[i].phase != FREE && s->records[i].predecessor == token &&
            s->records[i].phase != LIVE && s->records[i].phase != RETIRED) return -EBUSY;
    s->maps[logical].record = 0; r->phase = RETIRED; reap(r); return 0;
}

static int close_storage(struct storage *s)
{
    s->closing = true;
    for (unsigned i = 0; i < RECORDS; ++i)
        if (s->records[i].phase != FREE) return -EBUSY;
    return 0;
}

/* Deterministic fake lower memory belongs to fixture, never to storage. */
struct fixture { struct storage s; uint8_t lower[RECORDS][PAGE_BYTES]; };
static unsigned checks, cases;
#define CHECK(x) do { ++checks; if (!(x)) { \
    fprintf(stderr, "FAIL line=%d case=%u: %s\n", __LINE__, cases, #x); exit(1); } } while (0)
#define CASE() (++cases)
static struct descriptor sample(const uint8_t *bytes, uint32_t length)
{
    struct descriptor d = {.scope=7, .slot=31, .store=1, .source=91, .operation=1,
        .generation=1, .gc_epoch=1, .pool=3, .provider=5, .lease=9, .logical=0,
        .length=length, .decoded=PAGE_BYTES, .crc=crc32c(bytes, length),
        .representation=OPAQUE_ORIGINAL, .codec_namespace=ORIGINAL, .codec=1,
        .version=1, .framing=RAW_LZ4, .digest={1,2,3}};
    return d;
}
static void fresh(struct fixture *f)
{
    memset(f, 0, sizeof(*f)); CHECK(init(&f->s,7,31,32)==0);
}
static struct receipt submit(struct fixture *f, uint64_t token)
{
    const uint8_t *image = NULL; unsigned where = 0;
    CHECK(issue(&f->s,token,&image,&where)==0);
    CHECK(where && where <= RECORDS);
    memcpy(f->lower[where-1U],image,PAGE_BYTES);
    struct record *r = find(&f->s,token);
    CHECK(r && !memcmp(image,f->lower[where-1U],PAGE_BYTES));
    return (struct receipt){token,r->desc.generation,f->s.scope,where,PAGE_BYTES,0,true,true};
}
static uint64_t live(struct fixture *f, const struct descriptor *d, const uint8_t *bytes)
{
    uint64_t token=0;
    CHECK(reserve(&f->s,d,d,bytes,d->length,&token)==0);
    CHECK(publish(&f->s,token)==-ESTALE);
    struct receipt receipt=submit(f,token);
    CHECK(finish(&f->s,&receipt)==0);
    CHECK(finish(&f->s,&receipt)==-ESTALE);
    CHECK(publish(&f->s,token)==0);
    CHECK(publish(&f->s,token)==-ESTALE);
    CHECK(source_release(&f->s,token,false)==-ESTALE);
    CHECK(source_release(&f->s,token,true)==0);
    CHECK(source_release(&f->s,token,true)==-ESTALE);
    return token;
}
static struct receipt read_receipt(struct fixture *f, uint64_t pin)
{
    struct pin *p=find_pin(&f->s,pin); CHECK(p);
    struct record *r=find(&f->s,p->record); CHECK(r);
    return (struct receipt){pin,r->desc.generation,f->s.scope,block(&f->s,r),PAGE_BYTES,0,true,true};
}

int main(void)
{
    struct fixture f; uint8_t bytes[PAGE_BYTES], out[PAGE_BYTES];
    for (size_t i=0;i<sizeof(bytes);++i) bytes[i]=(uint8_t)(i*13U+7U);
    CASE(); CHECK(crc32c((const uint8_t *)"123456789",9)==UINT32_C(0xe3069283));
    CHECK(init(NULL,7,31,32)==-ENOMEM); CHECK(init(&f.s,7,31,31)==-EINVAL);
    const uint32_t lengths[]={0,1,3568,3569,4095,4096};
    for (size_t i=0;i<sizeof(lengths)/sizeof(lengths[0]);++i) {
        CASE(); fresh(&f); struct descriptor d=sample(bytes,lengths[i]); uint64_t token=123;
        int error=reserve(&f.s,&d,&d,bytes,sizeof(bytes),&token);
        if (lengths[i]==1 || lengths[i]==3568) {
            CHECK(error==0); CHECK(cancel(&f.s,token)==0); CHECK(cancel(&f.s,token)==-ESTALE);
        } else { CHECK(error==-EINVAL); CHECK(token==123); }
        CHECK(close_storage(&f.s)==0);
    }
    /* Independently supplied identity and digest must match every dimension. */
    for (unsigned i=0;i<21;++i) {
        CASE(); fresh(&f); struct descriptor d=sample(bytes,100), wrong=d; uint64_t token=123;
        switch(i) {
        case 0: ++wrong.scope; break; case 1: ++wrong.slot; break;
        case 2: ++wrong.store; break; case 3: ++wrong.source; break;
        case 4: ++wrong.operation; break; case 5: ++wrong.generation; break;
        case 6: ++wrong.gc_epoch; break; case 7: ++wrong.pool; break;
        case 8: ++wrong.provider; break; case 9: ++wrong.dictionary; break;
        case 10: ++wrong.lease; break; case 11: ++wrong.logical; break;
        case 12: ++wrong.length; break; case 13: ++wrong.decoded; break;
        case 14: ++wrong.crc; break; case 15: ++wrong.representation; break;
        case 16: ++wrong.codec_namespace; break; case 17: ++wrong.codec; break;
        case 18: ++wrong.version; break; case 19: ++wrong.framing; break;
        default: ++wrong.digest[0]; break;
        }
        CHECK(reserve(&f.s,&wrong,&d,bytes,sizeof(bytes),&token)==-ESTALE);
        CHECK(token==123); CHECK(close_storage(&f.s)==0);
    }
    CASE(); fresh(&f); struct descriptor d=sample(bytes,100); uint64_t token=0;
    CHECK(reserve(&f.s,&d,&d,bytes,99,&token)==-EMSGSIZE);
    d.crc^=1U; CHECK(reserve(&f.s,&d,&d,bytes,100,&token)==-EBADMSG); d.crc^=1U;
    d.codec=2; CHECK(reserve(&f.s,&d,&d,bytes,100,&token)==-EOPNOTSUPP);
    d.framing=RAW_LZO1X; CHECK(reserve(&f.s,&d,&d,bytes,100,&token)==0);
    CHECK(cancel(&f.s,token)==0); ++d.operation; d.codec_namespace=DIRECT; d.framing=ZSTD_FRAME;
    CHECK(reserve(&f.s,&d,&d,bytes,100,&token)==0); CHECK(cancel(&f.s,token)==0);
    ++d.operation; memset(d.digest,0,sizeof(d.digest)); CHECK(reserve(&f.s,&d,&d,bytes,100,&token)==-ENODATA);
    CHECK(close_storage(&f.s)==0);
    /* Failed, short, uncertain and unordered issued receipts quarantine. */
    for (unsigned i=0;i<5;++i) {
        CASE(); fresh(&f); d=sample(bytes,100); CHECK(reserve(&f.s,&d,&d,bytes,100,&token)==0);
        CHECK(source_release(&f.s,token,true)==-ESTALE); struct receipt r=submit(&f,token);
        CHECK(cancel(&f.s,token)==-ESTALE); struct receipt stale=r; ++stale.generation;
        CHECK(finish(&f.s,&stale)==-ESTALE); stale=r; ++stale.scope;
        CHECK(finish(&f.s,&stale)==-ESTALE); stale=r; ++stale.block;
        CHECK(finish(&f.s,&stale)==-ESTALE); stale=r; ++stale.token;
        CHECK(finish(&f.s,&stale)==-ESTALE); CHECK(find(&f.s,token)->phase==ISSUED);
        if(i==0) r.error=-ENOSPC; else if(i==1) r.bytes=PAGE_BYTES-1U;
        else if(i==2) r.definite=false; else if(i==3) r.ordered=false; else r.error=1;
        int expected=i==0?-ENOSPC:-EIO;
        CHECK(finish(&f.s,&r)==expected); CHECK(publish(&f.s,token)==expected);
        CHECK(find(&f.s,token)->source_held); CHECK(!f.s.maps[0].record);
        CHECK(source_release(&f.s,token,true)==-ESTALE); CHECK(close_storage(&f.s)==-EBUSY);
    }
    CASE(); fresh(&f); d=sample(bytes,3568); CHECK(reserve(&f.s,&d,&d,bytes,sizeof(bytes),&token)==0);
    CHECK(close_storage(&f.s)==-EBUSY); const uint8_t *image=NULL; unsigned where=0;
    CHECK(issue(&f.s,token,&image,&where)==-ESHUTDOWN); CHECK(cancel(&f.s,token)==0);
    CHECK(close_storage(&f.s)==0); CHECK(reserve(&f.s,&d,&d,bytes,sizeof(bytes),&token)==-ESHUTDOWN);
    CASE(); fresh(&f); d=sample(bytes,3568); token=live(&f,&d,bytes);
    uint64_t pin=0, destination=0; CHECK(pin_current(&f.s,0,&pin)==0);
    struct receipt r=read_receipt(&f,pin); struct descriptor snapshot={0};
    memset(out,0xa5,sizeof(out)); CHECK(read_bytes(&f.s,pin,&r,f.lower[r.block-1U],PAGE_BYTES,out,sizeof(out),&snapshot)==0);
    CHECK(same_descriptor(&snapshot,&d)); CHECK(!memcmp(out,bytes,d.length)); CHECK(out[d.length]==0xa5);
    for (size_t i=d.length;i<PAGE_BYTES;++i) CHECK(f.lower[r.block-1U][i]==0);
    for(unsigned i=0;i<7;++i) {
        CASE(); struct receipt bad=r; size_t capacity=PAGE_BYTES, out_capacity=sizeof(out); int expected=-EIO;
        if(i==0) {++bad.token; expected=-ESTALE;} else if(i==1) {bad.error=-ENOSPC;expected=-ENOSPC;}
        else if(i==2) --bad.bytes; else if(i==3) {--capacity;expected=-EMSGSIZE;}
        else if(i==4) {out_capacity=1;expected=-EMSGSIZE;} else if(i==5) {f.lower[r.block-1U][0]^=1;expected=-EBADMSG;}
        else {f.lower[r.block-1U][d.length]=1;expected=-EBADMSG;}
        memset(out,0xa5,sizeof(out)); snapshot=d;
        CHECK(read_bytes(&f.s,pin,&bad,f.lower[r.block-1U],capacity,out,out_capacity,&snapshot)==expected);
        CHECK(same_descriptor(&snapshot,&d)); for(size_t j=0;j<sizeof(out);++j) CHECK(out[j]==0xa5);
        if(i==5) f.lower[r.block-1U][0]^=1;
        if(i==6) f.lower[r.block-1U][d.length]=0;
    }
    CASE(); CHECK(relocate(&f.s,pin,&r,f.lower[r.block-1U],PAGE_BYTES,&destination)==0);
    CHECK(retire(&f.s,0,token)==-EBUSY); CHECK(cancel(&f.s,destination)==0);
    CHECK(relocate(&f.s,pin,&r,f.lower[r.block-1U],PAGE_BYTES,&destination)==0);
    struct receipt moved=submit(&f,destination); CHECK(finish(&f.s,&moved)==0);
    CHECK(f.s.maps[0].record==token); CHECK(publish(&f.s,destination)==0);
    CHECK(find(&f.s,token)->phase==RETIRED); CHECK(find(&f.s,destination)->desc.gc_epoch==2);
    CHECK(read_bytes(&f.s,pin,&r,f.lower[r.block-1U],PAGE_BYTES,out,sizeof(out),&snapshot)==0);
    CHECK(!memcmp(out,bytes,d.length)); CHECK(!memcmp(f.lower[r.block-1U],f.lower[moved.block-1U],PAGE_BYTES));
    CHECK(put(&f.s,pin)==0); CHECK(put(&f.s,pin)==-ESTALE); CHECK(!find(&f.s,token));
    CHECK(retire(&f.s,0,token)==-ESTALE); CHECK(retire(&f.s,0,destination)==0); CHECK(close_storage(&f.s)==0);
    CASE(); fresh(&f); d=sample(bytes,1); token=live(&f,&d,bytes);
    uint64_t pins[PINS]; for(unsigned i=0;i<PINS;++i) CHECK(pin_current(&f.s,0,&pins[i])==0);
    CHECK(pin_current(&f.s,0,&pin)==-ENOSPC); CHECK(close_storage(&f.s)==-EBUSY);
    CHECK(retire(&f.s,0,token)==0); CHECK(close_storage(&f.s)==-EBUSY);
    for(unsigned i=0;i<PINS;++i) CHECK(put(&f.s,pins[i])==0);
    CHECK(close_storage(&f.s)==0);
    CASE(); fresh(&f); d=sample(bytes,100); token=live(&f,&d,bytes);
    CHECK(pin_current(&f.s,0,&pin)==0); r=read_receipt(&f,pin);
    CHECK(relocate(&f.s,pin,&r,f.lower[r.block-1U],PAGE_BYTES,&destination)==0);
    CHECK(put(&f.s,pin)==0); moved=submit(&f,destination); moved.error=-EIO;
    CHECK(finish(&f.s,&moved)==-EIO); CHECK(publish(&f.s,destination)==-EIO);
    CHECK(f.s.maps[0].record==token); CHECK(find(&f.s,token)->readers==1);
    CHECK(retire(&f.s,0,token)==-EBUSY); CHECK(close_storage(&f.s)==-EBUSY);
    CASE(); fresh(&f); d=sample(bytes,100); token=live(&f,&d,bytes);
    for(unsigned i=0;i<RECORDS-1U;++i) {
        CHECK(pin_current(&f.s,0,&pins[i])==0); r=read_receipt(&f,pins[i]);
        CHECK(relocate(&f.s,pins[i],&r,f.lower[r.block-1U],PAGE_BYTES,&destination)==0);
        moved=submit(&f,destination); CHECK(finish(&f.s,&moved)==0); CHECK(publish(&f.s,destination)==0); token=destination;
    }
    CHECK(pin_current(&f.s,0,&pins[PINS-1U])==0); r=read_receipt(&f,pins[PINS-1U]);
    CHECK(relocate(&f.s,pins[PINS-1U],&r,f.lower[r.block-1U],PAGE_BYTES,&destination)==-ENOSPC);
    CHECK(f.s.maps[0].record==token); for(unsigned i=0;i<PINS;++i) CHECK(put(&f.s,pins[i])==0);
    CHECK(retire(&f.s,0,token)==0); CHECK(close_storage(&f.s)==0);
    CASE(); fresh(&f); d=sample(bytes,100); token=live(&f,&d,bytes); CHECK(pin_current(&f.s,0,&pin)==0);
    r=read_receipt(&f,pin); CHECK(retire(&f.s,0,token)==0); ++d.generation; ++d.operation;
    CHECK(reserve(&f.s,&d,&d,bytes,100,&destination)==-ESTALE); ++d.store; ++d.source;
    destination=live(&f,&d,bytes); CHECK(read_bytes(&f.s,pin,&r,f.lower[r.block-1U],PAGE_BYTES,out,sizeof(out),&snapshot)==-ESTALE);
    CHECK(put(&f.s,pin)==0); CHECK(retire(&f.s,0,destination)==0); CHECK(close_storage(&f.s)==0);
    CASE(); fresh(&f); d=sample(bytes,100); f.s.sequence=UINT64_MAX;
    CHECK(reserve(&f.s,&d,&d,bytes,100,&token)==-EOVERFLOW); CHECK(close_storage(&f.s)==0);
    CASE(); fresh(&f); d=sample(bytes,100); struct descriptor expected=d;
    CHECK(reserve(&f.s,&d,&expected,bytes,sizeof(bytes),&token)==0);
    CHECK(reserve(&f.s,&d,&expected,bytes,sizeof(bytes),&destination)==-ESTALE);
    bytes[0]^=1; r=submit(&f,token); bytes[0]^=1;
    CHECK(!memcmp(f.lower[r.block-1U],bytes,d.length)); CHECK(finish(&f.s,&r)==0);
    CHECK(publish(&f.s,token)==0); CHECK(pin_current(&f.s,0,&pin)==-ESTALE);
    CHECK(retire(&f.s,0,token)==-EBUSY); CHECK(source_release(&f.s,token,true)==0);
    struct descriptor second=sample(bytes,1); second.logical=1; second.slot=32; second.operation=2;
    destination=live(&f,&second,bytes); CHECK(f.s.maps[0].record==token);
    CHECK(f.s.maps[1].record==destination); CHECK(retire(&f.s,1,destination)==0);
    CHECK(retire(&f.s,0,token)==0); CHECK(close_storage(&f.s)==0);
    printf("PASS opaque storage host only cases=%u checks=%u storage=%zu record=%zu descriptor=%zu pin=%zu AUTH=0\n",cases,checks,sizeof(struct storage),sizeof(struct record),sizeof(struct descriptor),sizeof(struct pin));
    return 0;
}
