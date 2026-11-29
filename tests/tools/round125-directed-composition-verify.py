#!/usr/bin/env python3
"""One composed frozen R122 directed object attempt; never link or execute kernel/module."""
import ast
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
FREEZE = "1e2430a6ef73846239bf92bf560415645d421f81"
R121 = "e1a7c019128415bfab8371b5eddac5033c342b84"
TASK = "fe29d529002fae1f3e6bcc62ec2d3676d92e45f3"
R120 = "43da53a6345eab9b3a15b129291bd9d2d20e0ede"
LINUX = "c339f4010dea8b0d754f84ace70cd1b089878ef8"
TREE = "7494ea078a05b0b824c3f263260e45c1f78bcfd3"
GUARDS = ("SWAPZ_ROUND120_ORDINARY_FACTS_TEST", "SWAPZ_ROUND121_ORDINARY_ORIGIN_TEST")
GLUE = "mm/round098-swapz"
CORE = {"dm_swapz_ordinary_origin_snapshot", "dm_swapz_ordinary_map_note"}
PRODUCERS = {"swapz_ordinary_facts_" + name for name in ("active", "mint", "append", "invalidate")}
COLD = {"swapz_ordinary_facts_" + name for name in ("init", "start", "stop", "join", "seal", "export", "lost", "release")}
ORIGIN = "include/linux/swapz_ordinary_origin.h"
TARGET = "94ee1133771ffa225f14912ba260df46d258874b"
HEADER = "ca3d7b3547c8970ebabc0a92a5c4bf0366bed3c2"
PATCH = "e43f70e1a08c90805af80aa3d6ffdc537cc5489d"
PATCH_R122 = "65a7e1c7f2497093cb1d38ec184fb3f01d3cad26"
# Each helper belongs to the checkout from which the historical loader actually
# imports it. Do not resolve these paths relative to a moving branch.
HELPERS = {
    "r121": {"round111-connected-composed-verify.py": "fef867e688b2c8342f4447cc908bd3c13ec34f16"},
    "r111": {"round110-connected-preflight-stage.py": "b2ab565043799e96adc374aeb4cdaacbce45c1df",
             "round110-original-dm-composed-preflight.patch": "61a83b92c43be93d0a3ebffe614de4bc8ebe8660"},
    "composition": {"round109-connected-build-verify.py": "dc6478212a008c9e2eea24b022b69ad17b503366",
                    "round109-original-mm-area-preflight.patch": "3c38d165804cb62c7f0d99e27e1ed303987ec90e"},
    "connected": {
        "round107-dm-final-removal-verify.py": "b6139ba044ce06c71e732187905dab8572415e90",
        "round106-mm-owner-boundary-verify.py": "56bad5e8e15eedebb147981d780d57d3d928da22",
        "round105-mm-admission-join-verify.py": "01ff882ddcdbdd27da6b354a078921169aebce38",
        "round104-mm-core-witness-verify.py": "4e7bea38ad8529eb47eaae8718aacd1c5fbf3fde",
        "round103-external-join-verify.py": "11ae07a68761d11160b649a3503af64eecd3ec4a",
        "round102-unified-stage-verify.py": "20e6681c00ada2e72fc53d5dd6bc8073b1c4bf58",
        "round098-smp-directed-native-compile-verify.py": "96e6750971c182dfe87e6e57eac048c7c3a529b6"},
    "historical": {"round098-smp-directed-native-compile-verify.py": "96e6750971c182dfe87e6e57eac048c7c3a529b6",
                   "round101-mm-retirement-verify.py": "4ead4211a1c33cb003cc75571c7d1e80d06828b8"},
    "frozen": {"round119-pinned-source-transport.py": "aa36a89b28c02f92eddc0b6e369e59886cbe1082",
               "round121-original-bio-ordinary-facts.patch": PATCH,
               "round122-original-bio-native-read.patch": PATCH_R122,
               "round122-target-read-verify.py": "edf631ef4bc32b4451715bf8d2cf67e3a3f84df5"},
}
CHECKOUTS = {
    "frozen": FREEZE, "r121": R121, "r111": "4345f21b1da720e6c8d685c7b232bfcebe635d50",
    "composition": "1ede7cfc7be8e870cadf34afec7a655d4630750e",
    "connected": "6394bf9aec7709744caf294f8bd7e935ca481dcd",
    "historical": "d2baba1bda02b78eb7df265d22c5e9dbee09e2b1",
    "baseline": "5a36cabf0989dfffc75de52a6ab8cc021092ebf6",
}
CONSUMER = "tests/runtime/native/zswap-origin-consumer-source-test.py"
TARGET_TEST = "tests/tools/round122-target-read-verify.py"
CORE_TEST = "tests/runtime/native/round122-original-bio-native-read-test.py"
TEST_PINS = {
    CONSUMER: "0b22157932490a32e99a58cc80408f81a0845ccd",
    TARGET_TEST: "edf631ef4bc32b4451715bf8d2cf67e3a3f84df5",
    CORE_TEST: "e2710d4c202257a01dcdb9195577918605dca534",
    "tests/runtime/native/fixtures/round122-target-read.c": "3b9dac08f4983b44c9a83c208794715795554206",
    "docs/handoff/zswapz/round121/agent11-results.json": "ab212d19a4bcb5fd123779397663f1f7d0c642a9",
    "docs/handoff/zswapz/round122/agent11-results.json": "48498d9dd960a838b3b9d0a06f35c5c1e26fe6e1",
    "src/kernel/dm-target.c": TARGET,
    "src/kernel/native-ordinary-origin.h": HEADER,
    "src/kernel/native-ordinary-facts.c": "e11728d441a6cb87b9ac7a7ef65467c595753041",
    "src/kernel/native-ordinary-facts.h": "345e22a9df7ca1146aa253c34137784043833d9a",
}
ARTIFACT_PINS = {
    "r111-connected-source.diff": "eb83b239cee6e378a7d00f2998f9a7e4bb78371cdaf70f637611b6481ddfe50d",
    "results.json": "9d36b1702eaa3465cfc97137a4bc74c004ffa1dd2c4029ff834fb619c36f4a0c",
    "r121-evidence/r121-connected-source.diff": "53abfa00564919e4bb8271a10f594902112c3aeb0b6db456955dcc9e5166ebf1",
    "r121-evidence/results.json": "7b0a8be51855e5e9678f065c0a5129c6ce91801995afbb5af13b85bc7261bfce",
    "r121-evidence/effective.config": "baa7cf07515c4b99940628ce10959efff5a01a04560e27cb8d10b602a0976a9d",
}

