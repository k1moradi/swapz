#!/usr/bin/env python3
"""Frozen R120 composition and one changed-source connected link; never execute kernel code."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
FREEZE = "43da53a6345eab9b3a15b129291bd9d2d20e0ede"
TREE = "d44f6d929300c2e4029d86f39e1015bdccb12e0f"
TASK = "a89ad1b75785ae9fbd3c38483b3a90bfb91e044c"
R111 = "4345f21b1da720e6c8d685c7b232bfcebe635d50"
LINUX = "c339f4010dea8b0d754f84ace70cd1b089878ef8"
LINUX_TREE = "7494ea078a05b0b824c3f263260e45c1f78bcfd3"
GUARD = "SWAPZ_ROUND120_ORDINARY_FACTS_TEST"
PRODUCERS = {"swapz_ordinary_facts_active", "swapz_ordinary_facts_mint",
             "swapz_ordinary_facts_append", "swapz_ordinary_facts_invalidate"}
COLD = {"swapz_ordinary_facts_" + name for name in
        ("init", "start", "stop", "join", "seal", "export", "lost", "release")}
MM = {"mm/zswap.c": ("9e1efceae44c384370d0aa3e25748d127a5cd4ad",
                     "942161e3ddfc0214162835952126224c443c6a35"),
      "mm/swapz-trial-terminal.inc": ("697f3c9fc51738fedabc58cefc4eee6fddc8358c",
                                      "387312bc04cadc88e3aaba1326a1638b6bd62fe9")}
TARGET = {"src/kernel/dm-target.c": ("5ecc477dc6c795d89e2a67ad2f6424a94d314b2d",
                                     "a65289d6a049bba34dd8bd9d79b4f213f5ca725a")}
RECORDER = {"native-ordinary-facts.c": "e11728d441a6cb87b9ac7a7ef65467c595753041",
            "native-ordinary-facts.h": "345e22a9df7ca1146aa253c34137784043833d9a"}


def require(condition, reason):
    if not condition:
        raise RuntimeError(reason)


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def main():
    os.umask(0o077)
    frozen, r111, composition, connected, historical, baseline, linux, archive, scratch, evidence = (
        Path(x).resolve() for x in sys.argv[1:])
    evidence.mkdir(mode=0o700)
    scratch.mkdir(mode=0o700)
    state = {"round": 121, "agent": 10, "source_freeze": FREEZE, "source_tree": TREE,
             "task": TASK, "linux": LINUX, "linux_tree": LINUX_TREE, "AUTH": 0,
             "phase_a": "BLOCKED", "runtime": "NOT_RUN", "actual_physical_io": False,
             "handoff": "OFF", "forced_raw": "OFF", "import": "OFF",
             "target_semantics": "ARCHIVED_PARTIAL_COMPILE_ONLY_NOT_ORIGINAL_ACK",
             "status": "FAIL", "stage": "NOT_RUN", "full_build_attempts": 0,
             "full_kernel_link": "NOT_RUN", "modpost": "NOT_RUN", "module_link": "NOT_RUN",
             "completed_steps": [], "artifacts": {}, "first_error": None}
    try:
        import importlib.util
        path = frozen / "tests/tools/round111-connected-composed-verify.py"
        data = path.read_bytes()
        require(hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest() ==
                "fef867e688b2c8342f4447cc908bd3c13ec34f16", "R111 verifier pin")
        spec = importlib.util.spec_from_file_location("r111", path)
        prior = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(prior)
        git, pin = prior.git, prior.pin
        prior.symbol_census_selftest()
        state["tested_commit"] = git(ROOT, "rev-parse", "HEAD").decode().strip()
        state["parent"] = git(ROOT, "rev-parse", "HEAD^").decode().strip()
        require(state["parent"] == TASK, "task parent")
        require(git(frozen, "rev-parse", "HEAD").decode().strip() == FREEZE and
                git(frozen, "rev-parse", "HEAD^{tree}").decode().strip() == TREE and
                git(frozen, "rev-parse", "HEAD:src/kernel").decode().strip() ==
                "8b1933053ca4e06b88feef8267aa14f182ba56fa", "frozen R120 identity")
        require(not git(frozen, "status", "--porcelain", "--untracked-files=all"), "dirty R120")
        require(git(linux, "rev-parse", "HEAD^{tree}").decode().strip() == LINUX_TREE and
                len(git(linux, "ls-files", "-z").split(b"\0")) - 1 == 97310, "Linux tree/census")
        for key in ("KBUILD_MODPOST_WARN", "KBUILD_EXTRA_SYMBOLS"):
            require(not os.environ.get(key), "forbidden build environment " + key)
        diff = archive / "r111-connected-source.diff"
        manifest = archive / "results.json"
        require(sha(diff) == "eb83b239cee6e378a7d00f2998f9a7e4bb78371cdaf70f637611b6481ddfe50d",
                "R111 actual diff digest")
        require(sha(manifest) == "9d36b1702eaa3465cfc97137a4bc74c004ffa1dd2c4029ff834fb619c36f4a0c",
                "R111 actual manifest digest")
        accepted = json.loads(manifest.read_text())
        require(accepted["source_freeze"] == R111 and accepted["modpost"] == "PASS_GENUINE",
                "R111 actual manifest identity")
        git(linux, "apply", "--check", "--index", "--unidiff-zero", "--whitespace=error", str(diff))
        module = scratch / "module"
        helper = prior.stage(state, evidence, r111, composition, connected, historical,
                             baseline, linux, module)
        require(state["linux_stage"] == accepted["linux_stage"] and
                state["module_stage"] == accepted["module_stage"], "R111 exact stage manifest mismatch")
        state["r111_stage_verified"] = True
        state["stage"] = "R111_EXACT_ONLY"

        def overlay(root, patch, images, label):
            for name, (before, after) in images.items():
                pin(root / name, before)
            for suffix, options, side in (("check", ["--check"], 0), ("apply", [], 1),
                                          ("reverse-check", ["--reverse", "--check"], 1),
                                          ("reverse", ["--reverse"], 0), ("reapply", [], 1)):
                helper.step(state, evidence, label + "-" + suffix,
                            ["git", "apply", "--index", "--unidiff-zero", "--whitespace=error",
                             *options, str(patch)], root)
                for name, hashes in images.items():
                    pin(root / name, hashes[side])

        mm_patch = frozen / "tests/tools/round120-original-mm-ordinary-facts.patch"
        target_patch = frozen / "docs/handoff/zswapz/round120/agent3-candidate/round120-target-ordinary-facts.patch"
        pin(mm_patch, "34954cf8a98e43b1ed7e86368f7c8d3c92a66226")
        pin(target_patch, "44187b51dcc0ffe3a9984284ac47f558db45a981")
        overlay(linux, mm_patch, MM, "r120-mm")
        pin(module / "dm-target.c", TARGET["src/kernel/dm-target.c"][0])
        overlay(frozen, target_patch, TARGET, "r120-target")
        shutil.copyfile(frozen / "src/kernel/dm-target.c", module / "dm-target.c")
        pin(module / "dm-target.c", TARGET["src/kernel/dm-target.c"][1])
        git(frozen, "apply", "--reverse", "--index", "--unidiff-zero", "--whitespace=error", str(target_patch))
        require(not git(frozen, "status", "--porcelain", "--untracked-files=all"), "frozen target scratch not restored")
        glue = linux / helper.GLUE_DIR
        for name, expected in RECORDER.items():
            src = frozen / "src/kernel" / name
            pin(src, expected)
            shutil.copyfile(src, glue / name)
            pin(glue / name, expected)
        shutil.copyfile(glue / "native-ordinary-facts.h", module / "native-ordinary-facts.h")
        recorder = glue / "native-ordinary-facts.c"
        require("EXPORT_SYMBOL" not in recorder.read_text(), "recorder unexpected existing export")
        # Only the four actual hot producer APIs are needed by the archived module.
        # Cold ownership is not exported, and the original C bytes remain an exact prefix.
        with recorder.open("a") as stream:
            stream.write("\n#ifdef " + GUARD + "\n#include <linux/export.h>\n" +
                         "".join("EXPORT_SYMBOL_GPL(" + name + ");\n" for name in sorted(PRODUCERS)) +
                         "#endif\n")
        makefile = glue / "Makefile"
        original = makefile.read_text()
        require(original.count(R111) == 1, "R111 recorder metadata anchor")
        makefile.write_text(original.replace(R111, FREEZE, 1) +
                            "ifneq ($(filter -D" + GUARD + ",$(KCFLAGS)),)\n"
                            "obj-y += native-ordinary-facts.o\nendif\n")
        git(linux, "add", "--", helper.GLUE_DIR)
        git(linux, "diff", "--cached", "--check")
        require(not git(linux, "diff", "--name-only") and
                not git(linux, "ls-files", "--others", "--exclude-standard"), "unstaged source")
        paths = set(git(linux, "diff", "--cached", "--name-only").decode().splitlines())
        require(paths == set(accepted["linux_stage"]) | {helper.GLUE_DIR + "/" + n for n in RECORDER},
                "R120 Linux source census")
        require({p.name for p in module.iterdir()} == set(accepted["module_stage"]) |
                {"native-ordinary-facts.h"}, "R120 module source census")
        for name, metadata in accepted["linux_stage"].items():
            if name not in MM and name != helper.GLUE_DIR + "/Makefile":
                pin(linux / name, metadata["blob"])
        for name, metadata in accepted["module_stage"].items():
            if name != "dm-target.c":
                pin(module / name, metadata["blob"])
        state["linux_stage"] = {name: helper.image(linux / name) for name in sorted(paths)}
        state["module_stage"] = {p.name: helper.image(p) for p in sorted(module.iterdir())}
        (evidence / "r121-connected-source.diff").write_bytes(git(linux, "diff", "--cached", "--binary"))
        (evidence / "r120-target.patch").write_bytes(target_patch.read_bytes())
        state["stage"] = "PASS_R120_EXACT_COMPOSITION"
        state["recorder_export_allowlist"] = sorted(PRODUCERS)
        helper.step(state, evidence, "recorder-host-regression",
                    [sys.executable, "-B", str(frozen / "tests/runtime/native/native-ordinary-facts-test.py"), "-v"],
                    frozen, timeout=240)

        # Use the previously accepted genuine link verifier with the new source
        # pin and explicit R120 producer census. Its link attempt follows the
        # directed gate, never the other way around.
        prior.FREEZE = FREEZE
        prior.REQUIRED_IMPORTS = prior.REQUIRED_IMPORTS | PRODUCERS
        prior.PRIVATE_ONLY = prior.PRIVATE_ONLY | COLD
        helper.MODULE_GUARDS += " -D" + GUARD
        original_step = helper.step
        output = scratch / "output"
        off_output = scratch / "off-output"
        off_module = scratch / "off-module"
        shutil.copytree(module, off_module)

        def directed_step(current, destination, name, argv, cwd=None, timeout=60):
            original_step(current, destination, name, argv, cwd, timeout)
            if name != "modules-prepare":
                return
            base = argv[:-1]
            off = [("O=" + str(off_output)) if x.startswith("O=") else
                   x.replace(" -D" + GUARD, "") if x.startswith("KCFLAGS=") else x for x in base]
            off_output.mkdir()
            shutil.copyfile(output / ".config", off_output / ".config")
            original_step(state, evidence, "guard-off-olddefconfig", off + ["olddefconfig"], timeout=120)
            require((off_output / ".config").read_bytes() == (output / ".config").read_bytes(),
                    "guard-off config drift")
            original_step(state, evidence, "guard-off-prepare", off + ["modules_prepare"], timeout=900)
            targets = ["mm/zswap.o", "drivers/md/dm.o", helper.GLUE_DIR + "/native-ordinary-facts.o"]
            for mode, build, out, external in (("off", off, off_output, off_module),
                                                ("on", base, output, module)):
                original_step(state, evidence, mode + "-directed-kernel", build + ["-j2", "W=1", *targets],
                              timeout=1200)
                original_step(state, evidence, mode + "-directed-target",
                              build + ["M=" + str(external), "-j2", "W=1", "dm-target.o"], timeout=1200)
                for label, obj in (("zswap", out / "mm/zswap.o"), ("dm", out / "drivers/md/dm.o"),
                                   ("recorder", out / targets[2]), ("target", external / "dm-target.o")):
                    symbols = prior.text_command(evidence, mode + "-" + label + "-symbols", ["nm", str(obj)])
                    relocs = prior.text_command(evidence, mode + "-" + label + "-relocations",
                                                ["readelf", "-Wr", str(obj)])
                    if mode == "off":
                        require("swapz_ordinary_facts_" not in symbols and "swapz_ordinary_facts_" not in relocs,
                                "guard-off ordinary symbols " + label)
                    elif label == "recorder":
                        require(all(prior.definition_present(symbols, n, "T") for n in PRODUCERS | COLD),
                                "real recorder definitions")
                    elif label in ("zswap", "target"):
                        require(PRODUCERS <= prior.undefined(symbols) and
                                all(prior.relocation_present(relocs, n) for n in PRODUCERS),
                                "actual producer relocations " + label)
                    destination = evidence / (mode + "-" + label + ".o")
                    shutil.copyfile(obj, destination)
                    state["artifacts"][destination.name] = helper.image(destination)
            state["directed"] = "PASS_GUARD_ON_OFF_W1"
            require(not (output / "vmlinux").exists(), "unexpected prior full build")

        helper.step = directed_step
        prior.build(helper, state, evidence, linux, output, module)
        require(state["full_build_attempts"] == 1 and state["modpost"] == "PASS_GENUINE", "actual link")
        rows = state["private_export_rows"]
        require(all(rows[n][2:4] == ["vmlinux", "EXPORT_SYMBOL_GPL"] for n in PRODUCERS),
                "producer export census")
        symvers = (output / "Module.symvers").read_text()
        require(not any(line.split()[1] in COLD for line in symvers.splitlines() if len(line.split()) >= 4),
                "cold export")
        for name in ("mm", "controller"):
            code = (evidence / (name + "-admission-disassembly.txt")).read_text()
            require(re.search(r"\$0x(?:fffffff3|fffffffffffffff3),\s*%[er]ax", code),
                    "negative EACCES machine code " + name)
        state["status"] = "PASS_CONNECTED_COMPILE_LINK_ONLY"
        print("R121_CONNECTED_COMPILE_LINK_ONLY AUTH0 ARCHIVED_TARGET_NOT_ORIGINAL_ACK", flush=True)
        return 0
    except Exception as error:
        state["first_error"] = str(error).splitlines()[0][:500]
        print("R121_FIRST_ERROR " + state["first_error"], file=sys.stderr, flush=True)
        return 1
    finally:
        (evidence / "results.json").write_text(json.dumps(state, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    raise SystemExit(main())
