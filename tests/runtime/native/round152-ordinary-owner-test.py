#!/usr/bin/env python3
"""Rootless source-composed recorder owner lifetime, not native authority."""
import os
from pathlib import Path
import subprocess
import tempfile

FIXTURE = Path(__file__).resolve().parent / "fixtures/native-ordinary-facts-host.c"
CASES = ("owner-positive", "owner-deferred", "owner-failed-join", "owner-duplicate",
         "owner-overflow", "owner-late-entrant", "owner-record-overflow", "owner-canceled-deferred")


def run():
    if os.geteuid() == 0:
        raise SystemExit("BLOCKED: run unprivileged")
    with tempfile.TemporaryDirectory(prefix="swapz-r152-owner-") as directory:
        binary = str(Path(directory) / "owner")
        for compiler in ("gcc", "clang"):
            for sanitized in (False, True):
                command = [compiler, "-std=gnu11", "-O2", "-g", "-Wall", "-Wextra",
                           "-Wconversion", "-Wshadow", "-Wstrict-prototypes",
                           "-Wmissing-prototypes", "-Werror", "-pthread",
                           "-DSWAPZ_ROUND120_ORDINARY_FACTS_TEST", "-DSWAPZ_ORDINARY_FACTS_HOST_TEST",
                           "-DSWAPZ_ROUND152_OWNER_TEST", "-I", str(FIXTURE.parent),
                           str(FIXTURE), "-o", binary]
                if sanitized:
                    command += ["-fsanitize=address,undefined", "-fno-sanitize-recover=all",
                                "-fno-omit-frame-pointer", "-fno-pie", "-no-pie"]
                print(f"compile {compiler} sanitized={sanitized}", flush=True)
                subprocess.run(command, check=True, timeout=60)
                for case in CASES:
                    print(f"{compiler} sanitized={sanitized} {case}", flush=True)
                    subprocess.run([binary, case], check=True, timeout=10,
                                   env=dict(os.environ, ASAN_OPTIONS="detect_leaks=1:halt_on_error=1",
                                            UBSAN_OPTIONS="halt_on_error=1"))


if __name__ == "__main__":
    run()
