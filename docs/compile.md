# Build and Install

**Immutable naming policy (read before every prompt):** The project is `swapz`; the kernel module is `dm-swapz.ko` (loaded as `dm_swapz`); the Device Mapper target is exactly `swapz`; and the module alias is `dm-swapz`. Never put implementation-generation numbers in product, module, target, source-path, report, workflow, helper or schema names. `SWAPSPACE2` is the only physical backing format.

**Three-tier test policy:** `make fast_test` is development-only and never qualifies or publishes `test_results.json`; `make test` runs the algorithm and RAM path and returns INCOMPLETE (nonzero) until physical admission is qualified; `make test_full` adds all rootless DKMS and systemd integration. Both privileged tiers report BLOCKED (nonzero) without noninteractive privilege.

## Contents

- [Root Make API](#root-make-api)
- [Build](#build)
- [Secure Boot signing](#secure-boot-signing)
- [Install and uninstall](#install-and-uninstall)
- [Make swapz the primary swap](#make-swapz-the-primary-swap)
- [Kernel updates](#kernel-updates)
- [If swapz does not start](#if-swapz-does-not-start)
- [Stop swapz in this boot](#stop-swapz-in-this-boot)
- [Return to ordinary swap](#return-to-ordinary-swap)
- [CI rules](#ci-rules)

## Root Make API

These six goals are the only public ones:

| Goal | What it does |
| --- | --- |
| `make` | Builds the module and userspace. Loads nothing |
| `make install` | Installs the exact artifacts of a `make test_full` PASS, in either scope. Never rebuilds, signs, loads or activates |
| `make uninstall` | Removes the installed package, also after a kernel upgrade |
| `make fast_test` | Development checks and quick paired benchmarks |
| `make test` | Source, native, W=1, W=2 and loaded RAM tests. Ends INCOMPLETE |
| `make test_full` | The above plus rootless package and systemd integration. `SCOPE=install` runs only the safety checks that an install needs, in about five minutes |

Options are in [testing_standards.md](testing_standards.md#commands).

## Build

You need the running kernel's headers, a C compiler of the version that built the
kernel, `dmsetup`, `dkms` and Python 3. Everything is written below `build/`; only
the report `test_results.json` is outside it.

- `build/kernel/experimental/dm-swapz.ko` is the module. `build/kernel/w1` and `w2`
  are warning builds and are never loaded.
- `build/userspace/swapzctl` is the tool.
- The module contains the core plus separate SSE2, AVX2, AVX-512 or NEON files. The
  best supported one is chosen when the module loads.
- The build uses the compiler that the kernel headers name, if it exists and its
  version line matches. An explicit `CC` wins.
- A `pahole` or missing `vmlinux` notice only means that BTF data is skipped.
- The Device Mapper I/O interface is chosen by probing the headers, not by kernel
  version.
- Artifacts are normalized to mode 0644 or 0755 whatever the umask.

`build/source-build-info.h` stamps both binaries with the last commit that changed
anything except `test_results.json`, and with a clean flag. A report commit therefore
does not change the identity of tested artifacts.

`git clone --depth 50` is enough to build, test, publish and install: 3 MB of Git data
instead of 380 MB. It must reach back to the source of the installed package. `build/` can
be deleted at any time; the next `make` or test creates it again.

There is no supported range of kernel versions. CI compiles against the newest Ubuntu
24.04 HWE headers on x86_64 and ARM64. That proves compilation only.

## Secure Boot signing

With Secure Boot on, `make` signs the module with `kmodsign sha512` and the machine
owner key in `/var/lib/shim-signed/mok/` (`MOK.priv`, `MOK.der`). Set
`SWAPZ_MOK_PRIVATE_KEY` and `SWAPZ_MOK_CERT` to use another enrolled key.

- The signature is checked against the exact module bytes, and the certificate must be
  enrolled. `modinfo` output is not proof.
- A module with a wrong or foreign signature is refused, not signed again.
- `sudo` is used only for `kmodsign`, and never prompts during tests. A missing key or
  tool is BLOCKED.
- `make install` verifies the signature and never changes the module.

## Install and uninstall

DKMS runs with `AUTOINSTALL="no"`: a new kernel never gets an untested module. The
[kernel hooks](#kernel-updates) build and test one instead.

**Install** requires a PASS report from `make test_full`, in either scope, for the running
kernel and matching hashes for the module, `swapzctl` and the oracle. DKMS builds once for
compatibility; the installer then replaces its result with the tested module and
checks that `modinfo -n dm_swapz` finds it.

- It refuses group-writable inputs. With umask 0002, run
  `chmod g-w dkms.conf packaging/* src/kernel/*` first.
- It refuses to upgrade while `dm_swapz` is loaded or a swapz mapper exists.
- `dkms.conf` starts its commands with `env make`. DKMS injects `KERNELRELEASE` into
  commands that start with `make`, and the module Makefile would then build nothing.

**Uninstall** refuses while a unit is enabled or active or the module is in use. It
acts on the kernel that the package recorded, so it also works after an upgrade. Run it
before that old kernel is purged. Swap itself does not need the old kernel.

Both operations are journaled in `/var/lib/swapz-package-transactions` and roll back on
failure. If a journal remains, later operations stop until it is recovered; never
delete it to get past the refusal. A refused package is named file by file: a second hard
link is enough. `perf record` run as root makes such links in `/root/.debug`; use `-B`. The log of a failed DKMS build is
`/var/lib/swapz-package-diagnostics/dkms-build.latest.log`.

Packaging never loads or unloads a module, removes a mapper or changes swap.

## Make swapz the primary swap

The package is bound to one commit. Repeat all of this to install a newer swapz; a kernel
update [does not need it](#kernel-updates). Replace `/dev/sdXN` with the partition selected in
`/etc/swapz/primary-target`; it must be [authorized](AGENT_CONTEXT.md#authorized-storage).

1. If swapz is active, [stop it in this boot](#stop-swapz-in-this-boot).
2. If an older package is installed, run `make uninstall`.
3. Run `make test_full SCOPE=install` on clean, published `main` and require PASS. CI must be
   green for the same commit, because it runs the installer and systemd suites.
4. Run `chmod g-w dkms.conf packaging/* src/kernel/*`, then `make install`. Do not build
   or commit in between.
5. `sudo swapzctl primary qualification-import "$PWD/test_results.json"`
6. `sudo swapoff /dev/sdXN`, comment out its swap line in `/etc/fstab`, then
   `sudo systemctl daemon-reload`.
7. `sudo swapz-primary-boot-verify arm` must print `COLD_BOOT_HARNESS=ARMED`.
8. `sudo systemctl enable swapz-primary-mapper.service
   swapz-primary-boot-verify.service swapz-primary-runtime-health.service`. Never use
   `--now`, and never enable the `.swap` unit.
9. The owner reboots. Until then there is no swap. To use swapz at once instead:

   ~~~sh
   sudo swapz-primary-boot-verify start-now
   ~~~

   It allows one start in this boot and skips only the check for a new boot. The boot
   report still needs a real boot, so reboot at the next opportunity.

After the reboot, check:

~~~sh
swapon --show
sudo cat /var/lib/swapz/boot-acceptance/latest.env
journalctl -b -u swapz-primary-mapper -u swapz-primary-boot-verify
sudo python3 -I -B tests/tools/zswap-cooperation.py --expect swapz
~~~

Expect one swap device, `/dev/mapper/swapz-primary` or its `/dev/dm-N` name, with
priority -1, and `status=PASS` in the report.

After days of use, across restarts, check that nothing failed and how much was swapped:

~~~sh
journalctl -u swapz-primary-runtime-health | grep -E 'SWAPZ_RUNTIME_(TOTALS|HEALTH=(FAIL|DEGRADED)|STOP)'
~~~

Each `event=stop` line has the bytes that one start of swapz handled. Expect `fail=0` and
`failed=0`. A few `degraded` polls are normal on a slow boot disk: a check ran out of time.

## Kernel updates

swapz follows a kernel update by itself:

1. The kernel package runs `/etc/kernel/postinst.d/zz-swapz` and
   `/etc/kernel/header_postinst.d/zz-swapz`. As soon as the headers are there, they build
   the installed source for the new kernel, in about 20 seconds. The update prints
   `swapz: ready`, or a warning that the new kernel has no module yet.
2. The first boot into that kernel runs `swapz-primary-kernel.service` before swap starts.
   It builds the module if step 1 could not, writes and reads 16 MiB in every encoding on a
   RAM disk, runs garbage collection, and requires no failed request and no kernel warning.
3. On PASS it stores an admission record, and swapz starts in the same boot. Later boots
   only check the record.

Modules, records and logs are in `/var/lib/swapz/kernels/<release>/`. This test is much
shorter than `make test_full`. It proves that the qualified source works on that kernel,
not that it stays fast or survives long pressure. The packaged kernel keeps working, also
after another one was used.

~~~sh
sudo swapz-primary-kernel status
sudo swapz-primary-kernel build <release>
journalctl -b -u swapz-primary-kernel
~~~

If the test fails, there is no swap in that boot, and the next boot tests again. Fix the
source for the new kernel, then qualify and install it. If the computer crashed during the
test, it is not repeated: read `self-test.log` first, then delete `attempt.env`.

## If swapz does not start

The computer runs without swap; nothing on the partition changed. The first line of the
mapper's journal that contains `BLOCKED` or `FAILED` names the reason, except
`PRIMARY_RECOVER=FAILED ... errno=1`: a fresh boot has nothing to recover, and the service
ignores that line. `has not admitted it` means that the kernel is new; the reason is in
`journalctl -b -u swapz-primary-kernel`.

To use ordinary swap in this boot, run both commands:

~~~sh
sudo systemctl disable swapz-primary-mapper.service
sudo swapon /dev/sdXN
~~~

Packages built before `85b54616` need the first command. Their enabled mapper unit makes
systemd turn ordinary swap off again whenever a service starts.

## Stop swapz in this boot

Do this before a full test or an upgrade. It moves the swapped pages back to RAM, so free
memory first if much is swapped out. The service accepts no direct stop command. Stop it as a
shutdown does, through a dependency:

~~~sh
sudo systemd-run --wait --collect \
  -p Conflicts='swapz-primary-mapper.service swapz-primary-runtime-health.service' \
  -p After='swapz-primary-mapper.service swapz-primary-runtime-health.service' /bin/true
journalctl -b -u swapz-primary-mapper | grep PRIMARY_STOP= | tail -1
~~~

`PRIMARY_STOP=COMPLETE` must appear before you continue. Then either start swapz again with
`sudo swapz-primary-boot-verify start-now`, or turn ordinary swap on, so that a memory
shortage does not kill programs during a test:

~~~sh
sudo swapon /dev/sdXN
~~~

Before an uninstall, also disable the units:

~~~sh
sudo systemctl disable swapz-primary-mapper.service swapz-primary-boot-verify.service swapz-primary-runtime-health.service
~~~

## Return to ordinary swap

1. Disable the three `swapz-primary-*` services.
2. Restore the partition's line in `/etc/fstab`.
3. Reboot.

The partition header never changed, so no formatting is needed.

## CI rules

CI runs on every push to `main`. It checks builds and rootless tests only.

- Each commit that changes an implementation file must change the governing document in
  the same commit:

  | Changed | Document |
  | --- | --- |
  | `src/` | coding or testing standards |
  | `src/kernel/Makefile`, `src/kernel/VERSION` | coding, testing or this file |
  | `tests/` | testing standards |
  | `tests/runtime/benchmark/` | testing standards or `benchmark.md` |
  | `packaging/` | testing standards or this file |
  | `Makefile`, `dkms.conf` | this file |
  | kernel-debug, product-codec and systemd-package workflows | testing standards or this file |
  | other workflows | testing standards |

  Check it before pushing:
  `GITHUB_SHA=$(git rev-parse HEAD) python3 -B tests/runtime/native/repository-policy-test.py --enforce`
- History is linear. Never amend, rebase or force-push published commits. A policy
  failure on a published commit stays red; fix the next one.
- Report commits carry `[skip ci]` and contain only `test_results.json`. An
  implementation commit must never carry that marker.
- Markdown lives in `docs/`, except `AGENTS.md`. Python lives in `tests/`. C lives in
  `src/` or `tests/`.
