#!/usr/bin/env python3
"""Verify R161 handoffs and compose guarded source in a private projection."""
import base64
import gzip
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile

ROOT = Path(__file__).resolve().parents[2]
HANDOFF = ROOT / "docs/handoff/zswapz/round161"
PIN = "cadddbcb7958ccc9220dd190819e115822b0712b"
spec = importlib.util.spec_from_file_location("r160", ROOT / "tests/tools/round160-compose.py")
prior = importlib.util.module_from_spec(spec)
spec.loader.exec_module(prior)
require, identity, digest, ZERO = prior.require, prior.identity, prior.digest, prior.ZERO
COUNTS = {2: 2, 3: 2, 4: 6, 5: 4, 6: 3, 7: 6, 8: 7, 9: 3, 10: 1}


def transport(entry):
    result = {}
    folder = f"docs/handoff/zswapz/round161/agent{entry['agent']}/"
    for row in entry["files"]:
        name = str(prior.previous.prior.safe(row["name"]))
        require(Path(name).name == name, "transport filename")
        blob = subprocess.check_output(["git", "rev-parse", PIN + ":" + folder + name], cwd=ROOT, text=True, timeout=30).strip()
        require(blob == row["blob"], "pinned transport tree " + name)
        data = subprocess.check_output(["git", "cat-file", "blob", blob], cwd=ROOT, timeout=30)
        require(len(data) == row["size"] and hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest() == blob, "transport identity " + name)
        result[name] = data
    manifests = ["SHA256SUMS"] + (["supplemental-SHA256SUMS"] if entry["agent"] == 7 else [])
    checked = set()
    for name in manifests:
        found = prior.previous.verify_manifest(result, name)
        require(not checked & found, "duplicate outer checksum")
        checked |= found
    require(set(result) == checked | set(manifests), "outer manifest census")
    return result


def recover(entry, output):
    agent = entry["agent"]
    remote = transport(entry)
    packages = []
    if agent == 3:
        with gzip.GzipFile(fileobj=io.BytesIO(remote["implementation.patch.gz"])) as stream:
            patch = stream.read(prior.LIMIT + 1)
        pin = json.loads(remote["results.json"])["patch"]
        require(len(patch) == pin["uncompressed_bytes"] <= prior.LIMIT and digest(patch) == pin["uncompressed_sha256"], "A3 patch identity")
        packages.append(("main", {**remote, "implementation.patch": patch}, len(remote) - 1))
    elif agent == 10:
        packages.append(("main", remote, len(remote) - 1))
    else:
        name, encoding = {
            2: ("evidence.tar.xz", "xz"),
            4: ("handoff.tar.xz.b64.txt", "xz"),
            5: ("handoff.tar.xz", "xz"),
            6: ("candidate.tar.xz.b64.txt", "xz"),
            7: ("candidate.tar.xz", "xz"),
            8: ("candidate.tar.xz.b64.txt", "xz"),
            9: ("evidence.tar.xz", "xz"),
        }[agent]
        items = [("main", name, encoding)]
        if agent == 7:
            items.append(("supplement", "supplemental-negative.tar.gz.b64.txt", "gz"))
        for label, name, encoding in items:
            raw = base64.b64decode(b"".join(remote[name].split()), validate=True) if ".b64" in name else remote[name]
            members, count = prior.unpack(raw, encoding)
            packages.append((label, members, count))
    for label, members, count in packages:
        print("RECOVERED", agent, label, sorted(members), flush=True)
        for name, data in members.items():
            path = output / f"agent{agent}" / label / prior.previous.prior.safe(name)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
    return packages


def domains(data, filename, agent):
    """Split mixed projection patches into domain-homogeneous full-index patches."""
    parts = re.split(rb"(?m)^diff --git ", data)
    require(not parts[0].strip(), "unexpected patch preamble")
    result = {}
    for part in parts[1:]:
        name = part.splitlines()[0].decode("ascii").split(" ", 1)[0].removeprefix("a/")
        if name.startswith(("linux/", "product/")):
            domain = name.split("/", 1)[0]
        elif name.startswith(("mm/", "include/", "block/", "drivers/")):
            domain = "linux"
        elif name.startswith(("src/", "tests/")):
            domain = "product"
        else:
            raise ValueError(f"unrecognized patch path A{agent}: {filename}: {name}")
        result.setdefault(domain, []).append(b"diff --git " + part)
    require(result, "empty patch")
    return {domain: b"".join(parts) for domain, parts in result.items()}


