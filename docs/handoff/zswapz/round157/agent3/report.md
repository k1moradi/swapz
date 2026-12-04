# Round 157 Agent 3 — BLOCKED / actual partial resource candidate

AUTH=0; Phase A BLOCKED; observation UNKNOWN; persistence UNPROVEN; ORDINARY; experiments OFF; Phase B OFF; native/physical NO_GO; watchdog 90 seconds unchanged.

Actual patches and evidence are in five binary archive parts. Concatenate in order, verify archive SHA256 and extract:
```sh
cat handoff.tar.xz.part-0{0,1,2,3,4} > handoff.tar.xz
printf '%s  %s\n' e75a12d6d4de515c02abb0a25dbab02e865bfad50eb35b4acad82fa4aab7395d handoff.tar.xz | sha256sum -c -
mkdir evidence
tar -xJf handoff.tar.xz -C evidence
(cd evidence && sha256sum -c SHA256SUMS)
```
Archive is 12308 bytes, git blob bbf83fcf9a0dfc303892a208908a4fc028963f7e. Contains report.md, source-identities.json, numeric-results.json, exact full-index reversible linux.patch/product.patch, commands.txt, raw initial/final tests, restoration and patch verification logs, SHA256SUMS.

Exact source restore PASS: 142 files / 3425680 bytes. Linux changes move private optional SIO allocation to registration outside provider lock, retain across terminal joins, free only after unregister/drain. Product adds genuine cold surplus allocator segment isolation, excluded from ordinary allocation and GC, preserving original RAW fill/COW/GC geometry. No activation or new registration. New actual authority test 6/6 GCC and 6/6 Clang; updated primitive provider fixture 7/7 each; ASan/UBSan PASS, guard-off authority builds 2/2; forward/reverse byte exact 8 paths. Ordinary RAW writes 1024 / recycled 2 / held 256 blocks per authority test. No native compile or media evidence.

Incomplete: actual preallocated optional queue/staging, foreground READ queue reservation, live target/table/area/incarnation refs, optional allocator transfer and target claim/bind/release lifecycle remain open. No placeholder provider. Cold isolation refuses max geometry; exact same retained authority only, no cross-incarnation proof. Provider RT locking/native integration unproven; A2 terminal producer separate. A1 owns integration. See archive report.md for detailed limitations.
