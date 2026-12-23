#!/usr/bin/env python3
"""One owned-RAM-capable staged kernel build; never boot, load or access devices."""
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
import zipfile
import time
import io
import zlib

ROOT = Path(__file__).resolve().parents[2]
FREEZE = "3f09c7fc3a43e34461ea178b513168d1487dfdf6"
TASK = "92ceed78a1b42f99992461cd865e25f4a768ca48"
# Share exact historical pure helpers instead of cloning their implementations.
# Verify the imported bytes before executing any helper code.
HISTORICAL_HELPER = Path(__file__).with_name("round128-runtime-capable-build-verify.py")
HISTORICAL_HELPER_BLOB = "19f89c12c4b472a5645672e0d51bb538e4ef9de5"
raw_helper = HISTORICAL_HELPER.read_bytes()
if HISTORICAL_HELPER.is_symlink() or hashlib.sha1(b"blob " + str(len(raw_helper)).encode() + b"\0" + raw_helper).hexdigest() != HISTORICAL_HELPER_BLOB:
    raise RuntimeError("wrong R128 helper identity")
historical_spec = importlib.util.spec_from_file_location("round128_exact_helpers", HISTORICAL_HELPER)
historical_helper = importlib.util.module_from_spec(historical_spec)
historical_spec.loader.exec_module(historical_helper)
R121 = historical_helper.R121
R120 = historical_helper.R120
LINUX = historical_helper.LINUX
TREE = historical_helper.TREE
GUARDS = historical_helper.GUARDS
GLUE = historical_helper.GLUE
CORE = historical_helper.CORE
PRODUCERS = historical_helper.PRODUCERS
COLD = historical_helper.COLD
ORIGIN = historical_helper.ORIGIN
TARGET = historical_helper.TARGET
HEADER = historical_helper.HEADER
PATCH = historical_helper.PATCH
PATCH_R122 = historical_helper.PATCH_R122
HELPERS = historical_helper.HELPERS
CONSUMER = historical_helper.CONSUMER
TARGET_TEST = historical_helper.TARGET_TEST
CORE_TEST = historical_helper.CORE_TEST
ARTIFACT_PINS = historical_helper.ARTIFACT_PINS
R125_SOURCE = historical_helper.R125_SOURCE
R125_ZIP = historical_helper.R125_ZIP
R125_MANIFEST = historical_helper.R125_MANIFEST
R125_DIFF = historical_helper.R125_DIFF
LIFETIME = historical_helper.LIFETIME
GUARD_OFF_PATHS = historical_helper.GUARD_OFF_PATHS
RETAINED = historical_helper.RETAINED
NEW_OBJECTS = historical_helper.NEW_OBJECTS
LINK_GUARD = historical_helper.LINK_GUARD
LINK_PATCH = historical_helper.LINK_PATCH
LINK_DM = historical_helper.LINK_DM
R126_SOURCE = historical_helper.R126_SOURCE
R126_ZIP = historical_helper.R126_ZIP
R126_MANIFEST = historical_helper.R126_MANIFEST
R126_DIFF = historical_helper.R126_DIFF
CONFIG_SHA = historical_helper.CONFIG_SHA
R127_SOURCE = historical_helper.R127_SOURCE
R127_ZIP = historical_helper.R127_ZIP
R127_MANIFEST = historical_helper.R127_MANIFEST
R127_DIFF = historical_helper.R127_DIFF
VM_OPTIONS = historical_helper.VM_OPTIONS
RETAIN_OPTIONS = historical_helper.RETAIN_OPTIONS
require = historical_helper.require
sha = historical_helper.sha
blob = historical_helper.blob
git = historical_helper.git
pin = historical_helper.pin
pin_selftest = historical_helper.pin_selftest
strip_guard = historical_helper.strip_guard
layouts = historical_helper.layouts
verify_r125 = historical_helper.verify_r125
verify_r126 = historical_helper.verify_r126
elf_export_records = historical_helper.elf_export_records
read_symvers = historical_helper.read_symvers
verify_r127 = historical_helper.verify_r127
config_values = historical_helper.config_values
check_bzimage = historical_helper.check_bzimage

CHECKOUTS = dict(historical_helper.CHECKOUTS, frozen=FREEZE)
TEST_PINS = dict(historical_helper.TEST_PINS)
TEST_PINS.update({
    "tests/tools/round128-runtime-capable-build-verify.py": HISTORICAL_HELPER_BLOB,
    "src/kernel/zswap-import-codec.h": "5620e090815943407e863fd8888e390f1cd00c2f",
    "src/kernel/zswap-original-decode.c": "df73cfe682d01a52cec98e9ef7ac5c429c700926",
    "src/kernel/zswap-reclaim-credits.h": "91ab3243c0877ff492d84887d673aaa239f14326",
    "tests/tools/qualify-primary-lifecycle-nullblk.sh": "b2e5053a2c14294579f88ec4b04c1274d7bfaabb",
    "tests/tools/nullblk-identity.sh": "822a5a281bcd3ae0560c561559f5e35992214ffc",
    "tests/tools/owned-ram-resources.py": "977bde3db50c0e29b0988715adeb712cdcf24f01",
    "tests/runtime/native/zswap-origin-loaded-evidence-contract.py": "cf06b885bbca3107d84ffca81cb6e3e8542cb95d",
    "tests/runtime/native/zswap-origin-owned-ram-qualification.py": "5e0111062a6f0c04ac519216f62edcd16e9b8cc6",
})
DORMANT_EXCLUDED = (*historical_helper.DORMANT_EXCLUDED, "zswap-original-decode.c", "zswap-reclaim-credits.h")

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
    print("R129_PREFLIGHT_PASS exact helpers/artifacts/AST/dependencies/config", flush=True)