def require(condition, reason):
    if not condition:
        raise RuntimeError(reason)

def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def blob(data):
    return hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest()

def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args])

def pin(path, expected):
    require(path.is_file() and not path.is_symlink(), "missing pinned input: " + str(path))
    require(blob(path.read_bytes()) == expected, "blob mismatch: " + str(path))

def pin_selftest():
    with tempfile.TemporaryDirectory(prefix="r125-pin-") as directory:
        root = Path(directory)
        helper = root / "helper.py"
        actual = git(ROOT, "show", R121 + ":tests/tools/round111-connected-composed-verify.py")
        expected = HELPERS["r121"]["round111-connected-composed-verify.py"]
        require(blob(actual) == expected, "actual R121 helper identity")
        for value, marker in ((None, "missing pinned input"), (b"wrong\n", "blob mismatch")):
            if value is not None:
                helper.write_bytes(value)
            try:
                pin(helper, expected)
            except RuntimeError as error:
                require(marker in str(error), "incorrect pin failure")
            else:
                raise RuntimeError("missing/wrong helper was accepted")
        helper.write_bytes(actual)
        pin(helper, expected)
        ast.parse(helper.read_bytes())
    print("R125_PREFLIGHT_NEGATIVES missing=REJECTED wrong=REJECTED exact=PASS", flush=True)

