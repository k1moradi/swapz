# Round 158 Agent 3 — BLOCKED / actual partial target-resource implementation (AUTH0)

Concatenate six binary parts in order; archive is 15228 bytes. SHA256 ade32a0ebe14b5361ac786e8264e714a028df3a87fd3a9993aedde5a1fd9d4a0.

```sh
cat handoff.tar.xz.part-0{0,1,2,3,4,5} > handoff.tar.xz
printf '%s  %s\n' ade32a0ebe14b5361ac786e8264e714a028df3a87fd3a9993aedde5a1fd9d4a0 handoff.tar.xz | sha256sum -c -
mkdir evidence
tar -xJf handoff.tar.xz -C evidence
(cd evidence && sha256sum -c SHA256SUMS)
```

Archive includes report.md (detailed implementation and blockers), numeric-results.json, source-identities.json, full-index root-relative product.patch and empty Linux patch, commands.txt, raw initial/final compiler/test logs, restore and patch verification logs, SHA256SUMS. Source artifact 15843235190 verified 145/145, 3487797 bytes. 3 changed paths, forward/reverse byte exact, 6/6 new state tests each GCC/Clang ASan/UBSan, 16 contenders/one winner each (pthread lock primitive, not native concurrency). Initial header missing NULL corrected. Native compile/run NOT_RUN.

Actual guarded claim/bind/release callbacks; dedicated cold-allocated queue admission cell and RAW/compressed prep workspace with genuine existing FIFO/codec producer, separate final workspace and FIFO retirement; exact area, lease, folio, swap entry and store checks; ordinary preparation masks and all READ buffers excluded. No positive native registration. Narrow typed dependency contract; A1 must supply actual live table/area fence and pre-suspend/delete exclusion; A2 authentic clone snapshot and terminal join; A6 real lease-bound allocator settlement and refresh. DM per-BIO clone allocation not reserved pre-issue; cannot claim guaranteed queue reservation. Void suspend cannot refuse; dtr quarantine not a safe lifetime protocol. READ buffer isolation only, no independent lower credit/service proof. Native callback lock paths, full build and physical savings unproven. No repeat prior matrix. AUTH0, Phase A BLOCKED, observation UNKNOWN, persistence UNPROVEN, ORDINARY, experiments OFF, Phase B OFF, native/physical NO_GO, registered -EACCES and watchdog 90s unchanged. Agent 1 retains sole engineering integration.
