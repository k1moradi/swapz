#!/usr/bin/env python3
"""Verify R156 handoffs against R155; compose only private staged sources."""
import base64
import hashlib
import importlib.util
import io
import json
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import tarfile

ROOT = Path(__file__).resolve().parents[2]
HANDOFF = ROOT / "docs/handoff/zswapz/round156"
spec = importlib.util.spec_from_file_location("r154", ROOT / "tests/tools/round154-compose-native.py")
compose = importlib.util.module_from_spec(spec)
spec.loader.exec_module(compose)
require, identity, ZERO = compose.require, compose.identity, compose.ZERO
ARCHIVES = {
    2: ("72fa94abb97a27326eb5c9969750f727cda63a6798aeaa26842f21b2c39a2590", 17856, "xz", 11),
    3: ("b26d52db7f0a05cf58e14a7a63e67fd46b97e10e77ad0029ce5caa3eff4c261b", 10572, "xz", 6),
    5: ("bf3d755790b0d75de2416214e6cb52a5a6d339816a03138bc2b0dfd9b225c23a", None, "gz", 6),
}
PARTS = {
    2: [("part-00", "905e1f5296f30f1a6b83728e1ad829c7163275ea", 6000),
        ("part-01", "fff56affec36e129adcb133c6e1b1660288959b1", 6000),
        ("part-02", "aef7f971985475ea495345fd76dd585f33805f77", 6000),
        ("part-03", "6ae51490ed45cf804cbe3793c75b2dc4824c6d2c", 5809)],
    3: [("handoff.tar.xz", "5c280e37f6ae60ba98a036e40450bac592a81c26", 10572)],
    5: [("handoff.tar.gz.b64", "3479a18dd7c6c377c563e1c8a9d6d9d9a036494a", 26089)],
}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def safe(name):
    path = PurePosixPath(name)
    require(not path.is_absolute() and ".." not in path.parts
            and "\\" not in name, "unsafe path " + name)
    return path


def recover(agent, output):
    folder = HANDOFF / f"agent{agent}"
    pieces = []
    for name, blob, size in PARTS[agent]:
        require(re.fullmatch(r"[0-9a-f]{40}", blob) is not None, "malformed frozen blob identity")
        path = folder / name
        # Read the immutable Git object rather than potentially filtered checkout bytes.
        actual = subprocess.check_output(["git", "rev-parse", "HEAD:" + str(path.relative_to(ROOT))],
                                         cwd=ROOT, text=True, timeout=30).strip()
        require(actual == blob, "transport tree identity " + name + " " + actual)
        data = subprocess.check_output(["git", "cat-file", "blob", actual], cwd=ROOT, timeout=30)
        computed = hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()
        require(computed == blob and len(data) == size,
                f"transport exact blob {name}: {computed} {len(data)} expected {blob} {size}")
        pieces.append(data)
    raw = b"".join(pieces)
    if agent != 3:
        raw = base64.b64decode(re.sub(rb"\s+", b"", raw), validate=True)
    checksum, size, encoding, _ = ARCHIVES[agent]
    require(digest(raw) == checksum and (size is None or len(raw) == size), "decoded archive identity")
    members = {}
    total = 0
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:" + encoding) as tar:
        for index, member in enumerate(tar):
            require(index < 256, "archive member count")
            name = safe(member.name)
            if member.isdir():
                continue
            require(member.isfile() and name.parts and name not in members
                    and 0 <= member.size <= 2 * 1024 * 1024, "invalid member")
            total += member.size
            require(total <= 8 * 1024 * 1024, "archive expanded size")
            data = tar.extractfile(member).read(member.size + 1)
            require(len(data) == member.size, "archive member length")
            members[name] = data
    manifests = {name for name in members if name.name in ("SHA256SUMS", "SHA256SUMS.txt")}
    require(manifests, "missing inner manifest")
    checked = set()
    for name in manifests:
        for line in members[name].decode().splitlines():
            if not line.strip():
                continue
            match = re.fullmatch(r"([0-9a-f]{64}) [ *](.+)", line)
            require(match is not None, "malformed inner hash")
            relative = name.parent / safe(match[2])
            require(relative in members and digest(members[relative]) == match[1], "inner hash mismatch " + str(relative))
            checked.add(relative)
    require(set(members) == checked | manifests, "unlisted archive member")
    for name, data in members.items():
        path = output / f"agent{agent}" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    receipt = {"agent": agent, "archive_sha256": checksum, "parts": len(pieces),
               "files": len(members), "verified": len(checked)}
    print("RECOVERY_PASS", json.dumps(receipt), flush=True)
    return receipt, members


def patch_rows(data):
    rows = {}
    domain = None
    for part in re.split(rb"(?m)^diff --git ", data)[1:]:
        first = part.splitlines()[0].decode("ascii")
        match = re.fullmatch(r"a/([A-Za-z0-9_./-]+) b/\1", first)
        require(match is not None, "unexpected patch path")
        relative = match[1]
        safe(relative)
        scope = relative.split("/")[0]
        current = "linux" if scope in ("mm", "include", "block", "drivers") else "product" if scope in ("src", "tests") else None
        require(current is not None and domain in (None, current), "mixed patch domains")
        domain = current
        header = part.split(b"\n@@", 1)[0].decode("ascii")
        index = re.search(r"(?m)^index ([0-9a-f]{40})\.\.([0-9a-f]{40})(?: (100644|100755))?$", header)
        require(index is not None and relative not in rows, "missing/repeated full index")
        mode = index[3]
        if mode is None:
            new = re.search(r"(?m)^new file mode (100644|100755)$", header)
            require(new is not None and index[1] == ZERO, "unexpected mode")
            mode = new[1]
        require(index[2] != ZERO, "unexpected deletion")
        rows[relative] = (index[1], index[2], mode)
    require(rows, "empty patch")
    return domain, rows


