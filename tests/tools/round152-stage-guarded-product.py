#!/usr/bin/env python3
"""Stage exact R152 guarded test sources; never modify the source checkout."""
import base64
import json
from pathlib import Path
import shutil
import stat
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ROOT / "docs/handoff/zswapz/round152/agent1-staged-product.json"


def git_blob(data):
    return subprocess.check_output(
        ["git", "hash-object", "--stdin"], input=data, timeout=90
    ).decode("ascii").strip()


def verify(root, rows, key):
    for row in rows:
        path = root / row["path"]
        mode = path.lstat().st_mode
        if not stat.S_ISREG(mode) or ("100755" if mode & 0o111 else "100644") != row["mode"]:
            raise ValueError("R152 source mode mismatch: " + row["path"])
        if git_blob(path.read_bytes()) != row[key]:
            raise ValueError("R152 source identity mismatch: " + row["path"])


def stage(destination):
    record = json.loads(MANIFEST.read_text())
    rows = record["paths"]
    if len(rows) != 6 or len({row["path"] for row in rows}) != 6:
        raise ValueError("R152 guarded path census mismatch")
    if destination.exists() or destination.is_symlink() or destination == ROOT or ROOT in destination.parents:
        raise ValueError("R152 stage must be a new directory outside the source checkout")
    verify(ROOT, rows, "preimage")
    stored = (ROOT / record["patch"]).read_bytes()
    if git_blob(stored) != record["patch_blob"]:
        raise ValueError("R152 encoded patch identity mismatch")
    patch = base64.b64decode(stored.replace(b"\n", b""), validate=True)
    if git_blob(patch) != record["decoded_patch_blob"]:
        raise ValueError("R152 decoded patch identity mismatch")
    destination.mkdir(mode=0o700, parents=False)
    for name in ("src", "tests"):
        shutil.copytree(ROOT / name, destination / name, symlinks=True,
                        ignore=shutil.ignore_patterns("__pycache__", "*.o", "*.ko"))
    verify(destination, rows, "preimage")
    # git apply without an index operates only on the private source stage.
    for flags in (["--check"], []):
        subprocess.run(["git", "apply", *flags, "-"], cwd=destination,
                       input=patch, check=True, timeout=90)
    verify(destination, rows, "staged_postimage")
    verify(ROOT, rows, "preimage")
    print("R152_GUARDED_STAGE_PASS six exact postimages; source checkout unchanged")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: round152-stage-guarded-product.py NEW_DIRECTORY")
    stage(Path(sys.argv[1]).absolute())
