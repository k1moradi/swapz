#!/usr/bin/env python3
"""Install exact R160 postimages in private native build roots only; no loading."""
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
    # identities must remain byte-exact to the independently checked R160 candidate.
    for name, checksum in (
        ("joined/manifest.json", "546c9665cbce62a6d2984da65fb67eb163038368073d966c95252b7cf07424eb"),
        ("composition.json", "b0f1c2d8b938bca210774f8e85f970059a451d4bd4168f557f1a28456d5a9a94"),
        ("recovery.json", "06818dc4fe2cc773f3810b7e08f188be6e42e4d555bed543ef1ae05b17454028"),
    ):
        need(hashlib.sha256((staged / name).read_bytes()).hexdigest() == checksum,
             "R160 pinned source identity " + name)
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
        # R160 has exactly one new Linux test unit, never implicitly link it into ordinary Kbuild.
        if row["domain"] == "linux" and row["before"] == "0" * 40 and target.suffix == ".c":
            need(str(rel) == "block/swapz-census-bio-kunit.c", "unexpected new native unit")
        rows.append((target, candidate, row))
    need(len(seen) == receipt["unique_paths"], "change census")
    for target, candidate, row in rows:
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(candidate, target)
        need(identity(target) == (row["after"], row["mode"], row["sha256"]), "installed identity")
    print("R160_NATIVE_POSTIMAGES_VERIFIED", len(rows))

if __name__ == "__main__":
    need(len(sys.argv) == 4, "usage: STAGE PRODUCT LINUX")
    install(*(Path(arg).resolve() for arg in sys.argv[1:]))
