#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Run unchanged R145 block-first corpus on the verified current kernel, with a test-only measured capacity hook."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shlex
import subprocess

ROOT = Path(__file__).resolve().parents[4]
CODEC = ROOT / "tests/runtime/native/codec"
KERNEL = ROOT / "src/kernel"
TREE = "6a1a3596e95ade88dedb76cc9eafc594f5346766"
HISTORICAL = {"block-first-selection.c": "ccaf8215406e9416e1c8125b632dc47d3542a7bb",
              "block-first-selection.sh": "9ce8515bad332d7d94b4371e340a35ce7087fa57",
              "block-first-selection-summary.py": "cfdcd741ce8d88156665a29f3213d763ade236ac"}


def require(condition, reason):
    if not condition:
        raise RuntimeError(reason)


def run(command, **kwargs):
    command = [str(x) for x in command]
    print("+", shlex.join(command), flush=True)
    result = subprocess.run(command, cwd=ROOT, timeout=90, **kwargs)
    print("exit", result.returncode, flush=True)
    require(result.returncode == 0, "command failed: " + shlex.join(command))


def git(*args):
    return subprocess.check_output(("git", "--no-replace-objects", *args), cwd=ROOT, timeout=90).decode().strip()


def blob(data):
    return hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--cc", choices=("gcc", "clang"), required=True)
    parser.add_argument("--sanitizer", action="store_true")
    options = parser.parse_args()
    output = options.output.resolve()
    require(output != ROOT and ROOT not in output.parents, "external output required")
    require(not output.exists() or (output.is_dir() and not any(output.iterdir())), "empty output required")
    require(git("branch", "--show-current") == "main", "local main required")
    require(git("rev-parse", "HEAD:src/kernel") == TREE, "current kernel tree drift")
    require(not git("status", "--porcelain", "--", "src/kernel"), "current kernel working drift")
    for name, digest in HISTORICAL.items():
        require(blob((CODEC / name).read_bytes()) == digest, "historical runner drift: " + name)
    current_inputs = (CODEC / "round147-capacity-corpus.c", Path(__file__).resolve(),
                      CODEC.parent / "mapping/allocator-admission.c")
    for path in current_inputs:
        require(blob(path.read_bytes()) == git("rev-parse", "HEAD:" + str(path.relative_to(ROOT))),
                "current fixture drift: " + str(path))
    output.mkdir(parents=True, exist_ok=True, mode=0o700)
    source = (CODEC / "block-first-selection.c").read_text()
    declaration = '''\nextern int round147_capacity_corpus(const struct swapz_compressed_page *, unsigned, unsigned, unsigned, unsigned, const swapz_u8 (*)[SWAPZ_BLOCK_BYTES], unsigned, unsigned, unsigned, unsigned, unsigned);
extern int round147_capacity_finish(void);
'''
    anchor = '#include "predictor-route.h"\n'
    require(source.count(anchor) == 1, "declaration anchor")
    source = source.replace(anchor, anchor + declaration, 1)
    anchor = 'm->scan=reads;m->read_requests=read_requests;'
    require(source.count(anchor) == 1, "measurement anchor")
    source = source.replace(anchor, anchor + '''\n if(policy==DEFAULT)CHECK(round147_capacity_corpus(ordered,ordered_count,m->compressed,cap,cursor,&corpus[cohort][window],count,FIRST_SLOT,m->m,m->capacity,m->requests)==0);''', 1)
    anchor = 'free(workspace);fprintf(stderr,"PASS: matched RAM placements, COW generation and guarded decode\\n");'
    require(source.count(anchor) == 1, "final summary anchor")
    source = source.replace(anchor, 'CHECK(round147_capacity_finish()==0);' + anchor, 1)
    generated = output / "composed-corpus.c"
    generated.write_text(source)
    print("current kernel", TREE, "source blob", blob(source.encode()), "local head", git("rev-parse", "HEAD"), flush=True)
    flags = ["-std=c11", "-Wall", "-Wextra", "-Werror", "-I", KERNEL]
    if options.sanitizer:
        flags += ["-O1", "-g", "-fsanitize=address,undefined", "-fno-sanitize-recover=all", "-fno-omit-frame-pointer"]
    else:
        flags += ["-O2"]
    arch = {"x86_64": (("sse2", "-msse2"), ("avx2", "-mavx2"), ("avx512", "-mavx512f")),
            "aarch64": (("neon", ""),)}[os.uname().machine]
    objects = []
    for name, flag in arch:
        obj = output / f"predictor-{name}.o"
        run([options.cc, *flags, *([flag] if flag else []), "-c", KERNEL / f"predictor-{name}.c", "-o", obj])
        objects.append(obj)
    binary = output / "block-first-capacity"
    run([options.cc, *flags, generated, CODEC / "round147-capacity-corpus.c", KERNEL / "codec.c", KERNEL / "predictor.c", *objects, "-llz4", "-o", binary])
    env = os.environ | {"ASAN_OPTIONS": "detect_leaks=1:halt_on_error=1", "UBSAN_OPTIONS": "halt_on_error=1"}
    with (output / "corpus.bin").open("wb") as stream:
        run([binary, "--corpus"], stdout=stream, env=env)
    print("corpus SHA256", hashlib.sha256((output / "corpus.bin").read_bytes()).hexdigest(), flush=True)
    cpu = min(os.sched_getaffinity(0))
    with (output / "trial.csv").open("w") as csv, (output / "trial.log").open("w") as log:
        run(["/usr/bin/time", "-f", "elapsed=%e rss_kib=%M exit=%x", "timeout", "90s", "taskset", "-c", str(cpu), binary], stdout=csv, stderr=log, env=env)
    # The unchanged R145 CSV validator must still accept every old row.
    spec = importlib.util.spec_from_file_location("historical_validator", CODEC / "block-first-selection-summary.py")
    require(spec is not None and spec.loader is not None, "historical validator unavailable")
    validator = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(validator)
    summary, identities = validator.summarize(output / "trial.csv")
    (output / "summary.json").write_text(json.dumps({"round":147, "kernel_tree":TREE,
        "historical_assertions_passed":True,"identity_rows":len(identities),"measurements":summary}, indent=2)+"\n")
    require("REAL_CAPACITY_PASS" in (output / "trial.log").read_text(), "missing new corpus proof")


if __name__ == "__main__":
    main()
