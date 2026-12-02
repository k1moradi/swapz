#!/usr/bin/env python3
"""Current legacy-isolated storage regression, preserving exact Round088 provenance."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
KERNEL = ROOT / "src/kernel"
SOURCE = KERNEL / "zswap-original-storage.c"
FIXTURE = ROOT / "tests/runtime/native/fixtures/round088-original-storage.c"
HISTORICAL_COMMIT = "22fbdd0090e302bd17b3811145395ceb0a814a6c"
HISTORICAL_PINS = {
    "src/kernel/authority.c": "25bf2dbdc5a3af770d7027547a58254c1ba81265",
    "src/kernel/authority.h": "3bb5bab5a5bdb2aa087f5793fc8b5e90d6636031",
    "src/kernel/codec.c": "d920dcaac6f2b7de1334d4133770bd649719c66d",
    "src/kernel/codec.h": "e89d316b9cf49f82df0b77648c1be1731607987d",
    "src/kernel/engine.c": "20e91329fc1a1b713cb6638236c001e7d5e3f815",
    "src/kernel/engine.h": "0e505915fb2e1578b4c1cee36e32be8a30f3745f",
    "src/kernel/gc-cost.h": "2d317f1274ef36bdde157ff72acc26a9f7ae1e0e",
    "src/kernel/zswap-original-extent.c": "c6c5af281a636447126e1a8b67484d954158a300",
    "src/kernel/zswap-original-extent.h": "34572d01fffe1b276c2d023822266eda29a2137e",
    "src/kernel/Makefile": "ed6e19ae28a84a4a3e92117812adc445d5c2e8e5",
    "tests/runtime/native/repository-policy-test.py": "b200e0ca3e20d4c1f37e350ac9ef1c6426179817"
}
# Round089 moved raw publication into the shared helper and added guarded
# authority/engine paths. Compile CURRENT code without the shared feature
# macro, not a historical substitute or blanket pin refresh.
PINS = HISTORICAL_PINS | {
    "src/kernel/zswap-original-extent.c": "533c7d29cafd34b8a1019a2ac2cc7805a081cf9d",
    "src/kernel/zswap-original-extent.h": "5664e6078f7186a7791ea16764f770b8f67d6626",
    "src/kernel/authority.c": "50c12f856fa4c8f5028d4f0bdd42e804ceaac27c",
    "src/kernel/authority.h": "57cdc2b26052bbdeef6871aa1a71c3644f0d564a",
    "src/kernel/engine.c": "c3d28ea6fbb9459e91f34cafc01e10e2982e2380",
    "src/kernel/zswap-original-storage.c": "e96523cec505a6d6e822e832f2dc5a5cea589c32",
    "src/kernel/zswap-original-storage.h": "b84f033abf2518399d025c8941302917018892d8",
    "src/kernel/codec.c": "5797ed182bd2db4a24c525de7b58df431caa8c6d",
    "src/kernel/codec.h": "da2bd466b5fdc30cf280e3426c754ca43e8dadda",
    "src/kernel/engine.h": "8fd95277f77c309a51b7b54b15eff059a75c6bf6",
}
MUTANTS = [
    [
        "skip_flush",
        "flush_completed = !error;",
        "flush_completed = 0;"
    ],
    [
        "ignore_flush_error",
        "error = storage->ops.flush(storage->ops.context);",
        "error = storage->ops.flush(storage->ops.context);\n\t\tif (error) error = 0;"
    ],
    [
        "generation",
        "input->generation != authority->maps[spec->logical_page].generation + 1U ||",
        "input->generation < authority->maps[spec->logical_page].generation + 1U ||"
    ],
    [
        "rotation",
        "!authority->reuse_dead_segments &&",
        "authority->reuse_dead_segments <= 1U &&"
    ],
    [
        "decoder_retire",
        "storage->disk.records[index].state == SWAPZ_IMPORT_DISK_EMPTY)",
        "storage->disk.records[index].state != SWAPZ_IMPORT_DISK_OWNED)"
    ],
    [
        "skip_decoder_release",
        "storage->ops.decoder_put(storage->ops.context,\n\t\t\t\t\t\t storage->decoder[index]);",
        "(void)storage->decoder[index];"
    ],
    [
        "premature_publish",
        "error = storage->ops.flush(storage->ops.context);",
        "error = -EIO;"
    ],
    [
        "no_seal",
        "error = swapz_original_extent_seal(&storage->extent);",
        "error = 0;"
    ],
    [
        "external_read_alias",
        "if (!outside_owner(storage, output, capacity))",
        "if (!output || !capacity)"
    ]
]
REPORT = {"compilers": {}, "first_error": None, "phase_a": "BLOCKED",
          "source_mapped_authenticated": 0, "import_active": 0,
          "physical_io": False, "native": "NOT_RUN"}

def require(condition, reason):
    if not condition:
        raise RuntimeError(reason)

def git(*args):
    result = subprocess.run(["git", "--no-replace-objects", *args], cwd=ROOT,
                            capture_output=True, timeout=60)
    require(result.returncode == 0, "git metadata: " + args[0])
    return result.stdout

def run(args, timeout=120):
    return subprocess.run(args, cwd=ROOT, capture_output=True, text=True,
                          timeout=timeout, env=os.environ | {
                              "ASAN_OPTIONS": "halt_on_error=1:detect_leaks=1",
                              "UBSAN_OPTIONS": "halt_on_error=1:print_stacktrace=1"})

def compile_run(compiler, standard, source, binary, label, work):
    command = [compiler, "-std=" + standard, "-O1", "-g", "-Wall", "-Wextra",
               "-Werror", "-fsanitize=address,undefined", "-fno-omit-frame-pointer",
               "-fno-pie", "-no-pie", "-DSWAPZ_ORIGINAL_STORAGE_TEST",
               "-DSWAPZ_ORIGINAL_EXTENT_TEST", "-DSWAPZ_ROUND066_IMPORT_DISK_TEST",
               "-DSWAPZ_ROUND067_IMPORT_DISK_PAYLOAD_TEST", "-I", str(KERNEL),
               str(source), str(FIXTURE), str(KERNEL / "zswap-original-extent.c"),
               str(KERNEL / "authority.c"), str(KERNEL / "codec.c"), "-o", str(binary)]
    compiled = run(command)
    if compiled.returncode:
        (work / "first-child-error.log").write_text(compiled.stderr)
        raise RuntimeError(f"{compiler}/{label}: compile failed (exit={compiled.returncode})")
    return run([str(binary)])

def main(work):
    sha = git("rev-parse", "HEAD").decode().strip()
    REPORT["tested_commit"] = sha
    before = os.environ.get("SWAPZ_PUSH_BEFORE_SHA", "")
    require(re.fullmatch(r"[0-9a-f]{40}", before) and before != "0" * 40,
            "missing/invalid push before SHA")
    require(sha == os.environ.get("GITHUB_SHA") and
            os.environ.get("GITHUB_EVENT_NAME") == "push" and
            os.environ.get("GITHUB_REF") == "refs/heads/main" and
            git("symbolic-ref", "--short", "HEAD").strip() == b"main", "exact main push")
    parents = [l[7:] for l in git("cat-file", "-p", "HEAD").decode().split("\n\n", 1)[0].splitlines()
               if l.startswith("parent ")]
    require(parents == [before] and git("rev-parse", "HEAD^").decode().strip() == before,
            "event before not exact sole parent")
    REPORT["parent"] = before
    require(not git("status", "--porcelain", "--untracked-files=all"), "dirty checkout")
    require(not git("diff", "--check", before, sha, "--"), "diff whitespace")
    for path, expected in HISTORICAL_PINS.items():
        require(git("rev-parse", HISTORICAL_COMMIT + ":" + path).decode().strip() == expected,
                "historical blob mismatch " + path)
    REPORT["historical_commit"] = HISTORICAL_COMMIT
    REPORT["historical_pins"] = HISTORICAL_PINS
    for path, expected in PINS.items():
        require(git("hash-object", path).decode().strip() == expected, "blob mismatch " + path)
    REPORT["source_blobs"] = PINS | {
        str(p.relative_to(ROOT)): git("hash-object", str(p.relative_to(ROOT))).decode().strip()
        for p in (SOURCE, SOURCE.with_suffix(".h"), FIXTURE, Path(__file__).resolve())}
    prior = git("show", before + ":docs/testing_standards.md")
    current = (ROOT / "docs/testing_standards.md").read_bytes()
    require(current.startswith(prior) and len(current) > len(prior), "standards append")
    policy = run([sys.executable, "-B", "tests/runtime/native/repository-policy-test.py", "--enforce"])
    require(policy.returncode == 0, "canonical policy rejected exact push")
    original = SOURCE.read_text()
    boundary = "#ifdef SWAPZ_SHARED_ORIGINAL_TEST\nstatic int shared_ready"
    require(original.count(boundary) == 1, "legacy/shared boundary")
    legacy, shared = original.split(boundary, 1)
    # Round146 adds only the reviewed profile predicate and pre-lease rejection
    # to the isolated legacy implementation. Retain the exact historical
    # comparison, accounting explicitly for these additions rather than
    # dropping the legacy equality assertion.
    historical_legacy = git("show", HISTORICAL_COMMIT + ":src/kernel/zswap-original-storage.c").decode()
    helper_anchor = "static int record_index("
    lease_anchor = "\tlease = storage->ops.decoder_get(storage->ops.context, input->codec,"
    require(historical_legacy.count(helper_anchor) == 1 and
            historical_legacy.count(lease_anchor) == 1, "historical profile insertion anchors")
    reviewed_helper = "/* Keep the original LZO1X bitstream v0 profile distinct from the versioned\n * LZO-RLE stream. This is the exact decoder's source-profile signature\n * check (length >= 5 and first byte 17), applied to a CRC-verified sealed\n * extent BEFORE any decoder reference, reservation or map publication.\n * Do not include zswap-import-codec.h here: this neutral storage owner must\n * remain independently compilable without host LZ4/OpenSSL/Linux headers.\n * Profile validity alone is not source authentication or decompression.\n */\nstatic int original_stream_supported(const swapz_u8 *sealed_image,\n                                    const struct swapz_original_extent_record *record)\n{\n\treturn record->codec != SWAPZ_ORIGINAL_EXTENT_LZO1X ||\n\t       record->length < 5U || sealed_image[record->offset] != 17U;\n}\n\n"
    reviewed_guard = '\tif (!original_stream_supported(storage->image, &storage->record))\n\t\treturn -EOPNOTSUPP;\n'
    expected_legacy = historical_legacy.replace(helper_anchor, reviewed_helper + helper_anchor, 1)
    expected_legacy = expected_legacy.replace(lease_anchor, reviewed_guard + lease_anchor, 1)
    require(legacy.rstrip() + "\n#endif\n" == expected_legacy,
            "legacy source differs from historical implementation plus reviewed Round146 profile guard")
    require(len({m[0] for m in MUTANTS}) == len(MUTANTS), "mutation identities")
    for name, old, new in MUTANTS:
        require(legacy.count(old) == 1 and old != new, "legacy mutation anchor " + name)
    REPORT["preflight"] = "PASS"
    with tempfile.TemporaryDirectory(prefix="swapz-storage-") as tmp:
        tmp = Path(tmp)
        binary = tmp / "test"
        mutant = tmp / SOURCE.name
        for compiler, standard in (("gcc", "c2x"), ("clang", "c23")):
            baseline = compile_run(compiler, standard, SOURCE, binary, "baseline", work)
            match = re.fullmatch(r"PASS ROUND088_AGENT5 checks=(\d+) storage_bytes=(\d+) map_bytes=(\d+)\n",
                                 baseline.stdout)
            if baseline.returncode or not match or baseline.stderr:
                (work / "first-child-error.log").write_text(baseline.stderr + baseline.stdout)
                raise RuntimeError(f"{compiler}/baseline: execution failed (exit={baseline.returncode})")
            counts = list(map(int, match.groups()))
            results = {"checks": counts[0], "storage_bytes": counts[1],
                       "map_bytes": counts[2], "mutants": []}
            REPORT["compilers"][compiler] = results
            for name, old, new in MUTANTS:
                mutant.write_text(legacy.replace(old, new, 1) + boundary + shared)
                result = compile_run(compiler, standard, mutant, binary, name, work)
                if (result.returncode != 77 or result.stdout or
                    not re.fullmatch(r"SEMANTIC_FAIL line=\d+ [^\n]+\n", result.stderr)):
                    (work / "first-child-error.log").write_text(result.stderr + result.stdout)
                    raise RuntimeError(f"{compiler}/{name}: not semantic kill (exit={result.returncode})")
                results["mutants"].append({"name": name, "assertion": result.stderr.strip()})
            print(f"PASS {compiler} checks={counts[0]} storage={counts[1]} map={counts[2]} semantic_mutants={len(MUTANTS)}", flush=True)
    require(not git("status", "--porcelain", "--untracked-files=all"), "test modified checkout")

if __name__ == "__main__":
    os.umask(0o077)
    work = Path(sys.argv[1])
    work.mkdir(mode=0o700, parents=True, exist_ok=True)
    status = 0
    try:
        main(work)
    except RuntimeError as error:
        REPORT["first_error"] = str(error)[:320]
        status = 1
    except (OSError, subprocess.SubprocessError, UnicodeError):
        REPORT["first_error"] = "required operation unavailable"
        status = 1
    finally:
        REPORT["conclusion"] = "FAIL" if status else "PASS"
        (work / "results.json").write_text(json.dumps(REPORT, indent=2) + "\n")
        if status:
            print("ROUND088_AGENT5_FIRST_ERROR " + REPORT["first_error"], file=sys.stderr)
            print("Inspect private first-child-error.log if present; repair exact source, no unchanged rerun.", file=sys.stderr)
    raise SystemExit(status)
