#!/usr/bin/env python3
"""Verify frozen R153 handoffs and recover inert source for A1 review.

No member is executed; no production files are modified. Rootless only.
"""
import base64
import hashlib
import io
import json
import pathlib
import re
import sys
import tarfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
HANDOFF = ROOT / "docs/handoff/zswapz/round153"
MAX_MEMBER_BYTES = 16 * 1024 * 1024
MAX_TOTAL_BYTES = 64 * 1024 * 1024
MAX_MEMBERS = 1024


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def git_blob(data):
    return hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()


def safe_path(name):
    path = pathlib.PurePosixPath(name)
    require(not path.is_absolute() and ".." not in path.parts
            and not any("\\" in part for part in path.parts),
            "unsafe archive path")
    return path


def recover(entry, output):
    agent = entry["agent"]
    folder = HANDOFF / f"agent{agent}"
    encoded = bytearray()
    for part in entry["parts"]:
        name = part["name"]
        require(safe_path(name).name == name, "invalid part filename")
        data = (folder / name).read_bytes()
        require(len(data) == part["size"] and git_blob(data) == part["blob"],
                f"agent{agent}: encoded part identity mismatch")
        encoded.extend(re.sub(rb"\s+", b"", data))
    raw = base64.b64decode(encoded, validate=True)
    require(digest(raw) == entry["archive_sha256"],
            f"agent{agent}: decoded archive mismatch")
    destination = output / f"agent{agent}"
    destination.mkdir(mode=0o700)
    members = {}
    total = 0
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:xz") as archive:
        for index, member in enumerate(archive):
            require(index < MAX_MEMBERS, "too many archive members")
            name = safe_path(member.name)
            if member.isdir():
                continue
            require(member.isfile() and name.parts and name not in members
                    and 0 <= member.size <= MAX_MEMBER_BYTES,
                    "invalid or duplicate archive member")
            total += member.size
            require(total <= MAX_TOTAL_BYTES, "archive size limit")
            source = archive.extractfile(member)
            require(source is not None, "missing archive payload")
            with source:
                data = source.read(member.size + 1)
            require(len(data) == member.size, "archive member length mismatch")
            members[name] = data
    manifests = [name for name in members
                 if name.name in ("SHA256SUMS", "SHA256SUMS.txt")]
    require(manifests, f"agent{agent}: no inner checksum manifest")
    checked = set()
    for manifest in manifests:
        for line in members[manifest].decode("utf-8").splitlines():
            if not line.strip():
                continue
            match = re.fullmatch(r"([0-9a-f]{64}) [ *](.+)", line)
            require(match is not None, "malformed internal checksum")
            name = manifest.parent / safe_path(match[2])
            require(name in members and digest(members[name]) == match[1],
                    f"agent{agent}: inner checksum mismatch: {name}")
            checked.add(name)
    require(checked, "empty archive manifest coverage")
    for name, data in members.items():
        path = destination.joinpath(*name.parts)
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with path.open("xb") as target:
            target.write(data)
        path.chmod(0o600)
    return {"agent": agent, "archive_sha256": digest(raw),
            "parts": len(entry["parts"]), "files": len(members),
            "manifest_verified_files": len(checked),
            "unlisted_files": sorted(str(n) for n in members
                                     if n not in checked and n not in manifests)}


def main():
    output = pathlib.Path(sys.argv[1])
    output.mkdir(mode=0o700)
    entries = json.loads((HANDOFF / "agent1-handoff-index.json").read_text())["agents"]
    require([entry["agent"] for entry in entries] == list(range(2, 8)),
            "unexpected agent census")
    receipts = [recover(entry, output) for entry in entries]
    (output / "recovery.json").write_text(json.dumps(receipts, indent=2) + "\n")
    print(json.dumps(receipts, indent=2))


if __name__ == "__main__":
    main()
