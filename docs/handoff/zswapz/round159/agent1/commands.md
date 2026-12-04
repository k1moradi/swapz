# Joined R159 host evidence reproduction
Restore exact R159 source using the R160 source-ready receipt/helper. From restored root, run these actual commands with each compiler cc=gcc and cc=clang. Host tests use primitive shims; not native I/O or admission.

```sh
set -euo pipefail
for cc in gcc clang; do
  python3 -B product/tests/runtime/native/mapping/cooperative-run-terminal.py linux "$cc" split-only
  "$cc" -std=c17 -D_XOPEN_SOURCE=700 -DSWAPZ_COOPERATIVE_OWNER_TEST -Wall -Wextra -Werror -pedantic -pthread -O1 -g -fsanitize=address,undefined -fno-omit-frame-pointer -Iproduct/tests/runtime/native/mapping/mm-receipts-fixture -Ilinux/include -Iproduct/src/kernel product/tests/runtime/native/mapping/cooperative-settlement-handoff.c -o "/tmp/r159-settlement-$cc"
  "/tmp/r159-settlement-$cc"
  python3 -B product/tests/runtime/native/mapping/cooperative-settlement-provider.py linux "$cc"
  python3 -B product/tests/runtime/native/mapping/census-extent-read.py product "$cc"
  python3 -B product/tests/runtime/native/mapping/census-read-lifetime.py product "$cc"
  CC="$cc" python3 -B product/tests/runtime/native/mapping/cooperative-traversal.py linux --epoch-recovery
  (cd product && "$cc" -std=c17 -Wall -Wextra -Werror -DSWAPZ_COOPERATIVE_OWNER_TEST -DSWAPZ_ROUND153_LIVE_CENSUS_TEST -DSWAPZ_ROUND154_JOINED_CENSUS_TEST -DSWAPZ_ROUND155_CENSUS_BYTE_OWNER_TEST -Isrc/kernel tests/runtime/native/mapping/cooperative-open-tail.c src/kernel/authority.c src/kernel/codec.c -llz4 -o "/tmp/r159-open-tail-$cc" && "/tmp/r159-open-tail-$cc")
done
```

A1 used private temporary binary/log paths; raw stdout/stderr from both compilers byte-identical for each command. A7 checker ran independently on GitHub job 145290985829, not part of 14 host checks.
