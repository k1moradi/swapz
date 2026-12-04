#!/usr/bin/env python3
"""Stage exact R158 worker postimages; never load or touch a device."""
import base64
import gzip
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import re
import shutil
import sys
import tarfile

ROOT = Path(__file__).resolve().parents[2]
HANDOFF = ROOT / "docs/handoff/zswapz/round158"
spec = importlib.util.spec_from_file_location("r157", ROOT / "tests/tools/round157-compose.py")
previous = importlib.util.module_from_spec(spec)
spec.loader.exec_module(previous)
previous.HANDOFF = HANDOFF
require, identity, ZERO = previous.require, previous.identity, previous.ZERO
digest = previous.digest
ARCHIVES = {
    2: ("b79ae60e373db5675cca8020206307c0e5ee28fdd3eb10e509ee9ccaf4cb45c5", 22142, "gz", 6, True),
    3: ("ade32a0ebe14b5361ac786e8264e714a028df3a87fd3a9993aedde5a1fd9d4a0", 15228, "xz", 6, False),
    5: ("bbd021594ce95ae574401dd98f63e092fceba4c88a6cdeba0a34b5fa1bbb194d", 19196, "xz", 4, True),
}
COUNTS = {2: 8, 3: 3, 4: 9, 5: 4, 6: 3}
LIMIT = 2 * 1024 * 1024


def unzip(data):
    with gzip.GzipFile(fileobj=io.BytesIO(data)) as stream:
        result = stream.read(LIMIT + 1)
    require(len(result) <= LIMIT, "gzip expansion limit")
    return result


