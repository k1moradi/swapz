#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Run unchanged R145 block-first corpus on the verified current kernel, with a test-only measured capacity hook."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shlex
import subprocess

ROOT = Path(__file__).resolve().parents[4]
CODEC = ROOT / "tests/runtime/native/codec"
KERNEL = ROOT / "src/kernel"
TREE = "a395df4090499df47f9457b3eb2392f174a66924"
HISTORICAL = {"block-first-selection.c": "ccaf8215406e9416e1c8125b632dc47d3542a7bb",
              "block-first-selection.sh": "9ce8515bad332d7d94b4371e340a35ce7087fa57",
              "block-first-selection-summary.py": "cfdcd741ce8d88156665a29f3213d763ade236ac"}


def require(condition, reason):
    if not condition:
        raise RuntimeError(reason)


def run(command, **kwargs):
    command = [str(x) for x in command]
    print("+", shlex.join(command), flush=True)
    result = subprocess.run(command, cwd=ROOT, timeout=90, **kwargs)
    print("exit", result.returncode, flush=True)
    require(result.returncode == 0, "command failed: " + shlex.join(command))


def git(*args):
    return subprocess.check_output(("git", "--no-replace-objects", *args), cwd=ROOT, timeout=90).decode().strip()


def blob(data):
    return hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()


