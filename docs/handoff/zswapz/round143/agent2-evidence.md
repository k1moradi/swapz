# Round 143 — Agent 2 evidence

**Disposition: BLOCKED — full local target tree and local replay qualification.** No source delta proposed.

## Source identities

- Engineering source: `e5c724e63b53c69ca877535eef9344edc0a0e4dd`, parent `518a892f4571a4572466c393a80c050fb508c316`, tree `d438708bd2bdba6a2a228baba00cd9a51c31800c`
- Remote `main`: `7374d9fa968affcabbe9ac3266d73e1eb0645e94`, tree `12a19551551170120e900895529eaab94d8b0f4a`
- Current `main` is three documentation-only commits beyond the engineering source. GitHub compare lists only the round143 README and manifest; recursive-tree comparison confirms no non-round143 file differs from the engineering tree.
- Local `main` remains at the exact verified restore base `d2f4d994a306cd4190c8f3dd9be4f9a1e5f00f05`, tree `8092d3acd1e7c36c23ba2b4bb75da6a46f4f68d6`. It is clean and has no additional branches.

## Frozen source transport — PASS

Downloaded the exact R130 source transport artifacts referenced by the round143 README: workflow run `46560480336`, job `142346368748`, manifest artifact `15445801444`, and all 16 ordered chunk artifacts. Verified each ZIP CRC and exact single-member name, every chunk byte count and SHA-256, concatenated pack byte count `254101159`, and pack SHA-256 `479d92da94e58e81affefdbfe743c483e7537a4af97d39805c5034b0968f6b11`. `git index-pack --strict --stdin` succeeded. Local `HEAD` and tree exactly match the declared base; `git fsck --full --strict --no-reflogs --no-progress` exited 0.

## Exact target tree — remote metadata PASS; local bytes BLOCKED

GitHub recursive tree API returned non-truncated trees: base 2,682 leaves, target 2,739 leaves. Independently compared all 69 manifest postimage paths against the target tree; all path/blob-SHA/mode/type records match, there are zero deletions, zero duplicate target paths, and zero mismatches. Current `main` contains 2,741 leaves; the only additions after the target commit are the round143 README and manifest.

Direct `git ls-remote https://github.com/k1moradi/swapz.git HEAD` failed with exit 128: `Could not resolve host: github.com`. The immutable GitHub tree/manifest metadata is accessible, but the 69 target postimage contents could not be transferred into the local working tree. The local checkout therefore remains the verified 2,682-leaf base, not the 2,739-leaf target. All 69 missing postimage paths, blob SHAs, modes and sizes are enumerated in the committed `integrated-source-manifest.json` at `7374d9fa968affcabbe9ac3266d73e1eb0645e94`; the machine-readable result points to that exact manifest. This is not a complete restore, and no metadata-only `write-tree --missing-ok` reconstruction is claimed.

## Local test disposition

- 185-test current source-contract suite: **NOT RUN** — exact target postimages absent locally.
- Independent `io-replay-test.py` suite: **NOT RUN** — exact target postimages absent locally.
- Alternate interpreter and constrained two-CPU matched repetitions: **NOT RUN**.
- No source/harness changes; no watchdog changes; no assertion or fixture weakening.

## Exact-source hosted evidence (not local evidence)

Workflow run `46697658856` on the engineering commit passed exact-C x86_64 job `142822053343` and ARM64 job `142822053189`. Both logs report `Ran 185 tests` and `OK` (23.179 s x86_64, 22.653 s ARM64). The suite includes `test_identical_off_swapz_replay_contract`, which invokes the actual `tests/runtime/benchmark/io-replay-test.py` with the selected `sys.executable`, checks exit status 0 and the `OK` marker, and enforces the unchanged 90-second timeout. The nested child output is captured, so the child elapsed time is not separately observable in these logs. Project-goals run `46697658837` also completed successfully, including source-contract job `142822053892` and repository-policy job `142822053694`. These hosted checks do not establish local source reconstruction, local replay timing, or alternate-interpreter headroom.

Historical comparator only: R142 source `ca217204796b77341cc5bf1a93ae03908856eda1` recorded 89.439 s nested replay on alternate Python under two-CPU affinity, approximately 0.561 s below the unchanged 90 s watchdog. This is not R143 evidence; R143 matched repeats remain unqualified. No speculative optimization is justified.

## Safety and next step

No `make test`/`fast_test`, no privileged package changes, no kernel build/boot/module load, no device I/O, swap activation, generated memory pressure, or physical-media experiment. No branches, PRs, forks, force pushes, remote-ref updates, or remote-main writes.

`AUTH=0`; Phase A `BLOCKED`; observation `UNKNOWN`; persistence `UNPROVEN`; route `ORDINARY`; production experiments `OFF`; native/physical `NO_GO`.

A complete local fast-forward/checkout of the exact current `main`, or an authorized local transfer of all 69 immutable postimages, is required before Agent 2 can execute the requested local suite and replay timing repetitions.