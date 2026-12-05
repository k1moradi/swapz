#!/usr/bin/env python3
"""Stage exact R160 worker postimages; never load or touch a device."""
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
HANDOFF = ROOT / "docs/handoff/zswapz/round160"
spec = importlib.util.spec_from_file_location("r157", ROOT / "tests/tools/round157-compose.py")
previous = importlib.util.module_from_spec(spec)
spec.loader.exec_module(previous)
previous.HANDOFF = HANDOFF
require, identity, ZERO = previous.require, previous.identity, previous.ZERO
digest = previous.digest
COUNTS = {2: 5, 3: 3, 4: 5, 5: 3, 6: 3, 7: 2, 8: 4}
LIMIT = 2 * 1024 * 1024
PIN = "9924f34717fa89e1a934887bb806415b1445bfe7"

def transport(entry):
    import subprocess
    result = {}
    folder = f"docs/handoff/zswapz/round160/agent{entry['agent']}/"
    for row in entry["files"]:
        name = str(previous.prior.safe(row["name"]))
        blob = subprocess.check_output(["git", "rev-parse", PIN + ":" + folder + name], cwd=ROOT, text=True, timeout=30).strip()
        require(blob == row["blob"], "pinned transport tree " + name)
        data = subprocess.check_output(["git", "cat-file", "blob", blob], cwd=ROOT, timeout=30)
        require(len(data) == row["size"] and hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest() == blob, "transport identity " + name)
        result[name] = data
    checked = previous.verify_manifest(result, "SHA256SUMS")
    require(set(result) == checked | {"SHA256SUMS"}, "outer manifest census")
    return result

def unpack(raw, encoding):
    members, total = {}, 0
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:" + encoding) as tar:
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
    print("ARCHIVE_MEMBERS", sorted(members), flush=True)
    manifests = [name for name in members if re.fullmatch(r"(?:inner[-_.]?)?sha256(?:sums)?(?:[._-](?:txt|sha256|manifest|inner))?", Path(name).name, re.I)]
    require(len(manifests) == 1, "inner manifest census")
    manifest = manifests[0]
    prefix = manifest[:-len(Path(manifest).name)]
    checked = previous.verify_manifest(members, manifest, prefix)
    require(set(members) == checked | {manifest}, "unlisted archive member")
    return members, len(checked)

