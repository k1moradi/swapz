#!/usr/bin/env python3
"""Compose R154 guarded sources; preserve exact independent postimages.

Private directories only. No module load, device operation or authorization.
"""
import base64
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location(
    "r153_stage", ROOT / "tests/tools/round153-stage-product.py")
stage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(stage)
require = stage.require
identity = stage.identity
ZERO = stage.ZERO


def run(argv, cwd, data=None, check=True):
    return subprocess.run(argv, cwd=cwd, input=data, check=check, timeout=90)


def patch(root, data, *flags, reverse=False):
    options = ["--reverse"] if reverse else []
    for check in (["--check"], []):
        run(["git", "apply", "--whitespace=error", *flags, *options, *check, "-"],
            root, data)


def rows_linux(data):
    rows = {}
    for part in re.split(rb"(?m)^diff --git ", data)[1:]:
        first = part.splitlines()[0].decode("ascii")
        match = re.fullmatch(r"a/((?:block|drivers|include|mm)/[A-Za-z0-9_./-]+) b/\1", first)
        require(match is not None, "unexpected Linux path")
        path = match[1]
        require(".." not in Path(path).parts and path not in rows, "invalid path")
        header = part.split(b"\n@@", 1)[0].decode("ascii")
        index = re.search(r"(?m)^index ([0-9a-f]{40})\.\.([0-9a-f]{40}) (100644)$", header)
        require(index is not None, "missing full-index Linux identity")
        rows[path] = (index[1], index[2], index[3])
    require(rows, "empty Linux patch")
    return rows


def verify(root, rows, after=False):
    for relative, (before, post, mode) in rows.items():
        expected = post if after else before
        require(identity(root / relative) ==
                (expected, mode if expected != ZERO else None),
                "source identity mismatch: " + relative)


def exact(root, data, rows, *flags):
    verify(root, rows)
    patch(root, data, *flags)
    verify(root, rows, True)
    patch(root, data, *flags, reverse=True)
    verify(root, rows)
    patch(root, data, *flags)
    verify(root, rows, True)


def product(destination, previous, current):
    run([sys.executable, "-B", str(ROOT / "tests/tools/round153-stage-product.py"),
         str(destination), str(previous)], ROOT)
    expected = json.loads((ROOT / "docs/handoff/zswapz/round153/agent1-composition.json").read_text())
    for row in expected["paths"]:
        require(identity(destination / row["path"]) == (row["blob"], row["mode"]),
                "R153 combined identity mismatch: " + row["path"])
    names = ("agent2/product-successor.patch.txt",
             "agent3/evidence/product-successor.patch",
             "agent4/round154-agent4.patch.txt")
    touched = set()
    for name in names:
        data = (current / name).read_bytes()
        rows = stage.patch_rows(data, name)
        require(not touched.intersection(rows), "unexpected overlapping R154 product changes")
        exact(destination, data, rows)
        touched.update(rows)
        print("EXACT_R154_PRODUCT_PASS", name, flush=True)
    (destination / "docs").mkdir(exist_ok=True)
    shutil.copy2(ROOT / "docs/production-acceptance.json",
                 destination / "docs/production-acceptance.json")
    record = {"scope": "R154_GUARDED_PRODUCT_SOURCE_ONLY",
              "paths": [{"path": p, "blob": identity(destination / p)[0],
                         "mode": identity(destination / p)[1]} for p in sorted(touched)]}
    require(len(touched) == 13, "unexpected R154 product path census")
    (destination / "round154-composition.json").write_text(json.dumps(record, indent=2) + "\n")
    print(json.dumps(record, indent=2))


def mm(root, previous, current):
    p = (ROOT / "tests/tools/round152-original-mm-retirement-release.patch").read_bytes()
    require(hashlib.sha1(f"blob {len(p)}\0".encode() + p).hexdigest() ==
            "1eb22d9d315bc1f0ccfa8941b33f098ff5641d76", "R152 MM patch identity")
    exact(root, p, rows_linux(p), "--unidiff-zero")
    p = (previous / "agent3/round153-mm-page-lifetimes.patch.txt").read_bytes()
    # The retained lifetime overlay uses zero-context hunks against exact bytes.
    exact(root, p, rows_linux(p), "--unidiff-zero")
    p = (previous / "agent7/original-scheduler.patch").read_bytes()
    require(identity(root / "mm/zswap.c")[0] == "af8fab6e04d9aed817c2e1be03101a544236bf3b",
            "R153 MM retirement preimage")
    patch(root, p)
    require(identity(root / "mm/zswap.c")[0] == "cbebd46f881186a9955152342475942977b395ec",
            "R153 combined MM scheduler identity")
    p = (current / "agent3/evidence/linux-successor.patch").read_bytes()
    exact(root, p, rows_linux(p))
    print("R154_EXACT_MM_PASS", identity(root / "mm/zswap.c"),
          identity(root / "mm/zsmalloc.c"), flush=True)


def merge_file(current, base, successor, output, label):
    result = subprocess.run(
        ["git", "merge-file", "-p", "--diff3", "-L", "retained-R126",
         "-L", "exact-base", "-L", "R154-successor", str(current),
         str(base), str(successor)], capture_output=True, timeout=90)
    output.write_bytes(result.stdout)
    if result.returncode:
        print("COMPOSITION_BLOCKED", label, result.returncode,
              result.stderr.decode(errors="replace"), flush=True)
        return False
    current.write_bytes(result.stdout)
    print("COMPOSITION_MERGED", label, identity(current)[0], flush=True)
    return True


