# Agent operating context

Read this file after every fetch of `main` and before any action on a real device.
[AGENTS.md](../AGENTS.md) has the Git and safety rules.

## Current state

Last updated 2026-12-26.

- **Goal:** swapz is the default swap on the Lubuntu host, behind zswap, on the stock
  kernel.
- **Active:** swapz is the default swap, 14.2 GiB, priority -1, on 7.0.0-56-generic. Package
  `e6a3a68f` was installed and started without a reboot (`start-now`) on 2026-12-26 11:11, so its
  first boot is still to come. The module for 7.0.0-48-generic is built from the same source.
- **Boot and shutdown:** the restart of 2026-12-26 with the package before, `d8bd3e53`. The
  shutdown ended in `PRIMARY_STOP=COMPLETE`, the first one with the new stop order. swapz then
  started by itself on a kernel for which it was only rebuilt: `KERNEL_CHECK=PASS`, boot
  report PASS, HEALTHY, zswap on zstd.
- **Memory:** 18.2 MB of tables while empty instead of 122 MB, because the logical map exists
  only for pages that zswap has handed over, and 3.4 MB of payload caches. Reading 370 MB back
  raised the caches to 10.7 MB; 50 seconds later they were at 3.4 MB again.
- **Normal use:** `dff8a272` was the only swap for 16 hours beside large builds: 8.2 GiB in
  swap at most, 4.2 GB from zswap, 1.7 GB written, no failed request, no GC. In the first 15
  hours no memory was free for a map chunk 2,011 times; the reserve served each, and no WRITE
  waited.
  `d8bd3e53` after it for 6 hours: 5.9 GiB in swap at most, 1.2 GB from zswap, 0.56 GB written,
  no failed request; 343 of 347 health checks healthy, 4 ran out of time.