def recover(entry, output):
    agent = entry["agent"]
    remote = transport(entry)
    if agent in (3, 6):
        raw = base64.b64decode(b"".join(remote["product.patch.gz.b64"].split()), validate=True)
        with gzip.GzipFile(fileobj=io.BytesIO(raw)) as stream:
            patch = stream.read(LIMIT + 1)
        require(len(patch) <= LIMIT, "gzip expansion limit")
        if agent == 6:
            pin = json.loads(remote["source-identities.json"])["patch"]
            require(len(raw) == pin["gzip_bytes"] and digest(raw) == pin["gzip_sha256"] and len(patch) == pin["bytes"] and digest(patch) == pin["sha256"], "A6 patch identity")
        members, count = dict(remote), len(remote) - 1
        members["product.patch"] = patch
    else:
        name, encoding, checksum = {
            2: ("handoff.tar.xz.b64", "xz", "65c4480f9986ebb162024b8a2d4c04ad5239493314637bb9d7daaceb3827abe5"),
            4: ("handoff.tar.xz.b64.txt", "xz", None),
            5: ("handoff.tar.xz.b64.txt", "xz", "02079d060bfc1560038fae4213688f3a00edeaf63f55789de8c3b738957d18d1"),
            7: ("candidate.tar.gz.b64.txt", "gz", "73c077b3498806cd02665a0c5881d1e4dd9d89c847f6e8c18f0944bb2b1e2c0a"),
            8: ("candidate.tar.gz", "gz", "6978a78edec666471216cedbae0d480d268b05ae944b22a87bb0893c579e9dab"),
        }[agent]
        raw = remote[name] if agent == 8 else base64.b64decode(b"".join(remote[name].split()), validate=True)
        require(checksum is None or digest(raw) == checksum, "decoded archive identity")
        members, count = unpack(raw, encoding)
    if agent == 2:
        members["linux.patch"] = members["linux.patch"] + members["native-block-core.patch"]
    print("RECOVERED", agent, sorted(members), flush=True)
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
            "8d593b2e9d096bfde792b9fb7536073af04da001c768406b2146eb64b81c6e57",
            "baseline manifest")
    output.mkdir()
    # Exact upstream preimage absent from the R159 scoped projection.
    upstream = HANDOFF / "agent1" / "blk-core.c.b64"
    core = base / "linux/block/blk-core.c"
    require(not core.exists(), "unexpected scoped block-core preimage")
    core.write_bytes(base64.b64decode(b"".join(upstream.read_bytes().split()), validate=True))
    require(identity(core)[0] == "8836c7028568b08640d0a1c26fe908dd8ebead4f", "pinned original block-core identity")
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
            filename = Path(name).name.removesuffix(".txt")
            if not filename.endswith(".patch") or not data.strip():
                continue
            # The extra upstream block-core preimage is not in the R159 projection.
            # Retain exact transport for a separate native apply/identity check.
            if agent == 2 and filename == "native-block-core.patch":
                (output / "native-block-core.patch").write_bytes(data)
                continue
            if filename.startswith("linux"):
                domain = "linux"
            elif filename.startswith("product") or agent in (7, 8):
                domain = "product"
            else:
                raise ValueError("unrecognized patch: " + filename)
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
        require(count > 0 and (COUNTS[agent] is None or count == COUNTS[agent]), "worker path census")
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
        if not previous.merge(original, target, entries, output, domain, relative):
            conflicts.append({"domain": domain, "path": relative, "agents": [e[0] for e in entries]})
            continue
        blob, mode = identity(target)
        changes.append({"domain": domain, "path": relative, "before": identity(original)[0],
                        "after": blob, "mode": mode, "sha256": digest(target.read_bytes()),
                        "agents": [e[0] for e in entries]})
    receipt = {"scope": "R160_SOURCE_ONLY_NO_AUTH", "worker_paths": sum(row["worker_paths"] for row in receipts),
               "unique_paths": len(candidates), "all_merges_clean": not conflicts,
               "changes": changes, "conflicts": conflicts, "native": "NOT_RUN"}
    (output / "composition.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print(json.dumps(receipt, indent=2), flush=True)
    require(not conflicts, "unresolved overlaps; preserve independent candidates; do not use joined projection")
    require((output / "native-block-core.patch").is_file(), "missing A2 separate native patch")
    manifest = json.loads((base / "manifest.json").read_text())
    rows = {row["path"]: row for row in manifest["entries"]}
    for change in changes:
        path = change["domain"] + "/" + change["path"]
        rows[path] = {"path": path, "blob": change["after"], "mode": change["mode"],
                      "sha256": change["sha256"], "bytes": (joined / path).stat().st_size}
    manifest["scope"] = "R160_JOINED_SOURCE_CANDIDATE_NOT_NATIVE_QUALIFIED"
    manifest["entries"] = [rows[name] for name in sorted(rows)]
    (joined / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    for row in manifest["entries"]:
        path = joined / row["path"]
        require(identity(path) == (row["blob"], row["mode"]) and
                digest(path.read_bytes()) == row["sha256"], "joined identity")
    print("R160_JOINED_CANDIDATE_VERIFIED", len(rows), sum(row["bytes"] for row in rows.values()),
          digest((joined / "manifest.json").read_bytes()), flush=True)


if __name__ == "__main__":
    require(len(sys.argv) == 3, "usage: BASE OUTPUT")
    stage(*(Path(arg).resolve() for arg in sys.argv[1:]))
