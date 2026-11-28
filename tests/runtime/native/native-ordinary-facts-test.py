#!/usr/bin/env python3
"""Actual isolated recorder C with an explicit host primitive boundary only."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

FIXTURES = Path(__file__).resolve().parent / "fixtures"
SOURCE = FIXTURES / "native-ordinary-facts-host.c"
CASES = [("valid",), ("maximum",), ("late",), ("contention",), ("wrap",),
         ("loss",), ("late-entry",), ("canceled",), ("late-export",), ("late-joined",)]
CASES += [("invalid", str(index)) for index in range(36)]
CASES += [("limit", str(index)) for index in range(3)]
CASES += [("racing",)] * 20 + [("append-racing",)] * 20


class NativeOrdinaryFacts(unittest.TestCase):
    def run_compiler(self, compiler, sanitize):
        executable = shutil.which(compiler)
        if executable is None:
            self.fail(f"required host compiler unavailable: {compiler}")
        with tempfile.TemporaryDirectory(prefix="swapz-facts-") as directory:
            binary = Path(directory) / "recorder"
            command = [executable, "-std=gnu11", "-O2", "-g", "-Wall", "-Wextra",
                       "-Wconversion", "-Wshadow", "-Wstrict-prototypes",
                       "-Wmissing-prototypes", "-Werror", "-pthread",
                       "-DSWAPZ_ROUND120_ORDINARY_FACTS_TEST",
                       "-DSWAPZ_ORDINARY_FACTS_HOST_TEST", "-I", str(FIXTURES),
                       str(SOURCE), "-o", str(binary)]
            if sanitize:
                command += ["-fsanitize=address,undefined", "-fno-sanitize-recover=all",
                            "-fno-omit-frame-pointer", "-fno-pie", "-no-pie"]
            compilation = subprocess.run(command, capture_output=True, timeout=60)
            self.assertEqual(compilation.returncode, 0, f"{compiler} compilation failed")
            environment = dict(os.environ, ASAN_OPTIONS="detect_leaks=1:halt_on_error=1",
                               UBSAN_OPTIONS="halt_on_error=1")
            for index, case in enumerate(CASES):
                with self.subTest(compiler=compiler, sanitize=sanitize, case=case, index=index):
                    result = subprocess.run([str(binary), *case], capture_output=True,
                                            timeout=10, env=environment)
                    self.assertEqual(result.returncode, 0, "host recorder scenario failed")
                    self.assertEqual(result.stderr, b"")
                    self.assertEqual(result.stdout, b"PASS: actual recorder host scenario only\n")

    def test_gcc(self):
        self.run_compiler("gcc", False)

    def test_clang(self):
        self.run_compiler("clang", False)

    def test_gcc_sanitized(self):
        self.run_compiler("gcc", True)

    def test_clang_sanitized(self):
        self.run_compiler("clang", True)


if __name__ == "__main__":
    if os.geteuid() == 0:
        raise SystemExit("BLOCKED: run the recorder host regression unprivileged")
    unittest.main()
