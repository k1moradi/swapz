#!/usr/bin/env python3
"""Round090 exact pinned original LZ4/LZO1X bridge, strict HOST ONLY.

No upstream rewrite, production Kbuild, VM, fake source credential, or device.
The previous accepted isolated noDict transformations are reused by SHA;
only the NEW bridge/fixture is compiled and exercised in this lane.
"""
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
import unittest
from unittest import mock

import current_source_qualification as binding

ROOT = Path(__file__).resolve().parents[2]
PREVIOUS = ROOT / "tests/tools/round085-original-decode-verify.py"
BRIDGE = ROOT / "src/kernel/zswap-original-decoder-bridge.c"
HEADER = ROOT / "src/kernel/zswap-original-decoder-bridge.h"
FIXTURE = ROOT / "tests/runtime/native/fixtures/round090-original-decoder-bridge.c"
PIN = "c339f4010dea8b0d754f84ace70cd1b089878ef8"
# The first R090 source failed policy; bind the actual successful receipt.
HISTORICAL_COMMIT = "a240810314b5951a618619049654c2887e14d2d4"
HISTORICAL_RECEIPT = {
    "source": HISTORICAL_COMMIT, "run": 45591425899, "job": 139126333980,
    "artifact": 15010139788,
    "artifact_sha256": "43101f2e20833d68155aedefa4065ecf22e5eb9ef6817bfcb081f860413a4bcf",
    "checks_per_compiler": 118930, "status": "HISTORICAL_PASS_ONLY",
}
MARKER = b"## Round129 A11 - downstream bridge source qualification"
PRIOR_PATH = "tests/tools/round085-original-decode-verify.py"
BINDING_PATH = "tests/tools/current_source_qualification.py"
RUNNER_PATH = "tests/tools/round090-original-decoder-bridge-verify.py"
HISTORICAL = {
    "src/kernel/authority.h": "c320498ce530c0887bf498cc4d5b121765bb41f3",
    "src/kernel/codec.c": "d920dcaac6f2b7de1334d4133770bd649719c66d",
    "src/kernel/codec.h": "e89d316b9cf49f82df0b77648c1be1731607987d",
    "src/kernel/zswap-import-codec.h": "0d888fe4c74115ab2388f1df1dc0b86ae4b9b6c6",
    "src/kernel/zswap-import-decoder-owner.c": "8e0c8f4d2085af7f2e17df412f3a1af654063571",
    "src/kernel/zswap-import-decoder-owner.h": "e1b4b903567070e2307f7d05f8e48c14e0bb3768",
    "src/kernel/zswap-original-decode.c": "eb1cd7f90d5edade9640e1ffe9dac3c8fe774644",
    "src/kernel/zswap-original-decode.h": "a247d1aaf9865de71f97cd980be806b8d8c7c20e",
    "src/kernel/zswap-original-decoder-bridge.c": "9324a581e27bad62d4e2d9c90192f6ad8b96faca",
    "src/kernel/zswap-original-decoder-bridge.h": "507b25debe0ca7b30b57ed6a350dab4868dced51",
    "src/kernel/zswap-original-extent.h": "34572d01fffe1b276c2d023822266eda29a2137e",
    "src/kernel/zswap-original-storage.h": "0da04b61921e3dbc0544cb9c9c8168513628997b",
    "tests/tools/round080-original-lzo1x-independent-decoder-verify.py": "c2bd6a4d35bc8261e94743f92166b7c436d3c1f2",
    PRIOR_PATH: "6beb60c0c42662e11c3fc827dcbdacb1c6167370",
    "tests/runtime/native/fixtures/round085-original-decode.c": "1de6f01fca08637c2877eeb396dca81a0e7efd02",
    "tests/runtime/native/fixtures/round090-original-decoder-bridge.c": "651986d5e70bf96dd7f7652ffc772a46997fe6e5",
    "tests/runtime/native/repository-policy-test.py": "b200e0ca3e20d4c1f37e350ac9ef1c6426179817",
}
# Current reviewed inputs include the R128 LZO profile check, expanded
# bridge fixture, transitive authority/storage headers and R128 Python helper.
CURRENT = HISTORICAL | {
    "src/kernel/zswap-original-decoder-bridge.c": "ddb6621e50075e24a0155060e570772e3cc48f96",
    "src/kernel/zswap-original-decoder-bridge.h": "02cb1952bcdbe4b88dd77af5a65d7382f6db2966",
    "src/kernel/codec.c": "5797ed182bd2db4a24c525de7b58df431caa8c6d",
    "src/kernel/codec.h": "da2bd466b5fdc30cf280e3426c754ca43e8dadda",
    "src/kernel/authority.h": "57cdc2b26052bbdeef6871aa1a71c3644f0d564a",
    "src/kernel/zswap-import-codec.h": "5620e090815943407e863fd8888e390f1cd00c2f",
    "src/kernel/zswap-original-decode.c": "df73cfe682d01a52cec98e9ef7ac5c429c700926",
    "src/kernel/zswap-original-extent.h": "5664e6078f7186a7791ea16764f770b8f67d6626",
    "src/kernel/zswap-original-storage.h": "b84f033abf2518399d025c8941302917018892d8",
    PRIOR_PATH: "72000c8702e4ebf9c1e19b52d69736e0c2b4affb",
    BINDING_PATH: "5f7c7fb19be35605d65b528401c80c591d194385",
}


