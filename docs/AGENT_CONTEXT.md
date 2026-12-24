# Agent operating context

Read this file after every fetch of `main` and before any action on a real device.
[AGENTS.md](../AGENTS.md) has the Git and safety rules.

## Current state

Last updated 2026-12-24.

- **Goal:** swapz is the default swap on the Lubuntu host, behind zswap, on the stock
  kernel.
- **Active:** swapz is the default swap since the boot of 2026-12-23 19:59, package `b432e3ee`
  on 7.0.0-56-generic: 14.2 GiB, priority -1. It started by itself; the boot report is PASS and
  the health monitor says HEALTHY. New in it: the cheap dead-segment proof, [automatic kernel
  support](compile.md#kernel-updates), TRIM only when it helps the device (this stick supports
  none), and read-ahead. The module for 7.0.0-48-generic is already built.
- **Known defect in `b432e3ee`:** when every page is in use and incompressible, WRITEs fail
  with `ENOSPC`. Linux then keeps the page in RAM, so nothing is lost, but swap stops
  helping. An eighth of the device was idle, and GC moved a whole segment to gain two or
  three blocks. Fixed on `main`, not installed yet: the foreground uses that space, and GC
  writes its survivors in bundles. On a full 768 MiB RAM device in 25 s: 2,515 refused
  WRITEs before, none now, and about 240 times as many pages overwritten. With USB-stick
  timing one GC pass takes 0.08 s instead of 0.8 s.
- **Published but not installed:** also `swapz-primary-boot-verify start-now`. Both go in with
  the next package.
- **Proven:** the complete `make test_full` for `b432e3ee`. On the active default swap, 98,304
  pages behind zswap, none wrong, no CPU notice (8 before). Device reads for the same work fell
  from 42,008 to 6,034 and the time from 214 s to 173 s, with other programs using the stick.
  The build and RAM self-test for a new kernel passed here and refused a module that returns
  one wrong bit. With `51586a78`: a clean `primary stop` with 276 MiB in use.
- **This stick limits writes.** swapz writes of about 70 KiB took 37 to 53 ms on average, reads
  2 to 7 ms. A plain file showed the same: 64 KiB took 2 ms or more than a second, depending on
  the stick's own housekeeping. On a RAM model without that, ordered swap-in is 10 times faster
  than before.
- **Not proven:** a boot into a kernel that swapz was not qualified on, a real shutdown with
  swapz active, TRIM on a real device, sustained GC near full, endurance, and the frozen
  acceptance policy.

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
