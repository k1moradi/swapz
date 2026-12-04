#!/usr/bin/env python3
"""Verify R157 transports, exact worker successors and private composition."""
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
import tempfile

ROOT = Path(__file__).resolve().parents[2]
HANDOFF = ROOT / "docs/handoff/zswapz/round157"
spec = importlib.util.spec_from_file_location("r156", ROOT / "tests/tools/round156-compose-native.py")
prior = importlib.util.module_from_spec(spec)
spec.loader.exec_module(prior)
require, identity, ZERO = prior.require, prior.identity, prior.ZERO
ARCHIVES = {
    2: ("32747f560ccffca1cf92614bcd1437c24bd8e567a1b97249c08a229959cb43ab", 15773, "gz", 10),
    3: ("e75a12d6d4de515c02abb0a25dbab02e865bfad50eb35b4acad82fa4aab7395d", 12308, "xz", 8),
    5: ("fc20f18cf5a3675e87de91b848235725afe0c87b826f9eb7397fdf773ac8c33d", 15524, "xz", 4),
}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read_transport(entry):
    folder = HANDOFF / f"agent{entry['agent']}"
    expected = {row["name"] for row in entry["files"]}
    require({p.name for p in folder.iterdir()} == expected, "transport census")
    result = {}
    for row in entry["files"]:
        name, blob = row["name"], row["blob"]
        require(prior.safe(name).name == name and re.fullmatch(r"[a-f0-9]{40}", blob), "transport path/blob")
        path = str((folder / name).relative_to(ROOT))
        actual = subprocess.check_output(["git", "rev-parse", "HEAD:" + path], cwd=ROOT, text=True, timeout=30).strip()
        require(actual == blob, "tree identity " + path)
        data = subprocess.check_output(["git", "cat-file", "blob", actual], cwd=ROOT, timeout=30)
        require(len(data) == row["size"] and hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest() == blob,
                "transport bytes " + path)
        result[name] = data
    return result


def verify_manifest(members, manifest, directory=""):
    checked = set()
    for line in members[manifest].decode().splitlines():
        if not line.strip():
            continue
        match = re.fullmatch(r"([a-f0-9]{64}) [ *](.+)", line)
        require(match is not None, "malformed manifest")
        name = directory + str(prior.safe(match[2]))
        require(name not in checked and name in members and digest(members[name]) == match[1],
                "checksum mismatch " + name)
        checked.add(name)
    return checked


def recover(entry, output):
    agent = entry["agent"]
    remote = read_transport(entry)
    if agent == 4:
        members = dict(remote)
        for name in ("product.patch", "tests.patch"):
            with gzip.GzipFile(fileobj=io.BytesIO(base64.b64decode(remote[name + ".gz.b64"], validate=True))) as stream:
                members[name] = stream.read(2 * 1024 * 1024 + 1)
            require(len(members[name]) <= 2 * 1024 * 1024, "patch bound")
        checked = verify_manifest(members, "SHA256SUMS")
        require(set(members) == checked | {"SHA256SUMS"}, "A4 unlisted files")
        require(not members["linux.patch"], "A4 Linux patch not empty")
        receipt = {"agent": agent, "files": len(members), "verified": len(checked), "transport_files": len(remote)}
    else:
        checksum, size, encoding, _ = ARCHIVES[agent]
        parts = sorted(n for n in remote if ".part" in n)
        require(len(parts) == (5 if agent == 3 else 4), "part census")
        raw = b"".join(remote[n] for n in parts)
        if agent != 3:
            raw = base64.b64decode(re.sub(rb"\s+", b"", raw), validate=True)
        require(len(raw) == size and digest(raw) == checksum, "archive identity")
        members = {}
        total = 0
        with tarfile.open(fileobj=io.BytesIO(raw), mode="r:" + encoding) as tar:
            for i, member in enumerate(tar):
                require(i < 256, "archive member count")
                name = str(prior.safe(member.name))
                if member.isdir():
                    continue
                require(member.isfile() and name not in members and 0 <= member.size <= 2*1024*1024, "invalid member")
                total += member.size
                require(total <= 8*1024*1024, "archive expanded size")
                data = tar.extractfile(member).read(member.size + 1)
                require(len(data) == member.size, "archive member length")
                members[name] = data
        manifests = {name for name in members if Path(name).name == "SHA256SUMS"}
        require(len(manifests) == 1, "inner manifest census")
        manifest = next(iter(manifests))
        prefix = manifest[:-len("SHA256SUMS")]
        checked = verify_manifest(members, manifest, prefix)
        require(set(members) == checked | manifests, "unlisted archive member")
        receipt = {"agent": agent, "files": len(members), "verified": len(checked),
                   "parts": len(parts), "transport_files": len(remote), "archive_sha256": checksum}
    for name, data in members.items():
        path = output / f"agent{agent}" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    print("RECOVERY_PASS", json.dumps(receipt), flush=True)
    return receipt, members


