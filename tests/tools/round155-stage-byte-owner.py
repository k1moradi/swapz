#!/usr/bin/env python3
"""Verify R155 A4, stage exact candidate, and export small worker source sets.

No activation, native load, or device operation. Export only private sources,
not Git history or generated objects.
"""
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import stat
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, ROOT / "tests/tools" / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


archive = load("archive_verifier", "round153-verify-handoffs.py")
compose = load("native_composer", "round154-compose-native.py")
archive.HANDOFF = ROOT / "docs/handoff/zswapz/round155"
require = compose.require


def apply_candidate(product, linux, recovery, evidence):
    recovery.mkdir(mode=0o700)
    entry, = json.loads((archive.HANDOFF / "agent1-handoff-index.json").read_text())["agents"]
    # Verify both the independently recorded Git blob IDs and worker SHA256.
    for line in (archive.HANDOFF / "agent4/SHA256SUMS.txt").read_text().splitlines():
        checksum, name = line.split("  ", 1)
        require(name in [p["name"] for p in entry["parts"]], "unexpected transport member")
        require(archive.digest((archive.HANDOFF / "agent4" / name).read_bytes()) == checksum,
                "transport checksum mismatch")
    result = archive.recover(entry, recovery)
    require(not result["unlisted_files"], "incomplete inner manifest")
    (evidence / "r155-recovery.json").write_text(json.dumps(result, indent=2) + "\n")
    expected = json.loads((archive.HANDOFF / "agent4/source-identities.json").read_text())
    matches = [p for p in recovery.rglob("*") if p.is_file()
               and archive.digest(p.read_bytes()) == expected["patch_sha256"]]
    require(len(matches) == 1, "expected exactly one authenticated patch")
    data = matches[0].read_bytes()
    rows = compose.stage.patch_rows(data, str(matches[0]))
    require(rows == {p["path"]: (p["preimage"], p["postimage"], p["mode"])
                     for p in expected["paths"]}, "patch identity table mismatch")
    compose.exact(product, data, rows)
    # The worker's immutable controller-header SHA256 is malformed (62 hex
    # characters). The authenticated full-index patch and exact forward/
    # reverse Git blob checks independently establish the bytes. Preserve
    # that single documented metadata defect, recompute its SHA256 and
    # verify every other supplied SHA256 without exception.
    corrected = []
    for row in expected["paths"]:
        actual = archive.digest((product / row["path"]).read_bytes())
        supplied = row["postimage_sha256"]
        if actual != supplied:
            require(row["path"] == "src/kernel/native-observation-controller.h"
                    and supplied == "9ad86d739231e945f366589d0f3d8f1b57948036644b97b0c03d8843fb98a0"
                    and row["postimage"] == "957bae190478007a72dcc243083dca6a1b1d5520",
                    "unexpected postimage SHA256 mismatch: " + row["path"] + " " + actual)
            corrected.append({"path": row["path"], "git_blob": row["postimage"],
                              "worker_sha256": supplied, "verified_sha256": actual,
                              "basis": "authenticated patch and exact reversible Git blob identity"})
            row["postimage_sha256"] = actual
            print("R155_MALFORMED_METADATA_CORRECTED", row["path"], actual, flush=True)
    require(len(corrected) == 1, "expected exactly one documented malformed hash")
    (evidence / "r155-metadata-correction.json").write_text(json.dumps(corrected, indent=2) + "\n")
    # Keep header ABI consistent with the built-in controller.
    header = "native-observation-controller.h"
    old = linux / "mm/round098-swapz" / header
    require(compose.identity(old)[0] == "df0112eaa70989a827c5964ae42fecbd51c9860a",
            "built-in controller header differs from candidate preimage")
    shutil.copy2(product / "src/kernel" / header, old)
    shutil.copy2(product / "src/kernel/census-byte-owner.h",
                 linux / "mm/round098-swapz/census-byte-owner.h")
    (evidence / "r155-composition.json").write_text(
        json.dumps({"scope": "A4_EXACT_GUARDED_SOURCE_ONLY", "paths": expected["paths"],
                    "recovery": result}, indent=2) + "\n")
    print("R155_A4_EXACT_FORWARD_REVERSE_PASS", len(rows), result, flush=True)


def worker_bundle(product, linux, evidence, output):
    output.mkdir(mode=0o700)
    entries = []
    def add(source, relative):
        require(source.is_file() and not source.is_symlink(), "invalid source " + str(source))
        target = output / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        require(not target.exists(), "duplicate source " + str(relative))
        shutil.copy2(source, target)
        blob, mode = compose.identity(target)
        entries.append({"path": str(relative), "blob": blob, "mode": mode,
                        "sha256": archive.digest(target.read_bytes()), "bytes": target.stat().st_size})
    # Include every staged product kernel unit and the actual modified Linux
    # paths, plus relevant unchanged MM/DM headers and build configuration.
    for source in sorted((product / "src/kernel").rglob("*")):
        if source.is_file():
            add(source, Path("product") / source.relative_to(product))
    for relative in ("tests/runtime/native/mapping/round155-census-owner.c",
                     "round154-composition.json", "docs/production-acceptance.json"):
        add(product / relative, Path("product") / relative)
    changed = subprocess.check_output(
        ["git", "-C", str(linux), "diff", "--name-only", "-z", "HEAD"]).decode().split("\0")
    added = subprocess.check_output(
        ["git", "-C", str(linux), "ls-files", "--others", "--exclude-standard", "-z"]).decode().split("\0")
    names = {p for p in changed + added if p and not p.startswith("src/kernel/")}
    names.update(("mm/Makefile", "mm/Kconfig", "mm/internal.h", "mm/swap.h",
                  "mm/zsmalloc.c", "mm/zswap.c", "mm/page_io.c", "mm/swapfile.c",
                  "include/linux/zswap.h", "include/linux/zsmalloc.h",
                  "include/linux/swap.h", "include/linux/dm-io.h",
                  "include/linux/device-mapper.h", "include/linux/memcontrol.h",
                  "include/linux/list_lru.h", "mm/list_lru.c", "mm/memcontrol.c",
                  "drivers/md/dm-core.h", "drivers/md/dm.c", "drivers/md/dm-io.c",
                  "drivers/md/dm-table.c", "drivers/md/Makefile", "block/bio.c"))
    for source in (linux / "mm/round098-swapz").rglob("*"):
        if source.is_file():
            names.add(str(source.relative_to(linux)))
    for relative in sorted(names):
        source = linux / relative
        if source.is_file():
            add(source, Path("linux") / relative)
        else:
            require(relative not in changed + added, "unexpected deleted source " + relative)
    for relative in ("original.config", "r126-results.json", "linux-composition.json",
                     "r155-composition.json", "r155-recovery.json",
                     "r155-metadata-correction.json"):
        add(evidence / relative, Path("receipts") / relative)
    manifest = {"schema": 1, "scope": "EXACT_SCOPED_SOURCE_PROJECTION_NOT_FULL_CHECKOUT",
                "original_linux": "c339f4010dea8b0d754f84ace70cd1b089878ef8",
                "entries": sorted(entries, key=lambda x: x["path"])}
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print("WORKER_SOURCE_FILES", len(entries), "BYTES", sum(x["bytes"] for x in entries), flush=True)


if __name__ == "__main__":
    action, *arguments = sys.argv[1:]
    paths = [Path(p).resolve() for p in arguments]
    if action == "apply":
        apply_candidate(*paths)
    elif action == "bundle":
        worker_bundle(*paths)
    else:
        raise SystemExit("unknown action")