def lower(linux, previous, current, product_root, r126, evidence):
    # Reconstruct the MM-only candidate without R126; retain exact base and
    # successor for a three-way composition, never apply zero-context offsets
    # to an already modified native file.
    mm_root = evidence / "mm-exact"
    mm_root.mkdir()
    stage.copy_preimages(linux, mm_root, ("mm/zswap.c", "mm/zsmalloc.c"))
    original = evidence / "zswap-original.c"
    shutil.copy2(mm_root / "mm/zswap.c", original)
    mm(mm_root, previous, current)
    require(hashlib.sha256(r126.read_bytes()).hexdigest() ==
            "7966fd99006b55c9536578c53734b0721afed633aa5fdeda2626215c5aa7a1ce", "R126 diff identity")
    patch(linux, r126.read_bytes(), "--index")
    r152 = base64.b64decode((ROOT / "tests/tools/round152-original-ordinary-lower.patch.base64.txt").read_bytes().replace(b"\n", b""), validate=True)
    require(hashlib.sha256(r152).hexdigest() ==
            "5858d6f652051760262235b3970262e5ae98e3116b25a882ea0ab8aca0770150", "R152 lower patch identity")
    # Save the true R126 terminal base before the R152 terminal hunk.
    terminal = "mm/swapz-trial-terminal.inc"
    debt = "include/linux/swapz_trial_debt.h"
    with tempfile.TemporaryDirectory(prefix="r154-terminal-") as name:
        exact_root = Path(name)
        stage.copy_preimages(linux, exact_root, (terminal, debt))
        base_terminal = evidence / "terminal-r126.inc"
        shutil.copy2(exact_root / terminal, base_terminal)
        p = (previous / "agent6/agent6-r126-terminal.patch.txt").read_bytes()
        exact(exact_root, p, rows_linux(p))
        patch(linux, r152, "--index")
        require(identity(linux / terminal)[0] == "9ce8a43321ab4d7391b4b23e292744e0bb08908a",
                "R152 terminal exact identity")
        require(merge_file(linux / terminal, base_terminal, exact_root / terminal,
                           evidence / "terminal-merged.inc", terminal),
                "R153 terminal overlap")
        require(identity(linux / terminal)[0] == "5a08ab6bee8af2962928729faa34de3b02aec4dd",
                "R153 terminal composition identity")
        shutil.copy2(exact_root / debt, linux / debt)
    p = (previous / "agent2/candidate/linux-successor.patch").read_bytes()
    exact(linux, p, rows_linux(p))
    p = (current / "agent2/linux-successor.patch.txt").read_bytes()
    exact(linux, p, rows_linux(p))
    # R126 zswap and newer scheduler touch several common function bodies.
    # Retain conflict output rather than choose one side or compile markers.
    joined = merge_file(linux / "mm/zswap.c", original, mm_root / "mm/zswap.c",
                        evidence / "zswap-merge.c", "mm/zswap.c")
    if not joined:
        run([sys.executable, "-B", str(ROOT / "tests/tools/round154-resolve-zswap.py"),
             str(evidence / "zswap-merge.c"), str(linux / "mm/zswap.c")], ROOT)
        require(identity(linux / "mm/zswap.c")[0] ==
                "88938f562116c87383965cd87e4d697f10b38962", "resolved zswap identity")
        joined = True
        print("EXACT_NINE_CONFLICTS_RESOLVED", flush=True)
    shutil.copy2(mm_root / "mm/zsmalloc.c", linux / "mm/zsmalloc.c")
    builtin = linux / "mm/round098-swapz"
    for filename in ("native-observation-controller.c", "native-ordinary-facts.c",
                     "native-ordinary-facts.h"):
        ok = merge_file(builtin / filename, ROOT / "src/kernel" / filename,
                        product_root / "src/kernel" / filename,
                        evidence / (filename + ".merge"), filename)
        if not ok:
            joined = False
    for filename in ("native-observation-recorder.c", "native-observation-recorder.h"):
        require(not (builtin / filename).exists(), "recorder path already exists")
        shutil.copy2(product_root / "src/kernel" / filename, builtin / filename)
    with (builtin / "Makefile").open("a") as out:
        out.write("\n# Guarded R154 built-in recorder owner; not a module.\nobj-y += native-observation-recorder.o\n")
    result = {"scope": "ORIGINAL_LINUX_SOURCE_COMPOSITION_ONLY",
              "all_merges_clean": joined,
              "paths": [{"path": p, "blob": identity(linux / p)[0]}
                        for p in ("mm/zswap.c", "mm/zsmalloc.c", terminal, debt,
                                  "drivers/md/dm.c", "drivers/md/dm-io.c", "mm/page_io.c",
                                  "mm/round098-swapz/native-observation-controller.c",
                                  "mm/round098-swapz/native-ordinary-facts.c",
                                  "mm/round098-swapz/native-ordinary-facts.h",
                                  "mm/round098-swapz/native-observation-recorder.c")]}
    (evidence / "linux-composition.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    action = sys.argv[1]
    args = [Path(arg).resolve() for arg in sys.argv[2:]]
    if action == "product":
        product(*args)
    elif action == "mm":
        mm(*args)
    elif action == "lower":
        lower(*args)
    else:
        raise SystemExit("unknown composition lane")
