#!/usr/bin/env python3
"""Rootless source-bound RAM lease and zero-physical-selector regression.

The imported module is the tracked production qualification driver; every
Git call, artifact read, remote observation and physical selector is mocked.
"""

from __future__ import annotations

from contextlib import ExitStack, redirect_stdout
import importlib.util
import io
import hashlib
import pwd
import json
from pathlib import Path
import stat
import struct
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
DRIVER = ROOT / "tests/tools/run-tests.py"
TESTED = "a" * 40
ADVANCED = "b" * 40
ARCHIVE = "c" * 40
RESTORED = "d" * 40
ARCHIVE_PARENT = "e" * 40
DIGEST = "f" * 64
IDENTITY = {"boot_sha256": "1" * 64, "kernel_sha256": "2" * 64}


def load_driver():
    spec = importlib.util.spec_from_file_location(
        "round013_real_make_test_driver", DRIVER)
    if spec is None or spec.loader is None:
        raise AssertionError("tracked make test driver unavailable")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


runner = load_driver()
probe_spec = importlib.util.spec_from_file_location(
    "ram_receipt_physical_probe", ROOT / "tests/tools/physical-swap-probe.py")
probe = importlib.util.module_from_spec(probe_spec)
probe_spec.loader.exec_module(probe)
selector_spec = importlib.util.spec_from_file_location(
    "ram_receipt_selector", ROOT / "tests/tools/algorithm-physical.py")
selector = importlib.util.module_from_spec(selector_spec)
selector_spec.loader.exec_module(selector)
identity_reader = runner.ram_qualification_identity
REAL_IDENTITY = identity_reader.current_identity


def completed(command, *, output=b"", exit_code=0):
    return subprocess.CompletedProcess(command, exit_code, output, b"")


def ram_result():
    artifacts = {
        "status": "AVAILABLE",
        "formatter_sha256": DIGEST,
        "module_sha256": DIGEST,
        "oracle_sha256": DIGEST,
    }
    return {
        "source_sha": TESTED,
        "tested_commit_sha": TESTED,
        "stages": [{"name": name, "status": "PASS", "exit_code": 0}
                   for name in runner.OFFICIAL_STAGE_NAMES],
        "qualified_artifacts": artifacts,
        "overall": "INCOMPLETE",
        "physical_qualification": {"overall": "NOT_RUN"},
    }


