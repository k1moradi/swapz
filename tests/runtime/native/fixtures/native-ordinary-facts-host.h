/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef SWAPZ_NATIVE_ORDINARY_FACTS_HOST_H
#define SWAPZ_NATIVE_ORDINARY_FACTS_HOST_H

/* Explicit host boundary: pthread locks and C atomics stand in for the kernel
 * primitives, not for the recorder algorithm. No kernel/device execution. */
#include <assert.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdatomic.h>
#include <stdlib.h>
#include <string.h>
#include <pthread.h>
#include <errno.h>

typedef uint8_t u8;
typedef uint32_t u32;
typedef uint64_t u64;
#define U64_MAX UINT64_MAX
typedef _Atomic int atomic_t;
#define ATOMIC_INIT(value) (value)
#define atomic_read(value) atomic_load(value)
#define atomic_set(pointer, value) atomic_store(pointer, value)
#define atomic_or(bits, pointer) ((void)atomic_fetch_or(pointer, bits))
#define atomic_andnot(bits, pointer) ((void)atomic_fetch_and(pointer, ~(bits)))
#define DEFINE_RAW_SPINLOCK(name) pthread_mutex_t name = PTHREAD_MUTEX_INITIALIZER
#define DEFINE_MUTEX(name) pthread_mutex_t name = PTHREAD_MUTEX_INITIALIZER
#define mutex_lock(lock) assert(pthread_mutex_lock(lock) == 0)
#define mutex_unlock(lock) assert(pthread_mutex_unlock(lock) == 0)
#define raw_spin_lock_irqsave(lock, flags) do { (flags) = 0; mutex_lock(lock); } while (0)
#define raw_spin_unlock_irqrestore(lock, flags) do { (void)(flags); mutex_unlock(lock); } while (0)
static bool host_trylock(pthread_mutex_t *lock);
#define raw_spin_trylock_irqsave(lock, flags) ((flags) = 0, host_trylock(lock))
#define smp_store_release(pointer, value) __atomic_store_n(pointer, value, __ATOMIC_RELEASE)
#define smp_load_acquire(pointer) __atomic_load_n(pointer, __ATOMIC_ACQUIRE)
#define GFP_KERNEL 0
static void *host_allocate(size_t count, size_t size);
static void host_release(void *pointer);
#define kvcalloc(count, size, flags) ((void)(flags), host_allocate(count, size))
#define kvfree(pointer) host_release(pointer)
static inline void memzero_explicit(void *pointer, size_t size)
{
	volatile u8 *bytes = pointer;

	while (size--)
		*bytes++ = 0;
}
#endif