def same_window_sources(output):
    """Compose only a private plan call in a temporary test translation unit.

    The engine writer, staging, completion and failure paths remain exact.
    No generated source is compiled into the product or historical fixture.
    """
    mapping = CODEC.parent / "mapping"
    for path in (KERNEL / "engine.c", KERNEL / "authority.c", mapping / "round148-same-window.h"):
        require(blob(path.read_bytes()) == git("rev-parse", "HEAD:" + str(path.relative_to(ROOT))),
                "same-window source drift: " + str(path))

    def replace_once(source, old, new):
        require(source.count(old) == 1, "same-window composition anchor: " + old[:80])
        return source.replace(old, new, 1)

    engine_source = (KERNEL / "engine.c").read_text()
    engine_source = replace_once(engine_source, '#include "engine.h"\n',
        '#include "engine.h"\nstatic int round148_plan(struct swapz_engine *, const struct swapz_compressed_page *, swapz_u8, swapz_u8, swapz_u8 *);\n')
    old_plan = ('error = swapz_engine_plan_bounded_policy(pages, compressed_count,\n'
                '\t\t\t\t\t\tplan_read_blocks,\n'
                '\t\t\t\t\t\te->plan_classes, e->plan_takes,\n'
                '\t\t\t\t\t\t&extent_count, 1, 1,\n'
                '\t\t\t\t\t\te->authority->next_block);')
    engine_source = replace_once(engine_source, old_plan,
        'error = round148_plan(e, pages, compressed_count, plan_read_blocks, &extent_count);')
    composed_engine = output / "same-window-engine.c"
    composed_engine.write_text(engine_source)
    allocator = (mapping / "allocator-admission.c").read_text()
    allocator = replace_once(allocator, '#include "../../../../src/kernel/engine.c"', f'#include "{composed_engine}"')
    allocator = replace_once(allocator, '#include "../../../../src/kernel/authority.c"', f'#include "{KERNEL / "authority.c"}"')
    allocator = replace_once(allocator, 'static int compare_capacity(', '#include "round148-same-window.h"\n\nstatic int compare_capacity(')
    allocator = replace_once(allocator, 'totals->chosen_payload_reads += chosen->payload_reads;',
        'totals->chosen_payload_reads += chosen->payload_reads;\n'
        '\tCHECK(same_observe(pages, baseline, &oracle, totals == &tiny_totals ? &same_tiny : '
        'totals == &matched_totals ? &same_matched : totals == &directed_totals ? &same_directed : &same_real) == 0);')
    allocator = replace_once(allocator, 'CHECK(match_alternative(pages, count, cap, cursor, &directed_totals, &choice) == 0);',
        'CHECK(match_alternative(pages, count, cap, cursor, &directed_totals, &choice) == 0);\n'
        '\t\tCHECK(same_directed_execute(pages, count, cap, cursor) == 0);')
    allocator = replace_once(allocator, 'print_capacity("matched", &matched_totals);',
        'print_capacity("matched", &matched_totals);\n'
        '\tsame_print("tiny", &same_tiny); same_print("matched", &same_matched); same_print("directed", &same_directed);\n'
        '\tCHECK(same_tiny.selected == 0 && same_matched.selected == 0 && same_directed.executed > 0);\n'
        '\tfprintf(stderr, "R148_SAME_WINDOW_SCRATCH choice=%zu execution=%zu suffix_quote=%zu retained_raw_new=0\\n", sizeof(struct capacity_choice), sizeof(struct same_window_execution), sizeof(struct placement));')
    composed_allocator = output / "same-window-allocator.c"
    composed_allocator.write_text(allocator)
    corpus = (CODEC / "round147-capacity-corpus.c").read_text()
    corpus = replace_once(corpus, '#include "../mapping/allocator-admission.c"', f'#include "{composed_allocator}"')
    corpus = replace_once(corpus, '++exact_raw_alternatives;', '''++exact_raw_alternatives;
    {
        struct capacity_choice same_choice;
        struct selection same_baseline;
        unsigned same_cold = 0, same_scan = 0;
        CHECK(fixture(cursor) == 0);
        CHECK(select_placement(pages, count, cap, &same_baseline) == 0);
        CHECK(choose_same_window(pages, &same_baseline, &same_choice) == 0);
        if (same_choice.split) {
            CHECK(same_verify_placement(pages, &same_baseline, &same_choice, &same_real) == 0);
            CHECK(verify_originals(pages, count, cap, original_bytes, &same_cold, &same_scan) == 0);
            CHECK(same_cold <= baseline_cold && same_scan <= baseline_scan);
            same_real.baseline_cold += baseline_cold; same_real.chosen_cold += same_cold;
            same_real.baseline_scan += baseline_scan; same_real.chosen_scan += same_scan;
            fprintf(stderr, "R148_REAL_WITNESS count=%u cap=%u cursor=%u natural_cut=%u M=%u C_before=%u C_after=%u requests=%u cold=%u/%u scan=%u/%u\\n",
                    count,cap,cursor,same_choice.split,same_choice.placement.extents,capacity(&same_baseline.compressed),capacity(&same_choice.placement),same_choice.placement.requests,baseline_cold,same_cold,baseline_scan,same_scan);
        }
    }''')
    corpus = replace_once(corpus, 'free(disk.storage); disk.storage = NULL;',
        'same_print("real", &same_real); CHECK(same_real.executed == same_real.selected && same_real.executed > 0);\n'
        '\tfree(disk.storage); disk.storage = NULL;')
    composed_corpus = output / "same-window-corpus.c"
    composed_corpus.write_text(corpus)
    for path in (composed_engine, composed_allocator, composed_corpus):
        print("composed test source", path.name, blob(path.read_bytes()), flush=True)
    return mapping, composed_allocator, composed_corpus


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--cc", choices=("gcc", "clang"), required=True)
    parser.add_argument("--sanitizer", action="store_true")
    parser.add_argument("--same-window", action="store_true", help="test-only same-window capacity plan through actual writer")
    options = parser.parse_args()
    output = options.output.resolve()
    require(output != ROOT and ROOT not in output.parents, "external output required")
    require(not output.exists() or (output.is_dir() and not any(output.iterdir())), "empty output required")
    require(git("branch", "--show-current") == "main", "local main required")
    require(git("rev-parse", "HEAD:src/kernel") == TREE, "current kernel tree drift")
    require(not git("status", "--porcelain", "--", "src/kernel"), "current kernel working drift")
    for name, digest in HISTORICAL.items():
        require(blob((CODEC / name).read_bytes()) == digest, "historical runner drift: " + name)
    current_inputs = (CODEC / "round147-capacity-corpus.c", Path(__file__).resolve(),
                      CODEC.parent / "mapping/allocator-admission.c")
    for path in current_inputs:
        require(blob(path.read_bytes()) == git("rev-parse", "HEAD:" + str(path.relative_to(ROOT))),
                "current fixture drift: " + str(path))
    output.mkdir(parents=True, exist_ok=True, mode=0o700)
    source = (CODEC / "block-first-selection.c").read_text()
    declaration = '''\nextern int round147_capacity_corpus(const struct swapz_compressed_page *, unsigned, unsigned, unsigned, unsigned, const swapz_u8 (*)[SWAPZ_BLOCK_BYTES], unsigned, unsigned, unsigned, unsigned, unsigned);
extern int round147_capacity_finish(void);
'''
    anchor = '#include "predictor-route.h"\n'
    require(source.count(anchor) == 1, "declaration anchor")
    source = source.replace(anchor, anchor + declaration, 1)
    anchor = 'm->scan=reads;m->read_requests=read_requests;'
    require(source.count(anchor) == 1, "measurement anchor")
    source = source.replace(anchor, anchor + '''\n if(policy==DEFAULT)CHECK(round147_capacity_corpus(ordered,ordered_count,m->compressed,cap,cursor,&corpus[cohort][window],count,FIRST_SLOT,m->m,m->capacity,m->requests)==0);''', 1)
    anchor = 'free(workspace);fprintf(stderr,"PASS: matched RAM placements, COW generation and guarded decode\\n");'
    require(source.count(anchor) == 1, "final summary anchor")
    source = source.replace(anchor, 'CHECK(round147_capacity_finish()==0);' + anchor, 1)
    generated = output / "composed-corpus.c"
    generated.write_text(source)
    print("current kernel", TREE, "source blob", blob(source.encode()), "local head", git("rev-parse", "HEAD"), flush=True)
    flags = ["-std=c11", "-Wall", "-Wextra", "-Werror", "-I", KERNEL]
    if options.sanitizer:
        flags += ["-O1", "-g", "-fsanitize=address,undefined", "-fno-sanitize-recover=all", "-fno-omit-frame-pointer"]
    else:
        flags += ["-O2"]
    arch = {"x86_64": (("sse2", "-msse2"), ("avx2", "-mavx2"), ("avx512", "-mavx512f")),
            "aarch64": (("neon", ""),)}[os.uname().machine]
    objects = []
    for name, flag in arch:
        obj = output / f"predictor-{name}.o"
        run([options.cc, *flags, *([flag] if flag else []), "-c", KERNEL / f"predictor-{name}.c", "-o", obj])
        objects.append(obj)
    binary = output / "block-first-capacity"
    corpus_source = CODEC / "round147-capacity-corpus.c"
    if options.same_window:
        mapping, allocator_source, corpus_source = same_window_sources(output)
        flags += ["-I", mapping]
        allocator_binary = output / "same-window-allocator"
        run([options.cc, *flags, allocator_source, KERNEL / "codec.c", "-o", allocator_binary])
    run([options.cc, *flags, generated, corpus_source, KERNEL / "codec.c", KERNEL / "predictor.c", *objects, "-llz4", "-o", binary])
    env = os.environ | {"ASAN_OPTIONS": "detect_leaks=1:halt_on_error=1", "UBSAN_OPTIONS": "halt_on_error=1"}
    if options.same_window:
        with (output / "same-window-allocator.log").open("w") as stream:
            run(["/usr/bin/time", "-f", "elapsed=%e rss_kib=%M exit=%x", "timeout", "90s", allocator_binary], stdout=stream, stderr=subprocess.STDOUT, env=env)
    with (output / "corpus.bin").open("wb") as stream:
        run([binary, "--corpus"], stdout=stream, env=env)
    print("corpus SHA256", hashlib.sha256((output / "corpus.bin").read_bytes()).hexdigest(), flush=True)
    cpu = min(os.sched_getaffinity(0))
    with (output / "trial.csv").open("w") as csv, (output / "trial.log").open("w") as log:
        run(["/usr/bin/time", "-f", "elapsed=%e rss_kib=%M exit=%x", "timeout", "90s", "taskset", "-c", str(cpu), binary], stdout=csv, stderr=log, env=env)
    # The unchanged R145 CSV validator must still accept every old row.
    spec = importlib.util.spec_from_file_location("historical_validator", CODEC / "block-first-selection-summary.py")
    require(spec is not None and spec.loader is not None, "historical validator unavailable")
    validator = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(validator)
    summary, identities = validator.summarize(output / "trial.csv")
    (output / "summary.json").write_text(json.dumps({"round":147, "kernel_tree":TREE,
        "historical_assertions_passed":True,"identity_rows":len(identities),"measurements":summary}, indent=2)+"\n")
    require("REAL_CAPACITY_PASS" in (output / "trial.log").read_text(), "missing new corpus proof")


if __name__ == "__main__":
    main()