R128_SOURCE = "d4393ca0c90e2c4e1df0a489becb3780eab827b2"
R128_ZIP = "eaa6a8269de19f7dd7c567a7ac68add207de411dec02da9628c417241892ec78"
R128_MANIFEST = "e3e2b64b09b231ae26061ae4ce1e88fbf0813f7e4c8e35d8bd868d561281e617"
R128_CONFIG = "cac47b4eddbe116e5ace2465d7388e707413c73458f6caa85dee852b2fef51c0"

# Modular null_blk permits later explicit no-default-device selection.
# No module is loaded in this verifier. Built-in configfs avoids a second
# prerequisite module; UNIX and inotify support the existing udev path.
OWNED_OPTIONS = {
    "BLK_DEV_NULL_BLK": ("m", "owned RAM backing capability, modular"),
    "CONFIGFS_FS": ("y", "configuration ownership interface"),
    "DMIID": ("y", "x86 DMI identity interface"),
    "NET": ("y", "udev netlink event transport"),
    "UNIX": ("y", "udev local IPC dependency"),
    "INOTIFY_USER": ("y", "udev userspace notification dependency"),
}
READINESS_REQUIRED = {
    "BLK_DEV_NULL_BLK": ("y", "m"), "CONFIGFS_FS": ("y", "m"),
    **{name: ("y",) for name in (
        "DMI", "DMIID", "EFI_PARTITION", "BLK_DEV_DM", "MODULES",
        "MODULE_UNLOAD", "BLK_DEV_INITRD", "RD_GZIP", "BINFMT_ELF",
        "BINFMT_SCRIPT", "PROC_FS", "SYSFS", "DEVTMPFS", "TMPFS",
        "SHMEM", "SWAP", "ZSWAP", "CGROUPS", "MEMCG", "PSI", "NET")},
}
READINESS_OFF = ("ZSWAP_DEFAULT_ON", "ZSWAP_SHRINKER_DEFAULT_ON",
                 "MODULE_FORCE_LOAD", "MODULE_FORCE_UNLOAD",
                 "MODULE_ALLOW_MISSING_NAMESPACE_IMPORTS")

def readiness(values):
    checks = {name: {"actual": values.get(name), "accepted": accepted,
                     "pass": values.get(name) in accepted}
              for name, accepted in READINESS_REQUIRED.items()}
    checks.update({name: {"actual": values.get(name), "accepted": ("n", None),
                          "pass": values.get(name, "n") == "n"} for name in READINESS_OFF})
    require(len(checks) == 28, "readiness census")
    return {"checks": checks, "passed": sum(check["pass"] for check in checks.values()),
            "runtime_admission": "BLOCKED", "AUTH": 0, "runtime_executed": False}

def owned_config(before, after):
    for name in VM_OPTIONS:
        require(before.get(name) == after.get(name) == "y", "prior VM capability changed: " + name)
    for name, value in RETAIN_OPTIONS.items():
        require(before.get(name, "n") == after.get(name, "n") == value,
                "prior invariant changed: " + name)
    for name, (value, _) in OWNED_OPTIONS.items():
        require(after.get(name) == value, "owned RAM configuration unresolved: " + name)
    require(after.get("INITRAMFS_SOURCE", '""') == '""', "unexpected embedded initramfs")
    require(readiness(before)["passed"] == 24 and readiness(after)["passed"] == 28,
            "owned RAM readiness transition")
    delta = [{"symbol": name, "before": before.get(name), "after": after.get(name),
              "reason": OWNED_OPTIONS.get(name, (None, "Kconfig dependency/default closure"))[1]}
             for name in sorted(before.keys() | after.keys()) if before.get(name) != after.get(name)]
    require(delta, "not a distinct owned RAM configuration")
    return delta

def verify_r128(archive):
    require(archive.stat().st_size == 56984042 and sha(archive) == R128_ZIP, "R128 archive digest")
    with zipfile.ZipFile(archive) as zipped:
        names = zipped.namelist()
        require(len(names) == 209 and len(set(names)) == len(names) and zipped.testzip() is None,
                "R128 ZIP census/CRC")
        def member(name):
            return zipped.read("r128-evidence/" + name)
        raw, diff, config = member("results.json"), member("r128-connected-source.diff"), member("effective.config")
        require(hashlib.sha256(raw).hexdigest() == R128_MANIFEST and
                hashlib.sha256(diff).hexdigest() == R127_DIFF and
                hashlib.sha256(config).hexdigest() == R128_CONFIG, "R128 manifest/diff/config")
        result = json.loads(raw)
        require(result["tested_commit"] == R128_SOURCE and result["AUTH"] == 0 and
                result["status"] == "PASS_EXPANDED_CONFIG_BZIMAGE_LINK_MODPOST_ONLY_NO_RUNTIME" and
                result["first_error"] is None and result["full_build_attempts"] == 1 and
                all(result[key] == "PASS" for key in ("full_kernel_link", "module_link", "modpost")) and
                result["eacces"] == "PASS_BOTH_ACTUAL" and
                result["config"]["effective_sha256"] == R128_CONFIG and
                result["embedded_provenance"]["clean"] == 0 and
                len(result["linux_stage"]) == 37 and len(result["module_stage"]) == 59 and
                len(result["module_imports"]) == 132 and not result["unresolved_module_imports"],
                "R128 terminal manifest")
        images = {"vmlinux": result["kernel_images"]["vmlinux"],
                  "kernel-Module.symvers": result["kernel_images"]["Module.symvers"],
                  "bzImage": result["kernel_images"]["bzImage"]}
        images.update({filename: result["objects"][label]["image"] for filename, label in
                       (("dm-swapz.ko", "module"), ("dm-swapz.o", "composite"),
                        ("dm-target.o", "target"), ("dm.o", "dm"))})
        for name, image in images.items():
            data = member(name)
            require(len(data) == image["bytes"] and blob(data) == image["blob"] and
                    hashlib.sha256(data).hexdigest() == image["sha256"], "R128 historical image " + name)
        require(len(result["commands"]) == 55, "R128 command census")
        for command in result["commands"]:
            require(command["exit"] == 0 and hashlib.sha256(member(command["log"])).hexdigest() == command["sha256"],
                    "R128 historical command " + command["label"])
    print("R129_R128_RECEIPT verified ZIP/CRC/manifest/diff/config/7 images/55 logs", flush=True)
    return result, diff, config

