/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef SWAPZ_HOST_UNALIGNED_H
#define SWAPZ_HOST_UNALIGNED_H
#include "kernel.h"
static inline uint16_t get_unaligned_le16(const unsigned char *p)
{
    return (uint16_t)((uint16_t)p[0] | ((uint16_t)p[1] << 8));
}
static inline uint32_t get_unaligned_le32(const unsigned char *p)
{
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}
static inline void put_unaligned_le32(uint32_t value, unsigned char *p)
{
    for (unsigned i=0; i<4; ++i) p[i]=(unsigned char)(value >> (8u*i));
}
static inline u32 host_get32(const void *p) { u32 v; memcpy(&v,p,sizeof(v)); return v; }
static inline u64 host_get64(const void *p) { u64 v; memcpy(&v,p,sizeof(v)); return v; }
static inline void host_put32(u32 v,void *p) { memcpy(p,&v,sizeof(v)); }
static inline void host_put64(u64 v,void *p) { memcpy(p,&v,sizeof(v)); }
#define get_unaligned(p) _Generic((p), const u32*:host_get32,u32*:host_get32,const u64*:host_get64,u64*:host_get64)(p)
#define put_unaligned(v,p) _Generic((p),u32*:host_put32,u64*:host_put64)(v,p)
#endif