def stage(base, output):
    output.mkdir()
    recovery = output / "recovery"
    independent = output / "independent"
    joined = output / "joined"
    shutil.copytree(base, joined)
    receipts = []
    candidates = {}
    for agent in ARCHIVES:
        receipt, members = recover(agent, recovery)
        receipts.append(receipt)
        seen = set()
        count = 0
        for name, data in members.items():
            if not re.search(rb"(?m)^diff --git ", data) or not name.name.endswith((".patch", ".patch.txt", ".diff")):
                continue
            domain, rows = patch_rows(data)
            require(domain not in seen, "multiple patches for domain")
            seen.add(domain)
            count += len(rows)
            work = independent / f"agent{agent}" / domain
            work.mkdir(parents=True)
            compose.stage.copy_preimages(base / domain, work, rows)
            compose.exact(work, data, rows)
            for relative, row in rows.items():
                candidates.setdefault((domain, relative), []).append((agent, work / relative, row))
            receipt.setdefault("patches", []).append({"path": str(name), "domain": domain,
                "paths": len(rows), "sha256": digest(data)})
            print("EXACT_FORWARD_REVERSE_PASS", agent, domain, len(rows), flush=True)
        require(seen == {"linux", "product"} and count == ARCHIVES[agent][3], "unexpected patch census")
        (output / "recovery.json").write_text(json.dumps(receipts, indent=2) + "\n")
    changes, conflicts = [], []
    for (domain, relative), entries in sorted(candidates.items()):
        original = base / domain / relative
        target = joined / domain / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        if len(entries) == 1:
            shutil.copy2(entries[0][1], target)
        else:
            require(original.is_file(), "overlap on new path")
            clean = True
            for agent, successor, row in entries:
                result = subprocess.run(["git", "merge-file", "-p", "--diff3", "-L", "accumulated",
                    "-L", "R155-exact", "-L", f"agent{agent}", str(target), str(original), str(successor)],
                    capture_output=True, timeout=90)
                if result.returncode:
                    path = output / "conflicts" / domain / (relative + f".agent{agent}.merge")
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(result.stdout)
                    conflicts.append({"domain": domain, "path": relative, "agent": agent,
                                      "status": result.returncode, "output": str(path.relative_to(output))})
                    clean = False
                    break
                target.write_bytes(result.stdout)
            if not clean:
                shutil.copy2(original, target)
                continue
        blob, mode = identity(target)
        changes.append({"domain": domain, "path": relative, "before": identity(original)[0],
                        "after": blob, "mode": mode, "sha256": digest(target.read_bytes()),
                        "agents": [entry[0] for entry in entries]})
    receipt = {"scope": "GUARDED_R156_SCOPED_SOURCE_ONLY", "all_merges_clean": not conflicts,
               "worker_paths": sum(ARCHIVES[n][3] for n in ARCHIVES), "unique_paths": len(candidates),
               "changes": changes, "conflicts": conflicts, "missing_agent": 4}
    (output / "composition.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print(json.dumps(receipt, indent=2), flush=True)
    require(not conflicts, "unresolved source overlap; independent postimages retained")


def install(staged, product, linux):
    receipt = json.loads((staged / "composition.json").read_text())
    require(receipt["all_merges_clean"] and not receipt["conflicts"], "unresolved composition")
    roots = {"linux": linux, "product": product}
    for row in receipt["changes"]:
        original = roots[row["domain"]] / row["path"]
        candidate = staged / "joined" / row["domain"] / row["path"]
        require(identity(original)[0] == row["before"], "original-stage preimage " + row["path"])
        require(identity(candidate) == (row["after"], row["mode"])
                and digest(candidate.read_bytes()) == row["sha256"], "composed identity")
    native_units = []
    for row in receipt["changes"]:
        original = roots[row["domain"]] / row["path"]
        original.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(staged / "joined" / row["domain"] / row["path"], original)
        if row["domain"] == "linux" and row["before"] == ZERO and original.suffix == ".c":
            require(row["path"].startswith("mm/"), "unexpected new native unit")
            native_units.append(row["path"][:-2] + ".o")
    for relative in native_units:
        obj = Path(relative)
        makefile = linux / obj.parent / "Makefile"
        require(makefile.is_file(), "missing native Kbuild")
        with makefile.open("a") as out:
            out.write("\n# R156 guarded native provider in private stage.\n"
                      "ifneq ($(filter -D" + ("SWAPZ_ROUND152_MM_FIXTURE" if obj.name == "swapz-mm-receipts.o" else "SWAPZ_COOPERATIVE_OWNER_TEST") + ",$(KCFLAGS)),)\n"
                      "obj-y += " + obj.name + "\nendif\n")
    (staged / "native-units.json").write_text(json.dumps(native_units, indent=2) + "\n")


if __name__ == "__main__":
    action, *args = sys.argv[1:]
    paths = [Path(arg).resolve() for arg in args]
    if action == "stage":
        stage(*paths)
    elif action == "install":
        install(*paths)
    else:
        raise SystemExit("unknown action")