def blob(data: bytes) -> str:
    return hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest()


def require(condition: bool, message: str) -> None:
    if not condition:
        raise binding.SourceInputError(message)


def committed_blob(root, commit, relative, expected=None):
    identity = binding.git(root, "rev-parse", commit + ":" + relative).decode().strip()
    require(expected is None or identity == expected, "committed pin mismatch: " + relative)
    path = root / relative
    require(path.is_file() and not path.is_symlink() and blob(path.read_bytes()) == identity,
            "committed working blob mismatch: " + relative)
    return identity


def bind_product(root, current=CURRENT, historical=HISTORICAL,
                 historical_commit=HISTORICAL_COMMIT, environment=None):
    commit = binding.verify_current(root, current, environment)
    binding.verify_historical(root, historical, historical_commit)
    require(MARKER in (root / binding.STANDARD).read_bytes().splitlines(),
            "bridge qualification standards missing")
    committed_blob(root, commit, RUNNER_PATH)
    return commit


def load_reviewed_prior(root, current=CURRENT, historical=HISTORICAL,
                        historical_commit=HISTORICAL_COMMIT, environment=None):
    commit = bind_product(root, current, historical, historical_commit, environment)
    # Executing a prior runner is allowed only after all product/fixture/helper
    # pins have passed. run_path must not run its __main__ entry point.
    return commit, runpy.run_path(str(root / PRIOR_PATH))


def verify_linux(root, pins):
    require((root / ".git").exists(), "original Linux Git metadata missing")
    require(binding.git(root, "rev-parse", "HEAD").decode().strip() == PIN,
            "original Linux checkout mismatch")
    require(not binding.git(root, "status", "--porcelain", "--untracked-files=all"),
            "dirty original Linux")
    for relative, expected in pins.items():
        committed_blob(root, PIN, relative, expected)


def retain_private(directory, name, value):
    # Bounded private evidence, never arbitrary child stderr in public JSON.
    with os.fdopen(os.open(directory / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600),
                   "w", encoding="utf-8", errors="replace") as stream:
        stream.write(value[:65536])


def record_failure(report, directory, stage, error):
    if report.get("first_error") is None:
        report["first_error"] = {
            "kind": type(error).__name__, "stage": stage,
            "reason": str(error) if isinstance(error, binding.SourceInputError) else "private diagnostic"}
    try:
        retain_private(directory, stage + ".stderr", str(error))
    except OSError:
        report["diagnostic_retention"] = "FAIL"
    return report["first_error"]


