#!/usr/bin/env python3
"""R120 A3: exact target source/extracted C checks; not kernel runtime/link."""
import argparse
import hashlib
from pathlib import Path
import re
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
FREEZE = "7cb5e18a1af3f81551b0abab8a71aa184f3dd3a0"
PRE = "5ecc477dc6c795d89e2a67ad2f6424a94d314b2d"
POST = "a65289d6a049bba34dd8bd9d79b4f213f5ca725a"
EXTRACTED = "1dc2725543fd89b7d061f89d3121c8e79a7d9fe4"
FIXTURE = "5b16a7acc1bdc0a12b79130f6e3c38de11dea8e5"
GUARD = "#if defined(SWAPZ_ROUND120_ORDINARY_FACTS_TEST)"
NAMES = ("swapz_ordinary_target_scope_locked", "swapz_ordinary_target_refuse",
         "swapz_ordinary_target_current", "swapz_ordinary_target_publish",
         "swapz_ordinary_target_endio", "swapz_ordinary_target_selected_locked",
         "swapz_ordinary_target_admit_locked", "swapz_ordinary_target_map_refusal")
MODES = ("valid-raw", "valid-packed", "inactive", "outside", "read", "typed", "carrier",
         "multi-page", "split", "fua", "no-swap", "wrong-device", "no-scope", "bad-range",
         "stale-registration", "stale-owner", "stale-target", "bad-origin-status", "bad-clone-status",
         "no-live-route", "zero-mint", "refused-map", "multi-run", "wrong-slot", "shared-map",
         "typed-map", "zero-map", "zero-generation", "out-of-extent", "wrong-live-count", "bad-raw-length",
         "publish-refusal", "stale-before-publish", "split-before-publish", "completion-error",
         "early-endio", "stale-before-endio", "endio-refusal", "duplicate-publish", "stopped-before-publish")


def require(condition, reason):
    if not condition:
        raise RuntimeError(reason)


def blob(data):
    return hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest()


def function(source, name):
    matches = list(re.finditer(r"(?m)^(?:static )?(?:bool|void|int) " + re.escape(name) +
                               r"\([^;]*?\)\n\{", source))
    require(len(matches) == 1, "function anchor " + name)
    start = matches[0].start()
    return source[start:source.index("\n}", matches[0].end()) + 2] + "\n"


def ordered(source, *anchors):
    offsets = [source.index(anchor) for anchor in anchors]
    require(offsets == sorted(set(offsets)), "ordering " + repr(anchors))


def extract(source, frozen):
    require(blob(source) == POST and blob(frozen) == PRE, "actual source pins")
    text = source.decode()
    depth = removed = 0
    inactive = []
    for line in text.splitlines(keepends=True):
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
    require(not depth and removed == 14 and "".join(inactive).encode() == frozen,
            "guard-off source differs from freeze")
    ordered(function(text, "swapz_map"), "entry = dm_per_bio_data", "entry->ordinary_operation =",
            "if (map_refusal != DM_MAPIO_SUBMITTED)", "list_add_tail(&entry->list, &ctx->incoming)",
            "swapz_ordinary_target_admit_locked")
    ordered(function(text, "swapz_raw_write"), "finish_error = swapz_finish_raw", "swapz_preserve_first_error",
            "swapz_ordinary_target_publish")
    ordered(function(text, "swapz_lane_gap_sync_published"), "entry->published_ns = published_ns",
            "swapz_ordinary_target_publish")
    ordered(function(text, "swapz_finalize_inflight_write"), "swapz_engine_complete_batched_run",
            "swapz_ordinary_target_publish", "swapz_wait_raw_selected_preparation")
    ordered(function(text, "swapz_end_io"), "*error = errno_to_blk_status", "observation_endio:",
            "swapz_ordinary_target_endio", "return DM_ENDIO_DONE;\n}")
    require("EXPORT_SYMBOL_GPL(swapz_ordinary" not in text and
            "SWAPZ_ORD_FACT_READ_COMPLETE" not in text, "unproved read/export")
    operation = re.search(r"(?ms)^struct swapz_ordinary_target_operation \{.*?^\};", text)
    require(operation, "operation type anchor")
    return (operation[0] + "\n" + "".join(function(text, name) for name in NAMES)).encode()


def run_host(actual, fixture):
    require(blob(actual) == EXTRACTED and blob(fixture.read_bytes()) == FIXTURE,
            "exact extraction/fixture pins")
    split = actual.index(b"\n};\n") + len(b"\n};\n")
    with tempfile.TemporaryDirectory(prefix="r120-a3-") as directory:
        scratch = Path(directory)
        (scratch / "actual-operation.h").write_bytes(actual[:split])
        (scratch / "actual-functions.h").write_bytes(actual[split:])
        for cc in ("gcc", "clang"):
            binary = scratch / cc
            version = subprocess.check_output([cc, "--version"], text=True).splitlines()[0]
            subprocess.run([cc, "-std=gnu11", "-Wall", "-Wextra", "-Werror", "-Wconversion", "-Wshadow",
                            "-fno-pie", "-no-pie", "-fsanitize=address,undefined", "-fno-sanitize-recover=all",
                            "-I" + str(scratch), str(fixture), "-o", str(binary)], check=True)
            checks = 0
            for mode in MODES:
                result = subprocess.run([str(binary), mode], capture_output=True, timeout=20)
                match = re.fullmatch(rb"R120_A3_HOST_ONLY mode=" + mode.encode() + rb" checks=(\d+) AUTH=0\n",
                                     result.stdout)
                require(result.returncode == 0 and match and not result.stderr,
                        f"{cc} first failing case {mode} exit={result.returncode}")
                checks += int(match[1])
            print(f"R120_A3_HOST_ONLY {version}: cases={len(MODES)} checks={checks} AUTH=0", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--extracted", type=Path,
                        help="exact connector-transported extraction; no full source/guard-off claim")
    parser.add_argument("--fixture", type=Path, default=ROOT / "tests/runtime/native/fixtures/round120-target-ordinary-facts.c")
    args = parser.parse_args()
    if args.extracted:
        actual = args.extracted.read_bytes()
        print("R120_A3 source extraction pin only; full source audit not run locally", flush=True)
    else:
        source = (ROOT / "src/kernel/dm-target.c").read_bytes()
        frozen = subprocess.check_output(["git", "-C", str(ROOT), "show", FREEZE + ":src/kernel/dm-target.c"])
        actual = extract(source, frozen)
        print("R120_A3 exact guard-off and actual source call sites PASS", flush=True)
    run_host(actual, args.fixture.resolve())
    print("R120_A3_PASS_HOST_ONLY NATIVE_NOT_RUN AUTH=0", flush=True)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        raise SystemExit("R120_A3_FIRST_ERROR " + str(error)[:300]) from None
