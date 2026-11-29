#!/usr/bin/env python3
"""R122 A3: source-bound extracted target C, not native kernel execution/link."""
import argparse
import hashlib
from pathlib import Path
import re
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
TASK = "ff1d998ae36a630e2ab7f5b94e3d25ae8b5a0a58"
PRE = "ec6f76692f7b5a17d1c4427610b7a1badf799081"
POST = "94ee1133771ffa225f14912ba260df46d258874b"
EXTRACTED = "2e0f1eaab85e7e8c3b5d1ee41338b82eacb7b474"
FIXTURE = "3b9dac08f4983b44c9a83c208794715795554206"
HEADER = "ca3d7b3547c8970ebabc0a92a5c4bf0366bed3c2"
CORE_PATCH = "e43f70e1a08c90805af80aa3d6ffdc537cc5489d"
CANONICAL_HEADER = "2db4abcfe0c95b9acb4e632863c5ff13ee3bb0c3"
GUARD = "#if defined(SWAPZ_ROUND120_ORDINARY_FACTS_TEST) && defined(SWAPZ_ROUND121_ORDINARY_ORIGIN_TEST)"
NAMES = tuple("swapz_ordinary_target_" + name for name in (
    "scope_locked", "request", "origin_matches_locked", "refuse", "current", "map_generation",
    "publish", "read_generation", "read_note", "endio", "selected_locked",
    "admit_locked", "map_refusal"))


def require(condition, reason):
    if not condition:
        raise RuntimeError(reason)


def blob(data):
    return hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest()


def function(source, name):
    matches = list(re.finditer(r"(?m)^static (?:bool|void|int|u64) " + re.escape(name) +
                               r"\([^;]*?\)\n\{", source))
    require(len(matches) == 1, "function anchor " + name)
    start = matches[0].start()
    return source[start:source.index("\n}", matches[0].end()) + 2] + "\n"


def ordered(source, *anchors):
    offsets = [source.index(anchor) for anchor in anchors]
    require(offsets == sorted(set(offsets)), "ordering " + repr(anchors))


def verify_native_header(header, patch):
    require(blob(header) == HEADER and blob(patch) == CORE_PATCH, "header/overlay identities")
    marker = b"diff --git a/include/linux/swapz_ordinary_origin.h b/include/linux/swapz_ordinary_origin.h\n"
    require(patch.count(marker) == 1, "canonical header overlay")
    section = patch.split(marker, 1)[1].split(b"\ndiff --git ", 1)[0]
    canonical = b"\n".join(line[1:] for line in section.splitlines()
                            if line.startswith(b"+") and not line.startswith(b"+++ ")) + b"\n"
    require(blob(canonical) == CANONICAL_HEADER, "canonical header identity")
    start = b"struct dm_target;\n"
    end = b"u64 map_generation);"
    def declaration(value):
        first = value.index(start)
        last = value.index(end, first) + len(end)
        return value[first:last]
    require(declaration(header) == declaration(canonical), "host literal differs from canonical")
    require(header.count(b"#include <linux/swapz_ordinary_origin.h>") == 1 and
            b"#ifndef SWAPZ_ORDINARY_FACTS_HOST_TEST\n#include <linux/swapz_ordinary_origin.h>\n#else\n"
            + declaration(canonical) in header, "native header must forward, not redefine")


