#!/usr/bin/env python3
"""Actual two-codec failed-before-cleanup decoder-owner release; HOST_ONLY."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
LINUX_PIN = "c339f4010dea8b0d754f84ace70cd1b089878ef8"
SNAPSHOT = "63bedea09e043134e23d4b243b7c83db8e12ad14"
SOURCE = ROOT / "src/kernel/zswap-original-decoder-shared.c"
HEADER = SOURCE.with_suffix(".h")
FIXTURE = ROOT / "tests/runtime/native/fixtures/round147-decoder-shared-failed-put.c"
FIXTURE_PARENT = ROOT / "tests/runtime/native/fixtures/round095-decoder-shared-lifetime.c"
PRIOR = ROOT / "tests/tools/round085-original-decode-verify.py"
HELPER = ROOT / "tests/tools/round080-original-lzo1x-independent-decoder-verify.py"
RECOVERY_MODES = ("before", "during", "postcleanup", "direct_before", "direct_during", "direct_postcleanup")
MODES = RECOVERY_MODES + ("put_before", "put_after", "drain_before",
         "cond_before", "cond_after", "mutex_before", "mutex_after", "shared_after",
         "init_clean", "init_partial", "clean", "direct_clean", "direct_partial",
         "forged", "unaccounted", "bad_type", "gate_begin_fault", "gate_finish_fault")
MUTANTS = (
    ("orphan_reference", "\tread_slot->busy = 0U;", "\tif (release_result)\n\t\tread_slot->lease.owner = NULL;\n\tread_slot->busy = 0U;", "exact_pending_slot", "before"),
    ("fault_latch", "\t\towner->faulted = 1U;\n\t\t(void)shared_owner_transition", "\t\t(void)shared_owner_transition", "fault_latched", "before"),
    ("fault_begin", "state == SHARED_OPEN || state == SHARED_READ_FAULTED", "state == SHARED_OPEN", "begin_after_fault", "before"),
    ("retry_report", "\t\t\treturn -EAGAIN;\n\t\t}\n\t\tif (result)", "\t\t\treturn -EUCLEAN;\n\t\t}\n\t\tif (result)", "first_quiescent_attempt", "before"),
    ("reopen_gate", "(result == -EBUSY || result == -EAGAIN))", "result == -EBUSY)", "final_quiescent_fault", "before"),
    ("terminal_state", "\towner->faulted = 1U;\n\tshared_owner_set_state(owner, SHARED_FAULTED);\n\treturn result;", "\towner->faulted = 1U;\n\tshared_owner_set_state(owner, SHARED_READ_FAULTED);\n\treturn result;", "terminal_direct_begin", "direct_partial"),
    ("terminal_errno", "owner && shared_owner_state(owner) == SHARED_CLOSING &&", "owner &&", "terminal_gate_begin", "put_before"),
    ("dead_lock_fence", "return state == SHARED_OPEN || state == SHARED_CLOSING ||", "return state == SHARED_FINISHING || state == SHARED_OPEN || state == SHARED_CLOSING ||", "no_dead_shared_lock", "init_clean"),
    ("forged_slot", "slot->busy || !!slot->lease.owner != !!slot->lease_acquired", "slot->busy", "preflight_no_callback", "forged"),
    ("retained_type", "owner->retained[index].codec != (swapz_u8)(index + 1U) ||", "0 ||", "terminal_first_result", "bad_type"),
    ("gate_begin_owner", "if (owner)\n\t\t\tshared_owner_set_state(owner, SHARED_FAULTED);\n\t\tSHARED_LOCK(gate);", "SHARED_LOCK(gate);", "gate_fault_owner_closed", "gate_begin_fault"),
    ("gate_finish_owner", "if (owner)\n\t\t\t\tshared_owner_set_state(owner, SHARED_FAULTED);\n\t\t\tgate->state = SHARED_FAULTED;", "gate->state = SHARED_FAULTED;", "gate_fault_owner_closed", "gate_finish_fault"),
)


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def object_id(data: bytes) -> str:
    return hashlib.sha1(b"blob " + str(len(data)).encode() + b"\x00" + data).hexdigest()


def invoke(argv: list[str], log: Path, *, timeout: int = 90, expected: int = 0) -> subprocess.CompletedProcess[str]:
    execution = subprocess.run(argv, cwd=ROOT, capture_output=True, text=True, timeout=timeout,
                               env=os.environ | {"ASAN_OPTIONS": "halt_on_error=1:detect_leaks=1",
                                                 "UBSAN_OPTIONS": "halt_on_error=1:print_stacktrace=1"}, check=False)
    log.write_text("$ " + " ".join(argv) + "\nEXIT " + str(execution.returncode) +
                   "\nSTDOUT\n" + execution.stdout + "\nSTDERR\n" + execution.stderr)
    require(execution.returncode == expected, "command exit " + log.name)
    if expected == 0:
        require(not execution.stderr, "unexpected stderr " + log.name)
    return execution


def build(compiler: str, linux: Path, directory: Path, evidence: Path,
          previous: dict, helpers: dict, name: str, source: Path | None = None) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    if source is not None:
        # Reuse the exact already sanitizer-compiled original codec, fixture,
        # owner, and adapter objects. Only the single semantic mutant C file
        # differs; recompiling upstream per mutant wastes time and RAM.
        baseline = directory.parent / "baseline"
        immutable_objects = [item for item in baseline.glob("*.o")
                             if item.name != SOURCE.stem + ".o"]
        require(len(immutable_objects) == 9, "missing baseline compiler objects")
        mutated_object = directory / (source.stem + ".o")
        flags = ["-I", str(baseline / "shim"), "-I", str(ROOT / "src/kernel"),
                 "-DSWAPZ_ORIGINAL_STORAGE_TEST=1", "-DSWAPZ_ORIGINAL_DECODER_SHARED_TEST=1",
                 "-DSWAPZ_ORIGINAL_EXTENT_TEST=1", "-DSWAPZ_ROUND066_IMPORT_DISK_TEST=1",
                 "-DSWAPZ_ROUND067_IMPORT_DISK_PAYLOAD_TEST=1"]
        require((baseline / "shim/linux/lzo.h").is_file(), "baseline codec shim missing")
        helpers["compile_object"](compiler, helpers["compiler_standard"](compiler),
                                  source, mutated_object, flags)
        binary = directory / name
        invoke([compiler, "-fsanitize=address,undefined", "-fno-pie", "-no-pie",
                *(str(item) for item in [*immutable_objects, mutated_object]),
                "-pthread", "-lcrypto", "-Wl,--wrap=pthread_mutex_lock",
                "-Wl,--wrap=memcpy", "-Wl,--wrap=swapz_zswap_import_decoder_owner_get",
                "-Wl,--wrap=swapz_zswap_import_decoder_owner_put",
                "-Wl,--wrap=swapz_zswap_import_decoder_owner_close_and_drain",
                "-Wl,--wrap=pthread_cond_destroy", "-Wl,--wrap=pthread_mutex_destroy",
                "-o", str(binary)],
               evidence / (name + "-link.log"))
        return binary
    shim = previous["build_shim"](linux, directory, helpers)
    staged = directory / "staged"
    staged.mkdir()
    compressor = previous["staged_bytes"]((linux / previous["LZ4_SOURCE"]).read_bytes(), LINUX_PIN, "")
    decompressor = previous["staged_decoder_bytes"]((linux / previous["LZ4_DECODER_SOURCE"]).read_bytes(), LINUX_PIN, "")
    require(object_id(compressor) == previous["LZ4_POSTIMAGE"] and
            object_id(decompressor) == previous["LZ4_DECODER_POSTIMAGE"], "vetted original LZ4 staging")
    (staged / "lz4_compress.c").write_bytes(compressor)
    (staged / "lz4_decompress.c").write_bytes(decompressor)
    (staged / "lz4defs.h").write_bytes((linux / "lib/lz4/lz4defs.h").read_bytes())
    standard = helpers["compiler_standard"](compiler)
    compile_object = helpers["compile_object"]
    objects = []
    for unit in (linux / "lib/lzo/lzo1x_compress_safe.c", linux / "lib/lzo/lzo1x_decompress_safe.c",
                 staged / "lz4_compress.c", staged / "lz4_decompress.c"):
        output = directory / (unit.stem + ".o")
        compile_object(compiler, "-std=gnu11", unit, output, ["-I", str(shim), "-DCONFIG_64BIT=1"], original=True)
        objects.append(output)
    adapter = directory / "original-compressor.c"
    adapter.write_text(previous["COMPRESS_ADAPTER"])
    flags = ["-I", str(shim), "-I", str(ROOT / "src/kernel"),
             "-DSWAPZ_ORIGINAL_STORAGE_TEST=1", "-DSWAPZ_ORIGINAL_DECODER_SHARED_TEST=1",
             "-DSWAPZ_ORIGINAL_EXTENT_TEST=1", "-DSWAPZ_ROUND066_IMPORT_DISK_TEST=1",
             "-DSWAPZ_ROUND067_IMPORT_DISK_PAYLOAD_TEST=1"]
    for unit in (ROOT / "src/kernel/codec.c", ROOT / "src/kernel/zswap-import-decoder-owner.c",
                 ROOT / "src/kernel/zswap-original-decode.c", source or SOURCE, FIXTURE, adapter):
        output = directory / (unit.stem + ".o")
        compile_object(compiler, standard, unit, output, flags)
        objects.append(output)
    binary = directory / name
    invoke([compiler, "-fsanitize=address,undefined", "-fno-pie", "-no-pie",
            *(str(item) for item in objects), "-pthread", "-lcrypto",
            "-Wl,--wrap=pthread_mutex_lock", "-Wl,--wrap=memcpy",
            "-Wl,--wrap=swapz_zswap_import_decoder_owner_get",
            "-Wl,--wrap=swapz_zswap_import_decoder_owner_put",
                "-Wl,--wrap=swapz_zswap_import_decoder_owner_close_and_drain",
                "-Wl,--wrap=pthread_cond_destroy", "-Wl,--wrap=pthread_mutex_destroy",
                "-o", str(binary)],
           evidence / (name + "-link.log"))
    return binary


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--linux-root", type=Path, required=True)
    parser.add_argument("--evidence-dir", type=Path, required=True)
    parser.add_argument("--no-mutants", action="store_true", help="development preflight only")
    args = parser.parse_args()
    os.umask(0o077)
    evidence = args.evidence_dir.resolve()
    evidence.mkdir(parents=True, exist_ok=True)
    linux = args.linux_root.resolve()
    results = {"round":148,"agent":4,"status":"FAIL","source_commit":None,"auth":0,"phase_a":"BLOCKED","ordinary":True,"experiments":"OFF",
               "original_linux_pin":LINUX_PIN,"held_snapshot":SNAPSHOT,"compilers":{},
               "native":"NO_GO","physical":"NO_GO","watchdog":90,"first_error":None}
    try:
        require(subprocess.check_output(["git", "-C", str(linux), "rev-parse", "HEAD"],text=True).strip() == LINUX_PIN,"Linux pin")
        require(not subprocess.check_output(["git", "-C", str(linux), "status", "--porcelain"],text=True),"Linux dirty")
        require(shutil.which("gcc") is not None and shutil.which("clang") is not None,"compilers missing")
        previous = runpy.run_path(str(PRIOR))
        helpers = runpy.run_path(str(HELPER))
        for path, digest in previous["ORIGINAL"].items():
            require(object_id((linux / path).read_bytes()) == digest,"Linux original source " + path)
        for path in (SOURCE, HEADER, FIXTURE, FIXTURE_PARENT, PRIOR, HELPER):
            require(path.is_file() and not path.is_symlink(), "source unavailable " + str(path))
        require(object_id(FIXTURE_PARENT.read_bytes()) == "e6a3d3adcf758560463d1d61ef394159bd7a8f25","immutable R095 fixture")
        results["source_blobs"] = {str(path.relative_to(ROOT)):object_id(path.read_bytes())
                                   for path in (SOURCE, HEADER, FIXTURE, FIXTURE_PARENT, PRIOR, HELPER)}
        results["source_commit"] = subprocess.check_output(["git", "-C", str(ROOT), "rev-parse", "HEAD"],text=True).strip()
        original = SOURCE.read_text()
        with tempfile.TemporaryDirectory(prefix="round147-shared-release-") as temp:
            for name in ("gcc","clang"):
                compiler = shutil.which(name)
                state = {"status":"FAIL","baseline":{},"mutants":{},"standard":helpers["compiler_standard"](compiler)}
                results["compilers"][name] = state
                directory = Path(temp) / name
                binary = build(compiler, linux, directory / "baseline", evidence, previous, helpers, name)
                for mode in MODES:
                    execution = invoke([str(binary),mode], evidence / (name + "-" + mode + ".log"))
                    prefix = "PASS R147_SHARED_RELEASE" if mode in RECOVERY_MODES else "PASS R148_TERMINAL"
                    require(execution.stdout.startswith(prefix + " mode=" + mode + " ") and
                            execution.stdout.count("\n") == 1, "baseline output malformed " + name + "/" + mode)
                    state["baseline"][mode] = execution.stdout.strip()
                if not args.no_mutants:
                    for mutant_name, anchor, mutation, expected, mode in MUTANTS:
                        require(original.count(anchor) == 1 and mutation != anchor,"mutation anchor " + mutant_name)
                        modified = directory / (mutant_name + "-source.c")
                        modified.parent.mkdir(parents=True, exist_ok=True)
                        modified.write_text(original.replace(anchor,mutation,1))
                        mutant = build(compiler, linux, directory / mutant_name, evidence,
                                       previous, helpers, name + "-" + mutant_name, modified)
                        execution = subprocess.run([str(mutant),mode], cwd=ROOT, capture_output=True,
                                                   text=True, timeout=90, env=os.environ | {
                                                       "ASAN_OPTIONS":"halt_on_error=1:detect_leaks=1",
                                                       "UBSAN_OPTIONS":"halt_on_error=1:print_stacktrace=1"})
                        (evidence / (name+"-"+mutant_name+"-mutant.log")).write_text(
                            "$ " + str(mutant) + " " + mode + "\nEXIT " + str(execution.returncode) +
                            "\nSTDOUT\n" + execution.stdout + "\nSTDERR\n" + execution.stderr)
                        require(execution.returncode == 77 and not execution.stdout and
                                execution.stderr.startswith("FIRST_ERROR round095-agent7 "+expected+" line=") and
                                "Sanitizer" not in execution.stderr and "runtime error:" not in execution.stderr,
                                "semantic mutant not killed "+name+"/"+mutant_name)
                        state["mutants"][mutant_name] = expected
                state["status"]="PASS"
        require(not subprocess.check_output(["git", "-C", str(linux), "status", "--porcelain"],text=True),"Linux modified")
        results["status"]="PASS_ACTUAL_BOUNDED_SHARED_RELEASE_HOST_ONLY"
        print("PASS ROUND148_AGENT4 actual original LZ4/LZO1X GCC+Clang bounded read retry and terminal teardown fences, historical fixture",file=sys.stderr)
        return 0
    except (OSError,ValueError,RuntimeError,subprocess.TimeoutExpired) as error:
        results["first_error"]={"type":type(error).__name__,"reason":str(error).split("\n",1)[0][:300]}
        print("FIRST_ERROR ROUND148_AGENT4 "+json.dumps(results["first_error"],sort_keys=True),file=sys.stderr)
        return 1
    finally:
        (evidence/"results.json").write_text(json.dumps(results,indent=2,sort_keys=True)+"\n")

if __name__ == "__main__":
    raise SystemExit(main())