def preflight(roots, old111, old121, transport):
    pin_selftest()
    ast.parse(Path(__file__).read_bytes())
    require(git(ROOT, "rev-parse", "HEAD^").decode().strip() == TASK, "immutable task parent")
    for name, expected in CHECKOUTS.items():
        require(git(roots[name], "rev-parse", "HEAD").decode().strip() == expected, "checkout identity " + name)
        require(not git(roots[name], "status", "--porcelain", "--untracked-files=all"), "dirty checkout " + name)
    for name, entries in HELPERS.items():
        for relative, expected in entries.items():
            path = roots[name] / "tests/tools" / relative
            pin(path, expected)
            if path.suffix == ".py":
                ast.parse(path.read_bytes())
    for relative, expected in TEST_PINS.items():
        path = roots["frozen"] / relative
        pin(path, expected)
        if path.suffix == ".py":
            ast.parse(path.read_bytes())
    for relative, expected in ARTIFACT_PINS.items():
        path = (old121 if relative.startswith("r121-evidence/") else old111) / relative
        require(path.is_file() and sha(path) == expected, "artifact input " + relative)
    # Confirm the exact retained Linux transport before restoring any source.
    manifest_path = transport / "manifest.json"
    require(sha(manifest_path) == "9648dd50e1966ec1f8a2afe9282638e404b0b44f4bba0d4888f8aa714ec6d336",
            "R119 manifest digest")
    manifest = json.loads(manifest_path.read_text())
    require(manifest["commit"] == LINUX and manifest["tree"] == TREE and
            manifest["tracked"] == 97310 and manifest["reachable_objects"] == 102990 and
            manifest["pack_sha256"] == "4fc2d4dd45fb0a95f95a1b39c8c005b60fc6b1c98fb0d177365a74d42cdf55c5" and
            len(manifest["files"]) == 12 and len(manifest["chunks"]) == 18,
            "R119 source manifest identity")
    for index, chunk in enumerate(manifest["chunks"]):
        require(chunk["name"] == f"chunk-{index:02d}.packpart", "R119 chunk name/order")
        path = transport / chunk["name"]
        require(path.is_file() and not path.is_symlink() and path.stat().st_size == chunk["bytes"] and
                sha(path) == chunk["sha256"], "R119 chunk digest " + chunk["name"])
    for tool in ("git", "gcc", "clang", "make", "ld", "nm", "readelf", "objdump", "flex", "bison", "bc", "pkg-config", "openssl", "perl"):
        require(shutil.which(tool), "missing prerequisite " + tool)
    from elftools.elf.elffile import ELFFile
    require(ELFFile is not None, "DWARF parser unavailable")
    subprocess.run(["pkg-config", "--exists", "libelf", "openssl"], check=True)
    config = (old121 / "r121-evidence/effective.config").read_text()
    require("CONFIG_SWAPZ_ORIGINAL_MM_CARRIER_TEST=y" in config and "CONFIG_MODULES=y" in config
            and "CONFIG_SMP=y" in config and "CONFIG_ZSWAP=y" in config, "effective config prerequisite")
    print("R125_PREFLIGHT_PASS exact helpers/artifacts/AST/dependencies/config", flush=True)


def strip_guard(data, directive):
    result = []
    depth = 0
    for line in data.splitlines(keepends=True):
        stripped = line.lstrip()
        if depth:
            if re.match(rb"#\s*if(?:def|ndef)?\b", stripped):
                depth += 1
            elif re.match(rb"#\s*endif\b", stripped):
                depth -= 1
        elif stripped.rstrip(b"\r\n") == directive:
            depth = 1
        else:
            result.append(line)
    require(depth == 0, "unbalanced development guard")
    return b"".join(result)

def layouts(path, names):
    from elftools.elf.elffile import ELFFile
    found = {}
    with path.open("rb") as stream:
        dwarf = ELFFile(stream).get_dwarf_info()
        for unit in dwarf.iter_CUs():
            for die in unit.iter_DIEs():
                if die.tag != "DW_TAG_structure_type":
                    continue
                attrs = die.attributes
                name = attrs.get("DW_AT_name")
                size = attrs.get("DW_AT_byte_size")
                if not name or not size or name.value.decode() not in names:
                    continue
                members = []
                for child in die.iter_children():
                    if child.tag != "DW_TAG_member":
                        continue
                    a = child.attributes
                    if "DW_AT_name" in a and "DW_AT_data_member_location" in a:
                        members.append([a["DW_AT_name"].value.decode(), a["DW_AT_data_member_location"].value])
                value = {"size": size.value, "members": members}
                key = name.value.decode()
                require(key not in found or found[key] == value, "inconsistent DWARF layout " + key)
                found[key] = value
    return found

