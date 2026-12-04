#!/usr/bin/env python3
"""Stage exact R159 worker postimages; never load or touch a device."""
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
HANDOFF = ROOT / "docs/handoff/zswapz/round159"
spec = importlib.util.spec_from_file_location("r157", ROOT / "tests/tools/round157-compose.py")
previous = importlib.util.module_from_spec(spec)
spec.loader.exec_module(previous)
previous.HANDOFF = HANDOFF
require, identity, ZERO = previous.require, previous.identity, previous.ZERO
digest = previous.digest
COUNTS = {2: 8, 3: 5, 4: 3, 5: 4, 6: 3}
LIMIT = 2 * 1024 * 1024
PIN = "230a4868d3e28adc0f7ba27f39f146c7100f0157"


def gunzip(data):
    with gzip.GzipFile(fileobj=io.BytesIO(data)) as stream:
        result = stream.read(LIMIT + 1)
    require(len(result) <= LIMIT, "gzip expansion limit")
    return result


def transport(entry):
    import subprocess
    result = {}
    folder = f"docs/handoff/zswapz/round159/agent{entry['agent']}/"
    for row in entry["files"]:
        name = str(previous.prior.safe(row["name"]))
        path = folder + name
        blob = subprocess.check_output(["git", "rev-parse", PIN + ":" + path], cwd=ROOT, text=True, timeout=30).strip()
        require(blob == row["blob"], "pinned transport tree " + path)
        data = subprocess.check_output(["git", "cat-file", "blob", blob], cwd=ROOT, timeout=30)
        require(len(data) == row["size"] and hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest() == blob,
                "transport identity " + path)
        result[name] = data
    return result


def archive(raw, expected_sha, expected_bytes):
    require(len(raw) == expected_bytes and digest(raw) == expected_sha, "archive identity")
    members, total = {}, 0
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:xz") as tar:
        for index, member in enumerate(tar):
            require(index < 256, "archive census")
            if member.isdir():
                if member.name not in (".", "./"):
                    previous.prior.safe(member.name)
                continue
            name = str(previous.prior.safe(member.name))
            require(member.isfile() and name not in members and 0 <= member.size <= LIMIT, "archive member")
            total += member.size
            require(total <= 8 * 1024 * 1024, "archive expansion limit")
            data = tar.extractfile(member).read(member.size + 1)
            require(len(data) == member.size, "archive member length")
            members[name] = data
    manifests = [name for name in members if Path(name).name == "SHA256SUMS"]
    require(len(manifests) == 1, "inner manifest census")
    manifest = manifests[0]
    checked = previous.verify_manifest(members, manifest, manifest[:-len("SHA256SUMS")])
    require(set(members) == checked | {manifest}, "unlisted archive member")
    return members, len(checked)


def recover(entry, output):
    agent = entry["agent"]
    remote = transport(entry)
    if agent == 2:
        parts = sorted(name for name in remote if name.startswith("handoff.tar.xz.b64.part"))
        require(len(parts) == 3, "A2 part census")
        encoded = b"".join(remote[name] for name in parts)
        require(len(encoded) == 17368 and digest(encoded) == "24728da52d7fbb1b6f4ba60e5c3615fe8e92b416fce5123a98807de8f3f1280e", "A2 encoded identity")
        members, count = archive(base64.b64decode(encoded, validate=True), "d725db3463bf6c6bd9eec7387f3269a75c6e67ab5a0c7b5a78452d2b543181d8", 13024)
    elif agent == 5:
        # Only the bounded in-slice alternative. Never concatenate the primary.
        previous.verify_manifest(remote, "SHA256SUMS")
        prefix = "alternative-in-slice-recovery/"
        raw = remote[prefix + "alternative-handoff.tar.xz"]
        parts = sorted(name for name in remote if name.startswith(prefix + "transport/part-"))
        require(len(parts) == 4 and base64.b64decode(b"".join(remote[n] for n in parts)) == raw, "A5 transport")
        members, count = archive(raw, "5ee706d2b185cadc5ad23e0923b865b677b003a734ac33c191c8297ecd01487c", 13388)
        for domain in ("linux", "product"):
            matches = [name for name in members if Path(name).name == domain + "-incremental.patch"]
            require(len(matches) == 1, "A5 incremental patch")
            members[domain + ".patch"] = members[matches[0]]
    else:
        members = dict(remote)
        checked = previous.verify_manifest(members, "SHA256SUMS")
        require(set(members) == checked | {"SHA256SUMS"}, "transport manifest census")
        count = len(checked)
        if agent == 3:
            pins = {row["name"]: row for row in json.loads(members["source-identities.json"])["patches"]}
            for domain in ("linux", "product"):
                name = domain + ".patch.gz"
                data = gunzip(members[name])
                require(digest(data) == pins[name]["uncompressed_sha256"], "A3 decoded patch")
                members[domain + ".patch"] = data
        elif agent == 4:
            data = gunzip(base64.b64decode(b"".join(members["product.patch.gz.b64"].split()), validate=True))
            require(len(data) == 18768 and digest(data) == "bb3304ff5f511953137911fc3a2b028926c5d5130a0e066e4ace4bec40cb83f6", "A4 decoded patch")
            members["product.patch"] = data
        elif agent == 6:
            encoded = b"".join(members[name] for name in sorted(members) if name.startswith("product.patch.gz.b64.part"))
            require(len(encoded) == 6356 and digest(encoded) == "60fb43702e1eb813656ad9ec95f40cbd2250fa8c040aeb19dd9371947215939e", "A6 encoded patch")
            raw = base64.b64decode(encoded, validate=True)
            require(len(raw) == 4766 and digest(raw) == "d2e667252a919263d1358095df9e6b589ad8ff49c59e78f32dd733a75d7d17e4", "A6 gzip")
            data = gunzip(raw)
            require(len(data) == 17019 and digest(data) == "5a1b248a379ae2f27bc8e449b753feff3561b3428b87fb654f92bb00d1c67d86", "A6 decoded patch")
            members["product.patch"] = data
    for name, data in members.items():
        path = output / ("agent" + str(agent)) / previous.prior.safe(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return members, count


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
            "143d0c91efc17449db513f5181b82277489b7720e88b4f34496c5e9ccdf2d737",
            "baseline manifest")
    output.mkdir()
    entries = json.loads((HANDOFF / "agent1-handoff-index.json").read_text())["agents"]
    entries = [entry for entry in entries if entry["agent"] in COUNTS]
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
    receipt = {"scope": "R159_SOURCE_ONLY_NO_AUTH", "worker_paths": sum(COUNTS.values()),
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
    manifest["scope"] = "R159_JOINED_SOURCE_CANDIDATE_NOT_NATIVE_QUALIFIED"
    manifest["entries"] = [rows[name] for name in sorted(rows)]
    (joined / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    for row in manifest["entries"]:
        path = joined / row["path"]
        require(identity(path) == (row["blob"], row["mode"]) and
                digest(path.read_bytes()) == row["sha256"], "joined identity")
    print("R159_JOINED_CANDIDATE_VERIFIED", len(rows), sum(row["bytes"] for row in rows.values()),
          digest((joined / "manifest.json").read_bytes()), flush=True)


if __name__ == "__main__":
    require(len(sys.argv) == 3, "usage: BASE OUTPUT")
    stage(*(Path(arg).resolve() for arg in sys.argv[1:]))
