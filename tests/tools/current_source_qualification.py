#!/usr/bin/env python3
"""Rootless current-source binding; reviewed pins are not historical pins."""
import hashlib
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

STANDARD = "docs/testing_standards.md"
MARKER = b"## Round128 A11 - reviewed current-source qualification"
SHA = re.compile(r"[0-9a-f]{40}\Z")


class SourceInputError(RuntimeError):
    """Only controlled repository-relative diagnostics, never raw Git stderr."""


def require(condition, reason):
    if not condition:
        raise SourceInputError(reason)


def git(root, *args):
    try:
        result = subprocess.run(["git", "--no-replace-objects", *args], cwd=root,
                                capture_output=True, timeout=30, check=False)
    except (OSError, subprocess.TimeoutExpired):
        raise SourceInputError("Git operation unavailable: " + args[0]) from None
    require(result.returncode == 0, "Git operation failed: " + args[0])
    return result.stdout


def blob(data):
    return hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest()


def verify_historical(root, pins, commit=None):
    for relative, expected in pins.items():
        if commit is not None:
            require(git(root, "rev-parse", commit + ":" + relative).decode().strip() == expected,
                    "historical pin mismatch: " + relative)
        require(git(root, "cat-file", "-t", expected) == b"blob\n",
                "historical blob unavailable: " + relative)


def verify_current(root, pins, environment=None):
    environment = os.environ if environment is None else environment
    commit = environment.get("GITHUB_SHA", "")
    require(SHA.fullmatch(commit) is not None and commit != "0" * 40,
            "exact checkout SHA missing or invalid")
    require(git(root, "rev-parse", "HEAD").decode().strip() == commit,
            "exact checkout SHA mismatch")
    require(not git(root, "status", "--porcelain", "--untracked-files=all"),
            "dirty checkout")
    for relative, expected in pins.items():
        require(git(root, "rev-parse", commit + ":" + relative).decode().strip() == expected,
                "reviewed current pin mismatch: " + relative)
        path = root / relative
        require(path.is_file() and not path.is_symlink() and blob(path.read_bytes()) == expected,
                "current working blob mismatch: " + relative)
    standard = root / STANDARD
    require(standard.is_file() and not standard.is_symlink(), "relevant standards missing")
    data = standard.read_bytes()
    require(MARKER in data.splitlines(), "relevant standards missing")
    require(git(root, "rev-parse", commit + ":" + STANDARD).decode().strip() == blob(data),
            "standards working blob mismatch")
    require(git(root, "rev-parse", "HEAD").decode().strip() == commit and
            not git(root, "status", "--porcelain", "--untracked-files=all"),
            "checkout changed during preflight")
    return commit


class BindingControls(unittest.TestCase):
    def test_controls(self):
        # Disposable synthetic repository, never the product checkout.
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            git(root, "init", "-q", "-b", "main")
            git(root, "config", "user.email", "test@example.invalid")
            git(root, "config", "user.name", "Rootless test")
            (root / "docs").mkdir()
            (root / STANDARD).write_bytes(b"historical standards\n")
            for path in ("source.c", "fixture.c", "helper.py"):
                (root / path).write_bytes(b"old\n")
            git(root, "add", ".")
            git(root, "commit", "-qm", "historical")
            old = git(root, "rev-parse", "HEAD").decode().strip()
            for path in ("source.c", "fixture.c", "helper.py"):
                (root / path).write_bytes(path.encode() + b"\n")
            git(root, "add", ".")
            git(root, "commit", "-qm", "current without standards")
            missing = git(root, "rev-parse", "HEAD").decode().strip()
            pins = {path: blob((root / path).read_bytes())
                    for path in ("source.c", "fixture.c", "helper.py")}
            with self.assertRaisesRegex(SourceInputError, "relevant standards missing"):
                verify_current(root, pins, {"GITHUB_SHA": missing})
            (root / STANDARD).write_bytes(b"historical standards\n" + MARKER + b"\n")
            git(root, "add", ".")
            git(root, "commit", "-qm", "relevant standards")
            current = git(root, "rev-parse", "HEAD").decode().strip()
            environment = {"GITHUB_SHA": current}
            self.assertEqual(verify_current(root, pins, environment), current)
            verify_historical(root, {"source.c": blob(b"old\n")}, old)
            with self.assertRaisesRegex(SourceInputError, "historical pin mismatch"):
                verify_historical(root, {"source.c": pins["source.c"]}, old)
            with self.assertRaisesRegex(SourceInputError, "exact checkout SHA mismatch"):
                verify_current(root, pins, {"GITHUB_SHA": old})
            with self.assertRaisesRegex(SourceInputError, "exact checkout SHA missing"):
                verify_current(root, pins, {})
            for path in pins:
                with self.subTest(path=path):
                    with self.assertRaisesRegex(SourceInputError, "reviewed current pin mismatch: " + path):
                        verify_current(root, pins | {path: blob(b"old\n")}, environment)
            (root / "source.c").write_bytes(b"uncommitted\n")
            with self.assertRaisesRegex(SourceInputError, "dirty checkout"):
                verify_current(root, pins, environment)
            with self.assertRaisesRegex(SourceInputError, "Git operation failed: rev-parse"):
                git(root, "rev-parse", "--verify", "not-a-commit")


if __name__ == "__main__":
    unittest.main()
