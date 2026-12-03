#!/usr/bin/env python3
"""Archive directed actual-recorder raw exports, not a loaded kernel capture."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

root = Path(sys.argv[1])
output = Path(sys.argv[2])
preimage = Path(sys.argv[3])
assert os.geteuid() != 0

def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

fixture = load("fact_fixture", root / "tests/runtime/native/phase-a-ordinary-evidence-v3-test.py")
old = load("old", preimage / "phase-a-ordinary-evidence-v3.py")
manifest, capture = fixture.matched_fact_capture()
print("uid", os.geteuid(), "python", sys.version.split()[0])
print("baseline structural-only", json.dumps(old.validate(manifest, capture), sort_keys=True))
for compiler in ("gcc", "clang"):
    print(subprocess.check_output([compiler, "--version"], text=True).splitlines()[0])
    with tempfile.TemporaryDirectory() as directory:
        binary = fixture.compile_fact_fixture(Path(directory), compiler)
        print(compiler, "compile exit=0")
        for mode in ("matched", "stale"):
            proc = subprocess.run([str(binary), mode], capture_output=True, check=False,
                                  timeout=10, env=dict(os.environ, ASAN_OPTIONS="detect_leaks=1:halt_on_error=1", UBSAN_OPTIONS="halt_on_error=1"))
            (output / f"{compiler}-{mode}.stdout").write_bytes(proc.stdout)
            (output / f"{compiler}-{mode}.stderr").write_bytes(proc.stderr)
            print(compiler, mode, "recorder exit", proc.returncode, "stdout bytes", len(proc.stdout), "stderr bytes", len(proc.stderr))
            assert proc.returncode == 0 and not proc.stderr
            projection = fixture.project_fact_records(proc.stdout, manifest["scope"])
            receipt = fixture.fact_receipt(projection)
            paths = [Path(directory) / name for name in ("manifest", "capture", "records", "receipt")]
            for path, value in zip(paths, (manifest, capture, projection, receipt), strict=True):
                path.write_text(json.dumps(value), encoding="utf-8")
                path.chmod(0o600)
            check = subprocess.run([sys.executable, "-B", str(root / "tests/tools/phase-a-ordinary-evidence-v3.py"), *map(str, paths)], capture_output=True, timeout=10)
            (output / f"{compiler}-{mode}-cli.stdout").write_bytes(check.stdout)
            (output / f"{compiler}-{mode}-cli.stderr").write_bytes(check.stderr)
            print(compiler, mode, "collector exit", check.returncode, "result", check.stdout.decode().strip())
            assert check.returncode == (0 if mode == "matched" else 2) and not check.stderr