def payload_identity(image, retained):
    from elftools.elf.elffile import ELFFile
    require(len(image) >= 0x250 and image[0x1fe:0x200] == b"\x55\xaa" and
            image[0x202:0x206] == b"HdrS", "boot payload header")
    require(int.from_bytes(image[0x206:0x208], "little") >= 0x20c and
            int.from_bytes(image[0x236:0x238], "little") & 1, "boot payload architecture")
    setup = ((image[0x1f1] or 4) + 1) * 512
    start = setup + int.from_bytes(image[0x248:0x24c], "little")
    length = int.from_bytes(image[0x24c:0x250], "little")
    require(length > 0 and start <= len(image) and length <= len(image) - start, "boot payload bounds")
    compressed = image[start:start + length]
    require(compressed[:2] == b"\x1f\x8b", "unexpected payload compression")
    decoder = zlib.decompressobj(31)
    decoded = decoder.decompress(compressed, 256 * 1024**2 + 1)
    require(len(decoded) <= 256 * 1024**2 and decoder.eof and not decoder.unused_data and
            not decoder.unconsumed_tail, "bounded complete gzip payload")
    left, right = (ELFFile(io.BytesIO(data)) for data in (decoded, retained))
    require(all(elf.elfclass == 64 and elf.little_endian and elf["e_machine"] == "EM_X86_64" and
                elf["e_type"] == "ET_EXEC" for elf in (left, right)) and
            left["e_entry"] == right["e_entry"], "payload ELF identity")
    load = [[segment for segment in elf.iter_segments() if segment["p_type"] == "PT_LOAD"]
            for elf in (left, right)]
    require(load[0] and len(load[0]) == len(load[1]), "payload load segment census")
    fields = ("p_flags", "p_vaddr", "p_paddr", "p_filesz", "p_memsz", "p_align")
    segments = []
    for first, second in zip(*load):
        require(all(first[key] == second[key] for key in fields) and
                first["p_filesz"] <= first["p_memsz"] and
                len(first.data()) == first["p_filesz"] and first.data() == second.data(),
                "payload load segment mismatch")
        segments.append({**{key: first[key] for key in fields},
                         "sha256": hashlib.sha256(first.data()).hexdigest()})
    return {"entry": hex(left["e_entry"]), "compressed_bytes": length,
            "compressed_sha256": hashlib.sha256(compressed).hexdigest(),
            "decoded_bytes": len(decoded), "decoded_sha256": hashlib.sha256(decoded).hexdigest(),
            "segments": segments, "executed": False}

def build_id(log):
    identifiers = re.findall(r"Build ID: ([0-9a-f]{40})\b", log.read_text())
    require(len(identifiers) == 1, "missing or ambiguous GNU build ID")
    return identifiers[0]

