#!/usr/bin/env python3
"""Verify and restore exact R159 scoped source; no network or Git required."""
import hashlib
import json
from pathlib import Path, PurePosixPath
import stat
import sys
import zipfile

ZIP_SHA = "28d01646ea658021e197af370e5f1c0a59efdef60e369c5b915765b4ec9a92a4"
MANIFEST_SHA = "8d593b2e9d096bfde792b9fb7536073af04da001c768406b2146eb64b81c6e57"
COMPOSITION_SHA = "8948513d79af56d701675cc90681e66144644e6e425ee2a135a5c96a4d16426a"
RECOVERY_SHA = "26dee53e29a516b28e5479601ebe944aa1e4673bab6f7a7a94cc54d69f22efe2"


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def restore(source, destination):
    require(not destination.exists() and not destination.is_symlink(), "destination must be new")
    require(source.stat().st_size == 1750470 and sha(source.read_bytes()) == ZIP_SHA, "ZIP identity")
    with zipfile.ZipFile(source) as archive:
        members = archive.infolist()
        require(len(members) == 255 and len({m.filename for m in members}) == 255
                and sum(m.file_size for m in members) == 6805956, "ZIP census")
        manifest = archive.read("joined/manifest.json")
        composition = archive.read("composition.json")
        recovery = archive.read("recovery.json")
        require(sha(manifest) == MANIFEST_SHA and sha(composition) == COMPOSITION_SHA
                and sha(recovery) == RECOVERY_SHA, "receipt identity")
        index = json.loads(manifest)
        receipt = json.loads(composition)
        require(receipt["all_merges_clean"] and not receipt["conflicts"]
                and receipt["unique_paths"] == 22 and len(receipt["changes"]) == 24
                and receipt["worker_paths"] == 23, "unexpected composition scope")
        entries = {row["path"]: row for row in index["entries"]}
        require(len(entries) == len(index["entries"]) == 154
                and sum(row["bytes"] for row in entries.values()) == 3705771, "joined file census")
        for row in receipt["changes"]:
            name = row["domain"] + "/" + row["path"]
            require(entries[name]["blob"] == row["after"] and entries[name]["sha256"] == row["sha256"]
                    and entries[name]["mode"] == row["mode"], "composition postimage")
        # Previous receipts are inert, not part of the current source index.
        require({m.filename for m in members if m.filename.startswith("joined/") and not m.is_dir()}
                == {"joined/manifest.json", "joined/composition.json", "joined/recovery.json"}
                   | {"joined/" + name for name in entries}, "joined payload census")
        verified = []
        for name, row in sorted(entries.items()):
            relative = PurePosixPath(name)
            require(not relative.is_absolute() and ".." not in relative.parts and "\\" not in name
                    and relative.as_posix() == name and relative.parts[0] in ("linux", "product", "receipts"),
                    "unsafe source path")
            member = archive.getinfo("joined/" + name)
            require(not member.is_dir() and stat.S_IFMT(member.external_attr >> 16) in (0, stat.S_IFREG),
                    "nonregular source member")
            data = archive.read(member)
            require(row["mode"] in ("100644", "100755") and len(data) == row["bytes"]
                    and sha(data) == row["sha256"] and hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest() == row["blob"],
                    "source identity " + name)
            verified.append((relative, row["mode"], data))
    destination.mkdir(mode=0o700)
    for relative, mode, data in verified:
        target = destination.joinpath(*relative.parts)
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with target.open("xb") as output:
            output.write(data)
        target.chmod(0o755 if mode == "100755" else 0o644)
    (destination / "manifest.json").write_bytes(manifest)
    (destination / "composition.json").write_bytes(composition)
    (destination / "recovery.json").write_bytes(recovery)
    print("R159_JOINED_SOURCE_VERIFIED", len(verified), sum(len(x[2]) for x in verified))


if __name__ == "__main__":
    require(len(sys.argv) == 3, "usage: restore ZIP NEW_DIRECTORY")
    restore(Path(sys.argv[1]), Path(sys.argv[2]))
