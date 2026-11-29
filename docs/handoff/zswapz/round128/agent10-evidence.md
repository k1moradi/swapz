# Round128 Agent10 — REPORT_READY: expanded-config bzImage/link/modpost PASS, no execution

Supersedes [pending evidence](https://github.com/k1moradi/swapz/commit/9ef1d1790f791794ad7a82275c45f3abfeae8ef0) and [BLOCKED notification](https://github.com/k1moradi/swapz/issues/246#issuecomment-7258623572). Owner requested finishing the original attempt while other workers continue. Writer lease remains RELEASED; no ref update, new build, dispatch or rerun. Immutable two-file terminal evidence candidate for A1 integration.

## Exact terminal execution
[Source d4393ca0c90e2c4e1df0a489becb3780eab827b2](https://github.com/k1moradi/swapz/commit/d4393ca0c90e2c4e1df0a489becb3780eab827b2), tree 344f662711cc5511b5e2ea2d039f649f2419c5e1, sole task parent 557bbf931365c5af29a55b87279b029754170ccb, freeze ea486df6b04d12ba453e32a2ee68bc1842b9e164. [Run 46281806391](https://github.com/k1moradi/swapz/actions/runs/46281806391), [job 141405457371](https://github.com/k1moradi/swapz/actions/runs/46281806391/job/141405457371), attempt1, terminal **success**, every step successful. Local Git DNS exit128 remains recorded; remote static checks and actual hosted first policy gate passed. Actual missing/wrong helper rejected, exact passed; standards missing=1 whitespace=1 meaningful=0; required/retained config negative controls passed. Actual hosted R125/126/127 receipts verified, R119 restored, strict indexed staging/lifetime/export roundtrips successful. Exact historical 37 Linux/59 module images and unchanged R127 diff. No historical minimal build repeated.

Resources: 90,043,019,264 bytes free, 4 jobs, kernel timeout3600s/module900s. GCC Ubuntu 13.3.0, GNU ld 2.42. Actual expanded kernel build includes bzImage/vmlinux/modules, genuine MODPOST Module.symvers, separate external composite and module LD/modpost. Both builds exit0; no warning lines in either log. All 55 verifier commands exit0, first_error null. No repeated build.

## Actual expanded configuration
Minimal SHA256 baa7cf07515c4b99940628ce10959efff5a01a04560e27cb8d10b602a0976a9d; requested 9862227706104f8386a8cb8e0dfcf588da883f14a8c5a1c7f5ae83b25d12af75; effective cac47b4eddbe116e5ace2465d7388e707413c73458f6caa85dee852b2fef51c0. Independently parsed all three configs, recomputed complete 254-symbol delta (239 new symbol rows, 15 existing value changes, zero removed rows), matched every before/after pair to config-delta.json SHA256 60800c1e3c86c2942ea1c79ef7f6954ce791586b5015a387a4af6b559f20143f. All 25 requested symbols=y, all 18 retained invariants match (including zswap and shrinker default OFF, lzo default, DM/carrier/modules, no forced load/unload, no missing namespace imports). Initrd/ELF/proc/sysfs/devtmpfs/tmpfs/shmem/cgroups/memcg/PSI/serial/virtio PCI/block/loop/LZO/LZ4/ZSTD present. INITRAMFS_SOURCE empty; no userspace supplied or executed. No assertion of actual boot success.

## Independently verified artifact
[Artifact 15318458103](https://github.com/k1moradi/swapz/actions/runs/46281806391/artifacts/15318458103), expires Dec13. Actual downloaded ZIP 56,984,042 bytes, SHA256 eaa6a8269de19f7dd7c567a7ac68add207de411dec02da9628c417241892ec78, 209 unique entries, CRC clean. Actual manifest SHA256 e3e2b64b09b231ae26061ae4ce1e88fbf0813f7e4c8e35d8bd868d561281e617. Composed diff SHA256 7193bb94eaef4ef0495d968e261d73cf3aa5d4ec6e631d0f4a9f40ce6f195b73, identical R127. All 55/55 actual command log hashes and exit receipts, all seven retained image sizes/Git blobs/SHA256 recomputed, exact match.

| Actual retained file | Bytes | SHA256 |
|---|---:|---|
| vmlinux | 100346560 | 0bb59560857bcb7343172914687ea53e7b581a4feeddf66383a1a64030132afd |
| kernel-Module.symvers | 257501 | 6df5952b0fa9b3c1949b28575fd965a8bb6479384ef22d31cab5118b2a12c4b6 |
| bzImage | 3228672 | e127fb2c68bfb7798804a0b0e67fbcf45cd1b92650366f09a02c9271a9b3b76e |
| dm-swapz.ko | 3268384 | f6f335eba9fa21fbf5f41db1ea8b2e494395419dd2cf8b7d2e5eaab48be6f35e |
| dm-swapz.o | 3189688 | 4d6a1269e5ebc7bc02bf16010ed2fbfeac09406fdb8d652e2a7df0da673d0a8f |
| dm-target.o | 1942832 | 6161d3db52f3e9dd218df3364f54b49ada68098e5610df03eb5d60d51e2da03b |
| dm.o | 912576 | d095a4f1dd830f9ebe53a158f9c40fdd603b1ed5fb23062c2800c10d2b00db89 |

Independent actual bzImage header: boot signature 55aa, HdrS, protocol 0x20f, xloadflags 0x61 (64-bit set), setup 16384 bytes, total 3228672 bytes. Not executed. vmlinux x86-64 EXEC, module x86-64 REL. Actual module GPL, vermagic 7.3.0+ SMP preempt mod_unload, no module dependency names. Embedded provenance read from actual ELF: historical R127 anchor 5dff147f77868045c8dcd1e9e5cbef2b2a5e9b0f, clean=0. This is not current-source provenance.

Independent actual nm/readelf on retained ELFs: 132/132 module undefined imports present in real kernel-generated symvers AND actual vmlinux definitions, all owner vmlinux, 76 ordinary +56 GPL exports, empty namespaces, zero unresolved; 4663 kernel export rows. 85 project-private target dependencies=51 actual composite definitions +34 external imports. Both guarded DM symbols actual __export_symbol in dm.o, actual __ksymtab in vmlinux, GPL empty namespace, two PLT32 call relocations each in target and final module. Retained MM helpers defined in vmlinux, not exported. Both actual EACCES disassembly logs independently verified; scope88/3 TUs and origin72/5 TUs per hosted DWARF. Standalone page_io/zswap/controller ELF files not retained; hosted image/layout receipts and hashed logs only.

## Deliberate exclusions and remaining gates
Historical staging, not current-source qualification:
| Frozen file | Frozen blob | Historical staged blob |
|---|---|---|
| zswap-import-codec.h | 6e1ad279d0384311a4092bdc9a13d5f1f16676e2 | 0d888fe4c74115ab2388f1df1dc0b86ae4b9b6c6 |
| zswap-original-extent.c | 533c7d29cafd34b8a1019a2ac2cc7805a081cf9d | c6c5af281a636447126e1a8b67484d954158a300 |
| zswap-original-extent.h | 5664e6078f7186a7791ea16764f770b8f67d6626 | 34572d01fffe1b276c2d023822266eda29a2137e |
| zswap-reclaim-policy.h | e43e589508ec04e6c278ba17bc75df2690b22a7c | not staged |

No initramfs payload, actual boot, module load, runtime lifetime/concurrency, lockdep, teardown, physical qualification or active exports. No current-source or upstream publication claim. Exact future VM execution requires separate authorization and independent userspace/harness/identity gates. **PASS_EXPANDED_CONFIG_BZIMAGE_LINK_MODPOST_ONLY_NO_RUNTIME**. AUTH0, Phase A BLOCKED, observation UNKNOWN, persistence UNPROVEN, ORDINARY, experimental OFF, native runtime/physical NO_GO. A1 may integrate these two terminal evidence files. No further A10 source writes.
