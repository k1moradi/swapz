# Round 148 — Agent 5 consolidated evidence

**REPORT_READY (test-only); production admission disabled.**

## Provenance and scope

Assignment c9ed526823465ce039c19abfd5421d1ac80f90ff, opening issue #266 comment 7360233450, STARTED 7360929488. Base transport 46935742682 / manifest 15637477140: ZIP SHA256 daab45d13a22b5872a5fb47c817549f7c94c0c06537275434a02b628895567ee; all 16 ordered members CRC/size/SHA256 verified, pack 259566371 bytes SHA256 5ca2e0e4d9d6b1636b0ef7a08485aa711f101c32a01d2731fd55f9b34e05fe77. Strict index-pack and full strict fsck passed. Base 3e0d5f3a97e58d637c1cf2f56d1210fc407527d3 / c665ab6f4a1bc73f64064ae901207a53a4ca5360. Independently reconstructed 17 exact postimages using indexed patch hunks and exact per-file bytes; Git write-tree equals d37550c3af3adeca4c6acb293c9f2c2d1bc7e65b, kernel 6a1a3596e95ade88dedb76cc9eafc594f5346766, authoritative snapshot b0c54af42cb351561e135302e1e385a3244ac376. Local main baseline 5eeb2391dd14f2c2d39bd98fc9bf27ed1fa3cd03. Local tested source 827f687a07cef7acabe16149ed02b689196dcc0d / c54187a1bbe3c171854a258ca9b072edfdb5150c; clean, final strict fsck exit 0. Immutable scoped source candidate 69de2283090cae46a46affa68c3550a3d4a0f7ff / f834816e1aa3e9fbbbcb19536db0a4f1f471cf4a, parent integrated main 8dab1b201e6ba281f8d4938b9fbffae3d1dc614c. Remote tree differs from local source-only tree by pre-existing handoff files; exact owned postimages verified. Two active test paths (+349/-1); kernel source unchanged, no remote ref mutation. No production code proven dead.

## Engineering

Existing R147 alternative required separate writer calls. New opt-in --same-window composes a temporary exact-source host translation unit, redirecting just the private planner call at swapz_engine_prepare_batched_run. All staging, lower-run preparation/completion, allocator shared dead-segment proof and writer loop remain actual code. No product hook, production export, new codec or persistent format. Test-owned bounded search uses the existing prefix/suffix geometry proposal, then shared authority proof for both alternatives. Require same allocated extent M, strict M<N excluding existing RAW/zero, candidate C lower than both current compressed and exact RAW, nonincreasing cold payload reads/extent count and same two requests. Require ordinary OPEN owner and a natural rotation boundary; reject GC-dependent or callback-dependent placement. Re-evaluate token and candidate before first reservation, check owner/epoch/geometry/generation and re-quote after first actual publication. First plan chooses legal 1/2/4 classes and positive ordered takes, normal suffix planner retained after publication. Actual success validates each map, extent, generation, lower blocks, request and alignment counter. Exact original bytes for real corpus RAW alternative and guarded decoded readback. No added RAW buffer retention. Fixture serialized; temporary test-only global execution pointer only valid within synchronous call, cleared on every exit. The actual natural run boundary is not an added publication, but its logical cut differs; that is the reason to retain this as test-only rather than change production ordering semantics.

## Exact results (per compiler, not pooled)

32736 tiny oracle comparisons, no mismatches. Original 3585 matched allocation cases: 3060 strict, 518 neutral, 7 tail erased; 45 geometry-only same-M opportunities/54 theoretical tail blocks; **zero** selected by conservative same-window choice. Tiny 1146 and matched 292 rows with holes inspected, zero selected. Five directed windows: aggregate M37 unchanged, C46→37, holes9→0, requests10→10, cold90→90, scan37→37. Natural first cut changes as follows:

| Count | Cap | Cursor | Baseline cut | Alternative cut | M | C before | C after | Cold reads | Scan reads |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
|16|2|251|3|11|7|10|7|20|7|
|11|0|253|4|5|7|8|7|14|7|
|16|2|248|12|14|9|10|9|20|9|
|16|2|251|3|10|7|10|7|20|7|
|14|3|253|4|5|7|8|7|16|7|

