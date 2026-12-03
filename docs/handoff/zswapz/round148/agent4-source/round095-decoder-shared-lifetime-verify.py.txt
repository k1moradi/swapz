#!/usr/bin/env python3
"""Actual shared provider lifetime host qualification; no accepted corpus replay."""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
PIN = "c339f4010dea8b0d754f84ace70cd1b089878ef8"
SOURCE = ROOT / "src/kernel/zswap-original-decoder-shared.c"
HEADER = SOURCE.with_suffix(".h")
FIXTURE = ROOT / "tests/runtime/native/fixtures/round095-decoder-shared-lifetime.c"
# The accepted R095 witness is immutable; only the reviewed current inputs run.
HISTORICAL_COMMIT = "21e8533bfdbdc8e09ee86e2a8e8c63f0a36a7cdd"
PRIOR_PATH = "tests/tools/round085-original-decode-verify.py"
BINDING_PATH = "tests/tools/current_source_qualification.py"
HISTORICAL = {
    "src/kernel/zswap-original-decode.c": "eb1cd7f90d5edade9640e1ffe9dac3c8fe774644",
    "src/kernel/zswap-original-decode.h": "a247d1aaf9865de71f97cd980be806b8d8c7c20e",
    "src/kernel/zswap-original-decoder-handles.h": "0f103783aee10d18df5c502fdf553f7ac6a0035d",
    "src/kernel/zswap-original-decoder-bridge.c": "9324a581e27bad62d4e2d9c90192f6ad8b96faca",
    "src/kernel/zswap-original-decoder-bridge.h": "507b25debe0ca7b30b57ed6a350dab4868dced51",
    "src/kernel/zswap-import-decoder-owner.c": "8e0c8f4d2085af7f2e17df412f3a1af654063571",
    "src/kernel/zswap-import-decoder-owner.h": "e1b4b903567070e2307f7d05f8e48c14e0bb3768",
    "src/kernel/zswap-import-codec.h": "0d888fe4c74115ab2388f1df1dc0b86ae4b9b6c6",
    "src/kernel/codec.c": "d920dcaac6f2b7de1334d4133770bd649719c66d",
    "src/kernel/codec.h": "e89d316b9cf49f82df0b77648c1be1731607987d",
    "src/kernel/zswap-original-decoder-shared.c": "3b48a4f6f31ef9c45034db7e0509efe92583e404",
    "src/kernel/zswap-original-decoder-shared.h": "19bce03addcee7a2eeb0983ea360d4e2a5df0912",
    "tests/runtime/native/fixtures/round095-decoder-shared-lifetime.c": "e6a3d3adcf758560463d1d61ef394159bd7a8f25",
    PRIOR_PATH: "6beb60c0c42662e11c3fc827dcbdacb1c6167370",
}
CURRENT = HISTORICAL | {
    # Round147 A4 reviewed shared-provider postimages; historical witness untouched.
    "src/kernel/zswap-original-decoder-shared.c": "8048ae20ce7a34eab8a7615f528217d3575f5ffa",
    "src/kernel/zswap-original-decoder-shared.h": "eaf01b6a1a1f1e697c0557d303be7e6092b3f95a",
    "src/kernel/zswap-original-decoder-bridge.c": "ddb6621e50075e24a0155060e570772e3cc48f96",
    "src/kernel/zswap-original-decoder-bridge.h": "02cb1952bcdbe4b88dd77af5a65d7382f6db2966",
    "src/kernel/codec.c": "5797ed182bd2db4a24c525de7b58df431caa8c6d",
    "src/kernel/codec.h": "da2bd466b5fdc30cf280e3426c754ca43e8dadda",
    "src/kernel/zswap-original-decode.c": "df73cfe682d01a52cec98e9ef7ac5c429c700926",
    "src/kernel/zswap-import-codec.h": "5620e090815943407e863fd8888e390f1cd00c2f",
    PRIOR_PATH: "72000c8702e4ebf9c1e19b52d69736e0c2b4affb",
    BINDING_PATH: "5f7c7fb19be35605d65b528401c80c591d194385",
}
MARKER = b"## Round134 A2 - standalone shared decoder current-source qualification"
MUTANTS = (
    ("copy_count", "\tif (!result)\n\t\tmemcpy(output, verified, SWAPZ_BLOCK_BYTES);\n\tcount_leave(&owner->active_reads);",
     "\tcount_leave(&owner->active_reads);\n\tif (!result)\n\t\tmemcpy(output, verified, SWAPZ_BLOCK_BYTES);",
     "copy_counted"),
    ("epoch_match", "if (identity != gate->last_session)", "if (!identity)",
     "epoch_callback_mismatch"),
    ("burned_session", "if (session <= gate->last_session)", "if (!session)",
     "failed_epoch_burned"),
    ("entrant_fence", "if (count_read(&gate->entrants))", "if (0)",
     "prelock_busy"),
    ("close_preflight", "owner->providers[index].active_readers != references[index])",
     "owner->providers[index].active_readers == 0U)", "first_owner_intact"),
)


