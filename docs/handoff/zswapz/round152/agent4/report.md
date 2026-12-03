# Round 152 Agent 4 — BLOCKED (guarded census implemented and tested)

## Candidate and verified evidence
Frozen engineering parent `5f70e6955cea2f034fcaa52d86060e74f7f4652a` / tree `c3904f6a0e89ea1fa2c29c36f700f73d07c332b6`. Restored actual history pack 47109064334 at `760432b8da5d9619816244be3db1d7287628df9d` / tree `0fcdafed553444f04bb7801ab3145bb20f8521ab`: 16/16 ZIP chunks CRC/length/SHA256 verified, 261928921 bytes, 59795 Git objects, strict index-pack/fsck exit 0. Published exact delta excludes this lane's inputs; seven existing touched/dependency blob identities verified against immutable frozen-parent fetch_file. Scoped source projection, not full frozen-parent history. First restore script exit 1 (mistakenly included toolchain.txt in JSON equality), corrected and retained. First container streaming request refused before execution; no numeric process receipt. No new transport, peer dependency or retired experiment.

Implemented actual authority map/sidecar census in authority.c/.h, guarded by SWAPZ_ROUND152_LIVE_CENSUS_TEST in userspace only. Explicit exclusive caller, bounded preallocated disjoint scratch, no hot-path allocation or status scan, output committed only on complete validation. Validates legal class/start/segment geometry, exact map reference multiplicity and unique record index, RAW/packed distinction, occupied interior, invalid/zero mapping, nonzero map generation, stale sequence, typed refusal, in-flight/batch/GC refusal. Dead and abandoned extents excluded from live M. Actual data-only authority stage/bind/seal/finish, overwrite/discard/GC transitions exercised.

| Directed execution | Result |
|---|---|
| GCC 14.2 strict C17 warnings-as-errors, ASan/UBSan | compile 0, run 0 |
| Clang 17 strict C17 warnings-as-errors, ASan/UBSan | compile 0, run 0 |
| Python physical allocation proxy refusal | 1/1 PASS, exit 0 |
| Normal host compilation without census macro | exit 0; census symbol absent |
| Exact patch reverse/forward/check/byte equality | exit 0 |

Host fixture packed 3 maps / 1 live block, RAW overwrite plus surviving packed extent 3 maps / 2 blocks, final sibling discard leaves RAW singleton 1/1, packed singleton 1/1, actual GC rotation 2/2; all 1/2/4 classes covered. Negative cases include corrupted refs, duplicate index, interior overlap, zero generation, typed reserved bit, orphan sidecar, stale sequence, insufficient scratch and pending ownership. No partial result on failure. Host map count is Nmap, not physically verified nonzero useful N: invalid maps can mean zero/unmapped, valid force-RAW could contain zero; header page0 exclusion and byte oracle must be bound to exact operation stream. Dummy compressed payload publication proves CRC binding, not decode/readback. Allocation consumption C remains UNKNOWN; no matched committed/failure-visible operation ledger. Tail subset of alignment holes, GC bytes already within physical write counters, cursor/program sum not live capacity. No kernel module compile/load, hosted CI or physical I/O. Physical report explicitly leaves census authority UNAVAILABLE; N/M/C null.

Native prerequisite: actual target lifetime and closed-admission DM SRCU/upper/preparation/worker/lower/completion drain; hold ordered_owner for entire scan, fail on contention/failed drain/GC recovery; explicit generation/cut/incarnation binding and authenticated byte oracle. Sequence is stale guard not synchronization; generation sum diagnostic only. Current fixture scratch cap 1048576 blocks/8 MiB does not cover selected large-card geometry; future native caller needs scalable bounded scratch. No native ownership claim from single-thread fixture. A1 owns integration and canonical standards; proposed standard is directed host fixture with exact strict GCC/Clang sanitizer commands, 90s watchdog, semantic negatives, and no physical upgrade without verified native census and cost ledger.

## Exact artifact recovery
All evidence is stored in this directory, split into four inert text parts. At immutable archive commit [1fadf51b](https://github.com/k1moradi/swapz/tree/1fadf51baa9d6ad269368af8555a9d35e98ca1d1/docs/handoff/zswapz/round152/agent4), all 4 parts read back with local blob SHA equality and SHA256 equality. The SHA256 manifest was published at [4643a337](https://github.com/k1moradi/swapz/blob/4643a3375a5c5ac801a8a03aee4220a4116dd452/docs/handoff/zswapz/round152/agent4/SHA256SUMS.txt). Remote readback reconstructed 11835 decoded bytes, SHA256 `75a25d25a26614f68f191621b1b6918481b956ff162cc1700c04e9f6ecd05afb`, identical to locally extracted archive. All 17 inner manifest members verified (exit 0). Outer manifest blob `ae71edbf75c6c7584acf57424b3c88bb48193836`; SHA256 `1a34203e45924f3660c1e29ee833caa18d8f29870d8157f07212041304a286c1`.

```sh
cat raw-evidence.part0[0-3].txt > raw-evidence.tar.gz.base64.txt
base64 -d raw-evidence.tar.gz.base64.txt > raw-evidence.tar.gz
sha256sum raw-evidence.tar.gz
mkdir -p a4-evidence
tar -xzf raw-evidence.tar.gz -C a4-evidence
(cd a4-evidence && sha256sum -c SHA256SUMS.txt)
```

Archive includes exact `agent4.patch.txt` (SHA256 `ac16555eefba112cf430e357e9f17082c8d956a17f25217ca538023bcfcc64c9`), full original report, source identities with pre/postimage blob hashes and modes, source cut, raw restoration/test logs, commands, numeric receipts and inner manifest. Only inert documentation artifacts written to GitHub; no production source integration, branch, PR, fork or force push.

AUTH=0; Phase A BLOCKED; observation UNKNOWN; persistence UNPROVEN; ORDINARY; experiments OFF; native/physical NO_GO; unchanged watchdog 90s.