These synthetic length witnesses demonstrate actual allocator geometry but not codec validity; the independent original-byte corpus validates real encoded data. Both compilers run exact historical corpus on current frozen source: 1120 windows / 5600 rows / 86120 guarded nonzero reads, 844 exact all-RAW alternatives (828 default +16 directed), 17904 original-byte checks including extra same-window readback. Identical 3145728-byte deterministic corpus SHA256 1db9afe5b6b4705446283a1d2a0ee923cb41cf9bdc37fe594bcbccb9cae250fe. 34 real rows with holes inspected; one selected and executed, real LZ4 witness N16 M7 C10→7, cap2 cursor251 natural cut11, requests2→2, cold20→20 scan7→7. All original bytes verified. No new physical writes saved in compressed alternative relative to baseline M; capacity holes avoided (not lower-write blocks), strict savings against all-RAW N. No physical-device inference.

## Failure atomicity and bounds

For each five directed cases, actual stale-generation and unknown callback pre-reservation refusal, actual second lower EIO retains exact successful prefix and ordinary suffix-only retry, late generation mutation after first actual publication refuses second run before reservation/write, no pending/in-flight authority. Existing R147/R145 assertions unchanged and rerun: shared proof 14 cases, stale owner, duplicate invalid input, mixed RAW/zero and portable fence failure, actual ENOSPC/GC suffix retry, strict GC R<F, rotation/recycle fault/refusal, overwrite uncertainty and wrap. Those are inherited guards, not a claim that the optional candidate was run with DM asynchronous/FUA or GC enabled. Candidate never allowed on GC-dependent quote; native/physical NOT_RUN. No new per-page RAW ownership or retention. Scratch object sizes measured: choice 344 B, synchronous execution context 32 B, suffix quote 340 B; existing selection 2360 B and bounded oracle DP 33800 B (test-only, not production hot-path recommendation). These are object sizes, not a peak stack bound. Search at most 63 cuts for <=64 input records; existing oracle bounded. Test-only observed CPU ticks: GCC tiny 6.807 ms, matched 4.767 ms, directed 0.126 ms, real 0.484 ms; Clang 8.510/4.108/0.143/0.474 ms. Directed execute/revalidate GCC 1.512 ms Clang 1.572 ms; real 0.310/0.276 ms. Host sanitizer measurements include fixture overhead, not production performance or a speedup claim.

## Executed builds and regressions

GCC14.2 / Clang17, Python3.13.5, liblz4 1.10.0. All runs used -Wall -Wextra -Werror, ASan/UBSan, no recover, leak detection. Exact commands and exits retained in archive. Separate canonical prerequisite builds allow watchdog-compliant execution; unchanged timeout 90s each fixture/command. No failed test/compiler exits in completed qualification. Initial rejected streaming tool invocation and incomplete transfer were transport-only; exact source restored and verified, no partial overlay used. No tests omitted due to peer dependencies.

| Suite | GCC seconds / exit | Clang seconds / exit |
|---|---:|---:|
| build | 10.08 / 0 | 7.81 / 0 |
| mapping | 48.11 / 0 | 44.17 / 0 |
| gc | 11.54 / 0 | 10.91 / 0 |
| lower-io | 0.78 / 0 | 0.77 / 0 |
| codec | 1.42 / 0 | 2.02 / 0 |
| predictor | 3.45 / 0 | 3.40 / 0 |
| Same-window allocator | 28.75 / 0 | 28.30 / 0 |
| Same-window original-byte corpus | 23.99 / 0 | 23.57 / 0 |

## Disposition / canonical standards addition for Agent 1

Keep ordinary writer and current optional gate unchanged. Future certified capacity tests must distinguish fewer writer invocations or publication events from a changed logical commit cut. A geometry-only proposal is never a certificate: bind owner/epoch and both exact allocator costs, re-validate before reservation and after prefix publication, preserve strict M<N and Ccmp<Craw, reject uncertain callback/GC placements, prove equal or lower read/request cost, and check original-byte reads and second-write failures on the actual writer loop. Retain the current --same-window opt-in host fixture and original historical assertions, not a new unreachable production planner API. Logical-prefix shift 3→11 is observable on failure; production integration and DM ownership/ACK equivalence remain unqualified. The 45 theoretical opportunities remain potential. No hot-path performance qualification or actual device/media savings. No production deletion or shared standards file modification; this consolidated appendix is the scoped standards proposal for sole integrator.

AUTH=0; Phase A BLOCKED; ORDINARY; experiments OFF; UNKNOWN/UNPROVEN; native and physical NO_GO; unchanged 90-second watchdog. All work local main only. Agent 1 alone integrates remote main.