class SourceLeaseTests(unittest.TestCase):
    def setUp(self):
        self.head = TESTED
        self.tracking = TESTED
        self.source = TESTED
        self.remote = TESTED
        self.dirty = None
        self.branch = b"main\n"
        self.race = False
        self.remote_error = False
        self.selector = mock.Mock(return_value=completed(
            ["mocked-selector"], exit_code=2))
        self.patches = []

        def git_command(*args, **_kwargs):
            if args == ("symbolic-ref", "--quiet", "--short", "HEAD"):
                return completed(args, output=self.branch)
            if args == ("ls-remote", "--exit-code", "origin",
                        "refs/heads/main"):
                if self.remote_error:
                    return completed(args, exit_code=128)
                return completed(args, output=(
                    self.remote + "\trefs/heads/main\n").encode("ascii"))
            raise AssertionError("unexpected Git call: " + repr(args))

        def git_head(_run, reference):
            if reference == "HEAD":
                if self.race:
                    self.race = False
                    return ADVANCED
                return self.head
            if reference == "refs/remotes/origin/main":
                return self.tracking
            raise AssertionError("unexpected Git ref: " + reference)

        self.patch(runner, "_sync_git_runner", return_value=git_command)
        self.patch(runner, "_git_head", side_effect=git_head)
        self.patch(runner, "_remote_origin_url",
                   return_value="https://github.com/k1moradi/swapz.git")
        self.patch(runner, "git_sha", side_effect=lambda: self.source)
        self.patch(runner, "tracked_source_checkout_preflight",
                   side_effect=lambda: self.dirty)
        self.patch(runner.subprocess, "run", self.selector)

    def patch(self, obj, name, *args, **kwargs):
        patcher = mock.patch.object(obj, name, *args, **kwargs)
        patcher.start()
        self.addCleanup(patcher.stop)

    def launch(self):
        return runner.run_algorithm_physical_selector_if_leased(
            TESTED, {"SWAPZ_ALGORITHM_RAM_NONCE": "not-a-real-nonce"},
            io.StringIO(), expected_head_sha=TESTED)

    def test_clean_stable_source_reaches_only_mocked_selector(self):
        completed_trial, refusal, attempted = self.launch()
        self.assertIsNone(refusal)
        self.assertTrue(attempted)
        self.assertEqual(completed_trial.returncode, 2)
        self.selector.assert_called_once()
        self.assertIn("algorithm-physical.py",
                      self.selector.call_args.args[0][-1])

    def test_five_pass_ram_stages_do_not_override_advanced_source(self):
        self.assertEqual(len(ram_result()["stages"]), 5)
        self.source = ADVANCED
        self.assertEqual(self.launch()[1], "source_advanced_after_ram")
        self.selector.assert_not_called()

    def test_local_main_advanced_without_source_stamp_change(self):
        self.head = ADVANCED
        self.assertEqual(self.launch()[1], "main_not_aligned")
        self.selector.assert_not_called()

    def test_remote_main_advanced_after_last_fetch(self):
        self.remote = ADVANCED
        trial, refusal, attempted = self.launch()
        self.assertIsNone(refusal)
        self.assertTrue(attempted)
        self.assertEqual(trial.returncode, 2)
        self.selector.assert_called_once()

    def test_dirty_tracked_checkout_refused(self):
        self.dirty = {"reason": "uncommitted_tracked_source",
                      "changed_paths": ["src/kernel/dm-target.c"]}
        self.assertEqual(self.launch()[1], "tracked_source_dirty")
        self.selector.assert_not_called()

    def test_checkout_not_main_or_missing_source(self):
        self.branch = b"detached\n"
        self.assertEqual(self.launch()[1], "checkout_not_on_main")
        self.branch = b"main\n"
        self.source = "unknown"
        self.assertEqual(self.launch()[1], "source_advanced_after_ram")
        self.selector.assert_not_called()

    def test_source_race_during_second_identity_read(self):
        original = runner._git_head
        count = 0

        def raced(run, reference):
            nonlocal count
            if reference == "HEAD":
                count += 1
                if count == 2:
                    return ADVANCED
            return original(run, reference)

        self.patch(runner, "_git_head", side_effect=raced)
        self.assertEqual(self.launch()[1], "source_raced_after_ram")
        self.selector.assert_not_called()

    def test_remote_ref_unavailable_and_invalid_sha(self):
        self.remote_error = True
        trial, refusal, attempted = self.launch()
        self.assertIsNone(refusal)
        self.assertTrue(attempted)
        self.assertEqual(trial.returncode, 2)
        self.assertEqual(
            runner.algorithm_ram_source_lease_refusal("invalid"),
            "invalid_tested_source")
        self.selector.assert_called_once()

    def test_selector_execution_error_is_not_misreported_as_no_invocation(self):
        self.selector.side_effect = OSError("synthetic failed spawn")
        trial, reason, attempted = self.launch()
        self.assertIsNone(trial)
        self.assertEqual(reason, "physical_selector_execution_unavailable")
        self.assertTrue(attempted)
        self.selector.assert_called_once()


class EvidencePublicationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.result = ram_result()
        self.patch(runner.ram_qualification_identity, "current_identity",
                   return_value=IDENTITY)
        self.patches = []
        self.patch(runner, "ROOT", self.root)
        self.patch(runner, "git_result", return_value=completed(
            ["git", "rev-parse", "HEAD"], output=(TESTED+"\n").encode()))
        self.patch(runner, "git_sha", return_value=TESTED)
        # Freeze the observed final digest snapshot independently of the
        # mutable report under test; a later report edit must not move it.
        self.patch(runner, "qualification_artifact_digests",
                   return_value=dict(self.result["qualified_artifacts"]))
        self.patch(runner, "algorithm_ram_source_lease_refusal",
                   return_value=None)

    def patch(self, obj, name, *args, **kwargs):
        patcher = mock.patch.object(obj, name, *args, **kwargs)
        patcher.start()
        self.addCleanup(patcher.stop)
        return patcher

    def test_private_create_only_evidence_and_noncandidate_metadata(self):
        evidence, nonce = runner.write_algorithm_ram_development_evidence(
            self.result, IDENTITY)
        self.assertEqual(len(nonce), 32)
        self.assertEqual(stat.S_IMODE(evidence.stat().st_mode), 0o600)
        record = json.loads(evidence.read_text())
        self.assertEqual(record["schema"],
                         "swapz-algorithm-ram-development-evidence-v2")
        self.assertEqual(record["boot_kernel_identity"], IDENTITY)
        self.assertEqual(record["source_sha"], TESTED)
        self.assertEqual(len(record["stages"]), 5)
        self.assertEqual(record["artifact_sha256"]["module_sha256"], DIGEST)
        self.assertEqual(record["nonce"], nonce)
        self.assertEqual(record["head"], TESTED)
        self.assertEqual([p for p in evidence.parent.iterdir()
                          if p.name.startswith(".algorithm-ram-evidence.")],
                         [])
        evidence.unlink()

    def test_actual_producer_reader_same_boot_and_kernel_only(self):
        # Mock read-only OS boundaries, not identity collection or receipt I/O.
        boot = b"aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee\n"
        build_id = b"\xa1" * 20
        kernel = os.uname_result(("Linux", "private-host", "6.12.0", "#1", "x86_64"))

        def read_source(path, limit):
            if path == identity_reader._BOOT_ID:
                return boot
            if path == identity_reader._KERNEL_NOTES:
                return struct.pack("=III", 4, len(build_id), 3) + b"GNU\0" + build_id
            raise AssertionError("unexpected identity source")

        with mock.patch.object(identity_reader, "current_identity", wraps=REAL_IDENTITY), \
             mock.patch.object(identity_reader, "_read_bounded", side_effect=read_source), \
             mock.patch.object(identity_reader.os, "uname", return_value=kernel), \
             mock.patch.object(probe, "ROOT", self.root):
            binding = identity_reader.current_identity()
            self.assertTrue(identity_reader.valid_identity(binding))
            evidence, nonce = runner.write_algorithm_ram_development_evidence(
                self.result, binding)
            original = evidence.read_bytes()
            self.assertNotIn(boot.strip(), original)
            self.assertNotIn(build_id.hex().encode(), original)
            self.assertNotIn(b"private-host", original)

            def admit():
                return probe._read_algorithm_ram_development_evidence(
                    evidence, os.getuid(), TESTED, TESTED, nonce)

            self.assertEqual(admit()["outcome"], "MAKE_TEST_RAM_PASS")
            for replacement in (b"bbbbbbbb-bbbb-4ccc-8ddd-eeeeeeeeeeee\n", b"unknown"):
                with self.subTest(boot=replacement == b"unknown"):
                    old_boot, boot = boot, replacement
                    with self.assertRaisesRegex(probe.ProbeError, "boot/kernel"):
                        admit()
                    with self.assertRaisesRegex(ValueError, "boot/kernel"):
                        runner.write_algorithm_ram_development_evidence(self.result, binding)
                    self.assertEqual(evidence.read_bytes(), original)
                    boot = old_boot
            build_id = b"\xb2" * 20
            with self.assertRaisesRegex(probe.ProbeError, "boot/kernel"):
                admit()
            build_id = b"\xa1" * 20
            record = json.loads(original)
            for malformed in (None, {}, {"boot_sha256": "0" * 64,
                                         "kernel_sha256": "2" * 64},
                              {**binding, "extra": True}):
                evidence.write_text(json.dumps({**record, "boot_kernel_identity": malformed}))
                with self.assertRaisesRegex(probe.ProbeError, "boot/kernel"):
                    admit()
            del record["boot_kernel_identity"]
            record["schema"] = "swapz-algorithm-ram-development-evidence-v1"
            evidence.write_text(json.dumps(record))
            with self.assertRaisesRegex(probe.ProbeError, "does not match"):
                admit()
            evidence.write_bytes(original[:len(original) // 2])
            with self.assertRaisesRegex(probe.ProbeError, "unreadable"):
                admit()
            evidence.write_bytes(original)
            self.assertEqual(admit()["outcome"], "MAKE_TEST_RAM_PASS")

    def test_missing_malformed_or_torn_os_identity_refuses(self):
        boot = b"aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee\n"
        build_id = b"\xa1" * 20
        note = struct.pack("=III", 4, len(build_id), 3) + b"GNU\0" + build_id
        kernel = os.uname_result(("Linux", "private-host", "6.12.0", "#1", "x86_64"))
        for responses in ((boot, OSError("fixture unreadable notes")),
                          (boot, note[:-1]), (boot, note + note),
                          (boot, b"\0" * 12),
                          (boot, note, b"bbbbbbbb-bbbb-4ccc-8ddd-eeeeeeeeeeee\n")):
            with self.subTest(case=len(responses)), \
                 mock.patch.object(identity_reader, "current_identity", wraps=REAL_IDENTITY), \
                 mock.patch.object(identity_reader, "_read_bounded", side_effect=responses), \
                 mock.patch.object(identity_reader.os, "uname", return_value=kernel):
                with self.assertRaisesRegex(ValueError, "boot/kernel identity unavailable"):
                    identity_reader.current_identity()

    def test_actual_preconsent_and_privileged_reader_revalidate_artifacts_and_identity(self):
        # Files, receipt writer and reader are real; all privileged/host and
        # Git boundaries are mocked. Never discover or mutate a block device.
        artifacts = {"status": "AVAILABLE"}
        for key, relative, executable in probe.PHYSICAL_ARTIFACTS:
            path = self.root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            payload = key.encode()
            path.write_bytes(payload)
            path.chmod(0o700 if executable else 0o600)
            artifacts[key] = hashlib.sha256(payload).hexdigest()
        self.result["qualified_artifacts"] = artifacts
        info = self.root / "build/source-build-info.h"
        info.write_text(f'#define SWAPZ_BUILD_SOURCE_SHA "{TESTED}"\n'
                        '#define SWAPZ_BUILD_SOURCE_CLEAN 1\n')
        with ExitStack() as patches:
            patch = lambda obj, name, **kwargs: patches.enter_context(
                mock.patch.object(obj, name, **kwargs))
            patch(runner, "qualification_artifact_digests", return_value=artifacts)
            evidence, nonce = runner.write_algorithm_ram_development_evidence(
                self.result, IDENTITY)
            patches.enter_context(mock.patch.object(probe, "ROOT", self.root))
            patches.enter_context(mock.patch.object(selector, "ROOT", self.root))
            patch(probe, "_git", side_effect=lambda *args: "main" if args[0] ==
                  "symbolic-ref" else TESTED)
            patch(probe, "_has_non_report_worktree_changes", return_value=False)
            patch(probe, "_development_code_source_sha", return_value=TESTED)
            patch(probe, "_require_development_linux_abi")
            patch(probe, "_require_physical_host")
            patch(probe, "_require_development_canonical_main",
                  side_effect=AssertionError("remote lookup forbidden"))
            # Use actual reader via the selector's dynamic-import boundary.
            specification = mock.Mock()
            patch(selector.importlib.util, "spec_from_file_location",
                  return_value=specification)
            patch(selector.importlib.util, "module_from_spec", return_value=probe)
            owner = pwd.getpwuid(os.getuid()).pw_name
            # The suite is normally executed unprivileged. A root-only CI
            # wrapper may still test the owner comparison using a synthetic name.
            if owner == "root":
                owner = "fixture-owner"
                patch(pwd, "getpwnam", return_value=mock.Mock(pw_uid=os.getuid()))
            patches.enter_context(mock.patch.dict(os.environ, {"SUDO_USER": owner}))
            patch(probe.os, "geteuid", return_value=0)
            binding = patch(identity_reader, "current_identity", return_value=IDENTITY)
            args = ["--algorithm-ram-evidence", str(evidence),
                    "--algorithm-ram-nonce", nonce]

            def privileged():
                return probe.current_development_evidence(nonce, evidence)

            self.assertIsNone(selector._canonical_source_preflight(args))
            self.assertEqual(privileged()["development_evidence"]["outcome"],
                             "MAKE_TEST_RAM_PASS")
            for field in ("boot_sha256", "kernel_sha256"):
                binding.return_value = {**IDENTITY, field: "3" * 64}
                self.assertEqual(selector._canonical_source_preflight(args),
                                 "canonical_source_verification_unavailable")
                with self.assertRaisesRegex(probe.ProbeError, "boot/kernel"):
                    privileged()
            binding.return_value = IDENTITY
            artifact_path = self.root / probe.PHYSICAL_ARTIFACTS[0][1]
            artifact_path.write_bytes(b"drift")
            self.assertEqual(selector._canonical_source_preflight(args),
                             "canonical_source_verification_unavailable")
            with self.assertRaisesRegex(probe.ProbeError, "artifact digests differ"):
                privileged()

    def test_unavailable_or_drifted_stage_binding_never_creates_receipt(self):
        for binding in (None, {}, {**IDENTITY, "kernel_sha256": "3" * 64}):
            with self.subTest(binding=binding):
                with self.assertRaisesRegex(ValueError, "boot/kernel"):
                    runner.write_algorithm_ram_development_evidence(self.result, binding)
                self.assertFalse((self.root / "build/tests/algorithm-ram-evidence.json").exists())

    def test_missing_or_malformed_artifact_refused_without_file(self):
        for artifact in ({"status": "UNAVAILABLE"},
                         {**self.result["qualified_artifacts"],
                          "module_sha256": "not-a-hash"}):
            with self.subTest(artifact=artifact):
                self.result["qualified_artifacts"] = artifact
                with self.assertRaises(ValueError):
                    runner.write_algorithm_ram_development_evidence(
                        self.result, IDENTITY)
                self.assertFalse(
                    (self.root / "build/tests/algorithm-ram-evidence.json").exists())

    def test_digest_drift_after_ram_stage_refused(self):
        self.result["qualified_artifacts"]["module_sha256"] = "1" * 64
        with self.assertRaisesRegex(ValueError, "artifact digests changed"):
            runner.write_algorithm_ram_development_evidence(self.result, IDENTITY)
        self.assertFalse(
            (self.root / "build/tests/algorithm-ram-evidence.json").exists())

    def test_invalid_nonce_refused_without_evidence(self):
        self.patch(runner.os, "urandom", return_value=b"")
        with self.assertRaisesRegex(ValueError, "nonce unavailable"):
            runner.write_algorithm_ram_development_evidence(self.result, IDENTITY)
        self.assertFalse(
            (self.root / "build/tests/algorithm-ram-evidence.json").exists())

    def test_source_changed_while_evidence_prepared(self):
        self.patch(runner, "algorithm_ram_source_lease_refusal",
                   return_value="source_advanced_after_ram")
        with self.assertRaisesRegex(ValueError, "source lease refused"):
            runner.write_algorithm_ram_development_evidence(self.result, IDENTITY)
        self.assertFalse(
            (self.root / "build/tests/algorithm-ram-evidence.json").exists())

    def test_source_races_between_evidence_publication_and_selector(self):
        self.patch(runner, "algorithm_ram_source_lease_refusal",
                   side_effect=(None, "source_raced_after_ram"))
        evidence, _ = runner.write_algorithm_ram_development_evidence(
            self.result, IDENTITY)
        selector = mock.Mock()
        try:
            with mock.patch.object(runner.subprocess, "run", selector):
                trial, refusal, attempted = (
                    runner.run_algorithm_physical_selector_if_leased(
                        TESTED, {"SWAPZ_ALGORITHM_RAM_NONCE": "synthetic"},
                        io.StringIO()))
            self.assertIsNone(trial)
            self.assertEqual(refusal, "source_raced_after_ram")
            self.assertFalse(attempted)
            selector.assert_not_called()
        finally:
            evidence.unlink()

    def test_boolean_exit_code_is_not_an_integer_zero_stage(self):
        self.result["stages"][0]["exit_code"] = False
        with self.assertRaisesRegex(ValueError, "five exact PASS stages"):
            runner.write_algorithm_ram_development_evidence(self.result, IDENTITY)

    def test_atomic_replace_exception_never_leaks_temporary(self):
        original_report = self.root / "build/tests/algorithm-ram-evidence.json"
        original_report.parent.mkdir(parents=True)
        original_report.write_text("prior complete record\n")
        self.patch(runner.os, "replace",
                   side_effect=OSError("synthetic publication failed"))
        with self.assertRaises(OSError):
            runner.write_algorithm_ram_development_evidence(self.result, IDENTITY)
        self.assertEqual(original_report.read_text(), "prior complete record\n")
        self.assertEqual([p for p in original_report.parent.iterdir()
                          if p.name.startswith(".algorithm-ram-evidence.")],
                         [])

    def test_source_git_unavailable_never_creates_evidence(self):
        self.patch(runner, "git_result", return_value=None)
        with self.assertRaisesRegex(ValueError, "cannot identify current HEAD"):
            runner.write_algorithm_ram_development_evidence(self.result, IDENTITY)
        self.assertFalse(
            (self.root / "build/tests/algorithm-ram-evidence.json").exists())


class ReportArchiveTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.restored_tree = ARCHIVE_PARENT
        self.archived_blob = ADVANCED
        self.archive_parents = (ARCHIVE + " " + ARCHIVE_PARENT).encode() + b"\n"
        self.restore_parents = (RESTORED + " " + ARCHIVE).encode() + b"\n"
        self.notice = (
            "ARCHIVED_GIT: https://github.com/k1moradi/swapz/blob/" +
            ARCHIVE + "/test_results.json (report_commit=" + ARCHIVE +
            "; main_commit=" + RESTORED + "; tested=" + TESTED +
            "; canonical test_results.json unchanged)")
        subject = ("test: latest run for " + TESTED[:12] +
                   " [skip ci]").encode()

        def git_head(_run, ref):
            records = {
                "HEAD": RESTORED,
                "refs/remotes/origin/main": RESTORED,
                ARCHIVE + "^": ARCHIVE_PARENT,
                RESTORED + "^": ARCHIVE,
                ARCHIVE + ":test_results.json": self.archived_blob,
                RESTORED + "^{tree}": self.restored_tree,
                ARCHIVE_PARENT + "^{tree}": ARCHIVE_PARENT,
            }
            return records.get(ref)

        def run(*args):
            self.calls.append(args)
            if args[:3] == ("rev-list", "--parents", "-n"):
                return completed(args, output=(
                    self.archive_parents if args[-1] == ARCHIVE else
                    self.restore_parents))
            if args[:2] == ("diff-tree", "--no-commit-id"):
                return completed(args, output=b"test_results.json\n")
            if args[:3] == ("show", "-s", "--format=%B"):
                content = subject if args[-1] == ARCHIVE else (
                    subject + b"\n\nswapz-canonical-restore: true")
                return completed(args, output=content+b"\n")
            raise AssertionError("unexpected archive command")

        for name, patched in (
                ("_sync_git_runner", mock.Mock(return_value=run)),
                ("_git_head", mock.Mock(side_effect=git_head)),
                ("_is_git_ancestor", mock.Mock(return_value=True)),
                ("tracked_source_checkout_preflight", mock.Mock(
                    return_value=None))):
            patcher = mock.patch.object(runner, name, patched)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_exact_report_only_archive_and_restoration_are_reviewable(self):
        self.assertIsNone(runner.archived_pretrial_checkpoint_refusal(
            self.notice, TESTED, ADVANCED))
        self.assertGreaterEqual(len(self.calls), 5)

    def test_wrong_restoration_tree_blocks_physical_checkpoint(self):
        self.restored_tree = "9" * 40
        self.assertEqual(runner.archived_pretrial_checkpoint_refusal(
            self.notice, TESTED, ADVANCED),
            "archive_blob_or_restoration_mismatch")

    def test_malformed_receipt_and_wrong_blob_rejected(self):
        self.assertEqual(runner.archived_pretrial_checkpoint_refusal(
            "untrusted archive", TESTED, ADVANCED),
            "invalid_archive_receipt")
        self.assertEqual(runner.archived_pretrial_checkpoint_refusal(
            self.notice, TESTED, DIGEST[:40]),
            "archive_blob_or_restoration_mismatch")


if __name__ == "__main__":
    unittest.main(verbosity=2)
