# Vision

**Immutable naming policy (read before every prompt):** The project is `swapz`; the kernel module is `dm-swapz.ko` (loaded as `dm_swapz`); the Device Mapper target is exactly `swapz`; and the module alias is `dm-swapz`. Never put implementation-generation numbers in product, module, target, source-path, report, workflow, helper or schema names. `SWAPSPACE2` is the only physical backing format. `SWZ` names the internal 4/8/16 KiB extent packing. Do not invent a new format identity.

**Three-tier test policy:** `make fast_test` is development-only and never qualifies or publishes `test_results.json`; `make test` runs the algorithm and RAM path and returns INCOMPLETE (nonzero) until physical admission is qualified; `make test_full` adds all rootless DKMS and systemd integration. Both privileged tiers report BLOCKED (nonzero) without noninteractive privilege. Neither certifies physical storage or a cold boot.

## Mission

Reduce the storage traffic caused by swapping compressible 4 KiB pages. Success
means fewer measured lower READ and WRITE bytes **and** requests for the same
verified work, including flush and GC, with correct data and acceptable read
latency, CPU and memory.

Ratios, encoded sizes, internal counters, green CI or one synthetic win do not
prove success. Matched work, independent device counters and byte-exact readback do.

**Goals by device class.** Compression can only shorten service that waits for the
device.

- Device-bound classes (serial and fast mixed, deep queues, SD card, SATA) must beat
  raw useful WRITE throughput.
- Latency-bound classes (QD1, fast QD4) and host-bound classes (NVMe Gen4 and Gen5)
  are guards: within 5% of raw.
- Every class must reduce lower WRITE bytes and requests. Real reclaim writes
  asynchronously, so the QD1 and QD4 rows are guards, not targets.

## Product

There is one implementation: a kernel module in C, a userspace tool, and the units
that make it the default swap.

- **Backing:** an existing ordinary Linux swap partition. Its header, UUID and
  partition table never change; only the data area after the first 4096 bytes is
  used, after a safe `swapoff`. Switching between ordinary swap and swapz needs no
  reboot and no reformatting.
- **Metadata:** all of it is bounded volatile RAM. The device holds payload bytes and
  zero padding only.
- **Compression:** each 4 KiB page is independent. LZ4 is the base. delta64 followed
  by the `DELTA64_SHUF8` byte-plane shuffle and LZ4 is used when it wins. RAW and
  zero-page handling cover the rest. Every emulated-device result uses this stack.
- **With zswap:** the stock kernel is enough. zswap keeps cold pages in RAM and evicts
  them as ordinary 4 KiB swap writes, which swapz packs. zswap decompresses a page
  before eviction and swapz compresses it again. Passing compressed bytes directly
  would need a patched kernel and is not pursued.

## Correctness that is not negotiable

- Every accepted BIO completes exactly once.
- Only the latest committed generation of a page is readable.
- Overwrite, DISCARD, PREFLUSH, FUA, suspend and GC keep their order.
- A failed, short, stale or corrupt operation fails closed and publishes nothing.
- GC moves only live data and never reuses an extent it cannot prove free.
- Every allocation, queue, scan and retry is bounded.

## Limits

- Swap contents are lost at every boot. Hibernation is unsupported.
- If swapz cannot start safely, the machine runs without swap. No other device is
  ever substituted.
- Fewer host writes are not a measurement of flash wear.
- Physical backing is off by default and needs explicit opt-in, an unchanged header
  and exclusive ownership. Which partitions may be used is in
  [AGENT_CONTEXT.md](AGENT_CONTEXT.md#authorized-storage).

## Direction

Correctness and lifecycle come first, then measured bottlenecks in production C.
Python and shell exist only to qualify the product. An idea that production does not use is
removed, code, options, counters and tests together, after its conclusion is recorded in
[ROADMAP.md](ROADMAP.md#settled-decisions).
