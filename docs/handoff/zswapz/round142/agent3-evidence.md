# Round142 A3 — integrated package/lifecycle transaction qualification (AUTH0)

**REPORT_READY — no source repair required.** Exact engineering candidate is the already-integrated `ca217204796b77341cc5bf1a93ae03908856eda1` / tree `f9e1eb17e4cfa5844939127f08330fa8b3a20919`. Agent 3 made no production, package, test, codec, format or standards change. Existing compression remains unchanged.

## Exact integrated source

Task `518a892f4571a4572466c393a80c050fb508c316`. Direct Git network access first failed with DNS resolution (exit 128), so the authorized source-transport path was used instead.

The frozen source transport was independently rebuilt from the cached manifest artifact plus all 16 ordered chunk artifacts. Manifest ZIP SHA256 `3fa1f2a502f62bda62496c08ff31dfb80f305ee1f3ae0b4b2c5d186ccf54082f`; reassembled pack 254101159 bytes, SHA256 `479d92da94e58e81affefdbfe743c483e7537a4af97d39805c5034b0968f6b11`. Every ZIP CRC, chunk name, length and SHA256 matched. `git index-pack --strict` and base-object `git fsck --full --strict` passed. Base commit/tree were exactly `d2f4d994a306cd4190c8f3dd9be4f9a1e5f00f05` / `8092d3acd1e7c36c23ba2b4bb75da6a46f4f68d6`, sole local branch `main`.

All 46 postimages from the authoritative Round142 integrated-source manifest were then fetched at immutable ref `ca217204...`; `docs/testing_standards.md` was fetched by blob SHA. Their Git blob SHA-1 values were independently recomputed from exact UTF-8 bytes: **46/46 matched** the manifest. Applying all 46 mode/SHA entries to the verified base index and running `git write-tree --missing-ok` produced exactly `f9e1eb17e4cfa5844939127f08330fa8b3a20919`. GitHub compare independently reports 46 changed paths from the frozen base to `ca217204...` and zero paths for `ca217204...ca217204`.

A3-relevant local postimages were additionally materialized and matched exactly:
- `src/userspace/swapz-primary.c` `847fe14916d485aa275ed10b88911000a8b10703`
- `src/userspace/swapz-primary.h` `5e51b962ea851a48f3ad07b8af20faebcf741004`
- `tests/runtime/native/primary-lifecycle-nullblk-qualifier-test.py` `49c5adc3f2dacff8437d19a111699935accbca61`

The packaging subtree is unchanged across the base and integrated tree: `5b8e80efac401206af5bbc669af523e96cf1094b`; Makefile blob `43cbb758559b332ba6f2d50fe5b37f4af4f49285`, `dkms.conf` blob `b592758c1f4ae1ef03cf86d79a28434e39f2dc6a`. No packaging path occurs in the 46-path overlay.

## Integrated consumer/lifecycle invariants

The removed private wrapper remains absent: zero tracked A3-scope references to `swapz_primary_partition_lock_acquire`, no global linked symbol and no dynamic export in strict GCC output. The five real descriptor-based `swapz_primary_partition_lock_at` callers remain at integrated source lines 12475, 12593, 13178, 13758 and 13951 (definition line 6187). The owner-release extraction remains exactly 2082 bytes, SHA256 `51eace9fa9b251b96b2987681fce7447b6a1b5f34392635d63fba3b85e4d6e23`, bounded by `swapz_primary_release_partition_owner_at` and `swapz_primary_page_limit_fits`.

Strict direct CLI builds as UID 1000 passed under GCC 14.2.0 and Clang 17.0.0 with `-std=c11 -O2 -g -Wall -Wextra -Werror -Wunused-function -Wunused-variable`. Help/version output matched across compilers; an unsupported primary action returned exit 2 with the same fail-closed diagnostic. Python was 3.13.5, Git 2.47.3, kmod 34.2, systemd 257.

A first rootless `make -C tests/suites test-userspace CC=gcc` attempt used a test HOME below group-writable `/mnt/data`; the production path-security invariant correctly rejected that ancestry and `swapz-primary-policy` aborted at the qualified-module open assertion. This was environment setup, not a source defect. Repeating unchanged code with a UID-1000 mode-0700 HOME below root-owned `/home` passed, including the four native userspace binaries, 128 deterministic DM observer schedules, 55 visible-admission cases and the 26-test namespace/ownership fixture.