- **zswap in front of it uses zstd**, set in `/etc/tmpfiles.d/zswap-compressor.conf`. It was
  still set after a reboot. Behind it swapz writes 61% to 73% less to the partition than
  ordinary swap. Numbers: [context.md](context.md#5-zswap-in-front-of-swapz).
- **Full device:** with incompressible pages on a completely full device no WRITE is refused.
  On a full 768 MiB RAM device in 25 s, versions before `dfd2093d` refused 2,515, and about
  240 times fewer pages were overwritten. With USB-stick timing one GC pass takes 0.08 s
  instead of 0.8 s. Since `444744c0` one scan of the map serves up to 32 GC passes instead of
  one; on a nearly full 4 GiB RAM device overwrites ran 12% faster than before.
- **Nearly full real partition:** `d68971f7` as the active default swap, 2026-12-24, 13:54 to
  20:35. 14,200 MiB of incompressible pages filled it to 94%, then one million pages were
  overwritten at random. GC ran for an hour at 94%, 6,592 passes in total. All 3,635,200
  pages read back correct, no refused WRITE, no kernel error, first 4096 bytes unchanged,
  always 32 reserve segments. Not repeated since. Numbers:
  [context.md](context.md#8-a-nearly-full-swap).
- **Proven:** the install scope for `e6a3a68f`, run beside other builds, and the complete
  `make test_full` for `444744c0`. Since then these changed: the map in chunks, one scan per
  TRIM pass, 64 read-ahead copies that go back when idle, the stop order in the service file,
  the health monitor's timeouts, test limits, and the removal of every option and probe that
  production does not use. Speed comparisons were not run for `e6a3a68f`.
  On the active default swap, 98,304 pages behind zswap, none wrong. Stopped with every unit
  that a shutdown stops and 605 MiB in use: 4 s, `PRIMARY_STOP=COMPLETE`, nothing left over,
  every byte intact. Beside `d8bd3e53` on a RAM disk, three rounds each, 512 MiB, 88%
  compressible: 7% fewer kernel instructions per page with 32 writers; no difference
  outside the spread with 4 writers or for reads.
- **This stick limits writes.** swapz writes of about 70 KiB took 37 to 53 ms on average, reads
  2 to 7 ms. A plain file showed the same: 64 KiB took 2 ms or more than a second, depending on
  the stick's own housekeeping. On a RAM model without that, ordered swap-in is 10 times faster
  than before.
- **The host is never idle and short of memory.** Test beside other work and never wait for
  quiet. Start a test only with 4 GB available and stop it below 2 GB. Turn swap off only when
  everything in it fits into memory with 5 GB to spare. Speed comparisons in seconds are not
  possible here; compare counts, see
  [testing_standards.md](testing_standards.md#what-a-full-run-contains).
- **Not proven:** TRIM on a real device, endurance, and the frozen acceptance policy.

## Authorized storage

Authority belongs to one partition on one computer. Never transfer a path, number,
identity or result between computers. A path is not an identity: check PARTUUID,
geometry, device number and parent on the opened device.

Only the data area after the first 4096 bytes may be written, and only after a safe
`swapoff`. Never repartition, run `mkswap` on, or rewrite the header, UUID or
partition table of a backing partition. Only the swapz mapper may receive `mkswap`.
No other disk, partition or filesystem may be touched.

### Lubuntu host, `/dev/sda4`

The owner authorizes this partition on this computer. It shares a SanDisk USB stick
with the root, boot and EFI partitions, which are out of bounds.

| Fact | Value |
| --- | --- |
| Size | 17,179,869,184 bytes |
| Usable swap | 14,910,460 KiB |
| Mapper | 3,727,616 logical pages |

Because the disk is shared with root, activation also needs the root-owned, mode
0600 file `/etc/swapz/primary-root-parent-scope`:

~~~text
schema=swapz-primary-shared-root-v1
scope_sha256=<64 hex digits>
~~~

The digest binds the machine (DMI UUID and machine-id), the root and target
partitions, the parent disk and the whole partition layout. `swapzctl primary plan`
prints the value to provision. The manager checks it at admission and again before
the first write. A missing or different record keeps the refusal. The record is a
scope, not a qualification.

This stick is slow: syncs can stall for 16 to 27 seconds. Other builds and sessions
run on this host; never stop them.

### Dedicated SD-card host, `/dev/sda1`

The owner's standing authorization of 2026-11-03 covers the removable card in the
first development computer, without a new request per run:

- partition path: `/dev/sda1`
- size: `124787884032` bytes
- UUID: `8c6a02a2-20e9-4e31-869a-48ef7f6c990b`
- PARTUUID: `f13428f6-01`
- parent: removable USB Multi-Card reader

It covers use of the data area, mapper creation and removal, `swapoff` and `swapon`,
bounded trials and deployment, when the technical gates pass. A changed identity
blocks everything.

### ARM64 virtual machine

The ARM64 port is approved and qualified on RAM only. No physical authority exists
there.

## Standing owner decisions

- Work on `main` only, autonomously, within the storage above.
- The stock-kernel route is final. The direct compressed handoff from zswap needs a
  patched kernel and was removed on 2026-12-23.
- `/dev/sda4` is the only swap device on the Lubuntu host. No fallback device or VM is
  needed. If swapz cannot start, the machine has no swap; never fall back to ordinary
  swap automatically (2026-12-23).
- swapz must install itself on a new kernel. If it does not, debug it until it does
  (2026-12-23).
- The test before an install takes about five minutes: `make test_full SCOPE=install`
  (2026-12-23). Run the default scope for speed-related changes and releases.
- After a successful trial, ask the owner whether to keep swapz or return to ordinary
  swap.
- Agents never reboot, crash or panic a computer. The owner reboots. Swapz may be turned on
  without a reboot (`start-now`, 2026-12-23) when memory pressure is low.
- Hibernation is unsupported.

## Rules for real-swap work

- Use bounded test processes in their own cgroup, with time limits, and watch
  `MemAvailable`, pressure and OOM events.
- A failed `swapoff` stops the work. Never force-remove a mapper.
- Never inject dangerous faults while other programs' pages are on the mapper. Use
  production-C tests or owned RAM devices.
- Find the cause of a failure before repeating it.
- `make test_full` cannot run while swapz is the active swap, in either scope.

## Readiness criteria

**Code:** for the exact commit, `make test_full` and CI pass; anonymous pages swap out
and in byte-exact; the maximum safe capacity holds with incompressible data; sustained
GC keeps making progress; DISCARD, flush, suspend and teardown keep order; CPU and RAM
stay bounded; no known critical defect.

**Deployment:** qualified artifacts are installed; the configuration names only the
authorized partition; each boot starts with an empty mapping; failure leaves a clear
no-swap state; shutdown uses ordinary deactivation; upgrade and uninstall work; the
boot verifier is armed.

**Boot:** only the verifier's report from a boot after arming counts. It is
`/var/lib/swapz/boot-acceptance/latest.env`.

Formal production sign-off also needs the frozen policy in
[`production-acceptance.json`](production-acceptance.json) and the owner's
authorization file. Neither is met. The owner chose to use swapz on this host without
it.

## Working-set budget

Keep all documentation within 64K tokens. Keep this file, [VISION.md](VISION.md) and
[README.md](README.md) in context; read the others by section.
