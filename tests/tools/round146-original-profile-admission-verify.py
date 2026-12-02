#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Frozen-source LZO-RLE admission regression against actual dormant storage."""

import argparse
import hashlib
import os
from pathlib import Path
import re
import shlex
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
KERNEL = ROOT / "src/kernel"
SOURCE = KERNEL / "zswap-original-storage.c"
FROZEN = "9402f9cf359bc52d85caf10be183abadb5bf148b"
OVERLAY = "79c005b477963543eca8decf8378a729142a4282"
PINNED_OVERLAY = {
    "tests/runtime/native/fixtures/round145-typed-transfer-owner.c": "7a09af509cca5ff587965519f6a1ecc9704e610d",
    "tests/runtime/native/fixtures/round145-decoder-bridge-drain.c": "eba28357555a0dacdc1d0ed268c4650e20edff58",
    "tests/tools/round145-typed-transfer-owner-verify.py": "f2706fce99cbb03cf6bd338d24a60442283b2972",
    "tests/tools/round145-decoder-bridge-drain-verify.py": "773c8cac79d7e2cd07dbb927e166a2e8363d346b",
}
# The frozen overlay remains an immutable historical binding. Current
# working bytes are the separately reviewed combined postimages, including
# A4's exact current-source verifier revisions below.
PINNED_CURRENT = PINNED_OVERLAY | {
    'tests/runtime/native/fixtures/round145-decoder-bridge-drain.c':
        '9081ec8ce93b019e2d2fccf5da0c3ac461beecb9',
    'tests/runtime/native/fixtures/round145-typed-transfer-owner.c':
        'c12c03848bbb617050c2ca628d45181372dbccfb',
    'tests/tools/round145-typed-transfer-owner-verify.py':
        '3f2a4faabda4b7a077afb2aedf08acd1ff706d1c',
    'tests/tools/round145-decoder-bridge-drain-verify.py':
        'c829f60ad99383222451f5a5d3e1cc8a10120986',
}
FLAGS = ("-std=c2x", "-O1", "-g", "-Wall", "-Wextra", "-Werror",
         "-fsanitize=address,undefined", "-fno-sanitize-recover=all",
         "-fno-omit-frame-pointer", "-fno-pie", "-no-pie",
         "-Dcurrent=get_current()", "-DSWAPZ_ORIGINAL_STORAGE_TEST",
         "-DSWAPZ_ORIGINAL_EXTENT_TEST", "-DSWAPZ_ROUND066_IMPORT_DISK_TEST",
         "-DSWAPZ_ROUND067_IMPORT_DISK_PAYLOAD_TEST", "-Isrc/kernel")
GUARD = "\tif (!original_stream_supported(storage->image, &storage->record))\n\t\treturn -EOPNOTSUPP;\n"
PACKED_GUARD = ("\tfor (index = 0; index < count; ++index)\n"
                "\t\tif (!original_stream_supported(storage->image, &records[index]))\n"
                "\t\t\treturn -EOPNOTSUPP;\n")
ENV = os.environ | {"ASAN_OPTIONS": "halt_on_error=1:detect_leaks=1",
                    "UBSAN_OPTIONS": "halt_on_error=1:print_stacktrace=1"}


def require(condition, reason):
    if not condition:
        raise RuntimeError(reason)


def git(*args):
    result = subprocess.run(("git", "--no-replace-objects", *args), cwd=ROOT,
                            capture_output=True, timeout=90)
    require(result.returncode == 0, "git failure " + shlex.join(args))
    return result.stdout


def object_id(data):
    return hashlib.sha1(b"blob " + str(len(data)).encode() + b"\x00" + data).hexdigest()


def run(command, *, expected_failure=False):
    command = [str(x) for x in command]
    print("+", shlex.join(command), flush=True)
    result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True,
                            timeout=90, env=ENV)
    print(result.stdout, end="", flush=True)
    print(result.stderr, end="", flush=True)
    print("exit", result.returncode, flush=True)
    if expected_failure:
        require(result.returncode == 77 and
                re.search(r"^SEMANTIC_FAIL line=\d+ ", result.stderr, re.MULTILINE) and
                "AddressSanitizer" not in result.stderr and
                "runtime error:" not in result.stderr,
                "hostile admission regression not semantically rejected")
    else:
        require(result.returncode == 0 and not result.stderr, "command failed")
    return result


def common_objects(compiler, fixture, work):
    """Compile unchanged large authority/engine units once per compiler/ABI."""
    flags = [flag for flag in FLAGS if flag != "-no-pie"]
    if fixture == "shared":
        flags.append("-DSWAPZ_SHARED_ORIGINAL_TEST")
    sources = [KERNEL / "authority.c", KERNEL / "zswap-original-extent.c",
               KERNEL / "codec.c",
               ROOT / f"tests/runtime/native/fixtures/round146-original-profile-{fixture}.c"]
    if fixture == "shared":
        sources.append(KERNEL / "engine.c")
    objects = []
    for source in sources:
        output = work / (compiler + "-" + fixture + "-" + source.stem + ".o")
        run([compiler, *flags, "-c", source, "-o", output])
        objects.append(output)
    return objects