def stage(base, output):
    require(digest((base / "manifest.json").read_bytes()) == "546c9665cbce62a6d2984da65fb67eb163038368073d966c95252b7cf07424eb", "baseline manifest")
    output.mkdir()
    # Test-only Kbuild preimage from exact original Linux, absent in R160 projection.
    core = base / "linux/block/Makefile"
    require(not core.exists(), "unexpected scoped Makefile preimage")
    encoded = (HANDOFF / "agent1" / "block-Makefile.b64").read_bytes()
    core.write_bytes(base64.b64decode(b"".join(encoded.split()), validate=True))
    require(identity(core)[0] == "e7bd320e3d6971a8abf584f5de42776bb54e8216", "pinned original Makefile identity")
    entries = json.loads((HANDOFF / "agent1-handoff-index.json").read_text())["agents"]
    require([entry["agent"] for entry in entries] == list(COUNTS), "agent census")
    candidates, receipts = {}, []
    for entry in entries:
        agent = entry["agent"]
        receipt = {"agent": agent, "transport_files": len(entry["files"]), "patches": [], "manifest_entries": 0}
        count = 0
        for label, members, verified in recover(entry, output / "recovery"):
            receipt["manifest_entries"] += verified
            for name, data in members.items():
                filename = Path(name).name.removesuffix(".txt")
                if not filename.endswith(".patch") or not data.strip():
                    continue
                if agent == 7 and label == "supplement":
                    # Independently applied all-new-file patch in private staging,
                    # reverse checked and computed complete postimage Git identities.
                    require(digest(data) == "ccdc6e1cd113a4066faef96b1d5896a0b1f2dfebc13d2f32ca1f6acf8766d2b4", "A7 abbreviated patch identity")
                    for short, full in (
                        ("b2f912a", "b2f912aa5a9998dcf97927b4060401f7ad53ac9f"),
                        ("1ad4b92", "1ad4b921bbd11ae1d920d164b9f6ed2cd7f7a9f0"),
                        ("347bb06", "347bb0658f0774c28cea6141e543581f914edc04"),
                    ):
                        old = f"index 0000000..{short}\n".encode()
                        require(data.count(old) == 1, "A7 index census")
                        data = data.replace(old, f"index {ZERO}..{full}\n".encode())
                for domain, patch in domains(data, filename, agent).items():
                    rows, flags = prior.patch_rows(patch, domain)
                    work = output / "independent" / f"agent{agent}" / label / filename / domain
                    work.mkdir(parents=True)
                    prior.previous.prior.compose.stage.copy_preimages(base / domain, work, rows)
                    prior.previous.prior.compose.exact(work, patch, rows, *flags)
                    for relative, row in rows.items():
                        candidates.setdefault((domain, relative), []).append((agent, work / relative, row))
                    count += len(rows)
                    receipt["patches"].append({"package": label, "file": filename, "domain": domain, "paths": len(rows), "sha256": digest(patch)})
                    print("EXACT_FORWARD_REVERSE_PASS", agent, label, domain, len(rows), flush=True)
        require(count == COUNTS[agent], f"worker path census A{agent}: {count}")
        receipt["worker_paths"] = count
        receipts.append(receipt)
        (output / "recovery.json").write_text(json.dumps(receipts, indent=2) + "\n")
    joined = output / "joined"
    shutil.copytree(base, joined)
    changes, conflicts = [], []
    for (domain, relative), entries in sorted(candidates.items()):
        original = base / domain / relative
        target = joined / domain / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        if not prior.previous.merge(original, target, entries, output, domain, relative):
            conflicts.append({"domain": domain, "path": relative, "agents": [e[0] for e in entries]})
            continue
        blob, mode = identity(target)
        changes.append({"domain": domain, "path": relative, "before": identity(original)[0],
                        "after": blob, "mode": mode, "sha256": digest(target.read_bytes()), "agents": [e[0] for e in entries]})
    receipt = {"scope": "R161_SOURCE_ONLY_NO_AUTH", "worker_paths": sum(row["worker_paths"] for row in receipts),
               "unique_paths": len(candidates), "all_merges_clean": not conflicts,
               "changes": changes, "conflicts": conflicts, "native": "NOT_RUN"}
    (output / "composition.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print(json.dumps(receipt, indent=2), flush=True)
    require(not conflicts, "unresolved overlaps; preserve independent candidates; do not use joined projection")
    manifest = json.loads((base / "manifest.json").read_text())
    rows = {row["path"]: row for row in manifest["entries"]}
    for change in changes:
        path = change["domain"] + "/" + change["path"]
        rows[path] = {"path": path, "blob": change["after"], "mode": change["mode"],
                      "sha256": change["sha256"], "bytes": (joined / path).stat().st_size}
    manifest["scope"] = "R161_JOINED_SOURCE_CANDIDATE_NOT_NATIVE_QUALIFIED"
    manifest["entries"] = [rows[name] for name in sorted(rows)]
    (joined / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    for row in manifest["entries"]:
        path = joined / row["path"]
        require(identity(path) == (row["blob"], row["mode"]) and digest(path.read_bytes()) == row["sha256"], "joined identity")
    print("R161_JOINED_CANDIDATE_VERIFIED", len(rows), sum(row["bytes"] for row in rows.values()),
          digest((joined / "manifest.json").read_bytes()), flush=True)


if __name__ == "__main__":
    require(len(sys.argv) == 3, "usage: BASE OUTPUT")
    stage(*(Path(arg).resolve() for arg in sys.argv[1:]))
