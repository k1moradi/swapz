/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef SWAPZ_HOST_KERNEL_H
#define SWAPZ_HOST_KERNEL_H
#include <stddef.h>
#include <stdint.h>
#include <string.h>
typedef uint32_t u32;
typedef uint64_t u64;
#define likely(x) (x)
#define unlikely(x) (x)
#define noinline __attribute__((noinline))
#define min(a,b) ((a)<(b)?(a):(b))
#define min_t(type,a,b) ((type)(a)<(type)(b)?(type)(a):(type)(b))
#define ALIGN(x,a) (((x)+((a)-1u))&~((uintptr_t)((a)-1u)))
#define IS_ALIGNED(x,a) (((x)&((a)-1u))==0)
#define BUILD_BUG_ON(x) _Static_assert(!(x), "kernel build invariant")
#endif