def require(ok, label):
    if not ok:
        raise RuntimeError(label)

def blob(data):
    return hashlib.sha1(b"blob " + str(len(data)).encode() + b"\x00" + data).hexdigest()

def compiler_run(compiler, linux, directory, previous, helpers, evidence, state):
    compile_object = helpers["compile_object"]
    checked = helpers["checked"]
    run = helpers["run_command"]
    standard = helpers["compiler_standard"](compiler)
    state["standard"] = standard
    shim = previous["build_shim"](linux, directory, helpers)
    staged = directory / "staged"
    staged.mkdir()
    compressor = previous["staged_bytes"]((linux / previous["LZ4_SOURCE"]).read_bytes(), PIN, "")
    decompressor = previous["staged_decoder_bytes"]((linux / previous["LZ4_DECODER_SOURCE"]).read_bytes(), PIN, "")
    require(blob(compressor) == previous["LZ4_POSTIMAGE"] and
            blob(decompressor) == previous["LZ4_DECODER_POSTIMAGE"], "staged codec identity")
    (staged / "lz4_compress.c").write_bytes(compressor)
    (staged / "lz4_decompress.c").write_bytes(decompressor)
    (staged / "lz4defs.h").write_bytes((linux / "lib/lz4/lz4defs.h").read_bytes())
    objects = []
    for relative in ("lib/lzo/lzo1x_compress_safe.c", "lib/lzo/lzo1x_decompress_safe.c",
                     "lib/lz4/lz4_compress.c", "lib/lz4/lz4_decompress.c"):
        name = Path(relative).name
        state["stage"] = "compile-original-" + name
        obj = directory / (name + ".o")
        compile_object(compiler, "-std=gnu11",
                       staged / name if relative.startswith("lib/lz4") else linux / relative,
                       obj, ["-I", str(shim), "-DCONFIG_64BIT=1"], original=True)
        objects.append(obj)
    adapter = directory / "original-compressor.c"
    adapter.write_text(previous["COMPRESS_ADAPTER"])
    flags = ["-I", str(shim), "-I", str(ROOT / "src/kernel"),
             "-DSWAPZ_ORIGINAL_STORAGE_TEST=1", "-DSWAPZ_ORIGINAL_DECODER_SHARED_TEST=1",
             "-DSWAPZ_ORIGINAL_EXTENT_TEST=1", "-DSWAPZ_ROUND066_IMPORT_DISK_TEST=1",
             "-DSWAPZ_ROUND067_IMPORT_DISK_PAYLOAD_TEST=1"]
    for source in (ROOT / "src/kernel/codec.c", ROOT / "src/kernel/zswap-import-decoder-owner.c",
                   ROOT / "src/kernel/zswap-original-decode.c", FIXTURE, adapter):
        state["stage"] = "compile-" + source.name
        obj = directory / (source.stem + ".o")
        compile_object(compiler, standard, source, obj, flags)
        objects.append(obj)
    original = SOURCE.read_text()
    for case in (None, *MUTANTS):
        name = case[0] if case else "baseline"
        source = SOURCE
        if case:
            _, old, new, expected = case
            require(original.count(old) == 1 and old != new, "mutation anchor " + name)
            source = directory / (name + ".c")
            source.write_text(original.replace(old, new, 1))
        state["stage"] = "compile-" + name
        obj = directory / (name + ".o")
        compile_object(compiler, standard, source, obj, flags + ["-fno-builtin-memcpy"])
        if case:
            state["mutants_compiled"] += 1
        binary = directory / name
        state["stage"] = "link-" + name
        checked([compiler, "-fsanitize=address,undefined", "-fno-pie", "-no-pie",
                 str(obj), *(str(item) for item in objects), "-pthread", "-lcrypto",
                 "-Wl,--wrap=memcpy,--wrap=pthread_mutex_lock,--wrap=swapz_zswap_import_decoder_owner_get",
                 "-o", str(binary)], name + " link")
        state["stage"] = "execute-" + name
        observed = run([str(binary)], name, timeout=65)
        failure = previous["runtime_failure"](observed, None)
        if case:
            state["mutants_executed"] += 1
            matched = re.fullmatch(r"FIRST_ERROR round095-agent7 " + re.escape(expected) +
                                   r" line=[1-9][0-9]*\n", observed.stderr)
            if (observed.returncode != 77 or observed.stdout or not matched or
                    (failure and failure["kind"] == "sanitizer")):
                state["first_error"] = failure or {"kind": "mutant_not_killed", "name": name}
                (evidence / (Path(compiler).name + "-" + name + ".stderr")).write_text(observed.stderr[:3600])
                raise RuntimeError("semantic mutant not killed: " + name)
            state["mutants_killed"].append(name)
            state["mutant_receipts"][name] = {"exit": observed.returncode,
                                              "first_error": observed.stderr.strip()}
        else:
            matched = re.fullmatch(r"PASS ROUND095_AGENT7 checks=(\d+) owner=(\d+) gate=(\d+) handle=(\d+) codecs=2 AUTH0\n", observed.stdout)
            if failure or not matched:
                state["first_error"] = failure or {"kind": "baseline_output"}
                (evidence / (Path(compiler).name + "-baseline.stderr")).write_text(observed.stderr[:3600])
                raise RuntimeError("baseline rejected")
            checks, owner, gate, handle = map(int, matched.groups())
            require(checks >= 81 and handle == 24, "incomplete lifetime coverage")
            state.update(checks=checks, owner_bytes=owner, gate_bytes=gate,
                         handle_bytes=handle, codecs=2)
    state.update(status="PASS", stage="complete")
    print("PASS ROUND095_AGENT7 " + Path(compiler).name, file=sys.stderr)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--linux-root", required=True, type=Path)
    parser.add_argument("--evidence-dir", required=True, type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    evidence = args.evidence_dir.resolve()
    evidence.mkdir(parents=True, exist_ok=True, mode=0o700)
    linux = args.linux_root.resolve()
    report = {"round": "095", "agent": 7, "status": "FAIL", "linux_pin": PIN,
              "compilers": {}, "first_error": None, "source_authenticated": 0,
              "phase_a": "BLOCKED", "direct_compressed_handoff": False,
              "forced_raw_bypass": False, "import_active": False, "native": "NOT_RUN"}
    state = None
    try:
        # Do not execute a changed staging/binding helper before its identity check.
        require(blob((ROOT / BINDING_PATH).read_bytes()) == CURRENT[BINDING_PATH],
                "reviewed binding helper drift")
        import current_source_qualification as binding
        report["tested_commit"] = binding.verify_current(ROOT, CURRENT)
        binding.verify_historical(ROOT, HISTORICAL, HISTORICAL_COMMIT)
        report["historical_commit"] = HISTORICAL_COMMIT
        report["historical_product_blobs"] = HISTORICAL
        report["reviewed_current_blobs"] = CURRENT
        require(MARKER in (ROOT / binding.STANDARD).read_bytes().splitlines(),
                "standalone qualification standards missing")
        previous = runpy.run_path(str(ROOT / PRIOR_PATH))
        require(previous["PIN"] == PIN, "Linux pin drift")
        helpers = previous["verify_inputs"](linux)
        checked = helpers["checked"]
        require(checked(["git", "-C", str(linux), "rev-parse", "HEAD"], "Linux pin") == PIN,
                "Linux source drift")
        require(not checked(["git", "-C", str(linux), "status", "--porcelain", "--untracked-files=all"], "pristine Linux"), "dirty Linux")
        parent = subprocess.check_output(["git", "-C", str(ROOT), "show", "HEAD^:docs/testing_standards.md"])
        current = (ROOT / "docs/testing_standards.md").read_bytes()
        require(current.startswith(parent), "complete parent standards prefix")
        report["standards"] = {"parent_blob": blob(parent), "parent_bytes": len(parent),
                               "current_blob": blob(current), "current_bytes": len(current)}
        for path, guard in (
                (HEADER, "SWAPZ_ORIGINAL_DECODER_SHARED_ACTIVE"),
                (ROOT / "src/kernel/zswap-original-decoder-handles.h", "SWAPZ_ORIGINAL_DECODER_HANDLES_ACTIVE"),
                (ROOT / "src/kernel/zswap-original-decoder-bridge.h", "SWAPZ_ORIGINAL_DECODER_BRIDGE_ACTIVE"),
                (ROOT / "src/kernel/zswap-import-codec.h", "SWAPZ_ZSWAP_IMPORT_ACTIVE")):
            require(path.read_text().splitlines().count("#define " + guard + " 0U") == 1,
                    "activation drift: " + guard)
        report["original_linux_blobs"] = previous["ORIGINAL"]
        report["staged_linux_blobs"] = {
            previous["LZ4_SOURCE"]: previous["LZ4_POSTIMAGE"],
            previous["LZ4_DECODER_SOURCE"]: previous["LZ4_DECODER_POSTIMAGE"],
        }
        report["source_blobs"] = {str(path.relative_to(ROOT)): blob(path.read_bytes())
                                  for path in (SOURCE, HEADER, FIXTURE, Path(__file__))}
        with tempfile.TemporaryDirectory(prefix="round095-shared-provider-") as temporary:
            for name in ("gcc", "clang"):
                state = {"status": "FAIL", "stage": "init", "first_error": None,
                         "mutants_compiled": 0, "mutants_executed": 0, "mutants_killed": [],
                         "mutant_receipts": {}}
                report["compilers"][name] = state
                compiler = shutil.which(name)
                require(compiler is not None, "missing compiler " + name)
                directory = Path(temporary) / name
                directory.mkdir()
                compiler_run(compiler, linux, directory, previous, helpers, evidence, state)
        require(not checked(["git", "-C", str(linux), "status", "--porcelain", "--untracked-files=all"], "final pristine Linux"), "Linux changed")
        require(binding.verify_current(ROOT, CURRENT) == report["tested_commit"],
                "product changed during qualification")
        report["status"] = "PASS_ACTUAL_SHARED_PROVIDER_LIFETIME_HOST_ONLY"
        return 0
    except (RuntimeError, OSError, subprocess.TimeoutExpired) as error:
        first = state["first_error"] if state else None
        first = first or {"kind": type(error).__name__, "location": "unavailable",
                          "reason": str(error).split("\n", 1)[0][:350]}
        if state is not None:
            state["first_error"] = first
        report["first_error"] = first
        print("FIRST_ERROR ROUND095_AGENT7 " + json.dumps(first, sort_keys=True), file=sys.stderr)
        return 1
    finally:
        (evidence / "results.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")

if __name__ == "__main__":
    raise SystemExit(main())