class BridgeBindingControls(unittest.TestCase):
    def test_source_binding_and_runpy(self):
        # Disposable synthetic main; no product checkout or codecs are faked.
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            git = lambda *args: binding.git(root, *args)
            git("init", "-q", "-b", "main")
            git("config", "user.email", "test@example.invalid")
            git("config", "user.name", "Rootless test")
            source = "src/bridge.c"
            fixture = "tests/bridge-fixture.c"
            files = (source, fixture, PRIOR_PATH, BINDING_PATH, RUNNER_PATH)
            for relative in files + (binding.STANDARD,):
                path = root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"historical\n")
            git("add", ".")
            git("commit", "-qm", "historical")
            old = git("rev-parse", "HEAD").decode().strip()
            history = {relative: blob(b"historical\n") for relative in files}
            for relative in files:
                (root / relative).write_text(relative + "\n")
            (root / PRIOR_PATH).write_text(
                "import current_source_qualification as binding\n"
                "IMPORTED = binding.MARKER\n"
                "assert __name__ != '__main__'\n")
            (root / binding.STANDARD).write_bytes(binding.MARKER + b"\n" + MARKER + b"\n")
            git("add", ".")
            git("commit", "-qm", "current")
            current = git("rev-parse", "HEAD").decode().strip()
            environment = {"GITHUB_SHA": current}
            pins = {relative: blob((root / relative).read_bytes()) for relative in files[:-1]}
            def load(pins=pins, history=history, environment=environment):
                return load_reviewed_prior(root, pins, history, old, environment)
            identity, prior = load()
            self.assertEqual(identity, current)
            self.assertEqual(prior["IMPORTED"], binding.MARKER)
            # A wrong source, fixture or helper pin must stop before runpy.
            with mock.patch.object(runpy, "run_path") as execute:
                for relative in pins:
                    with self.subTest(relative=relative):
                        with self.assertRaisesRegex(binding.SourceInputError, "reviewed current pin mismatch"):
                            load(pins=pins | {relative: history[relative]})
                with self.assertRaisesRegex(binding.SourceInputError, "historical pin mismatch"):
                    load(history=history | {source: pins[source]})
                with self.assertRaisesRegex(binding.SourceInputError, "exact checkout SHA mismatch"):
                    load(environment={"GITHUB_SHA": old})
                with self.assertRaisesRegex(binding.SourceInputError, "exact checkout SHA missing"):
                    load(environment={})
                (root / fixture).write_bytes(b"dirty\n")
                with self.assertRaisesRegex(binding.SourceInputError, "dirty checkout"):
                    load()
                git("restore", fixture)
                git("update-index", "--assume-unchanged", PRIOR_PATH)
                (root / PRIOR_PATH).write_bytes(b"hidden edit\n")
                with self.assertRaisesRegex(binding.SourceInputError, "current working blob mismatch"):
                    load()
                git("update-index", "--no-assume-unchanged", PRIOR_PATH)
                git("restore", PRIOR_PATH)
                git("update-index", "--skip-worktree", RUNNER_PATH)
                (root / RUNNER_PATH).write_bytes(b"hidden entrypoint edit\n")
                with self.assertRaisesRegex(binding.SourceInputError, "committed working blob mismatch"):
                    load()
                git("update-index", "--no-skip-worktree", RUNNER_PATH)
                git("restore", RUNNER_PATH)
                (root / binding.STANDARD).write_bytes(binding.MARKER + b"\n")
                git("add", binding.STANDARD)
                git("commit", "-qm", "missing bridge standards")
                with self.assertRaisesRegex(binding.SourceInputError, "bridge qualification standards missing"):
                    load(environment={"GITHUB_SHA": git("rev-parse", "HEAD").decode().strip()})
                execute.assert_not_called()

    def test_first_error_and_retention(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            report = {"first_error": None}
            original = record_failure(report, directory, "compile",
                                      RuntimeError("private arbitrary child diagnostic"))
            self.assertEqual(original["reason"], "private diagnostic")
            self.assertEqual((directory / "compile.stderr").stat().st_mode & 0o777, 0o600)
            self.assertIn("arbitrary child", (directory / "compile.stderr").read_text())
            self.assertIs(record_failure(report, directory, "revalidation",
                                         binding.SourceInputError("dirty checkout")), original)
            self.assertIs(record_failure(report, directory, "compile",
                                         RuntimeError("replacement")), original)
            self.assertEqual(report["diagnostic_retention"], "FAIL")
            self.assertNotIn("replacement", (directory / "compile.stderr").read_text())


def run_one(compiler: str, original_linux: Path, workspace: Path,
            prior: dict, helpers: dict, staged_compressor: bytes,
            staged_decoder: bytes, output: Path) -> dict:
    compiler_name = Path(compiler).name
    checked = helpers["checked"]
    compile_object = helpers["compile_object"]
    run_command = helpers["run_command"]
    standard = helpers["compiler_standard"](compiler)
    state = {"standard": standard, "stage": "compile", "status": "NOT_RUN",
             "actual_checks": 0, "first_error": None}
    try:
        shim = prior["build_shim"](original_linux, workspace, helpers)
        staged = workspace / "staged"
        staged.mkdir()
        (staged / "lz4_compress.c").write_bytes(staged_compressor)
        (staged / "lz4_decompress.c").write_bytes(staged_decoder)
        (staged / "lz4defs.h").write_bytes((original_linux / "lib/lz4/lz4defs.h").read_bytes())
        require(blob((staged / "lz4_compress.c").read_bytes()) == prior["LZ4_POSTIMAGE"] and
                blob((staged / "lz4_decompress.c").read_bytes()) == prior["LZ4_DECODER_POSTIMAGE"],
                "staged compiler file hash changed")
        objects = []
        for part in ("lib/lzo/lzo1x_compress_safe.c",
                     "lib/lzo/lzo1x_decompress_safe.c",
                     "lib/lz4/lz4_compress.c",
                     "lib/lz4/lz4_decompress.c"):
            source = staged / Path(part).name if part.startswith("lib/lz4") else original_linux / part
            obj = workspace / ("original-" + Path(part).stem + ".o")
            state["stage"] = "compile-original-" + Path(part).name
            compile_object(compiler, "-std=gnu11", source, obj,
                           ["-I", str(shim), "-DCONFIG_64BIT=1"], original=True)
            objects.append(obj)
        adapter = workspace / "original-compressor.c"
        adapter.write_text(prior["COMPRESS_ADAPTER"])
        product_flags = ["-I", str(shim), "-I", str(ROOT / "src/kernel"),
                         "-DSWAPZ_ORIGINAL_STORAGE_TEST=1",
                         "-DSWAPZ_ORIGINAL_EXTENT_TEST=1",
                         "-DSWAPZ_ROUND066_IMPORT_DISK_TEST=1",
                         "-DSWAPZ_ROUND067_IMPORT_DISK_PAYLOAD_TEST=1"]
        for source in (ROOT / "src/kernel/codec.c",
                       ROOT / "src/kernel/zswap-import-decoder-owner.c",
                       ROOT / "src/kernel/zswap-original-decode.c",
                       BRIDGE, FIXTURE, adapter):
            state["stage"] = "compile-product-" + source.name
            obj = workspace / ("product-" + source.stem + ".o")
            compile_object(compiler, standard, source, obj, product_flags)
            objects.append(obj)
        program = workspace / "bridge-host"
        state["stage"] = "link"
        checked([compiler, "-fsanitize=address,undefined", "-fno-pie", "-no-pie",
                 *(str(item) for item in objects), "-pthread", "-lcrypto",
                 "-o", str(program)], "bridge link")
        state["stage"] = "execute"
        execution = run_command([str(program)], "bridge run", timeout=60)
        match = re.fullmatch(
            r"PASS ROUND090_AGENT7 checks=(\d+) tokens=(\d+) actual_original=2 AUTH0\n",
            execution.stdout)
        failure = prior["runtime_failure"](execution, None)
        if failure is not None or match is None or execution.returncode != 0 or execution.stderr:
            diagnostics = (execution.stderr or execution.stdout).splitlines()
            location = next((line for line in diagnostics
                             if re.fullmatch(r"FIRST_ERROR agent7-bridge [A-Za-z0-9_]+ line=\d{1,8}", line)),
                            "unavailable")
            state["first_error"] = failure or {"kind": "fixture", "exit": execution.returncode,
                                               "location": location}
            if location != "unavailable" and state["first_error"]["kind"] != "sanitizer":
                state["first_error"]["location"] = location
            retain_private(output, compiler_name + "-actual-stderr.txt",
                           execution.stderr or execution.stdout)
            raise RuntimeError("actual source-linked bridge fixture rejected")
        state["actual_checks"] = int(match.group(1))
        require(state["actual_checks"] > 30000 and int(match.group(2)) == 64,
                "insufficient bridge regression checks")
        state["status"] = "PASS"
        state["stage"] = "complete"
        print(f"PASS ROUND090_AGENT7 {compiler_name} {standard} "
              f"actual_original_LZ4_LZO1X checks={state['actual_checks']} "
              f"lease_64 ABA_rejected close_no_reader_wait", file=sys.stderr)
        return state
    except (RuntimeError, OSError, subprocess.TimeoutExpired) as error:
        record_failure(state, output, compiler_name + "-" + state["stage"], error)
        state["status"] = "FAIL"
        print(f"FIRST_ERROR ROUND090_AGENT7 {compiler_name} "
              + json.dumps(state["first_error"], sort_keys=True), file=sys.stderr)
        return state


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--linux-root", type=Path)
    parser.add_argument("--evidence-dir", type=Path)
    parser.add_argument("--preflight-only", action="store_true")
    parser.add_argument("--binding-regression", action="store_true")
    args = parser.parse_args()
    os.umask(0o077)
    if args.binding_regression:
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(BridgeBindingControls)
        return 0 if unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful() else 1
    if args.linux_root is None or args.evidence_dir is None:
        parser.error("linux-root and evidence-dir are required")
    directory = args.evidence_dir.resolve()
    report = {"round": "090", "agent": 7, "status": "FAIL",
              "linux_pin": PIN, "source_mapped_authenticated": 0,
              "phase_a": "BLOCKED", "direct_compressed_handoff": False,
              "forced_raw_bypass": False, "import_active": False,
              "compilers": {}, "first_error": None,
              "expected_checkout": os.environ.get("GITHUB_SHA", ""),
              "historical_commit": HISTORICAL_COMMIT,
              "historical_receipt": HISTORICAL_RECEIPT,
              "historical_blobs": HISTORICAL, "reviewed_current_blobs": CURRENT}
    linux = args.linux_root.resolve()
    stage = "product-preflight"
    prior = None
    product_bound = False
    upstream_bound = False
    try:
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        require(Path(binding.__file__).resolve() == ROOT / BINDING_PATH,
                "unexpected source binding import")
        commit, prior = load_reviewed_prior(ROOT)
        product_bound = True
        report["tested_commit"] = commit
        report["runner_blob"] = committed_blob(ROOT, commit, RUNNER_PATH)
        require(prior["PIN"] == PIN and prior["LZ4_POSTIMAGE"] ==
                "63eb4be2e23caf770649af18f6a7b2b82d79a5e7" and
                prior["LZ4_DECODER_POSTIMAGE"] ==
                "8ca9e57ea0d03918e85e4aabcf472fe906b6bc7f",
                "unauthorized upstream staging pin")
        stage = "original-preflight"
        verify_linux(linux, prior["ORIGINAL"])
        upstream_bound = True
        helpers = prior["verify_inputs"](linux)
        stage = "staging-preflight"
        staged_compressor, staged_decoder = prior["stage_plan"](linux, helpers, report)
        for source in (BRIDGE, HEADER, FIXTURE):
            require(source.is_file() and source.stat().st_size > 300,
                    "missing new source: " + source.name)
        require("#define SWAPZ_ORIGINAL_DECODER_BRIDGE_ACTIVE 0U" in HEADER.read_text()
                and "SWAPZ_ORIGINAL_STORAGE_TEST" in BRIDGE.read_text(),
                "live production gate unexpectedly enabled")
        report["new_blobs"] = {str(path.relative_to(ROOT)): blob(path.read_bytes())
                               for path in (BRIDGE, HEADER, FIXTURE)}
        if args.preflight_only:
            report["status"] = "PASS_PREFLIGHT_ONLY"
        else:
            # The full lane already performs the exact preflight. Persist its
            # result before compilation instead of running the same stage twice.
            retain_private(directory, "preflight-results.json",
                           json.dumps(report | {"status": "PASS_PREFLIGHT_ONLY"}, indent=2) + "\n")
            with tempfile.TemporaryDirectory(prefix="round090-decoder-bridge-") as temporary:
                for compiler_name in ("gcc", "clang"):
                    stage = compiler_name + "-setup"
                    compiler = shutil.which(compiler_name)
                    require(compiler is not None, f"missing compiler {compiler_name}")
                    workspace = Path(temporary) / compiler_name
                    workspace.mkdir()
                    state = run_one(compiler, linux, workspace, prior, helpers,
                                    staged_compressor, staged_decoder, directory)
                    report["compilers"][compiler_name] = state
                    if state["status"] != "PASS":
                        report["first_error"] = {"compiler": compiler_name,
                                                **state["first_error"]}
                        break
                else:
                    report["status"] = "PASS_STAGED_HOST_ONLY"
    except (RuntimeError, OSError, ValueError, KeyError, subprocess.TimeoutExpired) as error:
        record_failure(report, directory, stage, error)
    finally:
        # A failed final revalidation cannot turn green or overwrite the
        # original first cause. Recheck committed bytes, not only Git status.
        try:
            if product_bound:
                require(bind_product(ROOT) == report["tested_commit"], "product checkout changed")
            if upstream_bound:
                verify_linux(linux, prior["ORIGINAL"])
        except (RuntimeError, OSError, ValueError, subprocess.TimeoutExpired) as error:
            record_failure(report, directory, "revalidation", error)
        if report["first_error"] is not None:
            report["status"] = "FAIL"
            print("FIRST_ERROR ROUND090_AGENT7 " +
                  json.dumps(report["first_error"], sort_keys=True), file=sys.stderr)
        try:
            name = "preflight-results.json" if args.preflight_only else "results.json"
            retain_private(directory, name, json.dumps(report, indent=2) + "\n")
        except OSError:
            print("FIRST_ERROR ROUND090_AGENT7 unable to retain private results", file=sys.stderr)
            return 1
        print(json.dumps(report, indent=2))
    if report["status"] == "PASS_PREFLIGHT_ONLY":
        print("PASS ROUND090_AGENT7 preflight exact pins and nine negative stage controls",
              file=sys.stderr)
    return 0 if report["status"].startswith("PASS") else 1


if __name__ == "__main__":
    raise SystemExit(main())
