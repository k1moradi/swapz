# Agent operating context

Read this file after every fetch of `main` and before any action on a real device.
[AGENTS.md](../AGENTS.md) has the Git and safety rules.

## Current state

Last updated 2026-12-23.

- **Goal:** swapz is the default swap on the Lubuntu host, behind zswap, on the stock
  kernel.
- **Installed and armed:** package `b432e3ee` on 7.0.0-56-generic, waiting for the owner's
  restart. New since the last boot: the cheap dead-segment proof, [automatic kernel
  support](compile.md#kernel-updates), TRIM only when it helps the device (this stick supports
  none), and read-ahead. Until then the machine runs on ordinary swap. The module for the
  other installed kernel, 7.0.0-48-generic, is already built.
- **Proven:** the complete `make test_full` for `b432e3ee`. Real swap on a RAM disk with the
  timing of this stick: ordered swap-in 1.7 s, before 18.8 s, ordinary swap 9.3 s. Overwriting
  1.5 GiB at the 16 GiB geometry: 57% less kernel CPU than `51586a78`. The build and RAM
  self-test for a new kernel passed here and refused a module that returns one wrong bit. The
  installed `swapzctl` accepts another kernel release only with a valid record. With
  `51586a78`: a boot with report PASS, byte-exact zswap and swapz runs on the active default
  swap, and a clean `primary stop` with 276 MiB in use.
- **Not proven:** a boot into a kernel that swapz was not qualified on, a real shutdown with
  swapz active, read-ahead on the real stick, TRIM on a real device, sustained GC near full, endurance, and the frozen acceptance policy.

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
