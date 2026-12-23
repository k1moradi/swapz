# Round165 Agent1 evidence — stock-kernel zswap cooperation

Date: 2026-12-22 and 2026-12-23. Host: Lubuntu, x86_64, Secure Boot on. Kernel
7.0.0-48-generic for the trials, 7.0.0-56-generic for the installed package.
Target: `/dev/sda4` only (existing SWAPSPACE2 partition on a removable USB stick
that also holds the root filesystem).

## Scope

zswap is already enabled on this kernel command line (`zswap.enabled=1
zswap.compressor=lz4`). No kernel change, no Phase A/B experiment and no
compressed handoff is involved. AUTH=0 for those paths is unchanged.

## Source status

| Source | Status |
|---|---|
| `e3b749a6` | `make test_full` PASS, five of five stages, report commit `442206c5`; CI green; first real `make install` succeeded |
| `9786ef23` | Adds the boot-graph and kernel-upgrade fixes (packaging, unit, tests, docs). Focused suites and the loaded lifecycle pass |
| `98d780cc` | Adds the boot-observer and health-monitor fixes. Focused suites and a live observer rehearsal pass |
| `0429dda0` | Test-fixture fixes only on top of that. **Qualified, installed and armed on 7.0.0-56:** `make test_full` PASS, five of five stages, report commit `a88b8ccd`; CI green |

The owner upgraded to kernel 7.0.0-56 and rebooted. The 7.0.0-48 package was
then removed on the new kernel, the first real use of that path, and `0429dda0`
was qualified, installed and imported there. The boot harness is armed, the
mapper, boot verifier and health monitor are enabled, and the ordinary swap line
in `/etc/fstab` is commented out (original kept as `/etc/fstab.before-swapz`).
The whole boot graph has no ordering cycle and the partition header is
unchanged. Ordinary swap stays active until the owner reboots.

Two earlier qualification attempts on 7.0.0-56 failed in test fixtures, not in
the product: a mock resolved `rm` through the caller's `PATH` and looped
(`2110f6b5`), and a 30-second hang guard expired while another build stalled the
shared USB stick (`4ff7c414`).

## Zswap cooperation on `/dev/sda4`

Source `c63ce160`, `algorithm-physical.py --zswap-cooperation`: PASS. The kernel
module sources are identical in `c63ce160`, `e3b749a6` and `98d780cc`; the
coordinator, packaging and tests changed. They are also identical in
`0429dda0`.

- 192 MiB workload, 64 MiB resident limit, 16 MiB zswap limit, two workers.
- 98,304 pages verified, 0 mismatched bytes, no OOM event, no decompression failure.
- zswap wrote back 71,406 pages. 479 MiB of logical WRITEs became 183 MiB in
  2,441 device WRITEs.

| Phase | swapz | Ordinary swap |
|---|---|---|
| fill | 42.7 s | 109.5 s |
| verify | 23.8 s | 177.4 s |
| rewrite | 7.6 s | 109.2 s |
| verify | 36.6 s | 297.7 s |
| Total | 110.6 s | 693.8 s |

This is one unpaired run of each on a shared, busy host. It is directional and is
not a benchmark claim. The ordinary-swap run ended BLOCKED because the kernel log
buffer wrapped, so only its phase times are usable.

## Defects found and fixed

1. **Full-map scan per released extent** (`4d158326`). At this device's geometry,
   overwriting 64 MiB of compressible data took 26.9 s. It now takes 0.32-0.56 s,
   and one 2 MiB discard fell from 708 ms to 9.9 ms. See ROADMAP ID185.
2. **DKMS built nothing** (`c891f83e`). DKMS injects `KERNELRELEASE`; the previous
   reset reached Kbuild as an empty override.
3. **DKMS status after image promotion** (`ead7180a`). DKMS adds
   `(Differences between built and installed modules)`; the installer now accepts
   exactly that note.
4. **Coordinator refused inside its own service** (`ead7180a`). A chrooted process
   has an empty mount table. The direct namespace inventory now decides, and it
   remains mandatory. In the service sandbox, 0 of 12 plans passed before and 10
   of 10 after.
5. **A failed build blocked every later start** (`7ecc70dd`). Its retained log sat
   in the transaction directory, where any entry means an unfinished install.
6. **Enabling the health monitor removed swap from the boot** (`9786ef23`). It was
   wanted by `swap.target` but starts after `basic.target`. systemd broke that
   cycle by deleting jobs, `swap.target` included.
7. **A kernel upgrade stranded the package** (`9786ef23`). Neither install nor
   uninstall accepted a package owned by the previous kernel.
8. **A healthy boot could never be recorded as PASS** (`98d780cc`). The observer
   rejected systemd's own alias units for the active mapper, and both observers
   used a `journalctl` option that does not exist, so the kernel log was never
   read.
9. Test-harness faults: durability walk across a mount point (`0f2e3a26`),
   already-dead orphans counted as leaked workers (`3dad8004`), and an executed
   late-race failure reported without its name (`e3b749a6`).

## Rehearsals

- Loaded primary lifecycle on an owned null_blk device: PASS as root at
  `7ecc70dd`, and PASS at `9786ef23` inside the mapper service's sandbox except
  `ProtectHome` (the checkout is below `/home`). 18 interruption cases and 13
  negative recovery cases.
- Real DKMS add, build, install, image promotion, status and remove in a private
  tree, with compressed kernel modules present: PASS.
- Installed package on the real host: qualification import, `arm`, unit
  enablement and same-boot preflight refusal behaved as specified, and the boot
  graph check exposed defect 6. `/etc/fstab`, enablement and ordinary swap were
  restored and compared afterwards.
- Boot observer and health monitor in their own sandboxes against a live swapz
  mapper on owned null_blk with real systemd: capacity, priority, target counters
  and passive swap unit all as expected. The remaining reported reasons came from
  the rehearsal itself: no mapper service, a non-removable RAM disk, and kernel
  errors injected by that day's fault tests.
- Next-boot preflight with the real target identity but private state, inside the
  service sandbox: PASS. No production authorization was created.

## Not verified

- A production start at boot. Everything is armed; it needs the owner's reboot.
- The shutdown path. systemd may run its own `swapoff` for the alias units while
  the manager stops. Swap contents are volatile and the raw header is never
  written, so the expected cost is a failed unit, but this was not observed.
- Sustained GC at high occupancy on real hardware, and endurance.
- The frozen production acceptance policy, which is unchanged and not met.
- Behaviour after a kernel upgrade or on another computer: the design then leaves
  the machine without swap until the owner runs `swapon` on the partition.

## CI

`07f7a838` and `cd01275f` have permanently red `rootless-contract` jobs from
mid-file standards edits. `ead7180a`, `c891f83e` and `7ecc70dd` are red in the
native target because of the late-race fixture corrected in `e3b749a6`.
`ead7180a` also carries an over-broad verifier pin refresh, reverted in
`c891f83e`; both commits re-ran frozen historical verifiers that pin older
sources. None of these is counted as a pass. The round issue has no comment: the
host's GitHub API token is invalid, so delivery is limited to this commit.