def merge(base, target, entries, output, domain, relative):
    if len(entries) == 1:
        shutil.copy2(entries[0][1], target)
        return True
    require(base.is_file(), "overlap on new path")
    results = []
    for order in (entries, list(reversed(entries))):
        with tempfile.TemporaryDirectory() as name:
            work = Path(name) / "merge"
            shutil.copy2(base, work)
            for agent, successor, row in order:
                result = subprocess.run(["git", "merge-file", "-p", "--diff3", "-L", "accumulated",
                    "-L", "R156-exact", "-L", f"agent{agent}", str(work), str(base), str(successor)],
                    capture_output=True, timeout=90)
                if result.returncode:
                    path = output / "conflicts" / domain / (relative + f".agent{agent}.merge")
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(result.stdout)
                    return False
                work.write_bytes(result.stdout)
            results.append(work.read_bytes())
    require(results[0] == results[1], "order-dependent merge " + relative)
    target.write_bytes(results[0])
    return True


def stage(base, output):
    require(digest((base / "manifest.json").read_bytes()) == "6962465a61aed16dc57b02ea68146b0a471a4ea226e0fd4cb2dea8382345e26a", "base manifest")
    output.mkdir()
    joined = output / "joined"
    shutil.copytree(base, joined)
    receipts, candidates = [], {}
    entries = json.loads((HANDOFF / "agent1-handoff-index.json").read_text())["agents"]
    require([e["agent"] for e in entries] == [2, 3, 4, 5], "agent census")
    for entry in entries:
        agent = entry["agent"]
        receipt, members = recover(entry, output / "recovery")
        receipts.append(receipt)
        seen = set()
        count = 0
        for name, data in members.items():
            if Path(name).name not in ("linux.patch", "product.patch", "tests.patch") or not data:
                continue
            domain, rows = prior.patch_rows(data)
            require(not (set(rows) & seen), "overlapping worker patches")
            seen.update(rows)
            count += len(rows)
            work = output / "independent" / f"agent{agent}" / Path(name).stem
            work.mkdir(parents=True)
            prior.compose.stage.copy_preimages(base / domain, work, rows)
            prior.compose.exact(work, data, rows)
            for relative, row in rows.items():
                candidates.setdefault((domain, relative), []).append((agent, work / relative, row))
            receipt.setdefault("patches", []).append({"path": name, "domain": domain, "paths": len(rows), "sha256": digest(data)})
            print("EXACT_FORWARD_REVERSE_PASS", agent, domain, len(rows), flush=True)
        require(count == (5 if agent == 4 else ARCHIVES[agent][3]), "patch path census")
        (output / "recovery.json").write_text(json.dumps(receipts, indent=2) + "\n")
    changes, conflicts = [], []
    for (domain, relative), entries in sorted(candidates.items()):
        original = base / domain / relative
        target = joined / domain / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        if not merge(original, target, entries, output, domain, relative):
            conflicts.append({"domain": domain, "path": relative, "agents": [e[0] for e in entries]})
            continue
        blob, mode = identity(target)
        changes.append({"domain": domain, "path": relative, "before": identity(original)[0],
                        "after": blob, "mode": mode, "sha256": digest(target.read_bytes()), "agents": [e[0] for e in entries]})
    receipt = {"scope": "GUARDED_R157_SCOPED_SOURCE_ONLY", "all_merges_clean": not conflicts,
               "worker_paths": 27, "unique_paths": len(candidates), "changes": changes, "conflicts": conflicts}
    (output / "composition.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print(json.dumps(receipt, indent=2), flush=True)
    require(not conflicts, "unresolved source overlap; independent postimages retained")
    index = json.loads((base / "manifest.json").read_text())
    rows = {row["path"]: row for row in index["entries"]}
    for change in changes:
        path = change["domain"] + "/" + change["path"]
        rows[path] = {"path": path, "blob": change["after"], "mode": change["mode"],
                      "sha256": change["sha256"], "bytes": (joined / path).stat().st_size}
    index["scope"] = "EXACT_R157_JOINED_SCOPED_SOURCE_NOT_FULL_CHECKOUT"
    index["entries"] = [rows[name] for name in sorted(rows)]
    (joined / "manifest.json").write_text(json.dumps(index, indent=2) + "\n")
    for row in index["entries"]:
        path = joined / row["path"]
        require(identity(path) == (row["blob"], row["mode"]) and digest(path.read_bytes()) == row["sha256"], "joined file identity")
    print("R157_JOINED_SOURCE_VERIFIED", len(rows), sum(row["bytes"] for row in rows.values()), digest((joined / "manifest.json").read_bytes()), flush=True)


if __name__ == "__main__":
    stage(*(Path(arg).resolve() for arg in sys.argv[1:]))
