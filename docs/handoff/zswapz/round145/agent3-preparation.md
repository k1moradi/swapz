# Round 145 — Agent 3 independent preparation (NOT ROUND_OPEN)

**PREFLIGHT_BLOCKED — historical archive publication only; exact source and host dependency preflight PASS. Implementation NOT_STARTED.**

Assignment: detached foreground RAW fallback and exactly-once completion. Exclusive production ownership src/kernel/dm-target.c plus related tests. No engine, authority, predictor or codec changes. Follow Agent1's updated [assignments](https://github.com/k1moradi/swapz/blob/b14957f8974c1a18c0fb43b73d3281bd0da69083/docs/handoff/zswapz/round145/README.md); no implementation until authoritative ROUND_OPEN and revalidation of the opening pin.

## Verified frozen source

Fresh source-only [run 46790522710](https://github.com/k1moradi/swapz/actions/runs/46790522710), job 143151502054, manifest artifact 15561468006. All 16 ordered chunks verified independently for exact ZIP member/CRC/size/SHA256. Manifest ZIP SHA256 167669d631e2ee9726386cb63bd9447c7b0edc5275ef7d644c21dfd079f6ee2e. Assembled 254864321-byte pack SHA256 962d51013abfed229b26132c6225ece943ede4e7971d563d6366a244e2f54de8. Git strict index-pack exit 0 (5.43s), full strict fsck exit 0 (9.51s). Local main HEAD 9402f9cf359bc52d85caf10be183abadb5bf148b, tree 8d47f22566686f83de186d39dca83cdcacd7a709, clean checkout. Engineering ancestor e5c724e63b53c69ca877535eef9344edc0a0e4dd and tree d438708bd2bdba6a2a228baba00cd9a51c31800c verified; all 69/69 Round143 manifest postimages verified against exact target tree including modes, sizes, Git blob hashes and complete diff path set. No src differences from engineering ancestor. Read AGENTS.md, relevant operating/coding/testing rules and archived Agent5 fallback evidence. Agent5 fallback fixture blob e01fb8e4a696433f8a500fbda293f41909462168; dm-target.c blob b7f2d43b4eca2df61bc180d50f3b6080ead62d6d. Existing Agent5 supplemental evidence is test-only, not native BIO lifetime or ACK proof.

## Host dependencies

Rootless uid 1000, affinity CPUs 0–4, cgroup quota four CPUs. GCC 14.2, Clang 17, Python 3.13.5, GNU Make 4.4.1, liblz4 1.10.0. GCC and Clang compiled and ran isolated warning-clean pthread/LZ4 4096-byte roundtrip with ASan+UBSan/leak detection, exits 0. No product tests, kernel build, loaded runtime or physical experiment. Clean source retained. [Machine-readable results](agent3-preparation-results.json), [transport verification receipt](agent3-transport-verification.txt), [archival dependency smoke source](agent3-dependency-smoke.c.txt).

## Publication and remaining blocker

R144 [evidence](../round144/agent3-evidence.md), [results/raw timing samples](../round144/agent3-results.json), [all 66 archived harness source files](../round144/agent3-artifacts/README.md), [publication manifest](../round144/agent3-artifacts/publication-manifest.json). This candidate supersedes e8fcc93dfff2e79ec8faa4be79db2591ae9881fe; it preserves original report and source chunk blob identities, renames loose archival .c/.py files to .c.txt/.py.txt under Agent1's latest placement rules and adds this independent receipt. Full original binary archive, separate raw log/disassembly files and corpus binaries not fully uploaded. DNS failure and connector non-UTF8/local-file transfer limitations remain; no regenerated measurements. Source subset, original four reports, numerical samples and artifact hashes are GitHub-published. Agent1 alone integrates; no remote-ref update. Initial streaming transport error recovered by noninteractive exec; root-owned inspection git status refused dubious ownership, rerun as uid 1000 passed. Repository-wide policy and product qualification not run for this candidate. Revalidate opening pin before implementation.

## Opening gate

No implementation started; no other worker dependency. Preserve existing tests and 90-second watchdog. Keep ordinary 4096-byte RAW uncompressed, detached async non-FUA only, immutable snapshots, fail-closed publication, no synchronous lower I/O from map, exactly one upper completion owner, bounded allocations. AUTH=0; Phase A BLOCKED; ORDINARY; production experiments OFF; native/physical NO_GO.
