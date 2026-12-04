#!/usr/bin/env python3
"""Restore the frozen small R155 scoped worker projection without Git/DNS."""
import hashlib
import json
from pathlib import Path, PurePosixPath
import stat
import sys
import zipfile

ZIP_SHA = "fd10e20745ca3b5dba586fe83a592e3d9c4c6ea3d1278f982ad48c867ef8a764"
MANIFEST_SHA = "6f15af5dfb1aef5685ed8d395034577eac35efdfe6051d0422be11c811d190ba"


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def restore(source, destination):
    require(not destination.exists() and not destination.is_symlink(),
            "destination must be new")
    require(source.stat().st_size <= 2 * 1024 * 1024, "unexpected ZIP size")
    require(sha(source.read_bytes()) == ZIP_SHA, "ZIP identity")
    with zipfile.ZipFile(source) as archive:
        members = archive.infolist()
        require(len(members) == 131 and
                len({member.filename for member in members}) == 131,
                "unexpected ZIP member census")
        require(sum(member.file_size for member in members) <= 4 * 1024 * 1024,
                "ZIP expanded size limit")
        manifest = archive.read("manifest.json")
        require(sha(manifest) == MANIFEST_SHA, "manifest identity")
        index = json.loads(manifest)
        require(index["scope"] == "EXACT_SCOPED_SOURCE_PROJECTION_NOT_FULL_CHECKOUT",
                "unexpected scope")
        entries = index["entries"]
        require(len(entries) == 130 and sum(row["bytes"] for row in entries) == 3350731,
                "source census")
        require(set(archive.namelist()) == {"manifest.json"} |
                {row["path"] for row in entries}, "unexpected ZIP payload")
        verified = []
        for row in entries:
            relative = PurePosixPath(row["path"])
            require(not relative.is_absolute() and ".." not in relative.parts
                    and "\\" not in row["path"] and relative.as_posix() == row["path"]
                    and relative.parts[0] in ("linux", "product", "receipts"),
                    "unsafe source path")
            member = archive.getinfo(row["path"])
            require(not member.is_dir() and
                    stat.S_IFMT(member.external_attr >> 16) in (0, stat.S_IFREG),
                    "nonregular member")
            require(row["mode"] in ("100644", "100755"), "unsupported source mode")
            data = archive.read(member)
            require(len(data) == row["bytes"] and sha(data) == row["sha256"]
                    and hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest() ==
                    row["blob"], "source identity " + row["path"])
            verified.append((relative, row["mode"], data))
    destination.mkdir(mode=0o700)
    for relative, mode, data in verified:
        path = destination.joinpath(*relative.parts)
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with path.open("xb") as target:
            target.write(data)
        path.chmod(0o755 if mode == "100755" else 0o644)
    (destination / "manifest.json").write_bytes(manifest)
    print("R155_SCOPED_SOURCE_VERIFIED", len(verified), sum(len(x[2]) for x in verified))


if __name__ == "__main__":
    require(len(sys.argv) == 3, "usage: restore ZIP NEW_DIRECTORY")
    restore(Path(sys.argv[1]), Path(sys.argv[2]))