def recover(entry, output):
    agent = entry["agent"]
    remote = previous.read_transport(entry)
    if agent in ARCHIVES:
        checksum, size, encoding, count, encoded = ARCHIVES[agent]
        parts = sorted(name for name in remote if ".part" in name)
        require(len(parts) == count, "archive part census")
        raw = b"".join(remote[name] for name in parts)
        if encoded:
            raw = base64.b64decode(raw, validate=True)
        require(len(raw) == size and digest(raw) == checksum, "archive identity")
        if agent == 2:
            remote["archive.tar.gz"] = raw
            previous.verify_manifest(remote, "SHA256SUMS")
        members, total = {}, 0
        with tarfile.open(fileobj=io.BytesIO(raw), mode="r:" + encoding) as tar:
            for index, member in enumerate(tar):
                require(index < 256, "archive census")
                name = str(previous.prior.safe(member.name))
                if member.isdir():
                    continue
                require(member.isfile() and name not in members and 0 <= member.size <= LIMIT,
                        "archive member")
                total += member.size
                require(total <= 8 * 1024 * 1024, "archive expansion limit")
                data = tar.extractfile(member).read(member.size + 1)
                require(len(data) == member.size, "archive member length")
                members[name] = data
        manifests = [name for name in members if Path(name).name == "SHA256SUMS"]
        require(len(manifests) == 1, "inner manifest census")
        manifest = manifests[0]
        prefix = manifest[:-len("SHA256SUMS")]
        checked = previous.verify_manifest(members, manifest, prefix)
        require(set(members) == checked | {manifest}, "unlisted archive member")
        if agent == 5:
            require(members[manifest] == remote["SHA256SUMS"], "outer/inner A5 manifest")
    else:
        members = dict(remote)
        if agent == 4:
            checked = previous.verify_manifest(members, "SHA256SUMS")
            require(set(members) == checked | {"SHA256SUMS"}, "A4 manifest census")
            pins = json.loads(members["source-identities.json"])["patches"]
            for domain in ("linux", "product"):
                data = unzip(base64.b64decode(members[domain + ".patch.gz.b64"], validate=True))
                require(len(data) == pins[domain]["bytes"] and digest(data) == pins[domain]["sha256"],
                        "A4 decoded patch identity")
                members[domain + ".patch"] = data
        else:
            for name in ("product.patch", "final.log"):
                members[name] = unzip(members[name + ".gz"])
            checked = previous.verify_manifest(members, "SHA256SUMS")
            require(set(members) == checked | {"SHA256SUMS"}, "A6 manifest census")
    for name, data in members.items():
        path = output / ("agent" + str(agent)) / previous.prior.safe(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return members, len(checked)


def patch_rows(data, domain):
    """Recognize full-index domain-relative or projection-relative patches."""
    rows, prefix = {}, None
    for part in re.split(rb"(?m)^diff --git ", data)[1:]:
        first = part.splitlines()[0].decode("ascii")
        match = re.fullmatch(r"a/([A-Za-z0-9_./-]+) b/\1", first)
        require(match is not None, "patch path")
        name = match[1]
        previous.prior.safe(name)
        current = name.startswith(domain + "/")
        require(prefix is None or prefix == current, "mixed prefix")
        prefix = current
        relative = name[len(domain) + 1:] if current else name
        allowed = ("mm/", "include/", "block/", "drivers/") if domain == "linux" else ("src/", "tests/")
        require(relative.startswith(allowed) and relative not in rows, "unexpected or repeated path")
        header = part.split(b"\n@@", 1)[0].decode("ascii")
        index = re.search(r"(?m)^index ([0-9a-f]{40})\.\.([0-9a-f]{40})(?: (100644|100755))?$", header)
        require(index is not None and index[2] != ZERO, "missing index or deletion")
        mode = index[3]
        if mode is None:
            new = re.search(r"(?m)^new file mode (100644|100755)$", header)
            require(new is not None and index[1] == ZERO, "unexpected mode")
            mode = new[1]
        rows[relative] = (index[1], index[2], mode)
    require(rows, "empty nonempty patch")
    return rows, ("-p2",) if prefix else ()


def stage(base, output):
    require(digest((base / "manifest.json").read_bytes()) ==
            "8b0897b316353838bb312bc2cc28243af3d13d27ac500283d0d1e63738ca6aed",
            "baseline manifest")
    output.mkdir()
    entries = json.loads((HANDOFF / "agent1-handoff-index.json").read_text())["agents"]
    require([entry["agent"] for entry in entries] == list(COUNTS), "agent census")
    candidates, receipts = {}, []
    for entry in entries:
        agent = entry["agent"]
        members, verified = recover(entry, output / "recovery")
        receipt = {"agent": agent, "transport_files": len(entry["files"]),
                   "manifest_entries": verified, "patches": []}
        count, domains = 0, set()
        for name, data in members.items():
            filename = Path(name).name
            if filename not in ("linux.patch", "product.patch") or not data.strip():
                continue
            domain = filename[:-len(".patch")]
            require(domain not in domains, "duplicate domain")
            domains.add(domain)
            rows, flags = patch_rows(data, domain)
            work = output / "independent" / ("agent" + str(agent)) / domain
            work.mkdir(parents=True)
            previous.prior.compose.stage.copy_preimages(base / domain, work, rows)
            previous.prior.compose.exact(work, data, rows, *flags)
            for relative, row in rows.items():
                candidates.setdefault((domain, relative), []).append((agent, work / relative, row))
            count += len(rows)
            receipt["patches"].append({"domain": domain, "paths": len(rows), "sha256": digest(data)})
            print("EXACT_FORWARD_REVERSE_PASS", agent, domain, len(rows), flush=True)
        require(count == COUNTS[agent], "worker path census")
        receipts.append(receipt)
        (output / "recovery.json").write_text(json.dumps(receipts, indent=2) + "\n")
    joined = output / "joined"
    shutil.copytree(base, joined)
    changes, conflicts = [], []
    for (domain, relative), entries in sorted(candidates.items()):
        original = base / domain / relative
        target = joined / domain / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        if not previous.merge(original, target, entries, output, domain, relative):
            conflicts.append({"domain": domain, "path": relative, "agents": [e[0] for e in entries]})
            continue
        blob, mode = identity(target)
        changes.append({"domain": domain, "path": relative, "before": identity(original)[0],
                        "after": blob, "mode": mode, "sha256": digest(target.read_bytes()),
                        "agents": [e[0] for e in entries]})
    receipt = {"scope": "R158_SOURCE_ONLY_NO_AUTH", "worker_paths": sum(COUNTS.values()),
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
    manifest["scope"] = "R158_JOINED_SOURCE_CANDIDATE_NOT_NATIVE_QUALIFIED"
    manifest["entries"] = [rows[name] for name in sorted(rows)]
    (joined / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    for row in manifest["entries"]:
        path = joined / row["path"]
        require(identity(path) == (row["blob"], row["mode"]) and
                digest(path.read_bytes()) == row["sha256"], "joined identity")
    print("R158_JOINED_CANDIDATE_VERIFIED", len(rows), sum(row["bytes"] for row in rows.values()),
          digest((joined / "manifest.json").read_bytes()), flush=True)


if __name__ == "__main__":
    require(len(sys.argv) == 3, "usage: BASE OUTPUT")
    stage(*(Path(arg).resolve() for arg in sys.argv[1:]))
