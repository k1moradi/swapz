#!/usr/bin/env bash
# Private rootless experiment: explicit output directory outside checkout.
set -euo pipefail
repo=$(cd "$(dirname "${BASH_SOURCE[0]}")/../../../.." && pwd -P)
out=$(realpath -m -- "${1:?provide output directory outside source tree}")
compiler=${CC:-gcc}; cpu=${CPU:-0}; configuration=${CONFIGURATION:-optimized}
trials=${TRIALS:-1}
# Reject invalid destinations and modes before creating any evidence files.
[[ "$out" != "$repo" && "$out" != "$repo/"* ]] || {
 echo 'output directory must be outside source tree' >&2; exit 2;
}
[[ "$configuration" == optimized || "$configuration" == sanitizer ]] || {
 echo 'configuration must be optimized or sanitizer' >&2; exit 2;
}
# A positive decimal count prevents silent zero-trial success and evaluation
# of an arbitrary shell arithmetic expression supplied through TRIALS.
[[ "$trials" =~ ^[1-9][0-9]{0,2}$ ]] || {
 echo 'TRIALS must be a decimal integer from 1 to 999' >&2; exit 2;
}
cd "$repo"
[[ $(git branch --show-current) == main ]]
[[ $(git rev-parse HEAD:src/kernel) == c2d5e5ecde65ae73c75d8e1d55d17fe5961f939f ]]
git diff --quiet HEAD -- src/kernel
mkdir -p -m 700 -- "$out"
# Never overwrite a prior experiment, even if a later command fails.
if [[ -n $(find "$out" -mindepth 1 -maxdepth 1 -print -quit) ]]; then
 echo 'output directory must be empty' >&2; exit 2
fi
flags=(-O2); if [[ $configuration == sanitizer ]]; then
 flags=(-O1 -g -fsanitize=address,undefined -fno-sanitize-recover=all -fno-omit-frame-pointer)
fi
common=(-std=c11 -Wall -Wextra -Werror -I src/kernel "${flags[@]}")
objects=()
case $(uname -m) in
 x86_64) for pair in sse2:-msse2 avx2:-mavx2 avx512:-mavx512f; do
  object="$out/predictor-${pair%:*}.o"; "$compiler" "${common[@]}" "${pair#*:}" -c "src/kernel/predictor-${pair%:*}.c" -o "$object"; objects+=("$object")
 done;;
 aarch64) object="$out/predictor-neon.o"; "$compiler" "${common[@]}" -c src/kernel/predictor-neon.c -o "$object"; objects+=("$object");;
 *) echo 'unsupported native architecture' >&2; exit 1;;
esac
"$compiler" "${common[@]}" tests/runtime/native/codec/block-first-selection.c src/kernel/{engine,authority,codec,predictor}.c "${objects[@]}" -llz4 -o "$out/block-first-selection"
export ASAN_OPTIONS=detect_leaks=1:halt_on_error=1 UBSAN_OPTIONS=halt_on_error=1
"$out/block-first-selection" --corpus | sha256sum > "$out/corpus.sha256"
for ((trial=1;trial<=trials;trial++)); do
 /usr/bin/time -f 'wall=%e rss_kib=%M exit=%x' timeout 90s taskset -c "$cpu" "$out/block-first-selection" > "$out/trial-$trial.csv" 2> "$out/trial-$trial.log"
done