def main():
    os.umask(0o077)
    frozen, r121, r111, composition, connected, historical, baseline, linux, old111, old121, transport, r125_zip, r126_zip, r127_zip, r128_zip, scratch, evidence = (
        Path(x).resolve() for x in sys.argv[1:])
    roots = dict(zip(CHECKOUTS, (frozen, r121, r111, composition, connected, historical, baseline)))
    scratch.mkdir()
    evidence.mkdir()
    state = {"round": 129, "agent": 10, "status": "BLOCKED", "source_freeze": FREEZE,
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
        print("R129_FAIL " + label + " " + first[:500], flush=True)

    def step(label, argv, cwd=None, timeout=900, allow_failure=False):
        log = evidence / (label + ".log")
        print("R129_BEGIN " + label, flush=True)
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
            print("R129_PASS " + label, flush=True)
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
                [FREEZE, "f6c1b4cd5e26af6c175909c683745a6a687e9922", "bdcac204ae1eaec0f1bf6f324965a2cce68fc4d9"], "frozen R122 identity")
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
        # Recover genuine R120 guard-off reference bytes, then restore the exact
        # independently qualified R125 staged source. No historical build runs.
        apply("r120-reference-check", r120diff, ("--check",))
        apply("r120-reference-apply", r120diff)
        require(manifest(linux, old["linux_stage"], helper) == old["linux_stage"], "R120 reference identity")
        guard_reference = {name: (linux / name).read_bytes() for name in GUARD_OFF_PATHS}
        apply("r120-reference-reverse-check", r120diff, ("--reverse", "--check"))
        apply("r120-reference-reverse", r120diff, ("--reverse",))
        require(not git(linux, "status", "--porcelain"), "R120 reverse clean")
        config = artifact / "effective.config"
        require(helper.image(config) == old["config"], "prior effective config hash")
        receipt, baseline_diff = verify_r125(r125_zip, config)
        state["historical_r125"] = {"source": R125_SOURCE, "run": 46252577224,
            "job": 141313958364, "artifact": 15306896692, "zip_sha256": R125_ZIP,
            "manifest_sha256": R125_MANIFEST, "diff_sha256": R125_DIFF,
            "object_count": 16, "new_compile": False, "controller_eacces": "PASS_HISTORICAL"}
        diff_path = scratch / "r125-baseline.diff"
        diff_path.write_bytes(baseline_diff)
        for label, args, applied in (
            ("check", ("--check",), False), ("apply", (), True),
            ("reverse-check", ("--reverse", "--check"), True),
            ("reverse", ("--reverse",), False), ("reapply", (), True),
        ):
            apply("r125-baseline-" + label, diff_path, args)
            if applied:
                require(manifest(linux, receipt["linux_stage"], helper) == receipt["linux_stage"], "R125 Linux postimages " + label)
                require(set(git(linux, "diff", "--cached", "--name-only").decode().splitlines()) == set(receipt["linux_stage"]), "R125 Linux census")
            else:
                require(not git(linux, "status", "--porcelain"), "R125 clean preimage " + label)
        require(hashlib.sha256(git(linux, "diff", "--cached", "--binary")).hexdigest() == R125_DIFF,
                "R125 reproduced staged diff")
        for name, pins in LIFETIME.items():
            pin(linux / name, pins[0])
        lifetime_test = frozen / "tests/runtime/native/round126-original-bio-lifetime-test.py"
        lifetime = frozen / "tests/tools/round126-original-bio-lifetime.patch"
        pin(lifetime, "00c6b7c91f24461243383c6f1c5a339aa3d50428")
        for label, args, side in (
            ("check", ("--check",), 0), ("apply", (), 1),
            ("reverse-check", ("--reverse", "--check"), 1),
            ("reverse", ("--reverse",), 0), ("reapply", (), 1),
        ):
            apply("lifetime-" + label, lifetime, args)
            for name, pins in LIFETIME.items():
                pin(linux / name, pins[side])
            for name, metadata in receipt["linux_stage"].items():
                if name not in LIFETIME:
                    pin(linux / name, metadata["blob"])
        state["lifetime_postimages"] = {name: pins[1] for name, pins in LIFETIME.items()}
        directive = b"#ifdef SWAPZ_ROUND121_ORDINARY_ORIGIN_TEST"
        for name, original in guard_reference.items():
            require(strip_guard((linux / name).read_bytes(), directive) == original, "composed guard-off " + name)
        state["guard_off_composed"] = {"count": 8, "paths": list(GUARD_OFF_PATHS)}
        shutil.copyfile(lifetime, evidence / "r126-lifetime.patch")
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
        state["canonical_header"] = {"module": HEADER, "linux": LIFETIME[ORIGIN][1],
                                     "staging_adaptation": False}
        shutil.copyfile(header, evidence / "module-origin-header.h")
        step("staged-diff-check", ["git", "diff", "--cached", "--check"], linux)
        require(not git(linux, "diff", "--name-only") and not git(linux, "ls-files", "--others", "--exclude-standard"), "unstaged Linux source")
        names = set(git(linux, "diff", "--cached", "--name-only").decode().splitlines())
        require(names == set(receipt["linux_stage"]), "candidate staged path census")
        state["linux_stage"] = manifest(linux, names, helper)
        state["module_stage"] = {x.name: helper.image(x) for x in sorted(module.iterdir())}
        require(state["module_stage"] == receipt["module_stage"], "exact historical 59 module source postimages")
        for name, image in receipt["linux_stage"].items():
            if name not in LIFETIME:
                require(state["linux_stage"][name] == image, "unchanged Linux stage " + name)
        accepted126, diff126 = verify_r126(r126_zip, config)
        require(git(linux, "diff", "--cached", "--binary") == diff126 and
                state["linux_stage"] == accepted126["linux_stage"] and
                state["module_stage"] == accepted126["module_stage"], "exact R126 composed source census")
        state["historical_r126"] = {"source": R126_SOURCE, "run": 46264912429, "job": 141352632393,
            "artifact": 15311676273, "zip_sha256": R126_ZIP, "manifest_sha256": R126_MANIFEST,
            "diff_sha256": R126_DIFF, "new_compile": False, "host_baseline": 45, "host_candidate": 51,
            "guard_off_objects": 4, "guard_on_objects": 4, "unchanged_receipts": 8}
        export_patch = frozen / "tests/tools/round126-ordinary-link-exports.patch"
        pin(export_patch, LINK_PATCH)
        dm_path = linux / "drivers/md/dm.c"
        original_dm = dm_path.read_bytes()
        for label, args, expected in (
            ("check", ("--check",), LIFETIME["drivers/md/dm.c"][1]),
            ("apply", (), LINK_DM), ("reverse-check", ("--reverse", "--check"), LINK_DM),
            ("reverse", ("--reverse",), LIFETIME["drivers/md/dm.c"][1]),
            ("reapply", (), LINK_DM),
        ):
            apply("export-" + label, export_patch, args)
            pin(dm_path, expected)
        inserted = (b"#ifdef SWAPZ_ROUND126_ORDINARY_LINK_TEST\n"
                    b"/* Compile/link qualification only; the original-owner checks stay above. */\n"
                    b"EXPORT_SYMBOL_GPL(dm_swapz_ordinary_origin_snapshot);\n"
                    b"EXPORT_SYMBOL_GPL(dm_swapz_ordinary_map_note);\n#endif\n\n")
        require(dm_path.read_bytes().count(inserted) == 1 and
                dm_path.read_bytes().replace(inserted, b"", 1) == original_dm,
                "independent link guard byte equivalence")
        require(strip_guard(dm_path.read_bytes(), b"#ifdef SWAPZ_ROUND121_ORDINARY_ORIGIN_TEST") ==
                guard_reference["drivers/md/dm.c"], "composed DM guard-off bytes")
        for name, metadata in accepted126["linux_stage"].items():
            pin(linux / name, LINK_DM if name == "drivers/md/dm.c" else metadata["blob"])
        state["linux_stage"] = manifest(linux, names, helper)
        state["export_overlay"] = {"blob": LINK_PATCH, "post": LINK_DM,
            "guard": LINK_GUARD, "new_exports": sorted(CORE), "guard_off_source": "PASS_EXACT"}
        step("export-staged-diff-check", ["git", "diff", "--cached", "--check"], linux)
        require(not git(linux, "diff", "--name-only") and not git(linux, "ls-files", "--others", "--exclude-standard"),
                "unstaged Linux source after export overlay")
        candidate_diff = git(linux, "diff", "--cached", "--binary")
        historical127, diff127 = verify_r127(r127_zip, config)
        require(candidate_diff == diff127 and state["linux_stage"] == historical127["linux_stage"] and
                state["module_stage"] == historical127["module_stage"], "exact R127 historical source stage")
        state["historical_r127"] = {"source": R127_SOURCE, "run": 46273232564, "job": 141378615279,
            "artifact": 15315023191, "zip_sha256": R127_ZIP, "manifest_sha256": R127_MANIFEST,
            "diff_sha256": R127_DIFF, "config_sha256": CONFIG_SHA, "new_compile": False}
        historical128, diff128, expanded_config = verify_r128(r128_zip)
        require(candidate_diff == diff128 and state["linux_stage"] == historical128["linux_stage"] and
                state["module_stage"] == historical128["module_stage"], "exact R128 historical source stage")
        state["historical_r128"] = {"source": R128_SOURCE, "run": 46281806391, "job": 141405457371,
            "artifact": 15318458103, "zip_sha256": R128_ZIP, "manifest_sha256": R128_MANIFEST,
            "diff_sha256": R127_DIFF, "config_sha256": R128_CONFIG, "new_compile": False}
        state["excluded_dormant_sources"] = {}
        for filename in DORMANT_EXCLUDED:
            current = TEST_PINS["src/kernel/" + filename]
            staged = state["module_stage"].get(filename, {}).get("blob")
            require(staged != current, "unexpected current source staging " + filename)
            state["excluded_dormant_sources"][filename] = {"frozen_blob": current,
                "staged_blob": staged, "reason": "preserve exact R128 linked source; not current-source qualification"}
        (evidence / "r129-connected-source.diff").write_bytes(candidate_diff)
        state["candidate_diff_sha256"] = hashlib.sha256(candidate_diff).hexdigest()
        shutil.copyfile(export_patch, evidence / "r129-link-exports.patch")
        state["stage"] = "PASS_EXACT_R128_HISTORICAL_STAGE"
        state["compiler"] = subprocess.check_output(["gcc", "--version"], text=True).splitlines()[0]
        state["linker"] = subprocess.check_output(["ld", "--version"], text=True).splitlines()[0]
        require(state["compiler"] == historical128["compiler"] and state["linker"] == historical128["linker"],
                "toolchain drift from R128")
        for key in ("KBUILD_MODPOST_WARN", "KBUILD_EXTRA_SYMBOLS", "KBUILD_MODPOST_NOFINAL", "KBUILD_MODPOST_NOERROR", "KBUILD_MODPOST_FLAGS", "KBUILD_EXTMOD"):
            require(not os.environ.get(key), "forbidden build environment " + key)
        for tool in ("make", "gcc", "ld", "nm", "readelf", "objdump", "objcopy", "modinfo", "ar", "pahole"):
            # BTF is disabled in the exact config; pahole is not needed.
            if tool != "pahole":
                require(shutil.which(tool), "missing link tool " + tool)
        free = shutil.disk_usage(scratch).free
        jobs = max(1, min(4, len(os.sched_getaffinity(0))))
        state["resources"] = {"free_bytes": free, "min_free_bytes": 12 * 1024**3,
            "jobs": jobs, "kernel_timeout_seconds": 3600, "module_timeout_seconds": 900,
            "workflow_timeout_minutes": 90, "monotonic_start": time.monotonic()}
        require(free >= state["resources"]["min_free_bytes"], "insufficient disk for genuine kernel build")
        print("R129_RESOURCES " + json.dumps(state["resources"], sort_keys=True), flush=True)
        output = scratch / "kernel-output"
        output.mkdir()
        (output / ".config").write_bytes(expanded_config)
        flags = re.sub(r"-I\S+/mm/round098-swapz", "-I" + str(linux / GLUE), historical128["on_flags"])
        # The exact staged inputs are not a clean product checkout. Keep the
        # historical qualification anchor and explicitly deny clean provenance.
        flags, source_count = re.subn(r'-DSWAPZ_BUILD_SOURCE_SHA=\S+',
            lambda _: '-DSWAPZ_BUILD_SOURCE_SHA=\\"' + R127_SOURCE + '\\"', flags)
        flags, clean_count = re.subn(r'-DSWAPZ_BUILD_SOURCE_CLEAN=\S+', '-DSWAPZ_BUILD_SOURCE_CLEAN=0', flags)
        require(source_count == clean_count == 1, "staged provenance flag census")
        state["embedded_provenance"] = {"source": R127_SOURCE, "clean": 0,
            "meaning": "historical staging qualification anchor, not current product provenance"}
        require(all("-D" + guard in flags for guard in (*GUARDS, LINK_GUARD)) and "-Werror" in flags,
                "exact candidate flags")
        state["on_flags"] = flags
        make = ["make", "-C", str(linux), "O=" + str(output), "ARCH=x86_64", "CC=gcc", "KCFLAGS=" + flags]
        (evidence / "expanded-r128.config").write_bytes(expanded_config)
        config_tool = linux / "scripts/config"
        require(config_tool.is_file(), "missing pinned Kconfig editor")
        step("request-runtime-config", [str(config_tool), "--file", str(output / ".config"),
             *[part for name, (value, _) in OWNED_OPTIONS.items()
               for part in (("--module" if value == "m" else "--enable"), name)]])
        shutil.copyfile(output / ".config", evidence / "requested.config")
        step("link-olddefconfig", make + ["olddefconfig"])
        shutil.copyfile(output / ".config", evidence / "effective.config")
        effective_config_sha = sha(output / ".config")
        before = config_values(evidence / "expanded-r128.config")
        after = config_values(output / ".config")
        state["config"] = {"prior_sha256": R128_CONFIG, "requested_sha256": sha(evidence / "requested.config"),
            "effective_sha256": effective_config_sha, "requested_options": OWNED_OPTIONS,
            "retained_options": RETAIN_OPTIONS, "effective_delta": owned_config(before, after)}
        state["readiness"] = readiness(after)
        require(effective_config_sha != R128_CONFIG, "not a new configuration")
        (evidence / "config-delta.json").write_text(json.dumps(state["config"], indent=2, sort_keys=True) + "\n")
        print("R129_CONFIG_DELTA " + json.dumps({"sha256": effective_config_sha,
              "changed": len(state["config"]["effective_delta"])}), flush=True)
        step("link-kernelrelease", make + ["-s", "kernelrelease"])
        release = (evidence / "link-kernelrelease.log").read_text().strip().splitlines()[-1]
        state["kernelrelease"] = release
        require(re.fullmatch(r"[A-Za-z0-9._+-]+", release), "kernel release output")
        # A first real same-kernel build is authorized. No independent repeat
        # of the previous directed builds, no archived objects in the output.
        require(not (output / "Module.symvers").exists() and not (output / "vmlinux").exists(),
                "unexpected pre-existing kernel link inputs")
        state["full_build_attempts"] = 1
        step("same-kernel-bzimage-vmlinux-modules", make + ["-j" + str(jobs), "bzImage", "vmlinux", "modules"], timeout=3600)
        vmlinux = output / "vmlinux"
        symvers = output / "Module.symvers"
        require(vmlinux.is_file() and symvers.is_file() and symvers.stat().st_size > 0,
                "missing genuine kernel link outputs")
        state["full_kernel_link"] = "PASS"
        bzimage = output / "arch/x86/boot/bzImage"
        require(bzimage.is_file(), "missing genuine bzImage")
        state["boot_header"] = check_bzimage(bzimage)
        boot_bytes, kernel_bytes = bzimage.read_bytes(), vmlinux.read_bytes()
        state["boot_payload_identity"] = payload_identity(boot_bytes, kernel_bytes)
        # Real in-memory corrupted-header and changed-load-byte controls.
        altered = bytearray(boot_bytes)
        altered[0x1fe] ^= 1
        try:
            payload_identity(altered, kernel_bytes)
        except RuntimeError:
            pass
        else:
            raise RuntimeError("bad boot signature accepted")
        altered = bytearray(kernel_bytes)
        altered[24] ^= 1
        try:
            payload_identity(boot_bytes, altered)
        except RuntimeError:
            pass
        else:
            raise RuntimeError("bad retained ELF entry accepted")
        state["boot_payload_negative_controls"] = 2
        del boot_bytes, kernel_bytes, altered
        step("kernel-build-id", ["readelf", "-nW", str(vmlinux)])
        state["kernel_build_id"] = build_id(evidence / "kernel-build-id.log")
        state["kernel_images"] = {name: helper.image(path) for name, path in
            (("vmlinux", vmlinux), ("Module.symvers", symvers), ("bzImage", bzimage))}
        shutil.copyfile(symvers, evidence / "kernel-Module.symvers")
        shutil.copyfile(bzimage, evidence / "bzImage")
        shutil.copyfile(vmlinux, evidence / "vmlinux")
        state["bzimage"] = "PASS_BUILD_ONLY_NOT_BOOTED"
        # Preserve actual ELF metadata, not a synthetic export list.
        step("kernel-elf-header", ["readelf", "-h", str(vmlinux)])
        step("kernel-symbols", ["nm", str(vmlinux)])
        exports = read_symvers(symvers)
        state["kernel_export_count"] = len(exports)
        # Retain the actual modular prerequisite and prove its transitive
        # imports terminate in the same linked kernel; no missing .ko allowed.
        null_modules = list(output.rglob("null_blk.ko"))
        require(len(null_modules) == 1, "missing or ambiguous same-kernel null_blk.ko")
        null_ko = null_modules[0]
        step("nullblk-symbols", ["nm", str(null_ko)])
        step("nullblk-modinfo", ["modinfo", str(null_ko)])
        step("nullblk-vermagic", ["modinfo", "-F", "vermagic", str(null_ko)])
        step("nullblk-depends", ["modinfo", "-F", "depends", str(null_ko)])
        step("nullblk-build-id", ["readelf", "-nW", str(null_ko)])
        null_imports = prior.undefined((evidence / "nullblk-symbols.log").read_text())
        kernel_defs = {line.split()[-1] for line in (evidence / "kernel-symbols.log").read_text().splitlines()
                       if len(line.split()) >= 3 and line.split()[-2] != "U"}
        require(null_imports <= exports.keys() and null_imports <= kernel_defs and
                all(exports[name]["owner"] == "vmlinux" for name in null_imports),
                "null_blk prerequisite imports unresolved or require additional modules")
        require(not (evidence / "nullblk-depends.log").read_text().strip() and
                (evidence / "nullblk-vermagic.log").read_text().split()[0] == release,
                "null_blk dependency/vermagic mismatch")
        require({"configfs_register_subsystem", "configfs_unregister_subsystem"} <= kernel_defs,
                "actual built-in configfs definitions missing")
        require((output / "drivers/firmware/dmi-id.o").is_file(), "missing actual DMI identity object")
        state["owned_prerequisites"] = {
            "null_blk": {"image": helper.image(null_ko), "build_id": build_id(evidence / "nullblk-build-id.log"),
                         "imports": {name: exports[name] for name in sorted(null_imports)},
                         "vermagic": (evidence / "nullblk-vermagic.log").read_text().strip(),
                         "depends": [], "loaded": False},
            "configfs": {"built_in": True, "actual_definitions": ["configfs_register_subsystem",
                                                                 "configfs_unregister_subsystem"]},
            "dmi_id": helper.image(output / "drivers/firmware/dmi-id.o")}
        shutil.copyfile(null_ko, evidence / "null_blk.ko")
        (evidence / "prerequisite-modules.json").write_text(json.dumps(state["owned_prerequisites"],
                                                                       indent=2, sort_keys=True) + "\n")
        state["core_exports"] = {name: exports.get(name) for name in sorted(CORE)}
        for name in CORE:
            require(name in exports and exports[name]["owner"] == "vmlinux" and
                    exports[name]["export"] == "EXPORT_SYMBOL_GPL" and exports[name]["namespace"] == "",
                    "missing or wrong built-in GPL export " + name)
        require(not RETAINED & exports.keys() and not COLD & exports.keys(), "unexpected retained/cold export")
        dm_obj = output / "drivers/md/dm.o"
        require(dm_obj.is_file(), "missing built-in DM object")
        state["actual_dm_export_relocations"] = elf_export_records(dm_obj)
        require(set(state["actual_dm_export_relocations"]) == CORE, "actual DM export relocation census")
        for label, path in (("dm", dm_obj), ("page-io", output / "mm/page_io.o"), ("zswap", output / "mm/zswap.o"),
                            ("controller", output / GLUE / "native-observation-controller.o")):
            require(path.is_file(), "missing real link prerequisite " + label)
            state["objects"][label] = {"image": helper.image(path),
                "layouts": layouts(path, {"swapz_mm_trial_scope", "swapz_ordinary_origin"})}
            step(label + "-symbols", ["nm", str(path)])
            step(label + "-relocations", ["readelf", "-Wr", str(path)])
        for label, symbol, path in (
            ("zswap", "swapz_mm_trial_scope_publish", output / "mm/zswap.o"),
            ("controller", "swapz_trial_controller_begin_registered", output / GLUE / "native-observation-controller.o"),
        ):
            step(label + "-admission", ["objdump", "-dr", "--disassemble=" + symbol, str(path)])
            require(re.search(r"\$0x(?:fffffff3|fffffffffffffff3),\s*%[er]ax",
                              (evidence / (label + "-admission.log")).read_text()), "negative EACCES " + label)
        state["eacces"] = "PASS_BOTH_ACTUAL"
        require(sha(output / ".config") == effective_config_sha, "kernel config changed")
        require(shutil.disk_usage(scratch).free >= 512 * 1024**2, "insufficient remaining module build disk")
        # Same output, compiler, flags and real kernel-generated Module.symvers.
        external = make + ["M=" + str(module)]
        step("external-module-link-modpost", external + ["-j" + str(jobs), "W=1", "modules"], timeout=900)
        ko = module / "dm-swapz.ko"
        composite = module / "dm-swapz.o"
        target_obj = module / "dm-target.o"
        require(all(path.is_file() for path in (ko, composite, target_obj)), "missing actual module ELF")
        state["module_link"] = "PASS"
        state["modpost"] = "PASS"
        for label, path in (("module", ko), ("composite", composite), ("target", target_obj)):
            state["objects"][label] = {"image": helper.image(path)}
            step(label + "-symbols", ["nm", str(path)])
            step(label + "-relocations", ["readelf", "-Wr", str(path)])
            step(label + "-elf-header", ["readelf", "-h", str(path)])
        state["objects"]["target"]["layouts"] = layouts(target_obj, {"swapz_mm_trial_scope", "swapz_ordinary_origin"})
        target_symbols = (evidence / "target-symbols.log").read_text()
        target_relocs = (evidence / "target-relocations.log").read_text()
        require(CORE <= prior.undefined(target_symbols) and
                all(prior.relocation_present(target_relocs, name) for name in CORE), "target external relocation seam")
        module_symbols = (evidence / "module-symbols.log").read_text()
        imports = prior.undefined(module_symbols)
        state["module_imports"] = {name: exports.get(name) for name in sorted(imports)}
        state["unresolved_module_imports"] = sorted(imports - exports.keys())
        require(not state["unresolved_module_imports"], "unresolved actual module imports")
        kernel_definitions = {line.split()[-1] for line in (evidence / "kernel-symbols.log").read_text().splitlines()
                              if len(line.split()) >= 3 and line.split()[-2] != "U"}
        require(imports <= kernel_definitions, "module imports lack actual linked kernel definitions")
        state["actual_kernel_definition_count"] = len(imports)
        require(all(exports[name]["owner"] == "vmlinux" for name in imports),
                "module imports require unretained prerequisite modules")
        require(CORE <= imports, "module lost original core imports")
        # No internal module dependency may masquerade as a kernel import.
        private_target = {name for name in prior.undefined(target_symbols) if name.startswith(("swapz_", "dm_swapz_"))}
        composite_symbols = (evidence / "composite-symbols.log").read_text()
        state["target_private_ownership"] = {
            name: ("kernel_export" if name in imports else "internal_composite")
            for name in sorted(private_target)}
        for name, ownership in state["target_private_ownership"].items():
            if ownership == "internal_composite":
                require(any(prior.definition_present(composite_symbols, name, kind) for kind in ("T", "t", "D", "d", "B", "b", "R", "r", "W")),
                        "missing actual internal composite owner " + name)
        step("module-modinfo", ["modinfo", str(ko)])
        step("module-vermagic", ["modinfo", "-F", "vermagic", str(ko)])
        step("module-license", ["modinfo", "-F", "license", str(ko)])
        require((evidence / "module-vermagic.log").read_text().split()[0] == release, "module kernel release mismatch")
        require((evidence / "module-license.log").read_text().strip() == "GPL", "module GPL license mismatch")
        state["vermagic"] = (evidence / "module-vermagic.log").read_text().strip()
        require(state["vermagic"] == state["owned_prerequisites"]["null_blk"]["vermagic"],
                "same-kernel prerequisite vermagic drift")
        step("module-build-id", ["readelf", "-nW", str(ko)])
        state["module_build_id"] = build_id(evidence / "module-build-id.log")
        step("module-source-anchor", ["modinfo", "-F", "swapz_build_source_sha", str(ko)])
        step("module-source-clean", ["modinfo", "-F", "swapz_build_source_clean", str(ko)])
        require((evidence / "module-source-anchor.log").read_text().strip() == R127_SOURCE and
                (evidence / "module-source-clean.log").read_text().strip() == "0",
                "staged module provenance metadata")
        for name, expected_size in (("swapz_mm_trial_scope", 88), ("swapz_ordinary_origin", 72)):
            census = {label: obj["layouts"][name] for label, obj in state["objects"].items()
                      if name in obj.get("layouts", {})}
            require(len(census) >= 2 and all(x["size"] == expected_size for x in census.values()) and
                    len({json.dumps(x, sort_keys=True) for x in census.values()}) == 1, "actual linked ABI " + name)
            state[name + "_layouts"] = census
        for name, metadata in state["linux_stage"].items():
            pin(linux / name, metadata["blob"])
        for name, metadata in state["module_stage"].items():
            pin(module / name, metadata["blob"])
        require(sha(output / ".config") == effective_config_sha and helper.image(symvers) == state["kernel_images"]["Module.symvers"],
                "kernel identity drift during module build")
        for label, path in (("dm-swapz.ko", ko), ("dm-swapz.o", composite),
                            ("dm-target.o", target_obj), ("dm.o", dm_obj)):
            shutil.copyfile(path, evidence / label)
        require(helper.image(bzimage) == state["kernel_images"]["bzImage"] and
                helper.image(vmlinux) == state["kernel_images"]["vmlinux"], "boot/kernel image drift")
        require(helper.image(null_ko) == state["owned_prerequisites"]["null_blk"]["image"], "null_blk image drift")
        state["status"] = "PASS_OWNED_RAM_CONFIG_BZIMAGE_LINK_MODPOST_ONLY_NO_RUNTIME"
        return 0
    except Exception as error:
        failure("verifier", str(error).splitlines()[0], state.get("child_exit"))
        print("R129_FIRST_ERROR " + str(state["first_error"]), flush=True)
        return 1
    finally:
        (evidence / "results.json").write_text(json.dumps(state, indent=2, sort_keys=True) + "\n")

