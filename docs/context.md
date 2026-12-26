# Linux memory, swap, zswap and swapz: technical context

How Linux reclaims memory, swaps, and hands I/O to swapz. This is background for
changing the code. It is not a list of rules, results or tasks.

**Current contracts (linked rather than restated):** [VISION.md](VISION.md) defines the
immutable product/module/SWZ names and three testing tiers: `make fast_test`,
`make test` and `make test_full`. [AGENTS.md](../AGENTS.md) and
[AGENT_CONTEXT.md](AGENT_CONTEXT.md) govern device use and reboots.
[coding_standards.md](coding_standards.md) holds the invariants.

The Linux functions named here were read in tag `v7.0` and on `master` at `c339f401`.
Kernel internals are not a stable interface; check the running kernel's source before
relying on them.

## 1. Pages, folios and extents

- A block device has sectors, not files. Swap BIOs carry no file names, processes or
  allocations.
- A **folio** is the kernel's unit of page ownership: one or more contiguous 4 KiB
  pages. It can be split, migrated, freed and reused, so a folio pointer is not an
  identity.
- One 4 KiB page can hold many program objects, and one object can span many pages.

```text
program objects -> virtual memory areas -> pages in folios -> swap entry
  -> swap BIO -> swapz logical 4 KiB page -> payload in a 4/8/16 KiB extent
```

## 2. What is reclaimed

| Memory | What reclaim does |
| --- | --- |
| Clean file page | Drops it; reads the file again later |
| Dirty file page | Writes it to its file |
| Anonymous memory (heap, stack) | Swaps it out |
| Shared memory and `tmpfs` | Can be swapped out |
| Locked, pinned or unevictable | Not swapped |

`kswapd` reclaims when free memory runs low. Allocations can also reclaim directly, and
cgroup limits start reclaim of their own. The task that triggers reclaim is usually not
the owner of the page.

## 3. Swap-out and swap-in

```text
memory pressure -> reclaim picks a folio -> swap entry and swap cache
  -> swap_writeout()
       zero-filled folio?        recorded in the zeromap, no I/O
       zswap_store() accepts?    stays compressed in RAM, no I/O
       otherwise                 swap BIO -> Device Mapper -> swapz_map()
```

- Memory is released only when the write has completed. If a swap write fails, Linux
  marks the folio dirty again and keeps the RAM copy. A target that reports success too
  early destroys that recovery path.
- In v7.0 each swap write carries one folio. Newer kernels can merge neighbouring folios
  into one BIO.
- Reclaim writes asynchronously and can be deep. Closed-loop QD1 tests do not represent
  it.
- Swap-in looks in the swap cache, then in zswap, then reads the device. Readahead can
  read neighbours, so a device READ is not always a page fault.
- Zero pages, zswap hits and swap-cache hits never reach swapz.

