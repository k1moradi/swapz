#!/usr/bin/env python3
"""Compose the reviewed R153 product candidates in a private R152 stage.

Exact individual source identity and independent reverse-order composition
are required. The canonical checkout is never modified. No route is enabled.
"""
import hashlib
import json
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
PATCHES = (
    "agent2/candidate/target-successor.patch",
    "agent3/product.patch.txt",
    "agent4/agent4.patch.txt",
    "agent5/agent5.patch.txt",
    "agent5/gcc-final/allocation-overlay.patch",
    "agent6/agent6-product.patch.txt",
    "agent7/credits.patch",
)
COPIES = (
    ("agent2/candidate/round153-ordinary-export-test.py",
     "tests/runtime/native/round153-ordinary-export-test.py",
     "dfe58f8deb85249d6b19801ba176d86f8a702b8a"),
    ("agent2/candidate/round153-ordinary-export-cases.c",
     "tests/runtime/native/round153-ordinary-export-cases.c",
     "c1cb76f6189212e733ef9b2d4948f07442ad9946"),
    ("agent7/round153-cooperative-owner-test.py.txt",
     "tests/tools/round153-cooperative-owner-test.py",
     "fb645fd838966e2e239de50d0460d1d6214025a7"),
    ("agent7/zswap-cooperative-owner-test.c.txt",
     "tests/tools/zswap-cooperative-owner-test.c",
     "c6e94c73948f9aaa6091214eb7ed86f8abe77a58"),
)
ZERO = "0" * 40


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def identity(path):
    if not path.exists():
        require(not path.is_symlink(), "dangling source symlink")
        return (ZERO, None)
    mode = path.lstat().st_mode
    require(stat.S_ISREG(mode), "source is not a regular file")
    data = path.read_bytes()
    blob = hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()
    return (blob, "100755" if mode & 0o111 else "100644")


def patch_rows(data, name):
    if name == "agent7/credits.patch":
        return {"src/kernel/zswap-reclaim-credits.h": (
            "b0e425393e82827f1fa8ed918b3733096e0caa6c",
            "899054cff90b617b690d3e9a073fe5a6d62d4b9b", "100644")}
    rows = {}
    for part in re.split(rb"(?m)^diff --git ", data)[1:]:
        first = part.splitlines()[0].decode("ascii")
        match = re.fullmatch(r"a/((?:src|tests)/[A-Za-z0-9_./-]+) b/\1", first)
        require(match is not None, "unexpected patch path")
        path = match[1]
        require(".." not in Path(path).parts and path not in rows,
                "invalid or repeated patch path")
        header = part.split(b"\n@@", 1)[0].decode("ascii")
        index = re.search(r"(?m)^index ([0-9a-f]{40})\.\.([0-9a-f]{40})(?: (100[67][45][45]))?$", header)
        require(index is not None, "missing full-index patch identity")
        mode = index[3]
        if mode is None:
            new_mode = re.search(r"(?m)^new file mode (100[67][45][45])$", header)
            require(new_mode is not None and index[1] == ZERO, "unexpected mode")
            mode = new_mode[1]
        require(mode in ("100644", "100755"), "unsupported source mode")
        rows[path] = (index[1], index[2], mode)
    require(rows, "empty patch")
    return rows


def apply(root, patch, reverse=False):
    flags = ["--reverse"] if reverse else []
    for check in (["--check"], []):
        subprocess.run(["git", "apply", *flags, *check, "-"], cwd=root,
                       input=patch, check=True, timeout=90)


def copy_preimages(source, target, paths):
    for relative in paths:
        path = source / relative
        if path.exists():
            destination = target / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, destination)


def verify_patch(source, data, rows):
    with tempfile.TemporaryDirectory(prefix="r153-isolated-") as name:
        target = Path(name)
        copy_preimages(source, target, rows)
        for relative, (before, _, mode) in rows.items():
            require(identity(target / relative) ==
                    (before, mode if before != ZERO else None),
                    "preimage mismatch: " + relative)
        apply(target, data)
        for relative, (_, after, mode) in rows.items():
            require(identity(target / relative) == (after, mode),
                    "postimage mismatch: " + relative)
        apply(target, data, reverse=True)
        for relative, (before, _, mode) in rows.items():
            require(identity(target / relative) ==
                    (before, mode if before != ZERO else None),
                    "reverse mismatch: " + relative)


def main():
    destination, recovered = (Path(arg).resolve() for arg in sys.argv[1:3])
    require(len(sys.argv) == 3, "usage: stage NEW_DIRECTORY VERIFIED_RECOVERY")
    receipts = json.loads((recovered / "recovery.json").read_text())
    require([row["agent"] for row in receipts] == list(range(2, 8)) and
            all(not row["unlisted_files"] for row in receipts),
            "recovery coverage incomplete")
    subprocess.run([sys.executable, "-B",
                    str(ROOT / "tests/tools/round152-stage-guarded-product.py"),
                    str(destination)], check=True, timeout=90)
    patches = []
    touched = set()
    for name in PATCHES:
        data = (recovered / name).read_bytes()
        rows = patch_rows(data, name)
        verify_patch(destination, data, rows)
        patches.append(data)
        touched.update(rows)
        print("isolated exact forward/reverse PASS:", name, flush=True)
    with tempfile.TemporaryDirectory(prefix="r153-order-") as name:
        alternate = Path(name)
        copy_preimages(destination, alternate, touched)
        for patch in patches:
            apply(destination, patch)
        for patch in reversed(patches):
            apply(alternate, patch)
        for relative in sorted(touched):
            require(identity(destination / relative) == identity(alternate / relative),
                    "composition order mismatch: " + relative)
    for source, relative, expected in COPIES:
        path = destination / relative
        require(not path.exists() and not path.is_symlink(), "fixture already exists")
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(recovered / source, path)
        path.chmod(0o644)
        require(identity(path) == (expected, "100644"), "fixture identity mismatch")
        touched.add(relative)
    result = {"scope": "GUARDED_PRODUCT_SOURCE_COMPOSITION_ONLY",
              "paths": [{"path": path, "blob": identity(destination / path)[0],
                         "mode": identity(destination / path)[1]}
                        for path in sorted(touched)]}
    (destination / "round153-composition.json").write_text(
        json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