if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--preflight":
        paths = tuple(Path(x).resolve() for x in sys.argv[2:])
        require(len(paths) == 14, "preflight argument census")
        preflight(dict(zip(CHECKOUTS, paths[:7])), *paths[7:10])
        verify_r125(paths[10], paths[8] / "r121-evidence/effective.config")
        verify_r126(paths[11], paths[8] / "r121-evidence/effective.config")
        verify_r127(paths[12], paths[8] / "r121-evidence/effective.config")
        verify_r128(paths[13])
    elif len(sys.argv) == 2 and sys.argv[1] == "--self-test":
        pin_selftest()
        ast.parse(Path(__file__).read_bytes())
        before = {**dict.fromkeys(VM_OPTIONS, "y"), **RETAIN_OPTIONS,
                  "DMI": "y", "EFI_PARTITION": "y"}
        after = dict(before, **{name: value for name, (value, _) in OWNED_OPTIONS.items()})
        require(owned_config(before, after), "owned RAM configuration control")
        for name in set(VM_OPTIONS) | set(RETAIN_OPTIONS) | set(OWNED_OPTIONS) | set(READINESS_REQUIRED):
            broken = dict(after)
            broken[name] = "n" if after[name] in ("y", "m") else "y"
            try:
                owned_config(before, broken)
            except RuntimeError:
                continue
            raise RuntimeError("config negative control accepted " + name)
        require(readiness(after)["runtime_admission"] == "BLOCKED", "static authority regression")
        print("R129_CONFIG_CONTROLS required/retained symbols fail closed", flush=True)
    else:
        raise SystemExit(main())
