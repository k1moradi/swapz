#!/usr/bin/env python3
"""Install exact R161 postimages in private native build roots only; no loading."""
import hashlib
import json
from pathlib import Path, PurePosixPath
import shutil
import sys

def need(ok, reason):
    if not ok:
        raise ValueError(reason)

def identity(path):
    if not path.exists():
        return "0" * 40, None, None
    need(path.is_file() and not path.is_symlink(), "not regular " + str(path))
    data = path.read_bytes()
    return hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest(), "100755" if path.stat().st_mode & 0o111 else "100644", hashlib.sha256(data).hexdigest()

def install(staged, product, linux):
    # The native stage may be re-uploaded in a new ZIP, but its source
    # identities must remain byte-exact to the independently checked R161 candidate.
    for name, checksum in (
        ("joined/manifest.json", "2c5ca232f6da390a015859a0f2cd1767becc60d2d1ca2179b86f07b43e29ce68"),
        ("composition.json", "14192e52be0228ae310b85c0724c45cc177cdbe5ff5653fe3205494862da8eec"),
        ("recovery.json", "f0c2c77ff93e93d6e1b257109ec12ff3c1d01c333e275a4d0593f344b5f6fd31"),
    ):
        need(hashlib.sha256((staged / name).read_bytes()).hexdigest() == checksum,
             "R161 pinned source identity " + name)
    receipt = json.loads((staged / "composition.json").read_text())
    need(receipt["all_merges_clean"] and not receipt["conflicts"], "unresolved composition")
    roots = {"linux": linux, "product": product}
    seen = set()
    rows = []
    for row in receipt["changes"]:
        rel = PurePosixPath(row["path"])
        need(not rel.is_absolute() and ".." not in rel.parts and rel.as_posix() == row["path"], "unsafe path")
        key = (row["domain"], str(rel))
        need(key not in seen and row["domain"] in roots, "path identity")
        seen.add(key)
        target = roots[row["domain"]] / rel
        candidate = staged / "joined" / row["domain"] / rel
        need(identity(target)[0] == row["before"], "original preimage " + str(target))
        need(identity(candidate) == (row["after"], row["mode"], row["sha256"]), "postimage " + str(candidate))
        # R161 introduces no new Linux C units; the pre-existing KUnit object is opt-in.
        need(not (row["domain"] == "linux" and row["before"] == "0" * 40), "unexpected new Linux unit")
        rows.append((target, candidate, row))
    need(len(seen) == receipt["unique_paths"], "change census")
    for target, candidate, row in rows:
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(candidate, target)
        need(identity(target) == (row["after"], row["mode"], row["sha256"]), "installed identity")
    print("R161_NATIVE_POSTIMAGES_VERIFIED", len(rows))

if __name__ == "__main__":
    need(len(sys.argv) == 4, "usage: STAGE PRODUCT LINUX")
    install(*(Path(arg).resolve() for arg in sys.argv[1:]))