def main():
    os.umask(0o077)
    frozen, r121, r111, composition, connected, historical, baseline, linux, old111, old121, transport, scratch, evidence = (
        Path(x).resolve() for x in sys.argv[1:])
    roots = dict(zip(CHECKOUTS, (frozen, r121, r111, composition, connected, historical, baseline)))
    scratch.mkdir()
    evidence.mkdir()
    state = {"round": 125, "agent": 10, "status": "BLOCKED", "source_freeze": FREEZE,
             "task": TASK, "linux": LINUX, "linux_tree": TREE, "AUTH": 0, "phase_a": "BLOCKED",
             "runtime": "NOT_RUN", "native": "NO_GO", "physical": "NO_GO", "experimental": "OFF",
             "full_build_attempts": 0, "full_kernel_link": "NOT_RUN", "modpost": "NOT_RUN",
             "module_link": "NOT_RUN", "first_error": None, "commands": [], "completed_steps": [],
             "objects": {}, "stage": "NOT_RUN", "failures": [], "read_qualification": "FROZEN_R122_SOURCE_ONLY_NO_NATIVE_RUNTIME"}
    def failure(label, first, rc=None):
        entry = {"step": label, "first": first[:500], "exit": rc}
        state["failures"].append(entry)
        if state["first_error"] is None:
            state["first_error"] = entry
        print("R125_FAIL " + label + " " + first[:500], flush=True)

    def step(label, argv, cwd=None, timeout=900, allow_failure=False):
        log = evidence / (label + ".log")
        print("R125_BEGIN " + label, flush=True)
        with log.open("wb") as stream:
            try:
                rc = subprocess.run(argv, cwd=cwd, stdout=stream, stderr=subprocess.STDOUT, timeout=timeout).returncode
            except subprocess.TimeoutExpired:
                rc = 124
        state["commands"].append({"label": label, "argv": list(map(str, argv)), "exit": rc,
                                  "log": log.name, "sha256": sha(log)})
        if rc:
            lines = log.read_text(errors="replace").splitlines()
            first = next((l.strip() for l in lines if re.search(r"fatal error:|error:|Error [0-9]|FAIL|not found|Permission denied|AssertionError:|RuntimeError:", l)), next((l.strip() for l in reversed(lines) if l.strip()), "exit " + str(rc)))
            failure(label, first, rc)
            if not allow_failure:
                raise RuntimeError(label + " exit " + str(rc))
        else:
            state["completed_steps"].append(label)
            print("R125_PASS " + label, flush=True)
        return rc

    def apply(label, patch, args=()):
        step(label, ["git", "apply", "--index", "--unidiff-zero", "--whitespace=error",
                     *args, str(patch)], linux)

    def manifest(root, entries, helper):
        return {name: helper.image(root / name) for name in sorted(entries)}

    try:
        preflight(roots, old111, old121, transport)
        state["preflight"] = "PASS"
        state["tested_commit"] = git(ROOT, "rev-parse", "HEAD").decode().strip()
        require(git(frozen, "rev-parse", "HEAD", "HEAD^{tree}", "HEAD:src/kernel").decode().splitlines() ==
                [FREEZE, "57c2b217f53a12811c5a52c78c2e1a0e134b6b12", "5347e2f83e368d90031f684a8afa3d66dce813c9"], "frozen R122 identity")
        require(git(linux, "rev-parse", "HEAD", "HEAD^{tree}").decode().splitlines() == [LINUX, TREE] and
                len(git(linux, "ls-files", "-z").split(b"\0")) - 1 == 97310 and
                not git(linux, "status", "--porcelain"), "Linux identity/census")
        for key in ("KBUILD_MODPOST_WARN", "KBUILD_EXTRA_SYMBOLS"):
            require(not os.environ.get(key), "forbidden environment " + key)
        prior_path = r121 / "tests/tools/round111-connected-composed-verify.py"
        pin(prior_path, "fef867e688b2c8342f4447cc908bd3c13ec34f16")
        spec = importlib.util.spec_from_file_location("r111", prior_path)
        prior = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(prior)
        prior.symbol_census_selftest()
        # Reuse the independently inspected exact-frozen consumer receipt, not an earlier candidate.
        state["existing_consumer_source_ci"] = {"source": "a1106263bbbc1ed03ed06fe1e1f8162916c68d9c", "matched_freeze": FREEZE, "consumer_blob": TEST_PINS[CONSUMER], "run": 46246809424,
            "jobs": [141295701702, 141295701435], "controls_per_job": 61,
            "conclusion": "PASS_HISTORICAL_BLOB_MATCHED_CI", "new_execution": False}
        # The complete suite is already qualified on this exact frozen input.
        # Do not repeat the historical run or count it as a new execution.
        step("full-target-source-host", [sys.executable, "-B", str(frozen / TARGET_TEST)],
             frozen, timeout=300, allow_failure=True)
        r111diff = old111 / "r111-connected-source.diff"
        r111manifest = old111 / "results.json"
        artifact = old121 / "r121-evidence"
        r120diff = artifact / "r121-connected-source.diff"
        r120manifest = artifact / "results.json"
        for path, digest in ((r111diff, "eb83b239cee6e378a7d00f2998f9a7e4bb78371cdaf70f637611b6481ddfe50d"),
                             (r111manifest, "9d36b1702eaa3465cfc97137a4bc74c004ffa1dd2c4029ff834fb619c36f4a0c"),
                             (r120diff, "53abfa00564919e4bb8271a10f594902112c3aeb0b6db456955dcc9e5166ebf1"),
                             (r120manifest, "7b0a8be51855e5e9678f065c0a5129c6ce91801995afbb5af13b85bc7261bfce")):
            require(sha(path) == digest, "artifact digest " + path.name)
        accepted, old = (json.loads(x.read_text()) for x in (r111manifest, r120manifest))
        require(old["status"] == "PASS_CONNECTED_COMPILE_LINK_ONLY" and old["source_freeze"] == R120, "R120 manifest identity")
        module = scratch / "module"
        apply("r111-artifact-check", r111diff, ("--check",))
        helper = prior.stage(state, evidence, r111, composition, connected, historical, baseline, linux, module)
        require(state["linux_stage"] == accepted["linux_stage"] and state["module_stage"] == accepted["module_stage"],
                "R111 exact stage mismatch")
        require(manifest(linux, accepted["linux_stage"], helper) == accepted["linux_stage"], "R111 staged bytes")
        apply("r111-artifact-reverse-check", r111diff, ("--reverse", "--check"))
        apply("r111-artifact-reverse", r111diff, ("--reverse",))
        require(not git(linux, "status", "--porcelain"), "R111 reverse clean source")
        apply("r120-artifact-check", r120diff, ("--check",))
        apply("r120-artifact-apply", r120diff)
        require(manifest(linux, old["linux_stage"], helper) == old["linux_stage"], "actual R120 manifest mismatch")
        require(set(git(linux, "diff", "--cached", "--name-only").decode().splitlines()) == set(old["linux_stage"]), "R120 census")
        patch = frozen / "tests/tools/round121-original-bio-ordinary-facts.patch"
        pin(patch, PATCH)
        core = json.loads((frozen / "docs/handoff/zswapz/round121/agent11-results.json").read_text())["native_files"]
        require(len(core) == 9 and core[ORIGIN]["post"] == "2db4abcfe0c95b9acb4e632863c5ff13ee3bb0c3", "core manifest identity")
        originals = {}
        for name, hashes in core.items():
            if name == ORIGIN:
                require(not (linux / name).exists(), "new header already exists")
            else:
                pin(linux / name, hashes["pre"])
                originals[name] = (linux / name).read_bytes()
        for label, args, side in (("check", ("--check",), "pre"), ("apply", (), "post"),
                                  ("reverse-check", ("--reverse", "--check"), "post"),
                                  ("reverse", ("--reverse",), "pre"), ("reapply", (), "post")):
            apply("r121-core-" + label, patch, args)
            for name, hashes in core.items():
                if name == ORIGIN and side == "pre":
                    require(not (linux / name).exists(), "header reverse")
                else:
                    pin(linux / name, hashes[side])
        for name, old_bytes in originals.items():
            require(strip_guard((linux / name).read_bytes(), b"#ifdef SWAPZ_ROUND121_ORDINARY_ORIGIN_TEST") == old_bytes,
                    "guard-off R121 source " + name)
        state["guard_off_r121_core_source"] = "PASS_8_EXACT"
        state["r121_postimages"] = core
        patch122 = frozen / "tests/tools/round122-original-bio-native-read.patch"
        pin(patch122, PATCH_R122)
        overlay = json.loads((frozen / "docs/handoff/zswapz/round122/agent11-results.json").read_text())["patch"]["files"]
        require(len(overlay) == 4 and len({item["path"] for item in overlay}) == 4, "R122 overlay census")
        original122 = {item["path"]: (linux / item["path"]).read_bytes() for item in overlay}
        require({item["path"] for item in overlay} <= core.keys(), "R122 overlay unexpected path")
        for label, args, side in (("check", ("--check",), "pre"), ("apply", (), "post"),
                                  ("reverse-check", ("--reverse", "--check"), "post"),
                                  ("reverse", ("--reverse",), "pre"), ("reapply", (), "post")):
            for item in overlay:
                require(item["pre"] == core[item["path"]]["post"], "R122/R121 pin disagreement")
            apply("r122-core-" + label, patch122, args)
            for item in overlay:
                pin(linux / item["path"], item[side])
        for name, previous in original122.items():
            directive = b"#ifdef SWAPZ_ROUND121_ORDINARY_ORIGIN_TEST"
            require(strip_guard((linux / name).read_bytes(), directive) == strip_guard(previous, directive),
                    "guard-off R122 source " + name)
        state["guard_off_r122_core_source"] = "PASS_4_EXACT"
        state["r122_postimages"] = overlay
        pin(linux / ORIGIN, "eda762be64efadc4fde1114f0cb3b62522572c1e")
        shutil.copyfile(patch122, evidence / "r122-core.patch")
        step("core-actual-c-host", [sys.executable, "-B", str(frozen / CORE_TEST), str(linux)],
             frozen, timeout=300, allow_failure=True)
        target = frozen / "src/kernel/dm-target.c"
        header = frozen / "src/kernel/native-ordinary-origin.h"
        pin(target, TARGET)
        pin(header, HEADER)
        require(strip_guard(target.read_bytes(), b"#if defined(SWAPZ_ROUND120_ORDINARY_FACTS_TEST) && defined(SWAPZ_ROUND121_ORDINARY_ORIGIN_TEST)") ==
                git(frozen, "show", R120 + ":src/kernel/dm-target.c"), "guard-off target source mismatch")
        state["guard_off_target_source"] = "PASS_EXACT_R120_ACTIVE"
        shutil.copyfile(target, module / target.name)
        for name, digest in (("native-ordinary-facts.c", "e11728d441a6cb87b9ac7a7ef65467c595753041"),
                             ("native-ordinary-facts.h", "345e22a9df7ca1146aa253c34137784043833d9a")):
            pin(frozen / "src/kernel" / name, digest)
        require((linux / GLUE / "native-ordinary-facts.c").read_bytes().startswith((frozen / "src/kernel/native-ordinary-facts.c").read_bytes()), "recorder prefix")
        pin(linux / GLUE / "native-ordinary-facts.h", "345e22a9df7ca1146aa253c34137784043833d9a")
        shutil.copyfile(linux / GLUE / "native-ordinary-facts.h", module / "native-ordinary-facts.h")
        # Frozen R122 already forwards the canonical native header. Keep its bytes.
        shutil.copyfile(header, module / header.name)
        pin(module / header.name, HEADER)
        require(header.read_bytes().count(b"#include <linux/swapz_ordinary_origin.h>") == 1,
                "canonical forwarding include")
        state["canonical_header"] = {"module": HEADER, "linux": "eda762be64efadc4fde1114f0cb3b62522572c1e",
                                     "staging_adaptation": False}
        shutil.copyfile(header, evidence / "module-origin-header.h")
        step("staged-diff-check", ["git", "diff", "--cached", "--check"], linux)
        require(not git(linux, "diff", "--name-only") and not git(linux, "ls-files", "--others", "--exclude-standard"), "unstaged Linux source")
        names = set(git(linux, "diff", "--cached", "--name-only").decode().splitlines())
        require(names == set(old["linux_stage"]) | set(core), "R121 staged path census")
        require({x.name for x in module.iterdir()} == set(old["module_stage"]) | {header.name}, "module stage census")
        state["linux_stage"] = manifest(linux, names, helper)
        state["module_stage"] = {x.name: helper.image(x) for x in sorted(module.iterdir())}
        for name, image in old["linux_stage"].items():
            if name not in core:
                require(state["linux_stage"][name] == image, "untouched Linux stage " + name)
        for name, image in accepted["module_stage"].items():
            if name != target.name:
                require(state["module_stage"][name] == image, "untouched module stage " + name)
        (evidence / "r125-connected-source.diff").write_bytes(git(linux, "diff", "--cached", "--binary"))
        shutil.copyfile(patch, evidence / "r121-core.patch")
        state["stage"] = "PASS_EXACT_FROZEN_R122_COMPOSITION"
        state["compiler"] = subprocess.check_output(["gcc", "--version"], text=True).splitlines()[0]
        state["linker"] = subprocess.check_output(["ld", "--version"], text=True).splitlines()[0]
        config = artifact / "effective.config"
        require(helper.image(config) == old["config"], "prior effective config hash")
        flags = re.sub(r"-I\S+/mm/round098-swapz", "-I" + str(linux / GLUE), old["guards"])
        flags = flags.replace(R120, FREEZE) + " -D" + GUARDS[1] + " -g"
        require(all("-D" + guard in flags for guard in GUARDS) and "-Werror" in flags, "consistent flags")
        require("CONFIG_SWAPZ_ORIGINAL_MM_CARRIER_TEST=y" in config.read_text(), "carrier config")
        off_module = scratch / "off-module"
        shutil.copytree(module, off_module)
        for mode in ("off", "on"):
            output = scratch / (mode + "-output")
            output.mkdir()
            shutil.copyfile(config, output / ".config")
            current_flags = flags if mode == "on" else " ".join(x for x in flags.split() if x not in {"-D" + g for g in GUARDS})
            state[mode + "_flags"] = current_flags
            make = ["make", "-C", str(linux), "O=" + str(output), "ARCH=x86_64", "CC=gcc", "KCFLAGS=" + current_flags]
            if step(mode + "-olddefconfig", make + ["olddefconfig"], allow_failure=True):
                continue
            require((output / ".config").read_bytes() == config.read_bytes(), "effective config drift " + mode)
            shutil.copyfile(output / ".config", evidence / (mode + ".config"))
            if step(mode + "-prepare", make + ["-j2", "modules_prepare"], allow_failure=True):
                continue
            external = module if mode == "on" else off_module
            paths = {"bio": "block/bio.o", "dm": "drivers/md/dm.o", "page-io": "mm/page_io.o",
                     "zswap": "mm/zswap.o", "swapfile": "mm/swapfile.o",
                     "controller": GLUE + "/native-observation-controller.o",
                     "recorder": GLUE + "/native-ordinary-facts.o", "target": "dm-target.o"}
            for label, path in paths.items():
                prefix = mode + "-" + label
                is_module = label == "target"
                argv = make + (["M=" + str(external)] if is_module else []) + ["-j2", "W=1", path]
                rc = step(prefix, argv, timeout=1200, allow_failure=True)
                if rc:
                    state["objects"][prefix] = {"exit": rc}
                    continue
                try:
                    obj = (external if is_module else output) / path
                    require(obj.is_file(), "missing directed object " + prefix)
                    retained = evidence / (prefix + ".o")
                    shutil.copyfile(obj, retained)
                    symbols = subprocess.check_output(["nm", str(obj)], text=True)
                    relocs = subprocess.check_output(["readelf", "-Wr", str(obj)], text=True)
                    (evidence / (prefix + "-symbols.txt")).write_text(symbols)
                    (evidence / (prefix + "-relocations.txt")).write_text(relocs)
                    state["objects"][prefix] = {"exit": 0, "image": helper.image(retained), "layouts": {},
                        "private_imports": sorted(x for x in prior.undefined(symbols) if x.startswith(("swapz_", "dm_swapz_"))),
                        "core_definitions": sorted(x for x in CORE if prior.definition_present(symbols, x, "T")),
                        "core_relocations": sorted(x for x in CORE if prior.relocation_present(relocs, x))}
                    state["objects"][prefix]["layouts"] = layouts(obj, {"swapz_mm_trial_scope", "swapz_ordinary_origin"})
                    if mode == "off":
                        require(not re.search(r"swapz_ordinary_facts_|dm_swapz_ordinary_|swapz_mm_ordinary_scope_snapshot|swapz_ordinary_bio_reject", symbols + relocs),
                                "guard-off ordinary symbol leak " + label)
                    if label in ("zswap", "controller"):
                        name = "swapz_mm_trial_scope_publish" if label == "zswap" else "swapz_trial_controller_begin_registered"
                        code = subprocess.check_output(["objdump", "-dr", "--disassemble=" + name, str(obj)], text=True)
                        (evidence / (prefix + "-admission.txt")).write_text(code)
                        require(re.search(r"\$0x(?:fffffff3|fffffffffffffff3),\s*%[er]ax", code), "negative EACCES " + prefix)
                    require(not (output / "vmlinux").exists() and not (output / "Module.symvers").exists() and
                            not (external / "dm-swapz.ko").exists(), "forbidden full-link output")
                except Exception as error:
                    failure(prefix + "-object-evidence", str(error).splitlines()[0])
                    state["objects"].setdefault(prefix, {"exit": 0})["evidence_error"] = str(error).splitlines()[0][:500]
        for name, metadata in state["linux_stage"].items():
            pin(linux / name, metadata["blob"])
        for name, metadata in state["module_stage"].items():
            pin(module / name, metadata["blob"])
        exports = {}
        for name in state["linux_stage"]:
            if name.endswith((".c", ".h", ".inc")):
                for symbol in re.findall(r"EXPORT_SYMBOL_GPL\(\s*(\w+)\s*\)", (linux / name).read_text()):
                    exports.setdefault(symbol, []).append(name)
        require(not (COLD & exports.keys()), "cold API export")
        require(all(len(exports.get(x, [])) == 1 for x in PRODUCERS), "R120 staging producer exports")
        imports = set(state["objects"].get("on-target", {}).get("private_imports", []))
        state["missing_guarded_gpl_sources"] = sorted(x for x in imports if len(exports.get(x, [])) != 1)
        state["core_export_sources"] = {x: exports.get(x, []) for x in sorted(CORE)}
        state["core_definition_owners"] = {name: [key for key, item in state["objects"].items() if name in item.get("core_definitions", [])] for name in sorted(CORE)}
        for mode in ("off", "on"):
            for name in ("swapz_mm_trial_scope", "swapz_ordinary_origin"):
                census = {key: obj["layouts"][name] for key, obj in state["objects"].items()
                          if key.startswith(mode + "-") and name in obj.get("layouts", {})}
                state[mode + "_" + name + "_layouts"] = census
                require(len({json.dumps(x, sort_keys=True) for x in census.values()}) <= 1, "ABI layout drift " + mode + " " + name)
        state["object_success_count"] = sum(x["exit"] == 0 for x in state["objects"].values())
        if state["first_error"] is not None:
            return 1
        require(len(state["objects"]) == 16 and all(x["exit"] == 0 for x in state["objects"].values()), "directed object census")
        require({"on-controller", "on-target", "on-zswap"} <= state["on_swapz_mm_trial_scope_layouts"].keys(),
                "actual cross-TU scope layout unavailable")
        require(CORE <= set(state["objects"]["on-dm"]["core_definitions"]) and
                CORE <= set(state["objects"]["on-target"]["core_relocations"]), "actual core/target object seam")
        state["status"] = "PASS_DIRECTED_OBJECTS_ONLY_LINK_NOT_QUALIFIED"
        return 0
    except Exception as error:
        failure("verifier", str(error).splitlines()[0], state.get("child_exit"))
        print("R125_FIRST_ERROR " + str(state["first_error"]), flush=True)
        return 1
    finally:
        (evidence / "results.json").write_text(json.dumps(state, indent=2, sort_keys=True) + "\n")

if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--preflight":
        paths = tuple(Path(x).resolve() for x in sys.argv[2:])
        require(len(paths) == 10, "preflight argument census")
        preflight(dict(zip(CHECKOUTS, paths[:7])), *paths[7:])
    elif len(sys.argv) == 2 and sys.argv[1] == "--self-test":
        pin_selftest()
        ast.parse(Path(__file__).read_bytes())
    else:
        raise SystemExit(main())
