# R162 A8 — bounded typed placement and rotating GC

Status: REPORT_READY for guarded host review only; native authority, physical activation and strict sustained peak savings remain BLOCKED. No shared source integration, native loading, device operations, or gate changes. A1 owns integration.

## Exact baseline and patch

Artifact 15905469009, source run 47460204243 job 145483592984; both mandatory pinned helpers independently executed twice (fresh verification restore). Corrected manifest 9b5b75683a2418c8eb7558714d9db77876c2f67e07fd24e269e0bb5b08832383, 174 files / 3993874 bytes. R161 joined 24/24 and native PASS_NO_LOAD are baseline only. Three full-index paths, forward/reverse check and postimage comparison pass. No changes to A11 READ functions or generic allocator algorithms.

Archive: base64 -d candidate.tar.xz.b64.txt | tar -xJf - in private staging; verify internal SHA256SUMS. Contains product.patch, exact pre/post Git and SHA256 identities, restore and patch checks, build/reproduction instructions, initial errors and final raw logs. Patch SHA256 0d6cdd27bb8253f74ecee476f777bfc853d63987d85e76a9ecf726a74c4d7ca8.

## Implemented

Guarded original-specific bounded stage/issue/cancel/finish uses existing dynamic allocator lease and ordered transaction, preselected exact mapping slots, retained decoder identities, alias and compact-sequence preflight; full completion and flush witness before atomic publication. Exact unissued cancellation; after issue unknown retains abandoned capacity, decoder and cooperative lease debts. Ordinary RAW overwrite of typed record preserves old reader pin and decode; existing ordinary predecessor for typed bounded placement refuses rather than bypassing generic contract. Singleton retirement is supported through original-specific validation. No positive native caller or synthetic native authority.

Guarded packed GC uses existing selected GC destination, exact intact typed extent and source pins, original compressed bytes and metadata, fresh decoder references, atomic destination/source count/liveness/sequence/mapping publication after complete lower fixture receipt. Actual generic role exchange refuses while old readers pin source and succeeds after retirement. Failed flush retains old maps, new decoder debt and abandoned destination; roles unchanged. Complete intact extent only; partial survival, compound discards, unsupported sidecars/census context and ordinary predecessors remain refused. No second allocator, no READ algorithm changes. External fixture completion is not independent native witness; native zswap codec/provenance, A3/A9 handoff and terminal integration still needed.

## New evidence

GCC 14.2, Clang 17, GCC ASan/UBSan no-PIE: 3 processes each (bound, bound-unknown, gc-unknown), 9/9 PASS; guard-off and original-only syntax 4/4 PASS. Initial assertion assumed refusal after RAW seed/cancel; actual compact sequence base was unset and stage succeeded; fixture corrected to test monotonic identity and exact cancellation. Combined-guard initial compile lacked census feature define; corrected flags. Both first failures retained, not concealed. No new native compile or runtime test. Exact LZ4/LZO byte reconstruction and read/overwrite/retire checks in host fixture.

Fixed geometry 1280 physical blocks, 64 logical, 512 fixed GC role blocks separately counted. Same operations within each matched pair, ordered cuts of occupied prefix plus live closed tail; not an independent physical trace. Churn 800 cycles: lower write blocks 2400 to 1600; dead recycles 7 to 4; peak unavailable foreground blocks 768 to 768, settled 608 to 576, live 1 to 1. Live GC 12 cycles: 12 role exchanges and 21 recycles in both arms; GC write/read blocks 36 to 24 each; all write blocks 3156 to 3132; total READ blocks 72 to 96 (requests 72 to 48); peak 512 to 512; settled 259 to 258; closed tail 249 to 251. Typed CPU and GC workload READ p95/p99 higher. No strict sustained peak improvement, no route-win claim. R161 recompress negative remains applicable; no new recompress comparison, RAM residency, PSI, physical evidence or native latency. Numeric JSON reports GCC observations, other compiler logs retained. A6 owns tail elimination; A11 owns READ efficiency.

AUTH0 unchanged: Phase A BLOCKED, observation UNKNOWN, persistence UNPROVEN, ORDINARY, experiments OFF, Phase B OFF, native and physical NO_GO, registration -EACCES, watchdog 90s.
