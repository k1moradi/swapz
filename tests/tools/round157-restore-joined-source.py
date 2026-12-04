#!/usr/bin/env python3
"""Restore exact R156 joined scoped sources; no Git history or network needed."""
import hashlib
import json
from pathlib import Path, PurePosixPath
import stat
import sys
import zipfile

ZIP_SHA = "3f94a82f71df25477eeb08d45f4034d99649ebd3bc8d45570a5d9cbddc99b689"
BASE_SHA = "6f15af5dfb1aef5685ed8d395034577eac35efdfe6051d0422be11c811d190ba"
COMPOSITION_SHA = "4f07631d08ba279576b38f32b88f3d9ea2b0f9d96a427e7baa282ac73585efac"
RECOVERY_SHA = "df0a76c4d6e79c619e55a06dbd3e64d68bca1715a929e4a8b0ff19baa66d1ebe"


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def restore(source, destination):
    require(not destination.exists() and not destination.is_symlink(), "destination must be new")
    require(source.stat().st_size == 1178478 and sha(source.read_bytes()) == ZIP_SHA, "ZIP identity")
    with zipfile.ZipFile(source) as archive:
        members = archive.infolist()
        require(len(members) == 219 and len({m.filename for m in members}) == 219
                and sum(m.file_size for m in members) == 4410659, "ZIP census")
        base = archive.read("joined/manifest.json")
        composition = archive.read("composition.json")
        recovery = archive.read("recovery.json")
        require(sha(base) == BASE_SHA and sha(composition) == COMPOSITION_SHA
                and sha(recovery) == RECOVERY_SHA, "receipt identity")
        index = json.loads(base)
        receipt = json.loads(composition)
        require(receipt["all_merges_clean"] and not receipt["conflicts"]
                and receipt["unique_paths"] == 21 and receipt["missing_agent"] == 4,
                "unexpected composition scope")
        entries = {row["path"]: row for row in index["entries"]}
        require(len(entries) == 130, "base file census")
        for row in receipt["changes"]:
            name = row["domain"] + "/" + row["path"]
            previous = entries.get(name)
            require((previous["blob"] if previous else "0" * 40) == row["before"], "composition preimage")
            member = archive.getinfo("joined/" + name)
            entries[name] = {"path": name, "blob": row["after"], "mode": row["mode"],
                             "sha256": row["sha256"], "bytes": member.file_size}
        require(len(entries) == 142 and sum(row["bytes"] for row in entries.values()) == 3425680,
                "joined file census")
        require({m.filename for m in members if m.filename.startswith("joined/") and not m.is_dir()}
                == {"joined/manifest.json"} | {"joined/" + name for name in entries}, "joined payload census")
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
    index["scope"] = "EXACT_R156_JOINED_SCOPED_SOURCE_NOT_FULL_CHECKOUT"
    index["entries"] = [entries[name] for name in sorted(entries)]
    (destination / "manifest.json").write_text(json.dumps(index, indent=2) + "\n")
    (destination / "composition.json").write_bytes(composition)
    (destination / "recovery.json").write_bytes(recovery)
    print("R156_JOINED_SOURCE_VERIFIED", len(verified), sum(len(x[2]) for x in verified))


if __name__ == "__main__":
    require(len(sys.argv) == 3, "usage: restore ZIP NEW_DIRECTORY")
    restore(Path(sys.argv[1]), Path(sys.argv[2]))