def extract(source, frozen):
    require(blob(source) == POST and blob(frozen) == PRE, "exact source identities")
    text = source.decode()

    def strip_guarded(value):
        depth = removed = 0
        inactive = []
        for line in value.splitlines(keepends=True):
            if depth:
                if re.match(r"^\s*#\s*if(?:def|ndef)?\b", line):
                    depth += 1
                if re.match(r"^\s*#\s*endif\b", line):
                    depth -= 1
                continue
            if line.rstrip("\n") == GUARD:
                depth = 1
                removed += 1
            else:
                inactive.append(line)
        require(not depth and removed == 16, "guard block census")
        return "".join(inactive)
    require(strip_guarded(text) == strip_guarded(frozen.decode()),
            "guard-off source differs from freeze")
    for owner in ("swapz_ordinary_target_admit_locked", "swapz_ordinary_target_current"):
        ordered(function(text, owner), "swapz_ordinary_target_request",
                "dm_swapz_ordinary_origin_snapshot", "swapz_ordinary_target_origin_matches_locked"
                if owner.endswith("admit_locked") else "observed.operation == saved->operation")
    ordered(function(text, "swapz_map"), "entry = dm_per_bio_data", "entry->ordinary_operation =",
            "if (map_refusal != DM_MAPIO_SUBMITTED)", "list_add_tail(&entry->list, &ctx->incoming)",
            "swapz_ordinary_target_admit_locked")
    ordered(function(text, "swapz_raw_write"), "finish_error = swapz_finish_raw",
            "swapz_preserve_first_error", "swapz_ordinary_target_publish")
    ordered(function(text, "swapz_lane_gap_sync_published"), "entry->published_ns = published_ns",
            "swapz_ordinary_target_publish")
    ordered(function(text, "swapz_finalize_inflight_write"), "swapz_engine_complete_batched_run",
            "swapz_ordinary_target_publish", "swapz_wait_raw_selected_preparation")
    ordered(function(text, "swapz_read"), "swapz_ordinary_target_read_generation",
            "error = swapz_copy_bio_accounted(bio, ctx->read_page, true,",
            "swapz_ordinary_target_read_note")
    ordered(function(text, "swapz_ordinary_target_publish"), "swapz_ordinary_facts_append",
            "dm_swapz_ordinary_map_note", "operation->map_generation = generation")
    ordered(function(text, "swapz_end_io"), "*error = errno_to_blk_status", "observation_endio:",
            "swapz_ordinary_target_endio", "return DM_ENDIO_DONE;\n}")
    require(not re.search(r"SWAPZ_ORD_FACT_(WRITE_COMPLETE|READ_COMPLETE)|swapz_ordinary_facts_mint\(", text),
            "target must not mint or emit original completion")
    require("dm_swapz_ordinary_map_note" not in function(text, "swapz_ordinary_target_endio"),
            "no clone note at completion")
    operation = re.search(r"(?ms)^struct swapz_ordinary_target_operation \{.*?^\};", text)
    require(operation, "operation type anchor")
    return (operation[0] + "\n" + "".join(function(text, name) for name in NAMES)).encode()


def run_host(actual, fixture, header):
    require(blob(actual) == EXTRACTED and blob(fixture.read_bytes()) == FIXTURE and
            blob(header.read_bytes()) == HEADER, "exact extraction/fixture/header identities")
    modes = tuple(dict.fromkeys(re.findall(r'MODE\("([^"]+)"\)', fixture.read_text())))
    require(len(modes) == 64, "case census")
    split = actual.index(b"\n};\n") + len(b"\n};\n")
    with tempfile.TemporaryDirectory(prefix="r122-a3-") as directory:
        scratch = Path(directory)
        (scratch / "actual-operation.h").write_bytes(actual[:split])
        (scratch / "actual-functions.h").write_bytes(actual[split:])
        (scratch / "native-ordinary-origin.h").write_bytes(header.read_bytes())
        for cc in ("gcc", "clang"):
            binary = scratch / cc
            version = subprocess.check_output([cc, "--version"], text=True).splitlines()[0]
            subprocess.run([cc, "-std=gnu11", "-Wall", "-Wextra", "-Werror", "-Wconversion", "-Wshadow",
                            "-fno-pie", "-no-pie", "-fsanitize=address,undefined", "-fno-sanitize-recover=all",
                            "-I" + str(scratch), str(fixture), "-o", str(binary)], check=True)
            checks = 0
            for mode in modes:
                result = subprocess.run([str(binary), mode], capture_output=True, timeout=20)
                match = re.fullmatch(rb"R122_A3_HOST_ONLY mode=" + mode.encode() + rb" checks=(\d+) AUTH=0\n",
                                     result.stdout)
                require(result.returncode == 0 and match and not result.stderr,
                        f"{cc} first failing case {mode} exit={result.returncode}")
                checks += int(match[1])
            print(f"R122_A3_HOST_ONLY {version}: cases={len(modes)} checks={checks} AUTH=0", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--extracted", type=Path,
                        help="exact connector-transported extraction; no local full-source check")
    parser.add_argument("--fixture", type=Path, default=ROOT / "tests/runtime/native/fixtures/round122-target-read.c")
    parser.add_argument("--header", type=Path, default=ROOT / "src/kernel/native-ordinary-origin.h")
    args = parser.parse_args()
    if args.extracted:
        actual = args.extracted.read_bytes()
        print("R122_A3 extraction identity only; no local full-source check", flush=True)
    else:
        source = (ROOT / "src/kernel/dm-target.c").read_bytes()
        frozen = subprocess.check_output(["git", "-C", str(ROOT), "show", TASK + ":src/kernel/dm-target.c"])
        actual = extract(source, frozen)
        patch = subprocess.check_output(["git", "-C", str(ROOT), "show",
                                         TASK + ":tests/tools/round121-original-bio-ordinary-facts.patch"])
        verify_native_header(args.header.read_bytes(), patch)
        print("R122_A3 exact guard-off, source call sites and canonical header PASS", flush=True)
    run_host(actual, args.fixture.resolve(), args.header.resolve())
    print("R122_A3_PASS_HOST_ONLY NATIVE_NOT_RUN AUTH=0", flush=True)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        raise SystemExit("R122_A3_FIRST_ERROR " + str(error)[:300]) from None
