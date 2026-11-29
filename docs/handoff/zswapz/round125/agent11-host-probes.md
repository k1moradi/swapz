# Round 125 Agent 11 — reproducible host-only ownership probes

These are the exact C source files used in the Round 124 lifetime audit and rerun independently in Round 125. They are **not** native kernel/runtime tests. They use the genuine pinned `include/linux/swapz_trial_debt.h` and model callback, RCU and spin-gate services explicitly.

Pinned staged Linux commit: `c339f4010dea8b0d754f84ace70cd1b089878ef8` (tree `7494ea078a05b0b824c3f263260e45c1f78bcfd3`). Use the already verified R119/R121 artifacts and R120 composed diff, followed by the exact immutable R121/R122 patches. This is an offline host test only; no module insertion or physical I/O.

From the repository's `tests/archive/round125-agent11/` directory, after `LINUX_ROOT` points to the staged, source-only Linux tree:

```sh
set -eu
for compiler in gcc clang; do
  for source in a11-debt-probe.c a11-candidate-owner-probe.c; do
    binary="$(mktemp)"
    trap 'rm -f "$binary"' EXIT
    "$compiler" -std=gnu2x -Wall -Wextra -Werror \
      -fsanitize=undefined -fno-sanitize-recover=all -fno-omit-frame-pointer \
      -I "$LINUX_ROOT/include" "$source" -o "$binary"
    "$binary"
    rm -f "$binary"
    trap - EXIT
  done
done
```

Expected: `PASS 26 exact debt helper assertions; 192-slot saturation checked` and `PASS 34 isolated candidate owner checks; actual pinned debt primitives` from each compiler. Source SHA256:

- `a11-debt-probe.c`: `83bcd1cb3d7f844f6db2c43eb87c61a248a7f8fd1b55332fb45b411f60bdf4b4`.
- `a11-candidate-owner-probe.c`: `44b749113d2f306b86c8941b518c8364127e11f44411d7fe86367f47955faa92`.

**Actual-C lifetime replay** (separate): `tests/runtime/native/round122-original-bio-native-read-test.py` and `tests/archive/round123-agent11/round123-original-bio-lifetime-test.py` must reside in the same directory; the latter asserts the frozen R122 SHA256. On the strict indexed R121+R122 composed Linux tree, run the former for 42/42 and the latter with `--baseline` for 45/45, then strict indexed-apply `tests/archive/round123-agent11/round123-original-bio-lifetime.patch` and run without `--baseline` for 51/51 and `--check-guard-off-index` for four native files. 45/45 **documents three frozen R122 defects**; it is not evidence that the baseline is safe. The corrected 51/51 remains modeled actual-C evidence, not a kernel object/link/lockdep/runtime qualification.

The replay never adds REQ_SWAP to native READ, changes live I/O, grants admission, or installs the optional guarded source into a production path. The extra Clang baseline check needs `-Wno-unused-function` in the test fixture only because the modeled included ticket header leaves inline helpers unused; it does not relax warnings on any kernel source.
