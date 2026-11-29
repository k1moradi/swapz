#!/usr/bin/env python3
"""One frozen R121 directed object attempt. Never link a kernel/module or execute it."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
FREEZE = "e1a7c019128415bfab8371b5eddac5033c342b84"
TASK = "ff1d998ae36a630e2ab7f5b94e3d25ae8b5a0a58"
R120 = "43da53a6345eab9b3a15b129291bd9d2d20e0ede"
LINUX = "c339f4010dea8b0d754f84ace70cd1b089878ef8"
TREE = "7494ea078a05b0b824c3f263260e45c1f78bcfd3"
GUARDS = ("SWAPZ_ROUND120_ORDINARY_FACTS_TEST", "SWAPZ_ROUND121_ORDINARY_ORIGIN_TEST")
GLUE = "mm/round098-swapz"
CORE = {"dm_swapz_ordinary_origin_snapshot", "dm_swapz_ordinary_map_note"}
PRODUCERS = {"swapz_ordinary_facts_" + name for name in ("active", "mint", "append", "invalidate")}
COLD = {"swapz_ordinary_facts_" + name for name in ("init", "start", "stop", "join", "seal", "export", "lost", "release")}
ORIGIN = "include/linux/swapz_ordinary_origin.h"
TARGET = "ec6f76692f7b5a17d1c4427610b7a1badf799081"
HEADER = "d7e981ea30f4c1e95ad7d8e822d00f060e30e481"
PATCH = "e43f70e1a08c90805af80aa3d6ffdc537cc5489d"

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
    require(blob(path.read_bytes()) == expected, "blob mismatch: " + path.name)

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
    frozen, r111, composition, connected, historical, baseline, linux, old111, old121, scratch, evidence = (
        Path(x).resolve() for x in sys.argv[1:])
    scratch.mkdir()
    evidence.mkdir()
    state = {"round": 122, "agent": 10, "status": "BLOCKED", "source_freeze": FREEZE,
             "task": TASK, "linux": LINUX, "linux_tree": TREE, "AUTH": 0, "phase_a": "BLOCKED",
             "runtime": "NOT_RUN", "native": "NO_GO", "physical": "NO_GO", "experimental": "OFF",
             "full_build_attempts": 0, "full_kernel_link": "NOT_RUN", "modpost": "NOT_RUN",
             "module_link": "NOT_RUN", "first_error": None, "commands": [], "completed_steps": [],
             "objects": {}, "stage": "NOT_RUN", "read_qualification": "FROZEN_R121_REFUSES_UNFLAGGED_READ"}
    def step(label, argv, cwd=None, timeout=900, allow_failure=False):
        log = evidence / (label + ".log")
        print("R122_BEGIN " + label, flush=True)
        with log.open("wb") as stream:
            try:
                rc = subprocess.run(argv, cwd=cwd, stdout=stream, stderr=subprocess.STDOUT, timeout=timeout).returncode
            except subprocess.TimeoutExpired:
                rc = 124
        state["commands"].append({"label": label, "argv": list(map(str, argv)), "exit": rc,
                                  "log": log.name, "sha256": sha(log)})
        if rc:
            lines = log.read_text(errors="replace").splitlines()
            first = next((l.strip() for l in lines if re.search(r"fatal error:|error:|Error [0-9]|FAIL|not found|Permission denied", l)), "exit " + str(rc))
            if state["first_error"] is None:
                state["first_error"] = {"step": label, "exit": rc, "first": first[:500]}
            print("R122_FAIL " + label + " exit=" + str(rc) + " " + first[:500], flush=True)
            if not allow_failure:
                raise RuntimeError(label + " exit " + str(rc))
        else:
            state["completed_steps"].append(label)
            print("R122_PASS " + label, flush=True)
        return rc

    def apply(label, patch, args=()):
        step(label, ["git", "apply", "--index", "--unidiff-zero", "--whitespace=error",
                     *args, str(patch)], linux)

    def manifest(root, entries, helper):
        return {name: helper.image(root / name) for name in sorted(entries)}

    try:
        require(git(ROOT, "rev-parse", "HEAD^").decode().strip() == TASK, "immutable task parent")
        state["tested_commit"] = git(ROOT, "rev-parse", "HEAD").decode().strip()
        require(git(frozen, "rev-parse", "HEAD", "HEAD^{tree}", "HEAD:src/kernel").decode().splitlines() ==
                [FREEZE, "31102903b577bd2a47da6027e24b3fdb090d3c66", "6f3bf0ae10f3d45bf6def0d2bda4a165ac8252f3"], "frozen R121 identity")
        require(git(linux, "rev-parse", "HEAD", "HEAD^{tree}").decode().splitlines() == [LINUX, TREE] and
                len(git(linux, "ls-files", "-z").split(b"\0")) - 1 == 97310 and
                not git(linux, "status", "--porcelain"), "Linux identity/census")
        for key in ("KBUILD_MODPOST_WARN", "KBUILD_EXTRA_SYMBOLS"):
            require(not os.environ.get(key), "forbidden environment " + key)
        prior_path = r111 / "tests/tools/round111-connected-composed-verify.py"
        pin(prior_path, "fef867e688b2c8342f4447cc908bd3c13ec34f16")
        spec = importlib.util.spec_from_file_location("r111", prior_path)
        prior = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(prior)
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
                    "guard-off core source " + name)
        state["guard_off_core_source"] = "PASS_8_EXACT"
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
        # Staging-only canonical forwarding; the frozen module header is retained as evidence.
        forward = b"/* SPDX-License-Identifier: GPL-2.0-only */\n#include <linux/swapz_ordinary_origin.h>\n"
        (module / header.name).write_bytes(forward)
        shutil.copyfile(header, evidence / "module-origin-header-before.h")
        (evidence / "module-origin-header-after.h").write_bytes(forward)
        state["canonical_header_adaptation"] = {"before": HEADER, "after": blob(forward), "canonical": core[ORIGIN]["post"]}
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
        (evidence / "r122-connected-source.diff").write_bytes(git(linux, "diff", "--cached", "--binary"))
        shutil.copyfile(patch, evidence / "r121-core.patch")
        state["stage"] = "PASS_EXACT_FROZEN_R121_COMPOSITION"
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
                obj = (external if is_module else output) / path
                require(obj.is_file(), "missing directed object " + prefix)
                retained = evidence / (prefix + ".o")
                shutil.copyfile(obj, retained)
                symbols = subprocess.check_output(["nm", str(obj)], text=True)
                relocs = subprocess.check_output(["readelf", "-Wr", str(obj)], text=True)
                (evidence / (prefix + "-symbols.txt")).write_text(symbols)
                (evidence / (prefix + "-relocations.txt")).write_text(relocs)
                types = layouts(obj, {"swapz_mm_trial_scope", "swapz_ordinary_origin"})
                state["objects"][prefix] = {"exit": 0, "image": helper.image(retained), "layouts": types,
                    "private_imports": sorted(x for x in prior.undefined(symbols) if x.startswith(("swapz_", "dm_swapz_"))),
                    "core_definitions": sorted(x for x in CORE if prior.definition_present(symbols, x, "T")),
                    "core_relocations": sorted(x for x in CORE if prior.relocation_present(relocs, x))}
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
        for mode in ("off", "on"):
            for name in ("swapz_mm_trial_scope", "swapz_ordinary_origin"):
                census = {key: obj["layouts"][name] for key, obj in state["objects"].items()
                          if key.startswith(mode + "-") and name in obj.get("layouts", {})}
                state[mode + "_" + name + "_layouts"] = census
                require(len({json.dumps(x, sort_keys=True) for x in census.values()}) <= 1, "ABI layout drift " + mode + " " + name)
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
        if state["first_error"] is None:
            state["first_error"] = {"step": "verifier", "first": str(error).splitlines()[0][:500]}
        print("R122_FIRST_ERROR " + str(state["first_error"]), flush=True)
        return 1
    finally:
        (evidence / "results.json").write_text(json.dumps(state, indent=2, sort_keys=True) + "\n")

if __name__ == "__main__":
    raise SystemExit(main())