def compile_fixture(compiler, fixture, source, output, work, unchanged_objects):
    flags = [flag for flag in FLAGS if flag != "-no-pie"]
    if fixture == "shared":
        flags.append("-DSWAPZ_SHARED_ORIGINAL_TEST")
    storage_object = work / (output.name + "-storage.o")
    run([compiler, *flags, "-c", source, "-o", storage_object])
    # All source objects were built with identical sanitizer/compiler flags;
    # a mutant changes only the admitted storage translation unit.
    run([compiler, "-fsanitize=address,undefined", "-fno-pie", "-no-pie",
         storage_object, *unchanged_objects, "-o", output])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--self-test", action="store_true", help="also reject frozen source and all three bypass mutants")
    options = parser.parse_args()
    require(git("branch", "--show-current").strip() == b"main", "local main required")
    require(not git("status", "--porcelain", "--untracked-files=all"), "clean checkout required")
    require(git("rev-parse", FROZEN + ":src/kernel").strip() ==
            b"c2d5e5ecde65ae73c75d8e1d55d17fe5961f939f", "frozen kernel identity")
    for path, digest in PINNED_OVERLAY.items():
        require(object_id((ROOT / path).read_bytes()) == PINNED_CURRENT[path], "combined current file drift " + path)
        require(git("rev-parse", OVERLAY + ":" + path).decode().strip() == digest,
                "overlay source mismatch " + path)
    # Exact profile signature agreed with the pinned Linux original decoder:
    # the marker is first byte 17 on a >=5-byte stream, not metadata version 1.
    source_text = SOURCE.read_text()
    require(source_text.count(GUARD) == 2 and source_text.count(PACKED_GUARD) == 1,
            "three admission boundaries absent")
    frozen_bytes = git("show", FROZEN + ":src/kernel/zswap-original-storage.c")
    require(frozen_bytes != SOURCE.read_bytes(), "no source correction")
    print("source", git("rev-parse", "HEAD").decode().strip(),
          "frozen", FROZEN, "overlay", OVERLAY, flush=True)
    with tempfile.TemporaryDirectory(prefix="round146-original-profile-") as temporary:
        work = Path(temporary)
        source_candidates = {"corrected": SOURCE}
        if options.self_test:
            historical = work / "frozen-storage.c"
            historical.write_bytes(frozen_bytes)
            source_candidates["frozen"] = historical
            first = source_text.find(GUARD)
            second = source_text.find(GUARD, first + len(GUARD))
            require(first >= 0 and second > first, "guard occurrence")
            # Keep each mutant warning-clean: the legacy-only build still
            # references the helper. A dead, impossible post-seal length
            # condition disables exactly one authorization check.
            guarded_bypass = GUARD.replace(
                "if (!original_stream_supported(storage->image, &storage->record))",
                "if (!original_stream_supported(storage->image, &storage->record) &&\n"
                "\t    storage->record.length == 0U)")
            modifications = {
                "legacy_bypass": source_text[:first] + guarded_bypass + source_text[first + len(GUARD):],
                "shared_bypass": source_text[:second] + guarded_bypass + source_text[second + len(GUARD):],
                "packed_bypass": source_text.replace(PACKED_GUARD, "", 1),
            }
            for name, body in modifications.items():
                destination = work / (name + ".c")
                destination.write_text(body)
                source_candidates[name] = destination
        unchanged = {}
        for compiler in ("gcc", "clang"):
            run((compiler, "--version"))
            # The changed product translation unit has no new warning debt.
            run((compiler, "-std=c2x", "-O1", "-Wall", "-Wextra", "-Wpedantic",
                 "-Wconversion", "-Wshadow", "-Werror", "-Dcurrent=get_current()",
                 "-DSWAPZ_ORIGINAL_STORAGE_TEST", "-DSWAPZ_ORIGINAL_EXTENT_TEST",
                 "-DSWAPZ_ROUND066_IMPORT_DISK_TEST", "-DSWAPZ_ROUND067_IMPORT_DISK_PAYLOAD_TEST",
                 "-DSWAPZ_SHARED_ORIGINAL_TEST", "-Isrc/kernel", "-c", SOURCE,
                 "-o", work / (compiler + "-product.o")))
            for name, source in source_candidates.items():
                for fixture in ("legacy", "shared"):
                    if name == "legacy_bypass" and fixture == "shared":
                        continue
                    if name in ("shared_bypass", "packed_bypass") and fixture == "legacy":
                        continue
                    if (compiler, fixture) not in unchanged:
                        unchanged[(compiler, fixture)] = common_objects(compiler, fixture, work)
                    target = work / (compiler + "-" + fixture + "-" + name)
                    compile_fixture(compiler, fixture, source, target, work,
                                    unchanged[(compiler, fixture)])
                    result = run((target,), expected_failure=name != "corrected")
                    if name == "corrected":
                        require("PASS R146_ORIGINAL_PROFILE_" + fixture.upper() in result.stdout,
                                "missing verdict " + fixture)
                    else:
                        print("PASS semantic reject", compiler, name, fixture, flush=True)
    require(not git("status", "--porcelain", "--untracked-files=all"), "checkout changed")
    print("PASS R146 original LZO preauthority profiles HOST_ONLY AUTH0", flush=True)


if __name__ == "__main__":
    main()
