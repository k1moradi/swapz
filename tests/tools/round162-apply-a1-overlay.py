#!/usr/bin/env python3
"""Verify the R161 manifest and install the single guarded A1 prototype correction."""
import hashlib
import json
from pathlib import Path
import sys


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def blob(data):
    return hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()


def apply(root):
    manifest_path = root / "manifest.json"
    manifest_bytes = manifest_path.read_bytes()
    require(sha(manifest_bytes) == "2c5ca232f6da390a015859a0f2cd1767becc60d2d1ca2179b86f07b43e29ce68", "R161 baseline manifest")
    manifest = json.loads(manifest_bytes)
    relative = "linux/mm/swapfile.c"
    target = root / relative
    data = target.read_bytes()
    require(blob(data) == "a2f78c2ad7b5cf3e58db8f620b82b66ac8ac7ddd" and sha(data) == "dfef85f700a917f8fc1e36911cb5ab071438998eeb65aa12fcd28b954be696a9", "prototype preimage")
    old = b"#include <linux/zswap.h>\n"
    new = old + b"#if defined(SWAPZ_COOPERATIVE_OWNER_TEST) && defined(SWAPZ_ROUND161_SERVICE_TEST)\n#include <linux/zswap_cooperative.h>\n#endif\n"
    require(data.count(old) == 1, "header anchor")
    fixed = data.replace(old, new)
    require(blob(fixed) == "5fa8c806953f3e6b323c3ce04fbbd0e36debac88" and sha(fixed) == "7c00e4a14374205853b062360845845addb70a6f78fa14012fecc2ad94edc226", "prototype postimage")
    rows = [row for row in manifest["entries"] if row["path"] == relative]
    require(len(rows) == 1 and rows[0]["blob"] == blob(data) and rows[0]["sha256"] == sha(data), "manifest preimage")
    rows[0].update(blob=blob(fixed), sha256=sha(fixed), bytes=len(fixed))
    manifest["scope"] = "R161_JOINED_SOURCE_WITH_A1_NATIVE_PROTOTYPE_FIX_NOT_RUNTIME_QUALIFIED"
    updated = (json.dumps(manifest, indent=2) + "\n").encode()
    require(sha(updated) == "9b5b75683a2418c8eb7558714d9db77876c2f67e07fd24e269e0bb5b08832383", "updated manifest identity")
    # Verify every other source before making the one permitted correction.
    for row in manifest["entries"]:
        path = root / row["path"]
        actual = fixed if row["path"] == relative else path.read_bytes()
        require(path.is_file() and not path.is_symlink() and len(actual) == row["bytes"] and sha(actual) == row["sha256"] and blob(actual) == row["blob"], "source identity " + row["path"])
    target.write_bytes(fixed)
    manifest_path.write_bytes(updated)
    print("R161_A1_OVERLAY_VERIFIED", len(manifest["entries"]), sum(row["bytes"] for row in manifest["entries"]), sha(updated))


if __name__ == "__main__":
    require(len(sys.argv) == 2, "usage: ROOT")
    apply(Path(sys.argv[1]).resolve())