Additional local rootless results:
- primary lifecycle behavior/source guards: **38/38 PASS**, 10.332 s.
- exact owner-release fault extraction: **1/1 PASS**.
- focused systemd/lifecycle set: **36/36 PASS**, 11.335 s.
- package source-only transaction contracts: **3/3 PASS** (private transaction storage, admitted runtime-health dependencies, durable journal mode).
- exact systemd/package workflow contract: **8/8 PASS**, 119.899 s locally.
- repository policy regression: **18/18 PASS**, 27.086 s.
- package shell syntax for all five production package/systemd scripts: PASS.

## Local prerequisite boundary

The production preflight at `packaging/package-dkms.sh:179-180` requires the real host command set. On this local host, an exact command census found **one missing command only: `dmsetup`**. Real `/usr/sbin/modinfo` was executed rootlessly against an installed compressed kernel module and returned its vermagic; real `/usr/bin/systemd-escape` also executed rootlessly. No dependency was installed and no fake `dmsetup` was created.

Accordingly, four representative lifecycle transaction cases on the exact integrated source stop at preflight in 0.310 s: clean reinstall/uninstall, legacy-upgrade rollback, interrupted legacy recovery and CLI publication ordering. They fail with child exit 2, `BLOCKED: dmsetup unavailable`; rollback is not attempted and no package mutation occurs. This is retained as a local negative-preflight result, not called a source failure.

The existing package fixture has long-standing controlled shims for DKMS/depmod/modinfo/systemctl fault injection. Agent 3 did **not** add or alter a shim. It provides no `dmsetup` or `systemd-escape` shim, so those commands remain genuine host prerequisites.

## Exact integrated hosted closure

The already-terminal exact integrated job closes the local `dmsetup` environment gap without any new dispatch:

- workflow run [46666747281](https://github.com/k1moradi/swapz/actions/runs/46666747281), job **142710674163**, attempt 1, conclusion **success**.
- workflow `.github/workflows/systemd-package-readiness.yml`, Ubuntu 24.04 image version `20261122.23.1`.
- checkout explicitly fetched and checked out `ca217204796b77341cc5bf1a93ae03908856eda1`.
- exact workflow contract: **8/8 PASS**, 12.621 s.
- full hermetic package transaction suite: **114/114 PASS**, 417.075 s. This includes install/reinstall/uninstall, rollback, interrupted recovery, SIGKILL/SIGTERM recovery, DKMS/image normalization, journal durability, package locking and CLI-publication ordering.
- full rootless systemd suite: **167/167 PASS**, 72.107 s.
- runtime-health diagnostics: **78/78 PASS**, 13.339 s.
- workflow patch hygiene `git diff --check HEAD^ HEAD` and `git diff --check`: PASS.

Because the fixture does not create `dmsetup` or `systemd-escape`, successful hosted preflight proves those real commands were available there. The fixture does create a controlled `modinfo` shim for deterministic module-metadata fault cases, so this report does **not** claim the 114 hosted tests exercised system `modinfo`; real system `modinfo` availability/execution is independently demonstrated by the local rootless probe above.

Exact integrated project-goals run [46666747120](https://github.com/k1moradi/swapz/actions/runs/46666747120) also completed successfully. Repository-policy job **142710670791** passed both the regression suite and `repository-policy-test.py --enforce`; source-contract job **142710670918** succeeded; primary-lifecycle job **142710670965** succeeded; aggregate exact-SHA job **142719787397** succeeded.

## Integrity, scope and disposition

The source candidate is the existing integrated baseline itself, so `ca217204...ca217204` is an identical zero-file compare. No worker ref was moved. The restored base pack passed strict fsck before overlay; all 46 target postimages were fetched and independently hash-verified, and their reconstructed target tree is exact. A later local `git fsck` over the manifest-only overlay object database reports the intentionally non-materialized remote overlay blobs as missing; this is a transport/materialization limitation, not a source-content mismatch, and is not represented as a PASS. The exact remote commit was independently checked out by the successful hosted jobs above.

**Disposition: REPORT_READY, no implementation delta.** Integrated package/lifecycle transaction qualification is green at the exact engineering SHA. The local machine remains unable to execute the full package transaction fixture solely because genuine `dmsetup` is absent, but the exact integrated hosted run supplies terminal full-package coverage. This does not authorize deployment, native loading or physical media use.

AUTH=0. Phase A BLOCKED. UNKNOWN. ORDINARY. Production experiments OFF. Persistence UNPROVEN. Native/physical NO_GO. Existing production compression retained. Agent 1 remains the sole remote-main integrator.
