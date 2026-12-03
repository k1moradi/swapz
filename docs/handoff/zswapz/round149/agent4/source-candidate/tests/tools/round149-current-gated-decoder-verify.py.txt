#!/usr/bin/env python3
"""Current-only R096 composition. Historical R096 lane is unchanged.

The local projection mode qualifies only reviewed dependency bytes, not a
full source tree or a hosted receipt. Hosted mode requires the actual main
push event, checkout and sole parent; no historical receipt is substituted.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
REVIEWED = "6b8d7413bc134852ac370fd3eed41e453b9ab8bb"
ENGINEERING = "11c0f628d7a26c6068182d7c310f9036237bb16c"
LINUX = "c339f4010dea8b0d754f84ace70cd1b089878ef8"
KERNEL = {
    "authority.c": "50c12f856fa4c8f5028d4f0bdd42e804ceaac27c",
    "authority.h": "57cdc2b26052bbdeef6871aa1a71c3644f0d564a",
    "codec.c": "5797ed182bd2db4a24c525de7b58df431caa8c6d",
    "codec.h": "da2bd466b5fdc30cf280e3426c754ca43e8dadda",
    "gc-cost.h": "2d317f1274ef36bdde157ff72acc26a9f7ae1e0e",
    "zswap-original-storage.c": "e96523cec505a6d6e822e832f2dc5a5cea589c32",
    "zswap-original-storage.h": "b84f033abf2518399d025c8941302917018892d8",
    "zswap-original-extent.c": "533c7d29cafd34b8a1019a2ac2cc7805a081cf9d",
    "zswap-original-extent.h": "5664e6078f7186a7791ea16764f770b8f67d6626",
    "zswap-original-decoder-shared.c": "8048ae20ce7a34eab8a7615f528217d3575f5ffa",
    "zswap-original-decoder-shared.h": "eaf01b6a1a1f1e697c0557d303be7e6092b3f95a",
    "zswap-original-storage-shared-decoder.c": "c59cdf4d4e203a9a40d09e9048d3eba786d2e0cc",
    "zswap-original-storage-shared-decoder.h": "6b1e3dc0230740be0d5f0e038b270d4984b5277d",
    "zswap-original-decoder-handles.h": "0f103783aee10d18df5c502fdf553f7ac6a0035d",
    "zswap-original-decode.c": "df73cfe682d01a52cec98e9ef7ac5c429c700926",
    "zswap-original-decode.h": "a247d1aaf9865de71f97cd980be806b8d8c7c20e",
    "zswap-import-decoder-owner.c": "8e0c8f4d2085af7f2e17df412f3a1af654063571",
    "zswap-import-decoder-owner.h": "e1b4b903567070e2307f7d05f8e48c14e0bb3768",
    "zswap-import-codec.h": "5620e090815943407e863fd8888e390f1cd00c2f",
}
HARNESS = "tests/tools/round096-shared-storage-gated-decoder-verify.py"
STAGING = "tests/tools/round085-original-decode-verify.py"
HELPER = "tests/tools/round080-original-lzo1x-independent-decoder-verify.py"
FIXTURE = "tests/runtime/native/fixtures/round149-current-gated-decoder.c"
PINS = {"src/kernel/" + name: digest for name, digest in KERNEL.items()} | {
    HARNESS: "777adb749315dae8dad23ec2cf64a9bc84e15055",
    STAGING: "72000c8702e4ebf9c1e19b52d69736e0c2b4affb",
    HELPER: "c2bd6a4d35bc8261e94743f92166b7c436d3c1f2",
    "tests/tools/current_source_qualification.py": "5f7c7fb19be35605d65b528401c80c591d194385",
    "tests/runtime/native/fixtures/round096-shared-storage-gated-decoder.c": "8b4d32092e335f444ee44b354f71ac39a210746c",
    FIXTURE: "c65800cc1b0c9d743e77b9a7ba9b43093c6fbda3",
}
SHA = re.compile(r"[0-9a-f]{40}")
FAULT_PASS = re.compile(r"PASS ROUND149_GATE_FAULT codec=(\d+) fault=(\d+) checks=(\d+) held=(\d+) references=(\d+) lower_reads=(\d+)\n")
MUTANTS = {
    "lost_storage_quarantine": (
        "if (error == -EIO || error == -ESHUTDOWN || error > 0)\n\t\tstorage->state = STORAGE_FAULTED;",
        "if (error > 0)\n\t\tstorage->state = STORAGE_FAULTED;", ("1", "1")),
}


def require(condition, reason):
    if not condition:
        raise RuntimeError(reason)


def blob(data):
    return hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest()


def identity(data):
    return {"blob": blob(data), "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}


def git(root, *arguments):
    result = subprocess.run(["git", "--no-replace-objects", *arguments], cwd=root,
                            capture_output=True, timeout=90, check=False)
    require(result.returncode == 0, "git failed: " + arguments[0])
    return result.stdout.decode().strip()


def push_before(environment, event, head, parents):
    before = event.get("before", "")
    require(environment.get("GITHUB_ACTIONS") == "true" and
            environment.get("GITHUB_EVENT_NAME") == "push" and
            environment.get("GITHUB_REF") == event.get("ref") == "refs/heads/main" and
            environment.get("GITHUB_REPOSITORY") == event.get("repository", {}).get("full_name") == "k1moradi/swapz" and
            environment.get("GITHUB_SHA") == event.get("after") == head and
            event.get("forced") is False and event.get("created") is False and event.get("deleted") is False,
            "actual ordinary main push required")
    require(isinstance(before, str) and SHA.fullmatch(before) and before != "0" * 40 and
            environment.get("SWAPZ_PUSH_BEFORE_SHA") == before and parents == [before],
            "actual push before not sole parent")
    return before


def binding_controls():
    # Pure validator controls only, never install these values in os.environ.
    head, before = "1" * 40, "2" * 40
    environment = {"GITHUB_ACTIONS": "true", "GITHUB_EVENT_NAME": "push",
                   "GITHUB_REF": "refs/heads/main", "GITHUB_REPOSITORY": "k1moradi/swapz",
                   "GITHUB_SHA": head, "SWAPZ_PUSH_BEFORE_SHA": before}
    event = {"ref": "refs/heads/main", "repository": {"full_name": "k1moradi/swapz"},
             "after": head, "before": before, "forced": False, "created": False, "deleted": False}
    require(push_before(environment, event, head, [before]) == before, "validator positive control")
    cases = {
        "not_actions": (environment | {"GITHUB_ACTIONS": "false"}, event, [before]),
        "not_push": (environment | {"GITHUB_EVENT_NAME": "workflow_dispatch"}, event, [before]),
        "wrong_ref": (environment, event | {"ref": "refs/heads/other"}, [before]),
        "wrong_repo": (environment, event | {"repository": {"full_name": "other/swapz"}}, [before]),
        "wrong_after": (environment, event | {"after": before}, [before]),
        "forced": (environment, event | {"forced": True}, [before]),
        "missing_before": (environment, event | {"before": ""}, [before]),
        "wrong_env_before": (environment | {"SWAPZ_PUSH_BEFORE_SHA": head}, event, [before]),
        "zero_before": (environment, event | {"before": "0" * 40}, [before]),
        "wrong_parent": (environment, event, [head]),
        "merge_parent": (environment, event, [before, head]),
    }
    controls = {}
    for name, (env, payload, parents) in cases.items():
        try:
            push_before(env, payload, head, parents)
        except RuntimeError as error:
            controls[name] = str(error)
        else:
            raise RuntimeError("binding control accepted: " + name)
    return controls


def hosted_provenance():
    event_file = os.environ.get("GITHUB_EVENT_PATH")
    require(event_file, "actual push event file missing")
    event = json.loads(Path(event_file).read_bytes())
    head = git(ROOT, "rev-parse", "HEAD")
    parents = git(ROOT, "rev-list", "--parents", "-n", "1", head).split()[1:]
    before = push_before(os.environ, event, head, parents)
    require(git(ROOT, "symbolic-ref", "--short", "HEAD") == "main" and
            git(ROOT, "rev-parse", "--is-shallow-repository") == "false" and
            not git(ROOT, "status", "--porcelain", "--untracked-files=all") and
            not git(ROOT, "diff", "--check", before, head, "--"), "clean exact main push required")
    return {"tested_commit": head, "push_before": before, "hosted_push": True}


def verify_inputs(provenance):
    pins = dict(PINS)
    self_path = str(Path(__file__).resolve().relative_to(ROOT))
    pins[self_path] = blob((ROOT / self_path).read_bytes())
    snapshots = {}
    for relative, expected in pins.items():
        path = ROOT / relative
        require(path.is_file() and not path.is_symlink(), "nonregular input: " + relative)
        data = path.read_bytes()
        require(blob(data) == expected, "reviewed input mismatch: " + relative)
        if provenance["hosted_push"]:
            require(git(ROOT, "rev-parse", provenance["tested_commit"] + ":" + relative) == expected,
                    "checkout pin mismatch: " + relative)
        snapshots[relative] = data
    return snapshots


def run_suite(linux, work, report):
    sources = verify_inputs(report["provenance"])
    report["source_identities"] = {name: identity(data) for name, data in sources.items()}
    require(git(linux, "rev-parse", "HEAD") == LINUX and
            not git(linux, "status", "--porcelain", "--untracked-files=all"), "original Linux identity/cleanliness")
    with tempfile.TemporaryDirectory(prefix="swapz-r149-current-") as temporary:
        stage = Path(temporary)
        for name, data in sources.items():
            path = stage / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        # Execute only the immutable, verified helper copies. The R085 hosted
        # preflight is deliberately not called: it qualifies another lane.
        sys.path.insert(0, str(stage / "tests/tools"))
        try:
            prior = runpy.run_path(str(stage / STAGING))
            helper = runpy.run_path(str(stage / HELPER))
            harness = runpy.run_path(str(stage / HARNESS))
        finally:
            sys.path.pop(0)
        require(prior["PIN"] == LINUX and
                prior["LZ4_POSTIMAGE"] == "63eb4be2e23caf770649af18f6a7b2b82d79a5e7" and
                prior["LZ4_DECODER_POSTIMAGE"] == "8ca9e57ea0d03918e85e4aabcf472fe906b6bc7f",
                "original codec staging drift")
        original = {}
        for name, expected in prior["ORIGINAL"].items():
            data = (linux / name).read_bytes()
            require(blob(data) == expected, "original input mismatch: " + name)
            original[name] = identity(data)
        report["original_linux"] = LINUX
        report["original_identities"] = original
        report["staged_lz4"] = [prior["LZ4_POSTIMAGE"], prior["LZ4_DECODER_POSTIMAGE"]]

        def child(command, label):
            try:
                result = subprocess.run(command, cwd=stage, capture_output=True, text=True, timeout=90,
                                        env=os.environ | {"ASAN_OPTIONS": "halt_on_error=1:detect_leaks=1",
                                                          "UBSAN_OPTIONS": "halt_on_error=1:print_stacktrace=1"})
            except subprocess.TimeoutExpired as error:
                result = subprocess.CompletedProcess(command, 124,
                    (error.stdout or b"").decode(errors="replace"),
                    (error.stderr or b"").decode(errors="replace") + "\nWATCHDOG 90s\n")
            except OSError as error:
                result = subprocess.CompletedProcess(command, 127, "", str(error))
            with (work / "commands.jsonl").open("a") as receipts:
                receipts.write(json.dumps({"label": label, "command": command, "exit": result.returncode,
                                           "stdout": result.stdout, "stderr": result.stderr}) + "\n")
            return result

        def checked(command, evidence, label):
            result = child(command, label)
            if result.returncode or result.stderr:
                (evidence / "first-child-error.log").write_text(result.stderr + result.stdout)
                raise RuntimeError(label + ": exit=" + str(result.returncode))
            return result.stdout

        for compiler in ("gcc", "clang"):
            directory = stage / compiler
            directory.mkdir()
            report.setdefault("compiler_versions", {})[compiler] = checked([compiler, "--version"], work, compiler + "/version").splitlines()[0]
            standard = helper["compiler_standard"](compiler)
            faults = []

            def extra_cases(binary):
                for codec in (1, 2):
                    for fault in (1, 2):
                        output = checked([str(binary), str(codec), str(fault)], work,
                                         compiler + f"/fault/{codec}/{fault}")
                        match = FAULT_PASS.fullmatch(output)
                        require(match is not None, "fault verdict syntax")
                        actual_codec, actual_fault, checks, held, references, reads = map(int, match.groups())
                        require((actual_codec, actual_fault, held, references, reads) ==
                                (codec, fault, int(fault == 1), 2 + int(fault == 1), 1) and checks > 0,
                                "fault ownership verdict")
                        faults.append({"codec": codec, "fault": fault, "checks": checks,
                                       "held": held, "references": references, "lower_reads": reads})
                        print(output, end="", flush=True)

            print("ROUND149_CURRENT_COMPOSITION " + compiler, flush=True)
            result = harness["compile_join"](compiler, standard, linux, directory, work, prior, helper,
                                             stage / "src/kernel", fixture=stage / FIXTURE,
                                             run_checked=checked, run_negative=child,
                                             extra_cases=extra_cases, extra_mutants=MUTANTS)
            require(re.fullmatch(r"SEMANTIC_FAIL line=\d+ swapz_shared_storage_decoder_close\(&storage\) == -ESHUTDOWN",
                                 result["semantic_negatives"]["lost_storage_quarantine"]),
                    "wrong first semantic quarantine failure")
            report["compilers"][compiler] = result | {"standard": standard, "release_faults": faults}
    require(verify_inputs(report["provenance"]) == sources, "source changed during run")
    require(not git(linux, "status", "--porcelain", "--untracked-files=all"), "Linux changed during run")
    if report["provenance"]["hosted_push"]:
        require(hosted_provenance() == report["provenance"], "hosted checkout changed during run")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("linux", type=Path)
    parser.add_argument("evidence", type=Path)
    parser.add_argument("--local-projection", action="store_true")
    args = parser.parse_args()
    os.umask(0o077)
    args.evidence.mkdir(mode=0o700, parents=True, exist_ok=False)
    report = {"round": 149, "provider": "ACTUAL_CURRENT_SHARED_DECODER_GATE", "reviewed_source": REVIEWED,
              "engineering_snapshot": ENGINEERING, "source_mapped_authenticated": 0, "phase_a": "BLOCKED",
              "route": "ORDINARY", "import_active": 0, "physical_io": False, "native": "NOT_RUN",
              "lower": "MODELED_RAM_ONLY", "epoch": "MODELED_FRESH_EXTERNAL_BROKER_CAP_PAIR", "compilers": {}}
    status = 1
    try:
        if args.local_projection:
            require(not any(os.environ.get(key) for key in ("GITHUB_ACTIONS", "GITHUB_EVENT_NAME", "GITHUB_EVENT_PATH")),
                    "local projection must not run as hosted qualification")
            report["provenance"] = {"hosted_push": False, "scope": "EXACT_REVIEWED_DEPENDENCIES_ONLY",
                                    "local_head": git(ROOT, "rev-parse", "HEAD")}
        else:
            report["provenance"] = hosted_provenance()
        report["binding_controls"] = binding_controls()
        run_suite(args.linux.resolve(), args.evidence.resolve(), report)
        status = 0
    except (RuntimeError, OSError, subprocess.SubprocessError, ValueError, TypeError) as error:
        # Only controlled test diagnostics reach the console. Raw child output
        # remains private in the command receipts and first-child-error log.
        report["first_error"] = str(error)[:320] if type(error) is RuntimeError else type(error).__name__
        print("ROUND149_CURRENT_GATE_FIRST_ERROR " + report["first_error"], file=sys.stderr)
    finally:
        report["conclusion"] = "FAIL" if status else "PASS"
        (args.evidence / "results.json").write_text(json.dumps(report, indent=2) + "\n")
    return status


if __name__ == "__main__":
    raise SystemExit(main())