Sources: [`mm/page_io.c`](https://github.com/torvalds/linux/blob/v7.0/mm/page_io.c),
[`mm/vmscan.c`](https://github.com/torvalds/linux/blob/v7.0/mm/vmscan.c),
[`mm/swapfile.c`](https://github.com/torvalds/linux/blob/v7.0/mm/swapfile.c),
[`mm/swap_state.c`](https://github.com/torvalds/linux/blob/v7.0/mm/swap_state.c).

## 4. What Device Mapper gives to swapz

`swapz_map()` sees the operation, sector, size, flags and pages of a BIO. It does not see
the process, address, file, page age or whether zswap was involved. `REQ_SWAP` marks swap
writes in general; swap reads need not carry it. `current` is whoever submitted the I/O.

swapz limits BIOs to one 4 KiB page. Splitting keeps the page references, so a page from
a large folio can still be recognized while its BIO is alive.

**Inside `->map`.** The block layer queues any BIO submitted during `->map` and
dispatches it only after `->map` returns. Waiting there for lower I/O can never finish.
swapz therefore only queues and prepares a page there; the worker does all device I/O.

**What swapz keeps in RAM:** the mapping, generations, extent sequences, payload offsets,
lengths, encodings, CRCs, segment accounting and GC lists. Also a 64-slot preparation
pool, the immutable run being written, and payload caches. `read_metadata_cache` is a
historical name: it caches payload blocks. None of it can be rebuilt from the partition,
so a reboot or hibernation loses the swap contents.

**RAM cost:** 4 bytes per physical block and 37 bytes per 1 MiB segment, always: 18 MB for
the 16 GiB partition on the Lubuntu host. Then 28 bytes for each page of swap that zswap has
handed over, in chunks of 128 neighbouring pages: up to 105 MB more when all of it is in use.
Fixed buffers take another 4 MB. Reading ahead adds up to 7 MB, which go back 30 seconds
after their last use. `authority_metadata_ram` shows the current amount and
`authority_metadata_ram_max` the limit.

## 5. zswap in front of swapz

zswap is a compressed cache in RAM. A page reaches swapz in two ways:

1. **zswap does not store it.** Reasons include limits, memory pressure, allocation
   failure and poor compression. The page goes to the device as a normal swap write.
2. **zswap evicts it.** `zswap_writeback_entry()` decompresses the entry into a
   swap-cache folio, frees the compressed copy and submits a normal swap write.

In both cases swapz receives the original 4 KiB. It compresses the page again and packs
it with others. This costs CPU twice but needs no kernel change, and swapz saves the
device traffic that zswap alone cannot.

swapz cannot tell the two cases apart. The markers that Linux sets on evicted folios have
other uses and differ between versions, so no policy may depend on them. Passing
compressed bytes directly would need a new kernel interface, a compatible decoder and
shared ownership of the entry. That idea is closed.

To see the cooperation, compare zswap's `written_back_pages` and `zswpwb` with the target's
`logical_write` over the same interval. `tests/tools/zswap-cooperation.py` does this and
checks every page.

**Who uses what.** zswap and swapz do not compete for work: a page goes to swapz only when
zswap gives it up. On 2026-12-25, with 1.8 GB in swap, zswap held 1,265 MB of it in 397 MB of
RAM, and swapz had been handed 665 pages. Its processor cost is small beside the device: about
15,000 instructions for a page that does not compress and 40,000 for one that does. They did
compete for RAM: swapz kept 122 MB of tables for a full swap area, almost a third of what
zswap used. Since the map grows with use, that is 18 MB, and the rest is left to zswap and the
programs. zswap needs no smaller limit: its shrinker follows the pressure, and
`pool_limit_hit` was 0.

**Use zstd in zswap, not inside swapz.** zswap stores entries in small size steps, so a
better ratio keeps more pages in RAM and fewer reach swapz. swapz writes whole 4 KiB
blocks, so its size per page stays the same. Measured on the USB stick on 2026-12-24, two
loads that need 2 and 2.5 times their memory limit, four runs each, means:

| | Compile, LZ4 | Compile, zstd | Data, LZ4 | Data, zstd |
| --- | --- | --- | --- | --- |
| Time | 136 s | 62 s | 50 s | 38 s |
| CPU time | 46 s | 54 s | 12 s | 18 s |
| Written to the partition | 112 MiB | 60 MiB | 62 MiB | 19 MiB |
| Read from the partition | 437 MiB | 23 MiB | 109 MiB | 7 MiB |
| Written per MiB that reached swapz | 0.41 | 0.40 | 0.27 | 0.27 |

The written and read amounts of the two compressors never overlapped; the times of the data
load did. `zswap.enabled=1` on the kernel command line turns zswap on. A tmpfiles.d line
selects zstd at boot and loads its module:

~~~text
w- /sys/module/zswap/parameters/compressor - - - - zstd
~~~

**swapz writes much less than ordinary swap behind the same zswap.** The same two loads with
zstd on the same partition, 2026-12-24, order swapz, ordinary, ordinary, swapz, four runs
each, means:

| | Compile, ordinary | Compile, swapz | Data, ordinary | Data, swapz |
| --- | --- | --- | --- | --- |
| Pages that left zswap | 155 MiB | 151 MiB | 68 MiB | 68 MiB |
| Written to the partition | 155 MiB | 60 MiB | 68 MiB | 18 MiB |
| Write commands | 35,700 | 700 | 4,800 | 360 |
| Read from the partition | 7 MiB | 24 MiB | 1.3 MiB | 4.6 MiB |

swapz reads more because it reads ahead in 128 KiB chunks. In its last four runs 714 chunks
replaced 2,535 single reads, and a chunk took 2.6 ms where a single read took 2.1 ms.

The times are no clean measurement, because other builds ran during 14 of the 16 runs. The
compile took 50 to 404 s with swapz and 295 to 488 s with ordinary swap; the data load took
30 to 65 s and 56 to 366 s. In the only quiet run of each kind the compile took 50 s with
swapz and 488 s with ordinary swap.

## 6. systemd and swap

- systemd creates a swap unit from each `/etc/fstab` line, and one more for each other
  device name of an active swap area. The extra units have no file and start nothing.
- It keeps an empty placeholder, `LoadState=not-found`, for each unit that another unit
  mentions, even only for ordering.
- `Conflicts=` works in both directions, and the stop can survive when the start is
  dropped. An enabled unit that conflicts with a swap unit can therefore turn swap off
  whenever an unrelated service starts.
- `swap.target` is ordered before `basic.target`. A unit with default dependencies that
  `swap.target` wants creates a cycle, and systemd breaks it by deleting jobs.

## 7. Folio locality

Idea 113 in the [ROADMAP](ROADMAP.md#open-ideas) asks whether pages of one folio are later
read back together, so that packing them side by side would help. Points to respect if
anyone measures it:

- The folio that was written and the folio that is later read into are different. Match
  them by logical page and committed generation, never by pointer.
- Observe a folio only while its BIO is alive, and never keep a reference to it.
- Record an association only after publication, in a small volatile table. Overwrite,
  DISCARD, zero elision, GC and eviction invalidate it. A missing entry means unknown.
- Swap-offset neighbours, arrival order and readahead explain much of the same effect.
  Control for them.
- A huge-page test buffer is not evidence of related program data.
- Placement may only swap records of equal encoded length, and only if the whole run
  keeps its bytes, extents, requests and tail waste. It must never wait for a page.

## 8. A nearly full swap

Swap space that Linux has freed is not free for swapz. Linux sends a DISCARD only when all
512 slots of a cluster (2 MiB) are free, and swapz cannot see single freed slots on a stock
kernel. Until the cluster is empty or a slot is written again, GC keeps moving the dead page.

Measured on the USB stick on 2026-12-24 behind zswap, with 14,200 MiB of incompressible pages
from one program with a 1 GiB memory limit and eight threads:

| Phase | Result |
| --- | --- |
| Fill to 94% | 3 h 50 min, about 1 MiB/s: the stick's sustained write speed. Large swapz writes, no GC |
| One million random overwrites | 55 minutes without the pauses for other builds. GC started when all segments had been used once |
| GC at 94% for one hour | 197 of 256 blocks moved per segment; 4.3 MiB written per MiB of new pages. That is what a log with 11% spare space costs under random overwrites |
| Same program, swap only 66% used | Still 3.8 MiB per MiB, because Linux had freed single slots but no whole cluster |
| Program ends | Linux discarded 3,726,336 of the 3,727,616 pages at once |
| Reading back without rewriting | 8.4 MiB/s |

Reading, checking and overwriting one page took at most 8 ms in half of the cases, 1 s in 99%
and 17 s in 99.9%. The slowest case is unknown, because it fell into a pause for another
build. The root filesystem on the same stick froze for up to 35 s at a time.

`d68971f7` scanned the whole map once per GC pass, about 0.07 s of 0.38 s. `444744c0` scans
once per 32 passes. On a nearly full 4 GiB RAM device, two runs of 40 s each, that gave 19.1
and 19.4 MiB/s of random overwrites instead of 16.8 and 17.7, with 64 and 66 scans instead of
1,520 and 1,728, and no wrong page.

While swap is more than half full, Linux frees the slot of a page as soon as it is read back,
so even a program that only reads writes its pages out again. For the last part of the check
the limit was therefore raised to 5 GiB and pages that had passed were released.
