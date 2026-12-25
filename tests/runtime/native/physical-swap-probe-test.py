#!/usr/bin/env python3
import hashlib
import io
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import errno
import ast
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import struct
import stat
from types import SimpleNamespace
import tempfile
import time
import unittest
from unittest import mock

# Only against a hang: on a busy computer a helper program can start very late.
HANG_GUARD_SECONDS = 180


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "tools/physical-swap-probe.py"
SPEC = importlib.util.spec_from_file_location("physical_swap_probe", SCRIPT)
probe = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(probe)

REAL_RUNTIME_STATE_BASE = probe._runtime_state_base
REAL_LEGACY_RECOVERY_BASE = probe._legacy_recovery_base
REAL_ALGORITHM_RUNTIME_BASE = probe._algorithm_runtime_base
REAL_PARTITION_LOCK = probe._partition_lock
REAL_PATH_READ_TEXT = Path.read_text
REAL_PATH_IS_FILE = Path.is_file
REAL_PATH_EXISTS = Path.exists


def build_swap_header(device_bytes, *, bad_pages=(), byteorder="little",
                      last_page=None):
    header = bytearray(probe.PAGE_BYTES)
    complete_pages = device_bytes // probe.PAGE_BYTES
    if last_page is None:
        last_page = complete_pages - 1
    header[probe.SWAP_VERSION_OFFSET:probe.SWAP_VERSION_OFFSET + 4] = (
        1).to_bytes(4, byteorder)
    header[probe.SWAP_LAST_PAGE_OFFSET:probe.SWAP_LAST_PAGE_OFFSET + 4] = (
        last_page).to_bytes(4, byteorder)
    header[probe.SWAP_BAD_PAGES_OFFSET:probe.SWAP_BAD_PAGES_OFFSET + 4] = (
        len(bad_pages)).to_bytes(4, byteorder)
    for index, page in enumerate(bad_pages):
        offset = probe.SWAP_BAD_PAGE_LIST_OFFSET + index * 4
        header[offset:offset + 4] = int(page).to_bytes(4, byteorder)
    header[-len(probe.SWAP_SIGNATURE):] = probe.SWAP_SIGNATURE
    return bytes(header)


class PhysicalSwapProbeTests(unittest.TestCase):
    def setUp(self):
        # Recover-state tests use a private synthetic base, never the host's
        # real physical-recovery directory. Explicit base/lock tests override.
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.recovery_base = Path(temporary.name)
        # Synthetic recovery fixtures must not inherit a real host module.
        # Tests that exercise module ownership explicitly override this view.
        def fixture_exists(path):
            if str(path) == "/sys/module/dm_swapz":
                return False
            return REAL_PATH_EXISTS(path)

        module_presence = mock.patch.object(
            probe.Path, "exists", new=fixture_exists)
        module_presence.start()
        self.addCleanup(module_presence.stop)
        runtime_constant = mock.patch.object(
            probe, "ALGORITHM_RUNTIME_BASE", self.recovery_base)
        runtime_constant.start()
        self.addCleanup(runtime_constant.stop)
        for name, replacement in (
            ("_runtime_state_base", lambda target=None: self.recovery_base),
            ("_algorithm_runtime_base", lambda: self.recovery_base),
            ("_state_run_directory", lambda path, run_id=None: Path(path)),
            ("_partition_lock",
             lambda partuuid, base=None: os.open(os.devnull, os.O_RDONLY)),
        ):
            patch = mock.patch.object(probe, name, replacement)
            patch.start()
            self.addCleanup(patch.stop)

    def test_privileged_source_refusal_marker_is_exact_and_identity_free(self):
        arguments = ["run", "--development-only", "--algorithm-real-swap"]
        error = probe.ProbeError(
            "canonical main contains changed source after qualification")
        marker = probe._privileged_algorithm_source_admission_marker(
            error, arguments)
        self.assertEqual(
            marker,
            "PHYSICAL_ALGORITHM_SOURCE_ADMISSION="
            "privileged_canonical_source_advanced")
        for arguments_without_gate in (
                ["plan", "--development-only", "--algorithm-real-swap"],
                ["run", "--development-only"],
                ["run", "--algorithm-real-swap"],
                []):
            self.assertIsNone(
                probe._privileged_algorithm_source_admission_marker(
                    error, arguments_without_gate))
        self.assertIsNone(
            probe._privileged_algorithm_source_admission_marker(
                probe.ProbeError("private path or other gate"), arguments))

    def test_privileged_probe_refuses_partition_on_root_physical_parent(self):
        """A sibling root partition is not safe even when directly invoked."""
        def run(command, **_kwargs):
            if command[0] == "findmnt":
                return SimpleNamespace(stdout="/dev/sda3\n")
            if command[0] == "lsblk":
                return SimpleNamespace(stdout="8:3\n8:0\n")
            self.fail("unexpected read-only topology command")

        with mock.patch.object(probe, "_run", side_effect=run), \
             mock.patch.object(probe, "_physical_parent_identity",
                               return_value="8:0"):
            with self.assertRaisesRegex(
                    probe.ProbeError, "shares the root filesystem physical parent"):
                probe._require_root_not_on_target(8, 4)
        with mock.patch.object(probe, "_run", side_effect=run), \
             mock.patch.object(probe, "_physical_parent_identity",
                               return_value="8:0"):
            self.assertTrue(probe._require_root_not_on_target(
                8, 4, allow_shared_parent=True))
        with mock.patch.object(probe, "_run", side_effect=run), \
             mock.patch.object(probe, "_physical_parent_identity",
                               return_value="8:16"):
            self.assertFalse(probe._require_root_not_on_target(8, 17))
        with mock.patch.object(probe, "_run", side_effect=run), \
             mock.patch.object(probe, "_physical_parent_identity",
                               return_value="8:0"):
            with self.assertRaisesRegex(
                    probe.ProbeError, "contains or backs the root filesystem"):
                probe._require_root_not_on_target(8, 3)

    def test_physical_run_checks_ram_only_metadata_before_probe(self):
        # Production metadata is already RAM-only, so the gate must execute
        # and then permit the normal device-specific admission path.
        with mock.patch.object(
                probe, "_require_ram_only_metadata_for_physical_run") as gate, \
             mock.patch.object(probe, "run_probe") as run_probe:
            self.assertEqual(probe.main([
                "run", "--device", "/dev/swapz-synthetic",
                "--confirm-device", "/dev/swapz-synthetic",
                "--development-only", "--algorithm-real-swap",
            ]), 0)
            gate.assert_called_once_with()
            run_probe.assert_called_once()

    def test_pending_algorithm_cleanup_uses_runtime_state_only(self):
        # New algorithm trials must not inspect/provision persistent recovery
        # storage merely to determine that no same-boot trial is pending.
        with mock.patch.object(
                probe, "_legacy_recovery_base",
                side_effect=AssertionError("persistent recovery consulted")), \
             mock.patch.object(probe.os, "geteuid", return_value=0), \
             mock.patch.object(probe, "recover") as restore:
            self.assertEqual(probe.main(["recover-pending"]), 0)
            restore.assert_not_called()

    def test_pending_owned_recovery_retains_recovery_required_status(self):
        with mock.patch.object(probe.os, "geteuid", return_value=0), \
             mock.patch.object(
                 probe, "recover_pending_algorithm_trial",
                 side_effect=probe.RecoveryRequiredError(
                     "authenticated owned recovery did not finish")):
            with self.assertRaises(probe.RecoveryRequiredError) as refusal:
                probe.main(["recover-pending"])
            self.assertEqual(
                probe._terminal_error_status(refusal.exception),
                ("RECOVERY_REQUIRED", 3))

    def test_automatic_recovery_refuses_multiple_or_foreign_markers(self):
        one = self.recovery_base / "partition-11111111-01.active"
        two = self.recovery_base / "partition-22222222-01.active"
        with mock.patch.object(probe, "recover") as recovery:
            self.assertFalse(probe.recover_pending_algorithm_trial())
            one.write_text("{}")
            two.write_text("{}")
            with self.assertRaisesRegex(
                    probe.RecoveryRequiredError, "multiple recovery markers"):
                probe.recover_pending_algorithm_trial()
            recovery.assert_not_called()
            two.unlink()
            with self.assertRaisesRegex(
                    probe.RecoveryRequiredError, "trusted root-owned"):
                probe.recover_pending_algorithm_trial()
            recovery.assert_not_called()

    def test_shared_root_development_plan_binds_scope_and_target_without_recovery(self):
        target = {
            "major": 8, "minor": 4, "partuuid": "7fb9401d-04",
            "size_bytes": 16 * 1024 ** 3,
            "parent_major_minor": "8:0",
            "root_same_physical_parent": True,
        }
        evidence = {"source_sha": "a" * 40}
        plan = {
            "schema": "swapz-primary-plan-v1",
            "control_build_source_clean": True,
            "control_build_source_sha": evidence["source_sha"],
            "target_config_read": True,
            "target_partuuid": target["partuuid"],
            "target_device_preflight": True,
            "target_device_major": 8,
            "target_device_minor": 4,
            "target_device_bytes": target["size_bytes"],
            "original_swap_signature": True,
            # These deployment-only fields may be false/unavailable: the
            # bounded algorithm trial owns same-boot state in /run.
            "recovery_preflight_read": False,
            "recovery_directory_safe": False,
            "recovery_filesystem_supported": False,
            "recovery_directly_not_target": False,
            "recovery_active_marker_clear": False,
            "recovery_source_chain_checked": False,
            "recovery_same_physical_disk_as_target": True,
            "target_device_chain_checked": True,
            "target_physical_parent_major": 8,
            "target_physical_parent_minor": 0,
            "module_mapper_inventory_read": True,
            "dm_swapz_module_loaded": False,
            "swapz_mapper_absent": True,
            "mount_inventory_read": True,
            "target_not_mounted": True,
            "root_mount_source_chain_checked": True,
            "root_same_physical_disk_as_target": True,
            "shared_root_parent_exception_required": True,
            "shared_root_parent_exception_status": "valid",
            "shared_root_parent_scope_fingerprint": "b" * 64,
            "swap_inventory_read": True,
            "target_swap_size_ok": True,
            "target_swap_zero_used": True,
            "target_swap_priority_ok": True,
        }
        with mock.patch.object(
                probe, "_run",
                return_value=SimpleNamespace(
                    returncode=2, stdout=json.dumps(plan), stderr="")):
            probe._require_shared_root_development_plan(target, evidence)

        # Live raw swap is drained by the existing headroom-checked owned
        # transition; current occupancy is not an authorization failure.
        occupied = {**plan, "target_swap_zero_used": False}
        with mock.patch.object(probe, "_run", return_value=SimpleNamespace(
                returncode=2, stdout=json.dumps(occupied), stderr="")):
            probe._require_shared_root_development_plan(target, evidence)

        rejected = (
            ({"shared_root_parent_exception_status": "missing"},
             "shared-root host authorization"),
            ({"target_device_minor": 5}, "does not bind"),
            ({"target_not_mounted": False}, "every required gate"),
        )
        for mutation, diagnostic in rejected:
            with self.subTest(mutation=mutation):
                invalid = {**plan, **mutation}
                with mock.patch.object(
                        probe, "_run",
                        return_value=SimpleNamespace(
                            returncode=2, stdout=json.dumps(invalid), stderr="")):
                    with self.assertRaisesRegex(probe.ProbeError, diagnostic):
                        probe._require_shared_root_development_plan(
                            target, evidence)

        for observed, value in (("false", False), ("invalid", "/private/NEVER_EXPORT"),
                                ("missing", None)):
            invalid = {**plan, "target_not_mounted": False}
            invalid["control_build_source_clean"] = value
            if observed == "missing":
                del invalid["control_build_source_clean"]
            output = io.StringIO()
            with mock.patch.object(probe, "_run", return_value=SimpleNamespace(
                    returncode=2, stdout=json.dumps(invalid), stderr="")), \
                    mock.patch("sys.stderr", output):
                with self.assertRaisesRegex(probe.ProbeError, "failed_check=control_build_source_clean"):
                    probe._require_shared_root_development_plan(target, evidence)
            marker = json.loads(output.getvalue().split("=", 1)[1])
            self.assertEqual(marker["admission"], {
                "check": "control_build_source_clean", "observed": observed,
                "original_exit": 2})
            self.assertNotIn("NEVER_EXPORT", output.getvalue())

    def test_make_test_ram_evidence_reuses_exact_pass_without_fast_test(self):
        import pwd
        source = "a" * 40
        head = "b" * 40
        nonce = "c" * 32
        expected_uid = os.getuid()
        path = self.recovery_base / "algorithm-ram-evidence.json"
        record = {
            "schema": "swapz-algorithm-ram-development-evidence-v2",
            "boot_kernel_identity": {"boot_sha256": "1" * 64,
                                     "kernel_sha256": "2" * 64},
            "head": head,
            "source_sha": source,
            "nonce": nonce,
            "stages": [
                {"name": name, "status": "PASS", "exit_code": 0}
                for name in probe.QUALIFICATION_STAGE_NAMES
            ],
            "artifact_sha256": {
                "formatter_sha256": "d" * 64,
                "module_sha256": "e" * 64,
                "oracle_sha256": "f" * 64,
            },
        }
        path.write_text(json.dumps(record), encoding="utf-8")
        path.chmod(0o600)
        canonical = probe.ROOT / "build/tests/algorithm-ram-evidence.json"
        with mock.patch.object(probe, "ROOT", self.recovery_base.parent), \
             mock.patch.object(probe.Path, "__eq__",
                               side_effect=lambda other: str(other) == str(path)):
            pass
        # Exercise the parser with its canonical path under a temporary ROOT.
        temporary_root = self.recovery_base / "root"
        canonical = temporary_root / "build/tests/algorithm-ram-evidence.json"
        canonical.parent.mkdir(parents=True)
        canonical.write_text(json.dumps(record), encoding="utf-8")
        canonical.chmod(0o600)
        with mock.patch.object(probe, "ROOT", temporary_root), \
             mock.patch.object(probe.ram_qualification_identity, "current_identity",
                               return_value=record["boot_kernel_identity"]):
            parsed = probe._read_algorithm_ram_development_evidence(
                canonical, expected_uid, head, source, nonce)
        self.assertEqual(parsed["outcome"], "MAKE_TEST_RAM_PASS")
        self.assertEqual(parsed["artifact_digests"], record["artifact_sha256"])
        record["stages"][0]["status"] = "FAIL"
        canonical.write_text(json.dumps(record), encoding="utf-8")
        canonical.chmod(0o600)
        with mock.patch.object(probe, "ROOT", temporary_root), \
             mock.patch.object(probe.ram_qualification_identity, "current_identity",
                               return_value=record["boot_kernel_identity"]):
            with self.assertRaisesRegex(probe.ProbeError, "does not match"):
                probe._read_algorithm_ram_development_evidence(
                    canonical, expected_uid, head, source, nonce)

    def test_make_test_ram_evidence_requires_exact_integer_exit_and_object(self):
        head, source, nonce = "a" * 40, "b" * 40, "c" * 32
        temporary_root = self.recovery_base / "root"
        canonical = temporary_root / "build/tests/algorithm-ram-evidence.json"
        canonical.parent.mkdir(parents=True)
        record = {
            "schema": "swapz-algorithm-ram-development-evidence-v2",
            "boot_kernel_identity": {"boot_sha256": "1" * 64,
                                     "kernel_sha256": "2" * 64},
            "head": head, "source_sha": source, "nonce": nonce,
            "stages": [
                {"name": name, "status": "PASS", "exit_code": 0}
                for name in probe.QUALIFICATION_STAGE_NAMES
            ],
            "artifact_sha256": {
                key: "d" * 64 for key, _, _ in probe.PHYSICAL_ARTIFACTS
            },
        }
        with mock.patch.object(probe, "ROOT", temporary_root), \
             mock.patch.object(probe.ram_qualification_identity, "current_identity",
                               return_value=record["boot_kernel_identity"]):
            def read_record(payload):
                canonical.write_text(json.dumps(payload), encoding="utf-8")
                canonical.chmod(0o600)
                return probe._read_algorithm_ram_development_evidence(
                    canonical, os.getuid(), head, source, nonce)

            self.assertEqual(read_record(record)["outcome"], "MAKE_TEST_RAM_PASS")
            for invalid_exit in (False, 0.0, -0.0, "0", None, 1):
                with self.subTest(exit_code=repr(invalid_exit)):
                    invalid = {**record, "stages": [
                        {**record["stages"][0], "exit_code": invalid_exit},
                        *record["stages"][1:],
                    ]}
                    with self.assertRaisesRegex(probe.ProbeError, "does not match"):
                        read_record(invalid)
            for invalid in (None, [], 0, "record"):
                with self.subTest(record=invalid):
                    with self.assertRaisesRegex(probe.ProbeError, "does not match"):
                        read_record(invalid)
            invalid = {**record, "stages": [
                {**record["stages"][0], "extra": True}, *record["stages"][1:],
            ]}
            with self.assertRaisesRegex(probe.ProbeError, "does not match"):
                read_record(invalid)
            self.assertEqual(read_record(record)["outcome"], "MAKE_TEST_RAM_PASS")

    def test_make_test_ram_admission_ignores_remote_but_checks_artifacts(self):
        """Only the make-test nonce-bound record permits local-only admission."""
        import pwd

        source = "a" * 40
        artifacts = {
            "formatter_sha256": "d" * 64,
            "module_sha256": "e" * 64,
            "oracle_sha256": "f" * 64,
        }
        owner = pwd.getpwuid(
            os.stat(probe.ROOT, follow_symlinks=False).st_uid).pw_name
        evidence = {
            "outcome": "MAKE_TEST_RAM_PASS",
            "artifact_digests": artifacts,
        }
        expected_path = probe.ROOT / "build/tests/algorithm-ram-evidence.json"
        git_reads = []

        def local_git(*arguments):
            git_reads.append(arguments)
            if arguments[0] == "symbolic-ref":
                return "main"
            if arguments[:2] == ("rev-parse", "HEAD"):
                return source
            raise AssertionError("unexpected remote Git operation")

        build_info = (
            f'#define SWAPZ_BUILD_SOURCE_SHA "{source}"\n'
            '#define SWAPZ_BUILD_SOURCE_CLEAN 1\n'
        )
        with mock.patch.object(probe, "_require_development_linux_abi"), \
             mock.patch.object(probe, "_require_physical_host"), \
             mock.patch.object(probe.os, "geteuid", return_value=0), \
             mock.patch.dict(os.environ, {"SUDO_USER": owner}), \
             mock.patch.object(probe, "_git", side_effect=local_git), \
             mock.patch.object(
                 probe, "_development_code_source_sha",
                 return_value=source), \
             mock.patch.object(
                 probe, "_has_non_report_worktree_changes",
                 return_value=False), \
             mock.patch.object(
                 probe, "_require_development_canonical_main",
                 side_effect=AssertionError("remote main must not be checked")) as canonical, \
             mock.patch.object(
                 probe, "_read_algorithm_ram_development_evidence",
                 return_value=evidence) as pinned, \
             mock.patch.object(
                 probe.Path, "read_text", return_value=build_info), \
             mock.patch.object(
                 probe, "_artifact_digests",
                 return_value=artifacts) as verified:
            admitted = probe.current_development_evidence(
                "c" * 32, algorithm_ram_evidence=expected_path)
        self.assertEqual(admitted["source_sha"], source)
        self.assertEqual(admitted["artifact_digests"], artifacts)
        self.assertFalse(any("origin/main" in part for args in git_reads
                             for part in args))
        canonical.assert_not_called()
        pinned.assert_called_once()
        verified.assert_called_once()

    def test_unsupported_arch_direct_probe_stops_before_device_admission(self):
        with mock.patch.object(probe, "_require_development_linux_abi"), \
             mock.patch.object(probe.platform, "machine", return_value="riscv64"), \
             mock.patch.object(probe, "_require_physical_host") as host, \
             mock.patch.object(probe, "_git") as source, \
             mock.patch.object(probe, "inspect_target") as target:
            with self.assertRaisesRegex(probe.ProbeError, "kernel.*x86_64"):
                probe.current_development_evidence("1" * 32,
                                                   virtual_device_only=True)
        host.assert_not_called()
        source.assert_not_called()
        target.assert_not_called()

    def test_big_endian_development_probe_is_rejected(self):
        with mock.patch.object(probe.platform, "system", return_value="Linux"), \
             mock.patch.object(probe.platform, "machine", return_value="aarch64"), \
             mock.patch.object(probe.struct, "calcsize", return_value=8), \
             mock.patch.object(probe.os, "sysconf", return_value=4096), \
             mock.patch.object(probe.sys, "byteorder", "big"):
            with self.assertRaisesRegex(probe.ProbeError, "little-endian"):
                probe._require_development_linux_abi()

    def test_development_architecture_gate_requires_4k_64bit_native_linux(self):
        for machine in ("x86_64", "aarch64"):
            with self.subTest(machine=machine), \
                 mock.patch.object(probe.platform, "system", return_value="Linux"), \
                 mock.patch.object(probe.platform, "machine", return_value=machine), \
                 mock.patch.object(probe.struct, "calcsize", return_value=8), \
                 mock.patch.object(probe.os, "sysconf", return_value=4096):
                probe._require_development_linux_abi()
        for system, machine, pointer_bytes, page_bytes in (
                ("Darwin", "aarch64", 8, 4096),
                ("Linux", "armv7l", 4, 4096),
                ("Linux", "aarch64", 8, 16384),
                ("Linux", "aarch64", 4, 4096)):
            with self.subTest(system=system, machine=machine,
                              pointer_bytes=pointer_bytes, page_bytes=page_bytes), \
                 mock.patch.object(probe.platform, "system", return_value=system), \
                 mock.patch.object(probe.platform, "machine", return_value=machine), \
                 mock.patch.object(probe.struct, "calcsize",
                                   return_value=pointer_bytes), \
                 mock.patch.object(probe.os, "sysconf", return_value=page_bytes):
                with self.assertRaisesRegex(
                        probe.ProbeError, "physical development smoke requires"):
                    probe._require_development_linux_abi()

    def test_algorithm_pageout_oracle_unit_contracts(self):
        # The separate source-bound worker is never privileged in this test.
        # A no-swap host must not accidentally be used as real-swap evidence.
        command = [sys.executable, "-B",
                   str(ROOT / "runtime/native/algorithm-pageout-oracle-test.py"),
                   "-v"]
        completed = subprocess.run(
            command, cwd=ROOT, check=False, capture_output=True,
            text=True, timeout=HANG_GUARD_SECONDS)
        if completed.returncode:
            # Nested unittest stderr is private and may contain host paths.
            # Promote only an exact source-controlled test and numeric mismatch.
            failure = re.search(
                r"(?m)^(FAIL|ERROR): (test_[A-Za-z0-9_]{1,96}) "
                r"\(__main__\.AlgorithmPageoutOracleTest\.\2\)$",
                completed.stderr)
            known_tests = {
                "test_page_patterns_cover_entire_pages_and_differ",
                "test_byte_exact_verification_and_corruption_detection",
                "test_invalid_inputs_fail_before_allocating",
                "test_positive_protocol_does_not_claim_unobserved_device_io",
                "test_madvise_refusal_cannot_print_success",
            }
            if failure and failure.group(2) in known_tests:
                detail = ""
                if failure.group(1) == "FAIL":
                    # Bind the comparison to the selected first nested
                    # failure block, never a later test's assertion.
                    failure_block = completed.stderr[failure.end():].split(
                        "======================================================================",
                        1)[0][:8192]
                    numbers = re.search(
                        r"(?m)^AssertionError: ([0-9]{1,3}) != "
                        r"([0-9]{1,3})$", failure_block)
                    if numbers:
                        detail = (f" observed={numbers.group(1)}"
                                  f" expected={numbers.group(2)}")
                self.fail(
                    f"Nested pageout oracle failure: test={failure.group(2)} "
                    f"kind={failure.group(1)}{detail}")
            self.fail("Nested pageout oracle failure: test=unavailable "
                      "kind=unavailable; private log retained")

    def test_algorithm_pageout_reports_the_first_missing_backing_proof(self):
        # No block I/O is issued. Neither an advisory MADV_PAGEOUT nor mapper
        # swap usage alone may be reported as proven lower-device I/O.
        for used_kib, lower_write_bytes, failed_gate in (
                (0, 0, "mapper_usage"),
                (0, 4096, "mapper_usage"),
                (8192, 0, "lower_write")):
            with self.subTest(used_kib=used_kib,
                              lower_write_bytes=lower_write_bytes):
                with self.assertRaises(probe.ProbeError) as refusal:
                    probe._require_algorithm_pageout_backing(
                        used_kib, lower_write_bytes)
                message = str(refusal.exception)
                self.assertIn("anonymous_pageout=UNPROVEN", message)
                self.assertIn(f"gate={failed_gate}", message)
                self.assertIn(f"observed_mapper_used_kib={used_kib}", message)
                self.assertIn(
                    f"observed_lower_write_bytes={lower_write_bytes}", message)
        probe._require_algorithm_pageout_backing(8192, 4096)

    def test_algorithm_pageout_diagnostic_samples_only_read_only_host_counters(self):
        # Probe no target, perform no block I/O and retain no host identities.
        snapshots = {
            "/proc/vmstat": "pswpout 120\npswpin 50\nzswpout 30\nzswpwb 4\n",
            "/sys/module/zswap/parameters/enabled": "Y\n",
        }

        def read_only_source(path, *_args, **_kwargs):
            return io.StringIO(snapshots[str(path)])

        with mock.patch.object(probe.Path, "open", new=read_only_source):
            before = probe._algorithm_pageout_host_snapshot()
        self.assertEqual(before["zswap_enabled"], "YES")
        self.assertEqual(before["host_vmstat"]["pswpout"], 120)
        snapshots["/proc/vmstat"] = (
            "pswpout 128\npswpin 51\nzswpout 33\nzswpwb 4\n")
        with mock.patch.object(probe.Path, "open", new=read_only_source):
            after = probe._algorithm_pageout_host_snapshot()
        record = probe._algorithm_pageout_debug_record(8192, 0, before, after)
        self.assertEqual(record["gate"], "lower_write")
        self.assertEqual(record["mapper_used_kib"], 8192)
        self.assertEqual(record["lower_write_bytes"], 0)
        self.assertEqual(record["host_global_vmstat_delta"], {
            "pswpout": 8, "pswpin": 1, "zswpout": 3, "zswpwb": 0})
        self.assertNotIn("device", str(record))
        self.assertNotIn("serial", str(record))

    def test_algorithm_pageout_missing_optional_host_counters_is_not_success(self):
        with mock.patch.object(
                probe.Path, "open", side_effect=OSError(13, "refused")):
            sample = probe._algorithm_pageout_host_snapshot()
        self.assertEqual(sample, {
            "zswap_enabled": "UNKNOWN", "host_vmstat": {}})
        diagnostic = probe._algorithm_pageout_debug_record(
            0, 0, sample, sample)
        self.assertEqual(diagnostic["gate"], "mapper_usage")
        self.assertTrue(all(value is None for value in diagnostic[
            "host_global_vmstat_delta"].values()))
        with self.assertRaisesRegex(
                probe.ProbeError, "gate=mapper_usage"):
            probe._require_algorithm_pageout_backing(0, 0)

    def test_real_swap_removal_requires_normal_swapoff_and_inactive_proof(self):
        mapper = "/dev/mapper/swapz-demo-physical-1234567890abcdef"
        state = {"algorithm_real_swap": True, "development_only": True}
        active = {"kind": "partition", "used_kib": 12}
        with mock.patch.object(probe, "_verify_owned_mapper",
                               return_value=mapper), \
             mock.patch.object(probe, "block_identity",
                               return_value=(253, 12)), \
             mock.patch.object(probe, "_active_swap_for",
                               side_effect=[active, None, None]) as inventory, \
             mock.patch.object(probe, "_run", return_value=
                               subprocess.CompletedProcess([], 0)) as command:
            probe._prepare_owned_mapper_removal(state, {})
        self.assertEqual(inventory.call_count, 3)
        self.assertEqual(command.call_args_list, [
            mock.call(["swapoff", "--", mapper], timeout=120),
            mock.call(["udevadm", "settle", "--timeout=10"],
                      timeout=15, check=False)])

    def test_real_swap_teardown_reproves_identity_after_udev_settlement(self):
        mapper = "/dev/mapper/swapz-demo-physical-1234567890abcdef"
        state = {"algorithm_real_swap": True, "development_only": True}
        for refusal in (None, "udev", "mapper", "device", "active"):
            with self.subTest(refusal=refusal), ExitStack() as stack:
                events = []
                def verify(*_):
                    events.append("verify")
                    return "/dev/mapper/substituted" if refusal == "mapper" and \
                        "settle" in events else mapper
                def identify(_):
                    return (253, 13) if refusal == "device" and \
                        "settle" in events else (253, 12)
                def inventory(*_):
                    events.append("inventory")
                    return {"used_kib": 0} if refusal == "active" and \
                        "settle" in events else None
                def command(argv, **options):
                    self.assertEqual(argv, ["udevadm", "settle", "--timeout=10"])
                    self.assertEqual(options, {"timeout": 15, "check": False})
                    events.append("settle")
                    return subprocess.CompletedProcess(argv, 1 if refusal == "udev" else 0)
                stack.enter_context(mock.patch.object(probe, "_verify_owned_mapper", side_effect=verify))
                stack.enter_context(mock.patch.object(probe, "block_identity", side_effect=identify))
                stack.enter_context(mock.patch.object(probe, "_active_swap_for", side_effect=inventory))
                stack.enter_context(mock.patch.object(probe, "_run", side_effect=command))
                if refusal is None:
                    probe._prepare_owned_mapper_removal(state, {})
                    self.assertEqual(events, ["verify", "inventory", "settle", "verify", "inventory"])
                else:
                    with self.assertRaisesRegex(probe.ProbeError, "phase=mapper_cleanup"):
                        probe._prepare_owned_mapper_removal(state, {})
                    self.assertEqual(events.count("settle"), 1)

    def test_real_swap_udev_command_refusal_preserves_errno_and_stops_revalidation(self):
        mapper = "/dev/mapper/swapz-demo-physical-1234567890abcdef"
        def refused(*_args, **_options):
            try:
                raise PermissionError(errno.EACCES, "private-path-not-for-output")
            except OSError as error:
                raise probe.ProbeError("private command detail") from error
        with mock.patch.object(probe, "_verify_owned_mapper", return_value=mapper) as verify, \
                mock.patch.object(probe, "block_identity", return_value=(253, 12)), \
                mock.patch.object(probe, "_active_swap_for", return_value=None), \
                mock.patch.object(probe, "_run", side_effect=refused):
            with self.assertRaises(probe.ProbeError) as failure:
                probe._prepare_owned_mapper_removal(
                    {"algorithm_real_swap": True, "development_only": True}, {})
        self.assertIn("phase=mapper_cleanup check=udev_settle", str(failure.exception))
        self.assertIn("original_errno=13", str(failure.exception))
        self.assertNotIn("private", str(failure.exception))
        verify.assert_called_once()

    def test_real_swap_failed_swapoff_never_certifies_mapper_removal(self):
        mapper = "/dev/mapper/swapz-demo-physical-1234567890abcdef"
        state = {"algorithm_real_swap": True, "development_only": True}
        active = {"kind": "partition", "used_kib": 12}
        with mock.patch.object(probe, "_verify_owned_mapper",
                               return_value=mapper), \
             mock.patch.object(probe, "block_identity",
                               return_value=(253, 12)), \
             mock.patch.object(probe, "_active_swap_for",
                               return_value=active) as inventory, \
             mock.patch.object(probe, "_run",
                               side_effect=probe.ProbeError("swapoff failed")) as command:
            with self.assertRaisesRegex(probe.ProbeError, "swapoff failed"):
                probe._prepare_owned_mapper_removal(state, {})
        inventory.assert_called_once_with(253, 12)
        command.assert_called_once_with(
            ["swapoff", "--", mapper], timeout=120)

    def test_real_swap_unproven_inactivity_blocks_cleanup(self):
        mapper = "/dev/mapper/swapz-demo-physical-1234567890abcdef"
        state = {"algorithm_real_swap": True, "development_only": True}
        active = {"kind": "partition", "used_kib": 0}
        with mock.patch.object(probe, "_verify_owned_mapper",
                               return_value=mapper), \
             mock.patch.object(probe, "block_identity",
                               return_value=(253, 12)), \
             mock.patch.object(probe, "_active_swap_for",
                               side_effect=[active, active]), \
             mock.patch.object(probe, "_run") as command:
            with self.assertRaisesRegex(
                    probe.ProbeError, "remains active"):
                probe._prepare_owned_mapper_removal(state, {})
        command.assert_called_once_with(
            ["swapoff", "--", mapper], timeout=120)

    def test_real_swap_scope_cannot_activate_non_development_recovery(self):
        with mock.patch.object(probe, "_verify_owned_mapper",
                               return_value="/dev/mapper/owned"), \
             mock.patch.object(probe, "block_identity") as identify, \
             mock.patch.object(probe, "_run") as command:
            with self.assertRaisesRegex(
                    probe.ProbeError, "invalid runtime ownership scope"):
                probe._prepare_owned_mapper_removal(
                    {"algorithm_real_swap": True, "development_only": False}, {})
        identify.assert_not_called()
        command.assert_not_called()

    def algorithm_workload_fixture(self):
        policy = json.loads((ROOT.parent / "docs/production-acceptance.json").read_text())["primary_real_swap"]
        policy = {**policy, "reuse_rounds": 2, "concurrent_workers": 2}
        traffic = policy["minimum_swap_traffic_mib"] * 1024 * 1024
        pages = policy["workload_mib"] * 1024 * 1024 // probe.PAGE_BYTES
        counters = {
            "mapper_used_delta_kib": traffic // 1024,
            "swapz_logical_write_delta": traffic,
            "swapz_physical_write_delta": traffic,
            "swapz_logical_read_delta": traffic,
            "swapz_physical_read_delta": traffic,
            "lower_write_bytes_delta": traffic,
            "lower_read_bytes_delta": traffic,
            "lower_write_sector_delta": traffic // 512,
            "lower_read_sector_delta": traffic // 512,
            "pswpout_delta": traffic // probe.PAGE_BYTES,
            "pswpin_delta": traffic // probe.PAGE_BYTES,
        }
        rounds = [{
            **counters, "round": index, "concurrent_workers": 2,
            "mapper_used_start_kib": 0, "mapper_used_released_kib": 0,
            "release_swap_current_bytes": 0, "oom_delta": 0, "oom_kill_delta": 0,
            "cgroup_swap_current_bytes_after_fill": traffic,
            "cgroup_swap_peak_bytes": traffic,
            "aggregate_verified": {"verified_pages": pages,
                                   "verified_bytes": pages * probe.PAGE_BYTES,
                                   "mismatches": 0, "digest": "a" * 64,
                                   "expected_digest": "a" * 64},
        } for index in (1, 2)]
        result = {**{key: 2 * value for key, value in counters.items()},
                  "reuse_rounds": 2, "concurrent_workers": 2,
                  "slot_reuse_proven": True, "rounds": rounds,
                  "cgroup_swap_peak_bytes": traffic,
                  "oom_delta": 0, "oom_kill_delta": 0}
        workload = SimpleNamespace(
            Blocked=RuntimeError, QualificationFailure=ValueError,
            pin_real_swap_oracle=mock.Mock(return_value=(Path("/private/oracle"), "a" * 64)),
            parse_status=mock.Mock(return_value={"failed": 0, "error": 0}),
            _run_workload=mock.Mock(return_value=result))
        return workload, policy, result

    def test_algorithm_workload_uses_only_commit_bound_source_and_policy(self):
        def committed(*args):
            relative = args[1].split(":", 1)[1]
            return subprocess.CompletedProcess(
                [], 0, stdout=(probe.ROOT / relative).read_text())
        with mock.patch.object(probe, "_git_result", side_effect=committed):
            workload, policy = probe._algorithm_real_swap_workload("a" * 40)
        self.assertEqual(policy["workload_mib"], 384)
        self.assertEqual(policy["minimum_swap_traffic_mib"], 128)
        self.assertEqual(workload.REUSE_ROUNDS, policy["reuse_rounds"])
        self.assertNotIn("swapz_algorithm_primary_workload", sys.modules)
        with mock.patch.object(probe, "_git_result", return_value=
                               subprocess.CompletedProcess([], 0, stdout="changed")):
            with self.assertRaisesRegex(probe.ProbeError, "differs from admitted source"):
                probe._algorithm_real_swap_workload("a" * 40)
        calls = 0
        def changed_policy(*args):
            nonlocal calls
            calls += 1
            if calls == 2:
                return subprocess.CompletedProcess([], 0, stdout="wrong policy")
            return committed(*args)
        with mock.patch.object(probe, "_git_result", side_effect=changed_policy):
            with self.assertRaisesRegex(probe.ProbeError, "policy is not source-matched"):
                probe._algorithm_real_swap_workload("a" * 40)

    def test_algorithm_workload_preflight_stops_without_mapper_mutation(self):
        workload, policy, _result = self.algorithm_workload_fixture()
        workload.preflight_workload_environment = mock.Mock(side_effect=RuntimeError("refused"))
        with mock.patch.object(probe, "_algorithm_real_swap_workload", return_value=(workload, policy)), \
                mock.patch.object(probe, "_run") as mutation:
            with self.assertRaisesRegex(probe.ProbeError, "phase=anonymous_preflight"):
                probe._algorithm_real_swap_workload_preflight("a" * 40)
        workload.preflight_workload_environment.assert_called_once_with(384, 128, 384)
        mutation.assert_not_called()

    def test_algorithm_phase_failure_record_is_finite_and_private(self):
        """Physical phases are not interchangeable with pageout proof."""
        cases = (
            ([], False, False, "physical_setup"),
            ([{"status": "FAIL", "phase": "/private/KEEP_PRIVATE"}],
             False, False, "opened_dm_oracle"),
            ([{"status": "PASS"}], True, False, "anonymous_swap_oracle"),
            ([{"status": "PASS"}], True, True, "post_oracle_validation"),
        )
        for phases, started, completed, expected in cases:
            with self.subTest(expected=expected):
                record = probe._algorithm_physical_phase_failure_record(
                    {"physical_oracle_phases": phases,
                     "private_host_path": "/private/KEEP_PRIVATE"},
                    anonymous_started=started, anonymous_completed=completed)
                self.assertEqual(record, {
                    "schema": "swapz-algorithm-lifecycle-diagnostic-v1",
                    "phase": expected, "gate": "physical_execution",
                    "reason": "phase_refused"})
                self.assertNotIn("KEEP_PRIVATE", json.dumps(record))

    def test_owned_swap_activation_refusal_identifies_exact_branch(self):
        """Do not misclassify a used mapper as missing or authorize traffic."""
        for active, reason in (
                (None, "mapper_entry_missing"),
                ({"used_kib": 4096}, "initial_swap_usage_nonzero"),
                ({"used_kib": 516}, "initial_swap_usage_nonzero"),
                ({"used_kib": 66}, "initial_swap_usage_nonzero"),
                ({"used_kib": True}, "swap_usage_unavailable"),
                ({"used_kib": None}, "swap_usage_unavailable"),
                ({"used_kib": -1}, "swap_usage_unavailable")):
            with self.subTest(active=active):
                with self.assertRaisesRegex(
                        probe.ProbeError,
                        "run-owned swap mapper activation is unproven") as failure:
                    probe._require_run_owned_swap_activation(active)
                self.assertEqual(
                    failure.exception.algorithm_activation_reason, reason)
                record = probe._algorithm_physical_phase_failure_record(
                    {"physical_oracle_phases": [{"status": "PASS"}]},
                    anonymous_started=True, anonymous_completed=False,
                    activation_failure=reason)
                self.assertEqual(record["phase"], "anonymous_swap_activation")
                self.assertEqual(record["reason"], reason)
        self.assertEqual(probe._require_run_owned_swap_activation(
            {"used_kib": 0}), 0)
        self.assertEqual(probe._require_run_owned_swap_activation(
            {"used_kib": 12}), 12)
        self.assertEqual(probe._require_run_owned_swap_activation(
            {"used_kib": 64}), 64)
        # The real host exposed 55 foreign pages (220KiB) after swapon.
        # Their exact fixed baseline is allowed, not oracle attribution.
        self.assertEqual(probe._require_run_owned_swap_activation(
            {"used_kib": 220}), 220)
        self.assertEqual(probe._require_run_owned_swap_activation(
            {"used_kib": 512}), 512)
        # Untrusted or absent hints must not acquire a new public reason.
        default = probe._algorithm_physical_phase_failure_record(
            {"physical_oracle_phases": [{"status": "PASS"}]},
            anonymous_started=True, anonymous_completed=False,
            activation_failure="/private/KEEP_PRIVATE")
        self.assertEqual(default["phase"], "anonymous_swap_oracle")
        self.assertEqual(default["reason"], "phase_refused")

    def test_algorithm_activation_snapshot_is_read_only_and_failure_only(self):
        """Never turn background swap into a qualifying oracle baseline."""
        def proc_text(path, *, encoding):
            self.assertEqual(encoding, "ascii")
            if str(path) == "/proc/meminfo":
                return "MemAvailable:    2679384 kB\nprivate=NEVER_EXPORT\n"
            if str(path) == "/proc/pressure/memory":
                return "some avg10=0.17 avg60=0.00 avg300=0.00 total=10\n"
            self.fail("unexpected activation diagnostic read")

        with mock.patch.object(probe.Path, "read_text",
                               autospec=True, side_effect=proc_text) as read:
            self.assertEqual(probe._require_run_owned_swap_activation(
                {"used_kib": 0}), 0)
            read.assert_not_called()
            with self.assertRaises(probe.ProbeError) as caught:
                probe._require_run_owned_swap_activation(
                    {"used_kib": 516})
        self.assertEqual(caught.exception.algorithm_activation_reason,
                         "initial_swap_usage_nonzero")
        observation = caught.exception.algorithm_activation_observation
        self.assertEqual(observation, {
            "mapper_used_kib": 516,
            "mem_available_mib": 2616,
            "memory_psi_some_avg10_milli_pct": 170,
        })
        self.assertNotIn("NEVER_EXPORT", json.dumps(observation))
        record = probe._algorithm_physical_phase_failure_record(
            {"physical_oracle_phases": [{"status": "PASS"}]},
            anonymous_started=True, anonymous_completed=False,
            activation_failure=caught.exception.algorithm_activation_reason,
            activation_observation=observation)
        self.assertEqual(record["activation"], observation)

        # A missing procfs sensor must never override the first refusal
        # or fabricate a zero-pressure observation.
        with mock.patch.object(probe.Path, "read_text",
                               side_effect=OSError("NEVER_EXPORT")):
            with self.assertRaises(probe.ProbeError) as unavailable:
                probe._require_run_owned_swap_activation({"used_kib": 516})
        self.assertEqual(unavailable.exception.algorithm_activation_observation, {
            "mapper_used_kib": 516,
            "mem_available_mib": None,
            "memory_psi_some_avg10_milli_pct": None,
        })

    def test_algorithm_summary_preserves_bounded_foreign_mapper_baseline(self):
        workload, policy, result = self.algorithm_workload_fixture()
        for round_result in result["rounds"]:
            round_result["mapper_used_start_kib"] = 12
            round_result["mapper_used_released_kib"] = 12
        self.assertEqual(
            probe._algorithm_real_swap_summary(
                result, policy, "a" * 64, expected_mapper_baseline_kib=12)["status"],
            "PASS")
        # The default (production-style) interpretation remains zero-only.
        with self.assertRaisesRegex(probe.ProbeError, "round_integrity_and_io"):
            probe._algorithm_real_swap_summary(result, policy, "a" * 64)
        for field, bad_value in (("mapper_used_start_kib", 16),
                                 ("mapper_used_released_kib", 0)):
            with self.subTest(field=field):
                original = result["rounds"][1][field]
                result["rounds"][1][field] = bad_value
                with self.assertRaisesRegex(probe.ProbeError, "round_integrity_and_io"):
                    probe._algorithm_real_swap_summary(
                        result, policy, "a" * 64, expected_mapper_baseline_kib=12)
                result["rounds"][1][field] = original

    def test_algorithm_observed_foreign_baseline_never_counts_as_oracle_swap(self):
        """A 220KiB host baseline must remain byte-exact and immutable."""
        workload, policy, result = self.algorithm_workload_fixture()
        for record in result["rounds"]:
            record["mapper_used_start_kib"] = 220
            record["mapper_used_released_kib"] = 220
        self.assertEqual(
            probe._algorithm_real_swap_summary(
                result, policy, "a" * 64,
                expected_mapper_baseline_kib=220)["status"], "PASS")
        for field, changed_value in (
                ("mapper_used_start_kib", 224),
                ("mapper_used_released_kib", 216),
                ("mapper_used_delta_kib", 4)):
            with self.subTest(field=field):
                original = result["rounds"][0][field]
                result["rounds"][0][field] = changed_value
                with self.assertRaisesRegex(
                        probe.ProbeError,
                        "round_integrity_and_io|independent_traffic"):
                    probe._algorithm_real_swap_summary(
                        result, policy, "a" * 64,
                        expected_mapper_baseline_kib=220)
                result["rounds"][0][field] = original

    def test_algorithm_summary_failure_retains_single_emitted_diagnostic(self):
        workload, policy, result = self.algorithm_workload_fixture()
        result["rounds"] = []
        mapper = "/dev/mapper/swapz-demo-physical-1234567890abcdef"
        stderr = io.StringIO()
        # The summary validates evidence; the live-oracle wrapper emits the
        # one authenticated diagnostic before its caller recovers the mapper.
        with ExitStack() as stack:
            stack.enter_context(mock.patch.object(probe.sys, "stderr", stderr))
            for name, value in (
                    ("_verify_owned_mapper", mapper),
                    ("block_identity", (253, 12)),
                    ("_algorithm_real_swap_workload", (workload, policy)),
                    ("_git_result", subprocess.CompletedProcess(
                        [], 0, stdout="oracle")),
                    ("_run", subprocess.CompletedProcess(
                        [], 0, stdout="status"))):
                stack.enter_context(mock.patch.object(
                    probe, name, return_value=value))
            stack.enter_context(mock.patch.object(
                probe, "_active_swap_for",
                side_effect=[None, {"used_kib": 0}]))
            with self.assertRaisesRegex(
                    probe.ProbeError, "complete_reuse_rounds") as rejected:
                probe._run_algorithm_live_swap_oracle(
                    mapper,
                    {"source_sha": "a" * 40, "run_id": "1" * 32,
                     "dm_name": "owned"},
                    {"major": 8, "minor": 4}, Path("/private"))
        markers = [line for line in stderr.getvalue().splitlines()
                   if line.startswith("PHYSICAL_ALGORITHM_DEBUG=")]
        self.assertEqual(len(markers), 1)
        self.assertEqual(workload._run_workload.call_count, 1)
        self.assertEqual(rejected.exception.workload_diagnostic,
                         json.loads(markers[0].split("=", 1)[1]))

    def test_algorithm_live_oracle_pins_activation_baseline(self):
        mapper = "/dev/mapper/swapz-demo-physical-1234567890abcdef"
        workload, policy, result = self.algorithm_workload_fixture()
        for round_result in result["rounds"]:
            round_result["mapper_used_start_kib"] = 12
            round_result["mapper_used_released_kib"] = 12
        with ExitStack() as stack:
            for name, value in (
                    ("_verify_owned_mapper", mapper),
                    ("block_identity", (253, 12)),
                    ("_algorithm_real_swap_workload", (workload, policy)),
                    ("_git_result", subprocess.CompletedProcess(
                        [], 0, stdout="oracle")),
                    ("_run", subprocess.CompletedProcess(
                        [], 0, stdout="status"))):
                stack.enter_context(mock.patch.object(
                    probe, name, return_value=value))
            stack.enter_context(mock.patch.object(
                probe, "_active_swap_for",
                side_effect=[None, {"used_kib": 12}]))
            accepted = probe._run_algorithm_live_swap_oracle(
                mapper,
                {"source_sha": "a" * 40, "run_id": "1" * 32,
                 "dm_name": "owned"},
                {"major": 8, "minor": 4}, Path("/private"))
        self.assertEqual(accepted["status"], "PASS")
        self.assertEqual(
            workload._run_workload.call_args.kwargs["expected_mapper_baseline_kib"],
            12)
        self.assertIs(
            workload._run_workload.call_args.kwargs["development_progress_aware_psi"],
            True)

    @staticmethod
    def cooperation_module():
        path = Path(probe.__file__).with_name("zswap-cooperation.py")
        specification = importlib.util.spec_from_file_location(
            "zswap_cooperation_under_trial", path)
        module = importlib.util.module_from_spec(specification)
        specification.loader.exec_module(module)
        return module

    @staticmethod
    def cooperation_evidence():
        return {
            "schema": "swapz-zswap-cooperation-v1", "backing": "swapz",
            "verdict": "PASS", "problems": [],
            "total": {
                "zswap": {"zswpin": 5, "zswpout": 30000, "zswpwb": 20000},
                "lower": {"read_requests": 1, "read_bytes": 4096,
                          "write_requests": 1, "write_bytes": 60 << 20},
                "swapz": {"logical_write": 20000 * 4096, "logical_read": 4096,
                          "physical_write": 50 << 20, "physical_read": 4096,
                          "failed": 0, "error": 0}},
            "final_failed": 0, "final_error": 0,
            "expected_verified_pages": 8, "verified_pages": 8,
            "mismatched_pages": 0, "mismatched_bytes": 0, "oom_events": 0,
            "decompress_failures": 0, "released": True,
            "kernel_errors": False, "kernel_log_complete": True}

    def run_cooperation(self, evidence, *, active="swapz-demo-physical-1"):
        mapper = "/dev/mapper/swapz-demo-physical-1"
        workload, policy, _result = self.algorithm_workload_fixture()
        cooperation = self.cooperation_module()
        with ExitStack() as stack:
            for name, value in (
                    ("_verify_owned_mapper", mapper),
                    ("block_identity", (253, 12)),
                    ("_algorithm_real_swap_workload", (workload, policy)),
                    ("_zswap_cooperation_module", cooperation),
                    ("_git_result", subprocess.CompletedProcess(
                        [], 0, stdout="oracle"))):
                stack.enter_context(mock.patch.object(
                    probe, name, return_value=value))
            commands = stack.enter_context(mock.patch.object(probe, "_run"))
            stack.enter_context(mock.patch.object(
                probe, "_active_swap_for",
                side_effect=[None, {"used_kib": 0}]))
            stack.enter_context(mock.patch.object(
                cooperation, "discover_backing",
                return_value={"mapper": active}))
            qualify = stack.enter_context(mock.patch.object(
                cooperation, "qualify", return_value=evidence))
            stack.enter_context(mock.patch("sys.stdout", io.StringIO()))
            try:
                record = probe._run_algorithm_live_swap_oracle(
                    mapper, {"source_sha": "a" * 40, "run_id": "1" * 32,
                             "dm_name": "owned"},
                    {"major": 8, "minor": 4}, Path("/private"),
                    zswap_cooperation=True)
            finally:
                # The exact-attribution workload must never run as well.
                workload._run_workload.assert_not_called()
                self.assertEqual(
                    [call.args[0][0] for call in commands.call_args_list],
                    ["mkswap", "swapon"])
                self.qualify_calls = qualify.call_count
        return record

    def test_cooperation_trial_retains_reevaluated_evidence(self):
        record = self.run_cooperation(self.cooperation_evidence())
        self.assertEqual((record["status"], self.qualify_calls), ("PASS", 1))
        with mock.patch.object(probe, "_zswap_cooperation_module",
                               return_value=self.cooperation_module()):
            check = lambda value: probe._zswap_cooperation_record_error(
                value, "a" * 40)
            self.assertIsNone(check(json.loads(json.dumps(record))))
            # A stored PASS never outranks the counters beside it.
            forged = json.loads(json.dumps(record))
            forged["evidence"]["mismatched_bytes"] = 1
            self.assertEqual(
                check(forged), "zswap_cooperation_evidence_contradicts_verdict")
            for damage in (lambda r: r.pop("evidence"),
                           lambda r: r.update(status="FAIL"),
                           lambda r: r["evidence"].update(backing="raw"),
                           lambda r: r["evidence"].update(schema="other"),
                           lambda r: r["evidence"].update(problems=["x"]),
                           lambda r: r["evidence"].pop("total")):
                broken = json.loads(json.dumps(record))
                damage(broken)
                self.assertIsNotNone(check(broken))
            self.assertIsNotNone(check(None))

    def test_cooperation_trial_refuses_failure_and_foreign_swap(self):
        failed = self.cooperation_evidence()
        failed.update(verdict="FAIL", problems=["swapped-in bytes differ"])
        with self.assertRaisesRegex(probe.ProbeError, "bytes differ"):
            self.run_cooperation(failed)
        with self.assertRaisesRegex(probe.ProbeError, "not the owned mapper"):
            self.run_cooperation(self.cooperation_evidence(), active="foreign")
        self.assertEqual(self.qualify_calls, 0)

    def test_cooperation_mode_requires_the_owned_development_route(self):
        base = ["run", "--device", "/dev/x", "--confirm-device", "/dev/x",
                "--zswap-cooperation"]
        for extra in ([], ["--development-only"],
                      ["--development-only", "--algorithm-real-swap",
                       "--compare-raw"]):
            with self.subTest(extra=extra), \
                    mock.patch("sys.stderr", io.StringIO()), \
                    self.assertRaises(SystemExit):
                probe.main(base + extra)
        with self.assertRaisesRegex(probe.ProbeError, "zswap cooperation"):
            probe.run_probe("/dev/x", "/dev/x", None, None,
                            zswap_cooperation=True)

    def test_algorithm_terminal_first_cause_is_finite_and_fail_closed(self):
        """Source-owned terminal envelopes never export raw oracle stderr."""
        blocked_summary = (
            "BLOCKED: oracle phase=preflight "
            "verified_pages=0/1 verified_bytes=0/4096 "
            "expected_page_mismatches=0 observed_page_mismatches=0 "
            "expected_byte_mismatches=0 observed_byte_mismatches=0 "
            "error=MemoryDumpDenied errno=none cleanup_complete=true")
        cases = (
            ("real-swap oracle phase=terminal child_exit=1 "
             "evidence_complete=false: exited before ORACLE_WAITING=",
             "oracle_child_exit", "WAITING", 1, None),
            ("real-swap oracle phase=terminal child_exit=2 "
             "evidence_complete=false: exited before ORACLE_WAITING=: " +
             blocked_summary, "oracle_child_exit", "WAITING", 2, None),
            ("real-swap oracle phase=terminal child_exit=-9 "
             "evidence_complete=false: exited before ORACLE_FILLED=",
             "oracle_child_exit", "FILLED", -9, None),
            ("real-swap oracle phase=terminal child_exit=running "
             "evidence_complete=false: timed out waiting for ORACLE_VERIFIED=",
             "oracle_timeout", "VERIFIED", None, None),
            ("real-swap oracle phase=terminal child_exit=timeout "
             "evidence_complete=false: did not exit after byte verification",
             "oracle_timeout", "TERMINAL", None, None),
            ("real-swap oracle phase=terminal child_exit=running "
             "evidence_complete=false: cannot read real-swap oracle record errno=5",
             "oracle_transport", "TERMINAL", None, 5),
            ("real-swap oracle phase=terminal child_exit=running "
             "evidence_complete=false: closed output before ORACLE_FILLED=",
             "oracle_transport", "FILLED", None, None),
            ("real-swap oracle phase=terminal child_exit=0 "
             "evidence_complete=false: trailing output after ORACLE_VERIFIED",
             "oracle_protocol", "TERMINAL", 0, None),
            ("real-swap oracle emitted malformed JSON",
             "oracle_protocol", None, None, None),
            ("dedicated oracle cgroup membership differs from owned worker PIDs",
             "oracle_cgroup_ownership", None, None, None),
            ("cannot move admitted oracle into dedicated cgroup errno=3",
             "oracle_cgroup_ownership", None, None, 3),
            ("cgroup exceeded configured swap-usage bound",
             "cgroup_swap_limit", None, None, None),
            ("fresh dedicated oracle cgroup already recorded OOM events",
             "cgroup_oom", None, None, None),
            ("real-swap byte oracle reported corruption or incomplete verification",
             "byte_oracle", None, None, None),
            ("backing partition counters show no lower WRITE activity",
             "lower_write", None, None, None),
            ("real-swap oracle phase=terminal child_exit=2000 "
             "evidence_complete=false: exited before ORACLE_WAITING=",
             "producer_refused", None, None, None),
            ("real-swap oracle phase=terminal child_exit=running "
             "evidence_complete=false: exited before ORACLE_WAITING=",
             "producer_refused", None, None, None),
            ("real-swap oracle phase=terminal child_exit=2 "
             "evidence_complete=false: exited before ORACLE_WAITING=: "
             "PRIVATE=/owner/path", "producer_refused", None, None, None),
            ("some unknown producer failure /owner/secret",
             "producer_refused", None, None, None),
            ("real-swap oracle phase=terminal child_exit=2 "
             "evidence_complete=false: " + "X" * 769,
             "producer_refused", None, None, None),
        )
        for message, reason, expected_event, child_exit, error_number in cases:
            with self.subTest(reason=reason, message=message[:60]):
                stderr = io.StringIO()
                with mock.patch.object(probe.sys, "stderr", stderr):
                    diagnostic = probe._emit_algorithm_workload_failure(
                        RuntimeError(message + "; cleanup also failed: "
                                     "/root/SECONDARY_SECRET"))
                self.assertEqual(diagnostic["reason"], reason)
                self.assertEqual(diagnostic["original_errno"], error_number)
                self.assertEqual(diagnostic.get("oracle"), (
                    {"expected_event": expected_event, "child_exit": child_exit}
                    if expected_event is not None else None))
                marker = stderr.getvalue()
                self.assertEqual(marker.count("PHYSICAL_ALGORITHM_DEBUG="), 1)
                self.assertNotIn("/root/", marker)
                self.assertNotIn("SECONDARY_SECRET", marker)
                self.assertNotIn("PRIVATE=", marker)
                self.assertEqual(
                    json.loads(marker.split("=", 1)[1]), diagnostic)

        # Secondary cleanup OSError cannot replace an unavailable primary
        # errno even when it is the current chained exception.
        original = RuntimeError(
            "real-swap oracle phase=terminal child_exit=2 "
            "evidence_complete=false: exited before ORACLE_WAITING=")
        wrapped = RuntimeError(
            str(original) + "; cleanup also failed: /root/private")
        wrapped.__cause__ = OSError(13, "/root/private")
        with mock.patch.object(probe.sys, "stderr", io.StringIO()):
            record = probe._emit_algorithm_workload_failure(wrapped)
        self.assertEqual(record["reason"], "oracle_child_exit")
        self.assertIsNone(record["original_errno"])
        self.assertEqual(record["oracle"]["child_exit"], 2)

    def test_algorithm_workload_failure_marker_redacts_private_producer_details(self):
        stderr = io.StringIO()
        with mock.patch.object(probe.sys, "stderr", stderr):
            probe._emit_algorithm_workload_failure(RuntimeError(
                "backing partition counters show no lower READ activity; "
                "cleanup also failed: /private/KEEP_PRIVATE"))
        record = json.loads(stderr.getvalue().split("=", 1)[1])
        self.assertEqual(record["reason"], "lower_read")
        self.assertIsNone(record["original_errno"])
        self.assertNotIn("KEEP_PRIVATE", stderr.getvalue())

    def test_algorithm_swap_attribution_failure_reports_bounded_numbers(self):
        original = RuntimeError(
            "exact mapper usage and dedicated-cgroup swap charge differ; "
            "traffic attribution or mapper ownership is ambiguous")
        original.attribution_observation = {
            "round_index": 1, "expected_baseline_used_kib": 12,
            "initial_cgroup_swap_bytes": 134_217_728,
            "initial_mapper_used_kib": 131_088,
            "cgroup_swap_bytes": 134_217_728,
            "mapper_used_kib": 131_088, "mapper_used_delta_kib": 131_076,
            "gap_bytes": 4096, "recheck_samples": 60,
            "recheck_elapsed_usec": 3_000_000,
            "private_path": "/private/DO_NOT_PRINT"}
        wrapped = RuntimeError(
            str(original) + "; cleanup also failed: /private/DO_NOT_PRINT")
        wrapped.__cause__ = original
        stderr = io.StringIO()
        with mock.patch.object(probe.sys, "stderr", stderr):
            probe._emit_algorithm_workload_failure(wrapped)
        record = json.loads(stderr.getvalue().split("=", 1)[1])
        self.assertEqual(record["reason"], "swap_attribution")
        self.assertEqual(record["attribution"]["gap_bytes"], 4096)
        self.assertEqual(record["attribution"]["recheck_samples"], 60)
        self.assertEqual(record["attribution"]["cgroup_swap_bytes"],
                         134_217_728)
        self.assertNotIn("private", stderr.getvalue())
        self.assertNotIn("private_path", record["attribution"])

        # Booleans and arbitrary producer strings are never numeric evidence.
        original.attribution_observation.update(
            gap_bytes=True, recheck_samples="/private/DO_NOT_PRINT")
        stderr = io.StringIO()
        with mock.patch.object(probe.sys, "stderr", stderr):
            probe._emit_algorithm_workload_failure(wrapped)
        record = json.loads(stderr.getvalue().split("=", 1)[1])
        self.assertNotIn("attribution", record)
        self.assertNotIn("private", stderr.getvalue())

    def test_release_timeout_classifies_first_error_and_redacts_private_cleanup(self):
        original = RuntimeError(
            "swap slots did not return to baseline within the bounded release timeout")
        original.release_observation = {
            "expected_baseline_used_kib": 12,
            "cgroup_swap_bytes": 0,
            "mapper_used_kib": 16,
            "mapper_used_delta_kib": 4,
            "private_path": "/private/KEEP_PRIVATE"}
        wrapped = RuntimeError(str(original) +
                               "; cleanup also failed: /private/KEEP_PRIVATE")
        wrapped.__cause__ = original

        def observe():
            error_output = io.StringIO()
            with mock.patch.object(probe.sys, "stderr", error_output):
                probe._emit_algorithm_workload_failure(wrapped)
            return json.loads(error_output.getvalue().split("=", 1)[1]), error_output.getvalue()

        record, output = observe()
        self.assertEqual(record["reason"], "swap_slot_release")
        self.assertEqual(record["release"]["mapper_used_delta_kib"], 4)
        self.assertEqual(record["release"]["cgroup_swap_bytes"], 0)
        self.assertNotIn("KEEP_PRIVATE", output)
        original.release_observation["mapper_used_delta_kib"] = True
        invalid, output = observe()
        self.assertNotIn("release", invalid)
        self.assertNotIn("KEEP_PRIVATE", output)
        original.release_observation["mapper_used_delta_kib"] = 4096
        invalid, _ = observe()
        self.assertNotIn("release", invalid)


    def test_release_lifetime_carries_two_finite_samples_across_cleanup(self):
        cases = (
            ("cgroup_positive_only", (4096, 12), (4096, 12)),
            ("mapper_positive_only", (0, 16), (0, 16)),
            ("both_positive", (4096, 16), (4096, 16)),
            ("non_atomic_inconsistent", (4096, 12), (0, 16)),
            ("non_atomic_inconsistent", (4096, 20), (4096, 20)),
        )
        for expected, (first_charge, first_mapper), (last_charge, last_mapper) in cases:
            with self.subTest(expected=expected):
                first = RuntimeError(
                    "swap slots did not return to baseline within the bounded release timeout")
                previous = {"elapsed_usec": 10_000,
                            "cgroup_swap_bytes": first_charge,
                            "mapper_used_kib": first_mapper}
                last = {"elapsed_usec": 60_000,
                        "cgroup_swap_bytes": last_charge,
                        "mapper_used_kib": last_mapper}
                first.release_lifetime = {
                    "expected_baseline_used_kib": 12, "round_index": 2,
                    "owned_workers": 0, "previous": previous, "last": last,
                    "classification": expected,
                    "private_pid": 99999}  # Unauthenticated extras fail closed.
                first.release_observation = {
                    "expected_baseline_used_kib": 12,
                    "cgroup_swap_bytes": last_charge,
                    "mapper_used_kib": last_mapper,
                    "mapper_used_delta_kib": last_mapper - 12}
                wrapped = RuntimeError(
                    str(first) + "; cleanup also failed: /private/KEEP_SECRET")
                wrapped.__cause__ = first

                def observe():
                    output = io.StringIO()
                    with mock.patch.object(probe.sys, "stderr", output):
                        record = probe._emit_algorithm_workload_failure(wrapped)
                    self.assertEqual(json.loads(output.getvalue().split("=", 1)[1]),
                                     record)
                    self.assertNotIn("/private", output.getvalue())
                    return record

                # First test that arbitrary/private untrusted fields cannot
                # be promoted even when the known first error is recognized.
                self.assertNotIn("release_lifetime", observe())
                first.release_lifetime.pop("private_pid")
                record = observe()
                self.assertEqual(record["reason"], "swap_slot_release")
                self.assertEqual(record["release_lifetime"]["classification"], expected)
                self.assertEqual(record["release_lifetime"]["round_index"], 2)
                self.assertEqual(record["release_lifetime"]["owned_workers"], 0)
                self.assertEqual(record["release_lifetime"]["previous"], previous)
                self.assertEqual(record["release_lifetime"]["last"], last)
                self.assertIsNone(record["original_errno"])
                self.assertEqual(record["release"]["mapper_used_delta_kib"],
                                 last_mapper - 12)

                for mutation in (
                        {"last": {**last, "cgroup_swap_bytes": True}},
                        {"last": {**last, "mapper_used_kib": -1}},
                        {"last": {**last, "mapper_used_kib": 1 << 64}},
                        {"last": {**last, "elapsed_usec": 30_000_001}},
                        {"previous": {**previous, "elapsed_usec": 60_000}},
                        {"owned_workers": 2},
                        {"round_index": False},
                        {"classification": "all_clean"},
                        {"classification": "/private/KEEP_SECRET"}):
                    with self.subTest(mutation=mutation):
                        saved = first.release_lifetime
                        try:
                            first.release_lifetime = {**saved, **mutation}
                            self.assertNotIn("release_lifetime", observe())
                        finally:
                            first.release_lifetime = saved

    def test_release_lifetime_before_first_sample_keeps_unknown_numbers(self):
        first = RuntimeError(
            "swap slots did not return to baseline within the bounded release timeout")
        first.release_lifetime = {
            "classification": "last_sample_missing",
            "expected_baseline_used_kib": 12,
            "round_index": 1, "owned_workers": 0,
            "previous": None, "last": None}
        stderr = io.StringIO()
        with mock.patch.object(probe.sys, "stderr", stderr):
            record = probe._emit_algorithm_workload_failure(first)
        self.assertEqual(record["release_lifetime"]["classification"],
                         "last_sample_missing")
        self.assertNotIn("release", record)
        self.assertEqual(record["reason"], "swap_slot_release")
        self.assertNotIn("/private", stderr.getvalue())

    def test_algorithm_memory_pressure_remains_first_cause_after_child_cleanup_timeout(self):
        stderr = io.StringIO()
        original = RuntimeError("sustained cgroup memory PSI full exceeded safe stop threshold")
        original.pressure_observation = {
            "window_usec": 5_000_000, "stalled_usec": 4_500_000,
            "limit_usec": 4_250_000, "workload_phase": "fill",
            "mem_available_mib": 12000, "swapz_error": -5,
            "cgroup_io_some_usec": 700, "cgroup_io_full_usec": True,
            "swapz_lower_write_wall_ns": 900, "swapz_prep_wait_wall_ns": True,
            "swapz_lower_write_inflight": 1, "swapz_lower_write_age_ms": 4300,
            "swapz_ordered_worker_running": 1,
            "swapz_ordered_worker_queued": False,
            "swapz_ordered_queue_pending": 1,
            "backing_inflight_requests": 2,
            "cgroup_memory_max_events": "/private/KEEP_PRIVATE",
            "progress_window_usec": 4_000_000,
            "swapz_recent_progress_window_usec": 3_500_000,
            "swapz_recent_write_completed_delta": 0,
            "swapz_recent_physical_write_delta": 0,
            "swapz_recent_lower_write_sectors_delta": 0,
            "progress_sample_age_usec": 500_000,
            "cgroup_io_some_delta_usec": 100,
            "cgroup_io_full_delta_usec": 50,
            "cgroup_cpu_some_delta_usec": True,
            "swapz_physical_write_delta": 4096,
            "swapz_write_submitted_delta": 8192,
            "swapz_write_completed_delta": 1,
            "swapz_worker_wall_delta_ns": 200,
            "swapz_lower_write_wall_delta_ns": 125,
            "swapz_commit_nonio_wall_delta_ns": 50,
            "swapz_prep_wait_wall_delta_ns": True,
            "lower_write_sectors_delta": 8,
            "lower_write_requests_delta": 2,
            "workload_elapsed_usec": 12345678,
            "phase_elapsed_usec": 5123456,
            "round_index": 1,
            "private_path": "/private/KEEP_PRIVATE"}
        wrapped = RuntimeError(str(original) +
            "; cleanup also failed: oracle /private/path timed out after 5 seconds")
        wrapped.__cause__ = original
        with mock.patch.object(probe.sys, "stderr", stderr):
            probe._emit_algorithm_workload_failure(wrapped)
        record = json.loads(stderr.getvalue().split("=", 1)[1])
        self.assertEqual(record["reason"], "memory_pressure")
        self.assertEqual(record["phase"], "anonymous_workload")
        self.assertIsNone(record["original_errno"])
        self.assertEqual(record["pressure"]["stalled_usec"], 4_500_000)
        self.assertEqual(record["pressure"]["mem_available_mib"], 12000)
        self.assertEqual(record["pressure"]["swapz_error"], -5)
        self.assertEqual(record["pressure"]["cgroup_io_some_usec"], 700)
        self.assertEqual(record["pressure"]["swapz_lower_write_wall_ns"], 900)
        self.assertEqual(record["pressure"]["swapz_lower_write_inflight"], 1)
        self.assertEqual(record["pressure"]["swapz_lower_write_age_ms"], 4300)
        self.assertEqual(record["pressure"]["swapz_ordered_worker_running"], 1)
        self.assertIsNone(record["pressure"]["swapz_ordered_worker_queued"])
        self.assertEqual(record["pressure"]["swapz_ordered_queue_pending"], 1)
        self.assertEqual(record["pressure"]["backing_inflight_requests"], 2)
        self.assertIsNone(record["pressure"]["swapz_prep_wait_wall_ns"])
        self.assertIsNone(record["pressure"]["cgroup_io_full_usec"])
        self.assertIsNone(record["pressure"]["cgroup_memory_max_events"])
        self.assertIsNone(record["pressure"]["cgroup_cpu_some_delta_usec"])
        self.assertEqual(record["pressure"]["swapz_lower_write_wall_delta_ns"], 125)
        self.assertEqual(record["pressure"]["swapz_commit_nonio_wall_delta_ns"], 50)
        self.assertIsNone(record["pressure"]["swapz_prep_wait_wall_delta_ns"])
        self.assertEqual(record["pressure"]["progress_window_usec"], 4_000_000)
        self.assertEqual(record["pressure"]["swapz_recent_progress_window_usec"],
                         3_500_000)
        self.assertEqual(record["pressure"]["swapz_recent_physical_write_delta"], 0)
        self.assertEqual(record["pressure"]["swapz_recent_lower_write_sectors_delta"], 0)
        self.assertEqual(record["pressure"]["progress_sample_age_usec"], 500_000)
        self.assertEqual(record["pressure"]["lower_write_requests_delta"], 2)
        self.assertEqual(record["pressure"]["phase_elapsed_usec"], 5123456)
        self.assertIsNone(record["pressure"]["lower_read_sectors_total"])
        self.assertNotIn("private", stderr.getvalue())

    def test_workload_refusal_is_durable_across_normal_recovery(self):
        failure = probe.ProbeError("bounded anonymous swap workload refused: injected PSI stop")
        failure.workload_diagnostic = {
            "schema": "swapz-algorithm-workload-diagnostic-v1",
            "phase": "anonymous_workload", "gate": "bounded_primary_workload",
            "reason": "memory_pressure", "original_errno": None}
        _events, state, _target = self.simulate_physical_run(
            development_only=True, workload_failure=failure)
        self.assertEqual(state["stage"], "COMPLETE")
        self.assertEqual(state["_test_results"]["first_workload_failure"],
                         failure.workload_diagnostic)
        self.assertIn("injected PSI stop", state["_test_first_failure"])
        self.assertFalse(state["_test_owner_marker"])
        self.assertTrue(state["_test_consumed_claim"])

    def test_workload_results_write_failure_cannot_replace_first_refusal(self):
        failure = probe.ProbeError("bounded anonymous swap workload refused: injected PSI stop")
        failure.workload_diagnostic = {"reason": "memory_pressure"}
        stderr = io.StringIO()
        with mock.patch.object(probe.sys, "stderr", stderr):
            _events, state, _target = self.simulate_physical_run(
                development_only=True, workload_failure=failure,
                workload_results_save_failure=True)
        self.assertIn("injected PSI stop", state["_test_first_failure"])
        self.assertIn("PHYSICAL_RESULTS_DURABILITY=UNCERTAIN", stderr.getvalue())
        self.assertIn("results_errno=5", stderr.getvalue())
        self.assertEqual(state["stage"], "COMPLETE")
        self.assertFalse(state["_test_owner_marker"])

    def test_real_swap_rechecks_mapper_after_pin_before_mkswap(self):
        mapper = "/dev/mapper/swapz-demo-physical-1234567890abcdef"
        with mock.patch.object(
                probe, "_verify_owned_mapper",
                side_effect=[mapper, "/dev/mapper/substituted"]) as verify, \
             mock.patch.object(probe, "block_identity",
                               return_value=(253, 12)), \
             mock.patch.object(probe, "_active_swap_for",
                               return_value=None), \
             mock.patch.object(probe, "_algorithm_real_swap_workload",
                               return_value=self.algorithm_workload_fixture()[:2]), \
             mock.patch.object(probe, "_git_result",
                               return_value=subprocess.CompletedProcess([], 0, stdout="oracle")), \
             mock.patch.object(probe, "_run") as command:
            with self.assertRaisesRegex(
                    probe.ProbeError, "changed before real-swap formatting"):
                probe._run_algorithm_live_swap_oracle(
                    mapper, {"source_sha": "a" * 40}, {}, Path("/private"))
        self.assertEqual(verify.call_count, 2)
        command.assert_not_called()

    def test_real_swap_readback_reports_missing_lower_read_without_false_pass(self):
        mapper = "/dev/mapper/swapz-demo-physical-1234567890abcdef"
        for lower_read_missing in (False, True):
            with self.subTest(lower_read_missing=lower_read_missing), ExitStack() as stack:
                workload, policy, result = self.algorithm_workload_fixture()
                if lower_read_missing:
                    result["rounds"][0]["lower_read_bytes_delta"] = 0
                for name, value in (
                    ("_verify_owned_mapper", mapper),
                    ("block_identity", (253, 12)),
                    ("_algorithm_real_swap_workload", (workload, policy)),
                    ("_run", subprocess.CompletedProcess([], 0, stdout="status")),
                    ("_git_result", subprocess.CompletedProcess([], 0, stdout="oracle")),
                ):
                    stack.enter_context(mock.patch.object(probe, name, return_value=value))
                stack.enter_context(mock.patch.object(
                    probe, "_active_swap_for", side_effect=[None, {"used_kib": 0}]))
                state = {"source_sha": "a" * 40, "run_id": "1" * 32, "dm_name": "owned"}
                target = {"major": 8, "minor": 4}
                if lower_read_missing:
                    with self.assertRaisesRegex(probe.ProbeError, "UNPROVEN"):
                        probe._run_algorithm_live_swap_oracle(mapper, state, target, Path("/private"))
                else:
                    observed = probe._run_algorithm_live_swap_oracle(mapper, state, target, Path("/private"))
                    self.assertEqual(observed["verified_pages"], 196608)
                    self.assertEqual(observed["lower_read_bytes"], result["lower_read_bytes_delta"])
                    self.assertEqual(observed["status"], "PASS")
                args, options = workload._run_workload.call_args
                self.assertEqual(args[3:], (
                    384, 128, 384, probe.DEVELOPMENT_ORACLE_TIMEOUT_SECONDS))
                self.assertEqual(args[1], {"mapper_device": (253, 12)})
                options["telemetry_check"]()
                self.assertEqual(options["status_reader"](), {"failed": 0, "error": 0})
                workload.parse_status.assert_called_once_with("status")

    def test_algorithm_workload_summary_rejects_incomplete_or_zero_traffic_evidence(self):
        for field, value in (("lower_read_bytes_delta", 0), ("pswpin_delta", 0),
                             ("lower_write_bytes_delta", 0), ("oom_delta", 1),
                             ("cgroup_swap_current_bytes_after_fill", 1),
                             ("mapper_used_delta_kib", True), ("concurrent_workers", 1),
                             ("mapper_used_released_kib", 1)):
            with self.subTest(field=field):
                _workload, policy, result = self.algorithm_workload_fixture()
                result["rounds"][0][field] = value
                with self.assertRaises(probe.ProbeError):
                    probe._algorithm_real_swap_summary(result, policy, "a" * 64)
        for field, value in (("rounds", []), ("slot_reuse_proven", False),
                             ("lower_read_bytes_delta", 0)):
            with self.subTest(aggregate=field):
                _workload, policy, result = self.algorithm_workload_fixture()
                result[field] = value
                with self.assertRaises(probe.ProbeError):
                    probe._algorithm_real_swap_summary(result, policy, "a" * 64)

    def test_algorithm_physical_single_confirmation_unit_contracts(self):
        command = [sys.executable, "-B",
                   str(ROOT / "runtime/native/algorithm-physical-test.py"),
                   "-v"]
        completed = subprocess.run(
            command, cwd=ROOT, check=False, capture_output=True,
            text=True, timeout=HANG_GUARD_SECONDS)
        self.assertEqual(completed.returncode, 0, completed.stderr[-2000:])

    def save_recovery_fixture(self, state_dir, state):
        """Keep both synthetic records tied to their edited state identity."""
        (state_dir / probe.STATE_NAME).write_text(json.dumps(state))
        results_path = state_dir / probe.RESULTS_NAME
        results = json.loads(results_path.read_text())
        for state_field, result_field in (
                ("run_id", "run_id"),
                ("source_sha", "source_commit_sha"),
                ("helper_git_sha", "helper_git_sha"),
                ("helper_sha256", "helper_sha256"),
                ("device_arg", "device_uuid_path"),
                ("device", "canonical_device"),
                ("partuuid", "partuuid"),
                ("size_bytes", "device_size_bytes"),
                ("swapz_logical_sectors", "swapz_logical_sectors"),
                ("swapz_linux_swap_kib", "swapz_linux_swap_kib"),
                ("swapz_physical_blocks", "swapz_physical_blocks"),
                ("header_sha256", "original_header_sha256"),
                ("dm_name", "dm_name"),
                ("dm_uuid", "dm_uuid"),
                ("parent_major_minor", "parent_major_minor"),
                ("parent_model", "parent_model"),
                ("parent_transport", "parent_transport"),
                ("parent_size_bytes", "parent_size_bytes"),
                ("parent_removable", "parent_removable"),
                ("card_identity_sha256", "card_identity_sha256"),
                ("swap_was_active", "swap_was_active"),
                ("ownership_phase", "ownership_phase")):
            results[result_field] = state[state_field]
        results["major_minor"] = f"{state['major']}:{state['minor']}"
        results["development_only"] = state.get("development_only") is True
        results_path.write_text(json.dumps(results))

    def make_recovery_state(self, state_dir):
        state_dir.mkdir(mode=0o700)
        device_bytes = 16 * 1024 * 1024 * 1024
        header = build_swap_header(device_bytes)
        geometry = probe._swapz_backing_geometry(header, device_bytes)
        token = "1234567890abcdef"
        state = {
            "device_arg": "/dev/disk/by-uuid/test-swap",
            "device": "/dev/sda4",
            "major": 8,
            "minor": 4,
            "size_bytes": device_bytes,
            "swapz_logical_sectors": geometry["swapz_logical_sectors"],
            "swapz_linux_swap_kib": geometry["swapz_linux_swap_kib"],
            "swapz_physical_blocks": geometry["swapz_physical_blocks"],
            "partuuid": "deadbeef-04",
            "stage": "ORACLE_PASS",
            "header_sha256": hashlib.sha256(header).hexdigest(),
            "raw_header_preservation_required": True,
            "swap_was_active": True,
            "swap_priority": -1,
            "module_ownership": "NOT_STARTED",
            "swap_size_kib": geometry["raw_linux_swap_kib"],
            "run_id": "0123456789abcdef0123456789abcdef",
            "module_loaded_by_us": False,
            "dm_name": f"swapz-demo-physical-{token}",
            "dm_uuid": f"SWAPZ-TEST-PHYSICAL-{token}",
            "source_sha": "a" * 40,
            "helper_git_sha": "b" * 40,
            "helper_sha256": "c" * 64,
            "parent_major_minor": None,
            "parent_model": None,
            "parent_transport": None,
            "parent_size_bytes": None,
            "parent_removable": None,
            "card_identity_sha256": None,
            "ownership_phase": probe.RECOVERY_OWNERSHIP_PHASE,
        }
        (state_dir / probe.RESULTS_NAME).write_text("{}")
        self.save_recovery_fixture(state_dir, state)
        results_path = state_dir / probe.RESULTS_NAME
        results = json.loads(results_path.read_text())
        results["final_recovery_state"] = "ORACLE_PASS"
        results_path.write_text(json.dumps(results))
        # Other recovery tests intercept device and kernel operations. Provide
        # only a synthetic cleanup observation; production code is unmodified.
        # Synthetic cleanup PASS fixtures must carry every proof required
        # by _final_cleanup_evidence_error; omission is a fail-closed result.
        clean_observation = {
            "errors": [], "original_header_matches_final": True,
            "restored_swap_verified": True,
            "mapper_removal_succeeded": True,
            "module_cleanup_succeeded": True,
            "unrelated_mapper_inventory_unchanged": True,
            "active_partition_marker_present": True,
            "run_claim_consumed": True,
            "unrelated_swapfiles_restored": True,
        }
        cleanup_patch = mock.patch.object(
            probe, "_final_observations", return_value=clean_observation)
        cleanup_patch.start()
        self.addCleanup(cleanup_patch.stop)
        marker = {"run_id": state["run_id"], "partuuid": state["partuuid"],
                  "major": state["major"], "minor": state["minor"]}
        (self.recovery_base / f"partition-{state['partuuid']}.active").write_text(
            json.dumps(marker))
        (self.recovery_base / f"consumed-{state['run_id']}.json").write_text(
            json.dumps(marker))
        return state, header

    def test_recovery_fixture_does_not_inherit_host_module_presence(self):
        # A loaded host module is unrelated to the synthetic recovery run.
        self.assertFalse(Path("/sys/module/dm_swapz").exists())
        with tempfile.TemporaryDirectory() as directory:
            self.assertTrue(Path(directory).exists())
        # Other tests must still be able to model module ownership explicitly.
        with mock.patch.object(probe.Path, "exists", autospec=True,
                               return_value=True):
            self.assertTrue(Path("/sys/module/dm_swapz").exists())

    def test_dm_inventory_accepts_canonical_empty_dmsetup_output(self):
        expected = {
            "other_mapper_count": 0,
            "other_mapper_sha256": hashlib.sha256(b"[]").hexdigest(),
        }
        for output in ("No devices found\n", "  No devices found  \n"):
            with self.subTest(output=output), mock.patch.object(
                    probe, "_run",
                    return_value=subprocess.CompletedProcess(
                        args=[], returncode=0, stdout=output, stderr="")) as run:
                self.assertEqual(probe._dm_inventory_snapshot(), expected)
                self.assertEqual(
                    probe._dm_inventory_snapshot(
                        "swapz-demo-physical-owned",
                        "SWAPZ-TEST-PHYSICAL-owned"),
                    expected)
                self.assertEqual(run.call_count, 2)
                run.assert_called_with(
                    ["dmsetup", "info", "-c", "--noheadings", "-o",
                     "name,uuid"], check=False)

    def test_dm_inventory_rejects_ambiguous_success_or_command_failure(self):
        for output in ("", "  \n", "No devices found\nother map-uuid\n",
                       "No devices found now\n", "broken too many columns\n"):
            with self.subTest(output=output), mock.patch.object(
                    probe, "_run",
                    return_value=subprocess.CompletedProcess(
                        args=[], returncode=0, stdout=output, stderr="")):
                with self.assertRaisesRegex(
                        probe.ProbeError, "Device Mapper inventory"):
                    probe._dm_inventory_snapshot()
        with mock.patch.object(
                probe, "_run",
                return_value=subprocess.CompletedProcess(
                    args=[], returncode=1, stdout="No devices found\n",
                    stderr="device-mapper failure")):
            with self.assertRaisesRegex(
                    probe.ProbeError, "cannot snapshot Device Mapper inventory"):
                probe._dm_inventory_snapshot()

    def test_development_fast_test_evidence_is_fresh_exact_and_narrow(self):
        head = "a" * 40
        nonce = "b" * 32
        # Keep the fixture to the admission-critical fields. The producer may
        # append diagnostics such as errno/result_file; those do not replace
        # the nonce, clean-source, native-status or fast-test outcome gates.
        base = {
            "schema": "swapz-fast-test-development-evidence-v1",
            "head": head,
            "dirty": False,
            "nonce": nonce,
            "native_status": "PASS",
            "loaded_preflight": {"status": "PASS", "check": "complete"},
            "fast_test_status": "PASS",
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "development-evidence.json"

            def write(record, mode=0o600):
                path.write_text(json.dumps(record))
                path.chmod(mode)

            write(base)
            admitted = probe._read_fast_test_development_evidence(
                path, os.getuid(), head, nonce)
            self.assertEqual(admitted["outcome"], "FAST_TEST_PASS")

            # A complete successful producer record remains valid; these extra
            # fields are telemetry, not independent authorization.
            producer_record = {
                **base,
                "loaded_preflight": {
                    "status": "PASS", "check": "complete", "errno": "0"},
                "result_file": "synthetic-fast-mixed.json",
            }
            write(producer_record)
            admitted = probe._read_fast_test_development_evidence(
                path, os.getuid(), head, nonce)
            self.assertEqual(admitted["outcome"], "FAST_TEST_PASS")

            blocked = {
                **base,
                "loaded_preflight": {
                    "status": "BLOCKED", "check": "unclaimed_null_blk",
                    "errno": "unknown",
                },
                "fast_test_status": "BLOCKED",
            }
            write(blocked)
            admitted = probe._read_fast_test_development_evidence(
                path, os.getuid(), head, nonce)
            self.assertEqual(
                admitted["outcome"],
                "LOADED_PREFLIGHT_BLOCKED_UNCLAIMED_NULL_BLK")

            rejected = (
                ({**blocked, "loaded_preflight": {
                    "status": "BLOCKED", "check": "kernel_build"}},
                 head, nonce, "other_failure"),
                ({**base, "dirty": True}, head, nonce, "mismatch"),
                ({**base, "head": "c" * 40}, head, nonce, "mismatch"),
                ({**base, "schema": "other-evidence"}, head, nonce,
                 "mismatch"),
                (base, head, "c" * 32, "mismatch"),
                ({**base, "native_status": "PENDING"}, head, nonce,
                 "mismatch"),
                ({**base, "native_status": None,
                  "result_file": "PASS", "errno": "0"}, head, nonce,
                 "mismatch"),
                ({**base, "nonce": "d" * 32,
                  "result_file": "PASS"}, head, nonce, "mismatch"),
                ({**base, "fast_test_status": None,
                  "result_file": "PASS"}, head, nonce, "other_failure"),
                ({**base, "loaded_preflight": None,
                  "diagnostics": {"status": "PASS"}}, head, nonce,
                 "other_failure"),
                ({**base, "fast_test_status": "FAIL"}, head, nonce,
                 "other_failure"),
                ({**base, "loaded_preflight": {
                    "status": "BLOCKED", "check": "unclaimed_null_blk",
                    "errno": "unknown"}}, head, nonce, "other_failure"),
            )
            for record, expected_head, expected_nonce, diagnostic in rejected:
                with self.subTest(record=record, nonce=expected_nonce):
                    write(record)
                    with self.assertRaisesRegex(probe.ProbeError, diagnostic):
                        probe._read_fast_test_development_evidence(
                            path, os.getuid(), expected_head, expected_nonce)

            write(base, 0o644)
            with self.assertRaisesRegex(probe.ProbeError, "invalid_metadata"):
                probe._read_fast_test_development_evidence(
                    path, os.getuid(), head, nonce)

            path.unlink()
            path.symlink_to("missing-target")
            with self.assertRaisesRegex(probe.ProbeError, "errno_"):
                probe._read_fast_test_development_evidence(
                    path, os.getuid(), head, nonce)

    def test_development_report_only_descendant_uses_code_source(self):
        # Report publication advances main without changing the compiled
        # artifact source. Exercise real Git ancestry rather than invented
        # mocked revision IDs or a detached checkout.
        with tempfile.TemporaryDirectory() as directory:
            repository = Path(directory)

            def git(*args):
                process = subprocess.run(
                    ["git", "-C", str(repository), *args],
                    check=False, capture_output=True, text=True, timeout=HANG_GUARD_SECONDS)
                self.assertEqual(process.returncode, 0, process.stderr)
                return process.stdout.strip()

            git("init", "-q", "-b", "main")
            git("config", "user.name", "Swapz Fixture")
            git("config", "user.email", "fixture@example.invalid")
            (repository / "source.txt").write_text(
                "qualified production code\n", encoding="utf-8")
            git("add", "source.txt")
            git("commit", "-q", "-m", "test: source fixture")
            source = git("rev-parse", "HEAD")
            for publication in range(3):
                (repository / "test_results.json").write_text(
                    f'{{"publication":{publication}}}\n', encoding="utf-8")
                git("add", "test_results.json")
                git("commit", "-q", "-m",
                    f"test: latest run for {source[:12]} [skip ci]")
            report_head = git("rev-parse", "HEAD")
            with mock.patch.object(probe, "ROOT", repository):
                self.assertEqual(
                    probe._development_code_source_sha(report_head), source)
                self.assertEqual(probe._development_code_source_sha(source),
                                 source)
                # The publication subject must bind the actual code-source
                # prefix, not merely resemble the report commit grammar.
                git("switch", "-q", "-c", "wrong-source-prefix", report_head)
                (repository / "test_results.json").write_text(
                    '{"publication":"wrong-prefix"}\n', encoding="utf-8")
                git("add", "test_results.json")
                git("commit", "-q", "-m",
                    "test: latest run for ffffffffffff [skip ci]")
                with self.assertRaisesRegex(
                        probe.ProbeError, "non-report-only change"):
                    probe._development_code_source_sha(git("rev-parse", "HEAD"))
                git("switch", "-q", "main")
                # A report-file edit with a noncanonical commit message
                # cannot impersonate an official report-only publication.
                (repository / "test_results.json").write_text(
                    '{"publication":"untrusted"}\n', encoding="utf-8")
                git("add", "test_results.json")
                git("commit", "-q", "-m", "unreviewed report mutation")
                with self.assertRaisesRegex(
                        probe.ProbeError,
                        "development HEAD contains a non-report-only change"):
                    probe._development_code_source_sha(git("rev-parse", "HEAD"))

        source_text = SCRIPT.read_text(encoding="utf-8")
        self.assertIn('source_match.group(1) != code_source_sha', source_text)
        self.assertIn('"source_sha": code_source_sha', source_text)
        # Report-only descendant acceptance must not bypass either remote
        # gate or the exact HEAD recheck immediately before physical writes.
        self.assertIn(
            '_require_development_canonical_main(head, code_source_sha)',
            source_text)
        self.assertIn(
            'evidence["head"], evidence["source_sha"]', source_text)
        self.assertIn(
            'elif _remote_main_sha() != evidence["head"]', source_text)

    def test_development_late_report_and_canonical_restore_preserve_source(self):
        """A delayed old-source report after newer code is not code drift."""
        with tempfile.TemporaryDirectory() as directory:
            checkout = Path(directory)

            def git(*arguments):
                result = subprocess.run(
                    ["git", "-C", str(checkout), *arguments],
                    check=False, capture_output=True, text=True, timeout=HANG_GUARD_SECONDS)
                self.assertEqual(result.returncode, 0, result.stderr)
                return result.stdout.strip()

            git("init", "-q", "-b", "main")
            git("config", "user.name", "Swapz Fixture")
            git("config", "user.email", "fixture@example.invalid")
            (checkout / "source.c").write_text("old code\n", encoding="utf-8")
            git("add", "source.c")
            git("commit", "-q", "-m", "Initial code")
            old_source = git("rev-parse", "HEAD")
            (checkout / "source.c").write_text("new code\n", encoding="utf-8")
            git("add", "source.c")
            git("commit", "-q", "-m", "New code while old host tests")
            new_source = git("rev-parse", "HEAD")

            def publish(source):
                report = {
                    "schema": "swapz-test-results-v1",
                    "source_sha": source,
                    "tested_commit_sha": source,
                    "overall": "INCOMPLETE",
                }
                (checkout / "test_results.json").write_text(
                    json.dumps(report, sort_keys=True) + "\n", encoding="utf-8")
                git("add", "test_results.json")
                git("commit", "-q", "-m",
                    f"test: latest run for {source[:12]} [skip ci]")
                return report

            with mock.patch.object(probe, "ROOT", checkout):
                publish(old_source)
                self.assertEqual(
                    probe._development_code_source_sha(git("rev-parse", "HEAD")),
                    new_source)
                latest_report = publish(new_source)
                publish(old_source)
                (checkout / "test_results.json").write_text(
                    json.dumps(latest_report, sort_keys=True) + "\n",
                    encoding="utf-8")
                git("add", "test_results.json")
                git("commit", "-q", "-m",
                    f"test: latest run for {old_source[:12]} [skip ci]",
                    "-m", "swapz-canonical-restore: true")
                self.assertEqual(
                    git("rev-parse", "HEAD^{tree}"),
                    git("rev-parse", "HEAD~2^{tree}"))
                self.assertEqual(
                    probe._development_code_source_sha(git("rev-parse", "HEAD")),
                    new_source)
                # A forged old-source report is not authenticated history.
                (checkout / "test_results.json").write_text(
                    json.dumps({
                        "schema": "swapz-test-results-v1",
                        "source_sha": "f" * 40,
                        "tested_commit_sha": old_source,
                    }) + "\n", encoding="utf-8")
                git("add", "test_results.json")
                git("commit", "-q", "-m",
                    f"test: latest run for {old_source[:12]} [skip ci]")
                with self.assertRaisesRegex(
                        probe.ProbeError, "non-report-only change"):
                    probe._development_code_source_sha(git("rev-parse", "HEAD"))

    def test_development_remote_unrelated_file_allowlist(self):
        for path in (
                "test_results.json", "docs/testing_standards.md",
                "tests/runtime/benchmark/io-replay.py",
                "tests/runtime/native/source-contract-test.py",
                "tests/tools/run-tests.py", ".github/workflows/test.yml"):
            with self.subTest(path=path):
                self.assertTrue(probe._development_unrelated_canonical_path(path))
        for path in (
                "", "kernel/dm-swapz.c", "kernel/dm-swapz.h",
                "tests/runtime/benchmark/device-test.c",
                "tests/tools/qualify-primary-real-swap.py",
                "tests/tools/primary-real-swap-oracle.py",
                "tests/tools/physical-swap-probe.py",
                "docs/production-acceptance.json", "Makefile",
                "new-source-unclassified"):
            with self.subTest(path=path):
                self.assertFalse(probe._development_unrelated_canonical_path(path))

    def test_development_remote_report_only_advance_never_moves_local_main(self):
        """Fetched report-only commits cannot authorize modified source."""
        with tempfile.TemporaryDirectory() as directory:
            checkout = Path(directory) / "checkout"
            checkout.mkdir()
            canonical = Path(directory) / "canonical.git"

            def run_git(*arguments, cwd=checkout):
                result = subprocess.run(
                    ["git", *map(str, arguments)], cwd=cwd, check=False,
                    capture_output=True, text=True, timeout=HANG_GUARD_SECONDS)
                self.assertEqual(result.returncode, 0, result.stderr)
                return result.stdout.strip()

            run_git("init", "--bare", "-q", canonical, cwd=Path(directory))
            run_git("init", "-q", "-b", "main")
            run_git("config", "user.name", "Swapz Fixture")
            run_git("config", "user.email", "fixture@example.invalid")
            (checkout / "source.txt").write_text(
                "qualified source\n", encoding="utf-8")
            run_git("add", "source.txt")
            run_git("commit", "-q", "-m", "source fixture")
            source = run_git("rev-parse", "HEAD")
            run_git("update-ref", "refs/remotes/origin/main", source)
            run_git("switch", "-q", "-c", "report-publisher")
            for sequence in range(2):
                (checkout / "test_results.json").write_text(
                    json.dumps({"run": sequence}) + "\n", encoding="utf-8")
                run_git("add", "test_results.json")
                run_git("commit", "-q", "-m",
                        f"test: latest run for {source[:12]} [skip ci]")
            remote_report_head = run_git("rev-parse", "HEAD")
            run_git("push", "-q", canonical, "HEAD:refs/heads/main")
            run_git("switch", "-q", "main")

            with mock.patch.object(probe, "ROOT", checkout), \
                    mock.patch.object(
                        probe, "CANONICAL_MAIN_REMOTE", str(canonical)), \
                    mock.patch.object(
                        probe, "_remote_main_sha",
                        return_value=remote_report_head):
                probe._require_development_canonical_main(source, source)

            # Fetch must not rewrite the active checkout or its tracking ref.
            self.assertEqual(run_git("rev-parse", "HEAD"), source)
            self.assertEqual(run_git("rev-parse", "origin/main"), source)
            self.assertEqual(
                (checkout / "source.txt").read_text(encoding="utf-8"),
                "qualified source\n")

            run_git("switch", "-q", "report-publisher")
            # Only unrelated documentation and source-bound unit regressions
            # changed; the compiled module and physical helper remain pinned.
            (checkout / "docs").mkdir()
            (checkout / "docs" / "notes.md").write_text(
                "unrelated documentation\n", encoding="utf-8")
            (checkout / "tests/runtime/native").mkdir(parents=True)
            (checkout / "tests/runtime/native" / "new-test.py").write_text(
                "pass\n", encoding="utf-8")
            run_git("add", ".")
            run_git("commit", "-q", "-m", "docs: unrelated test update")
            benign_head = run_git("rev-parse", "HEAD")
            run_git("push", "-q", canonical, "HEAD:refs/heads/main")
            run_git("switch", "-q", "main")
            with mock.patch.object(probe, "ROOT", checkout), \
                    mock.patch.object(
                        probe, "CANONICAL_MAIN_REMOTE", str(canonical)), \
                    mock.patch.object(
                        probe, "_remote_main_sha", return_value=benign_head):
                probe._require_development_canonical_main(source, source)
            self.assertEqual(run_git("rev-parse", "HEAD"), source)
            run_git("switch", "-q", "report-publisher")
            (checkout / "source.txt").write_text(
                "changed source\n", encoding="utf-8")
            run_git("add", "source.txt")
            run_git("commit", "-q", "-m", "source change after qualification")
            changed_remote_head = run_git("rev-parse", "HEAD")
            run_git("push", "-q", canonical, "HEAD:refs/heads/main")
            run_git("switch", "-q", "main")
            with mock.patch.object(probe, "ROOT", checkout), \
                    mock.patch.object(
                        probe, "CANONICAL_MAIN_REMOTE", str(canonical)), \
                    mock.patch.object(
                        probe, "_remote_main_sha",
                        return_value=changed_remote_head):
                with self.assertRaisesRegex(
                        probe.ProbeError, "changed source"):
                    probe._require_development_canonical_main(source, source)

    def test_development_source_drift_before_fast_test_is_preemptive(self):
        import pwd

        pinned_head = "a" * 40
        changed_head = "c" * 40
        repository_owner = pwd.getpwuid(
            os.stat(probe.ROOT, follow_symlinks=False).st_uid).pw_name
        for drift in ("local", "origin", "remote"):
            with self.subTest(drift=drift):
                def git(*args):
                    if args[0] == "symbolic-ref":
                        return "main"
                    if args[0] == "status":
                        return ""
                    if args[:2] == ("rev-parse", "HEAD"):
                        return changed_head if drift == "local" else pinned_head
                    if args[:2] == ("rev-parse", "origin/main"):
                        return changed_head if drift == "origin" else pinned_head
                    self.fail(f"unexpected Git read: {args}")

                # Model sudo invocation by the actual checkout owner so this
                # control reaches the Git source gate instead of stopping at
                # the independent sudo-wrapper ownership prerequisite.
                with mock.patch.object(probe.platform, "machine",
                                       return_value="x86_64"), \
                        mock.patch.object(probe, "_require_physical_host"), \
                        mock.patch.object(probe.os, "geteuid", return_value=0), \
                        mock.patch.dict(os.environ,
                                        {"SUDO_USER": repository_owner}), \
                        mock.patch.object(probe, "_git", side_effect=git), \
                        mock.patch.object(
                            probe, "_development_code_source_sha",
                            return_value=pinned_head), \
                        mock.patch.object(
                            probe, "_require_development_canonical_main",
                            side_effect=(probe.ProbeError(
                                "canonical main must match before development smoke")
                                         if drift == "remote" else None)), \
                        mock.patch.object(probe.subprocess, "run") as fast_test, \
                        mock.patch.object(probe, "_artifact_digests") as digests:
                    with self.assertRaisesRegex(
                            probe.ProbeError, "must match before development smoke"):
                        probe.current_development_evidence("1" * 32)
                fast_test.assert_not_called()
                digests.assert_not_called()

    def test_development_recovery_preserves_header_without_swapon(self):
        with tempfile.TemporaryDirectory() as directory:
            state_dir = Path(directory) / "state"
            state, backup = self.make_recovery_state(state_dir)
            state.update({
                "swap_was_active": False,
                "swap_path": None,
                "swap_size_kib": None,
                "swap_priority": None,
                "swap_used_kib": None,
                "development_only": True,
                "development_scope": probe.DEVELOPMENT_SCOPE,
            })
            self.save_recovery_fixture(state_dir, state)
            commands = []

            def run(command, **kwargs):
                del kwargs
                commands.append(tuple(command))
                return subprocess.CompletedProcess(
                    command, 0, stdout="", stderr="")

            with mock.patch.object(probe, "_validate_state_dir"), \
                    mock.patch.object(
                        probe, "inspect_target_identity_for_recovery",
                        return_value={
                            "device": state["device"], "major": state["major"],
                            "minor": state["minor"],
                            "size_bytes": state["size_bytes"],
                            "partuuid": state["partuuid"],
                        }), \
                    mock.patch.object(probe, "_mapper_exists",
                                      return_value=False), \
                    mock.patch.object(probe, "_active_swap_for",
                                      return_value=None) as active_swap, \
                    mock.patch.object(probe, "_read_block0",
                                      return_value=backup), \
                    mock.patch.object(probe, "_holder_names", return_value=[]), \
                    mock.patch.object(probe, "_mountinfo_has_device",
                                      return_value=False), \
                    mock.patch.object(probe, "_run", side_effect=run), \
                    mock.patch.object(probe, "_save_state"), \
                    mock.patch.object(probe,
                                      "_release_partition_ownership"):
                recovered = probe.recover(
                    state_dir, state["device_arg"], state["device_arg"])

        self.assertEqual(recovered["stage"], "COMPLETE")
        self.assertEqual(active_swap.call_count, 2)
        self.assertFalse(any(command[0] == "swapon" for command in commands))
        self.assertFalse(any(command[:2] == ("dmsetup", "remove")
                             for command in commands))

    def test_claimed_pre_mutation_recovery_uses_current_pair_binding(self):
        with tempfile.TemporaryDirectory() as directory:
            state_dir = Path(directory) / "state"
            state, header = self.make_recovery_state(state_dir)
            state.update({
                "stage": "PREPARED",
                "swap_was_active": False,
                "swap_path": None,
                "swap_size_kib": None,
                "swap_priority": None,
                "swap_used_kib": None,
                "development_only": True,
                "development_scope": probe.DEVELOPMENT_SCOPE,
                "ownership_phase": probe.RECOVERY_OWNERSHIP_PHASE,
            })
            self.save_recovery_fixture(state_dir, state)
            results_path = state_dir / probe.RESULTS_NAME
            results = json.loads(results_path.read_text())
            results["final_recovery_state"] = "PREPARED"
            results_path.write_text(json.dumps(results))
            owner_marker = (
                self.recovery_base /
                f"partition-{state['partuuid']}.active")
            target = {
                "device": state["device"], "major": state["major"],
                "minor": state["minor"],
                "size_bytes": state["size_bytes"],
                "partuuid": state["partuuid"],
            }
            with mock.patch.object(probe, "_validate_state_dir"), \
                    mock.patch.object(
                        probe, "inspect_target_identity_for_recovery",
                        return_value=target), \
                    mock.patch.object(probe.Path, "exists",
                                      return_value=False), \
                    mock.patch.object(probe, "_mapper_exists",
                                      return_value=False), \
                    mock.patch.object(probe, "_active_swap_for",
                                      return_value=None), \
                    mock.patch.object(probe, "_read_block0",
                                      return_value=header), \
                    mock.patch.object(probe, "_holder_names",
                                      return_value=[]), \
                    mock.patch.object(probe, "_mountinfo_has_device",
                                      return_value=False):
                recovered = probe.recover(
                    state_dir, state["device_arg"], state["device_arg"])

            self.assertEqual(recovered["stage"], "COMPLETE")
            self.assertFalse(owner_marker.exists())
            self.assertTrue(
                (self.recovery_base /
                 f"consumed-{state['run_id']}.json").is_file())

    def test_development_recovery_final_swap_uncertainty_retains_ownership(self):
        with tempfile.TemporaryDirectory() as directory:
            state_dir = Path(directory) / "state"
            state, backup = self.make_recovery_state(state_dir)
            state.update({
                "stage": "ORACLE_PASS",
                "swap_was_active": False,
                "swap_path": None,
                "swap_size_kib": None,
                "swap_priority": None,
                "swap_used_kib": None,
                "development_only": True,
                "development_scope": probe.DEVELOPMENT_SCOPE,
            })
            self.save_recovery_fixture(state_dir, state)
            results_path = state_dir / probe.RESULTS_NAME
            saved_results = json.loads(results_path.read_text())
            saved_results.update({
                "start_timestamp": "2026-11-06T00:00:00Z",
                "oracle_suite": "PHASES_PASS_RECOVERY_PENDING",
            })
            results_path.write_text(json.dumps(saved_results))

            target = {
                "device": state["device"], "major": state["major"],
                "minor": state["minor"], "size_bytes": state["size_bytes"],
                "partuuid": state["partuuid"],
            }
            cleanup_samples = 0

            def final_observations(results, saved_state_dir, saved_state,
                                   observed_target):
                nonlocal cleanup_samples
                self.assertEqual(observed_target, target)
                cleanup_samples += 1
                if cleanup_samples == 1:
                    results["final_swap_error"] = "malformed final swap inventory"
                probe._save_results(saved_state_dir, results)
                return {
                    "errors": (["final_swap_inventory_unverifiable"]
                               if cleanup_samples == 1 else []),
                    "original_header_matches_final": True,
                    "restored_swap_verified": cleanup_samples > 1,
                    "mapper_removal_succeeded": True,
                    "module_cleanup_succeeded": True,
                    "unrelated_mapper_inventory_unchanged": True,
                    "active_partition_marker_present": True,
                    "run_claim_consumed": True,
                    "unrelated_swapfiles_restored": True,
                }

            # A successful retry may release the marker, but cannot rewrite
            # the historical failed observation into a physical-run PASS.
            real_release = probe._release_partition_ownership
            owner_marker = (
                self.recovery_base / f"partition-{state['partuuid']}.active")
            consumed_claim = (
                self.recovery_base / f"consumed-{state['run_id']}.json")
            with mock.patch.object(probe, "_validate_state_dir"), \
                    mock.patch.object(
                        probe, "inspect_target_identity_for_recovery",
                        return_value=target), \
                    mock.patch.object(probe, "_mapper_exists",
                                      return_value=False), \
                    mock.patch.object(probe, "_active_swap_for",
                                      return_value=None), \
                    mock.patch.object(probe, "_read_block0",
                                      return_value=backup), \
                    mock.patch.object(probe, "_holder_names", return_value=[]), \
                    mock.patch.object(probe, "_mountinfo_has_device",
                                      return_value=False), \
                    mock.patch.object(probe, "_final_observations",
                                      side_effect=final_observations), \
                    mock.patch.object(
                        probe, "_release_partition_ownership",
                        side_effect=real_release) as release:
                with self.assertRaisesRegex(
                        probe.ProbeError, "final cleanup evidence"):
                    probe.recover(
                        state_dir, state["device_arg"], state["device_arg"])

                release.assert_not_called()
                first_state = json.loads(
                    (state_dir / probe.STATE_NAME).read_text())
                self.assertEqual(first_state["stage"], "RECOVERY_REQUIRED")
                self.assertEqual(first_state["stage_before_recovery"],
                                 "ORACLE_PASS")
                self.assertTrue(owner_marker.is_file())
                self.assertTrue(consumed_claim.is_file())

                recovered = probe.recover(
                    state_dir, state["device_arg"], state["device_arg"])
                self.assertEqual(recovered["stage"], "COMPLETE")
                release.assert_called_once()

            self.assertEqual(cleanup_samples, 2)
            self.assertFalse(owner_marker.exists())
            self.assertTrue(consumed_claim.is_file())
            persisted = json.loads((state_dir / probe.STATE_NAME).read_text())
            self.assertEqual(persisted["stage"], "COMPLETE")
            results = json.loads((state_dir / probe.RESULTS_NAME).read_text())
            self.assertEqual(results["final_recovery_state"], "COMPLETE")
            self.assertEqual(results["oracle_suite"],
                             "PHASES_PASS_RECOVERY_PENDING")
            self.assertIn("final_swap_error", results)
            self.assertIn("final_swap_inventory_unverifiable",
                          results["recovery_error"])

    def test_development_recovery_rejects_noncanonical_inactive_state(self):
        cases = (
            ("development_scope", "wrong scope"),
            ("swap_path", "/dev/synthetic-stale-swap"),
            ("swap_size_kib", 1),
            ("swap_priority", -1),
            ("swap_used_kib", 0),
        )
        for field, value in cases:
            with self.subTest(field=field), \
                    tempfile.TemporaryDirectory() as directory:
                state_dir = Path(directory) / "state"
                state, _ = self.make_recovery_state(state_dir)
                state.update({
                    "swap_was_active": False,
                    "swap_path": None,
                    "swap_size_kib": None,
                    "swap_priority": None,
                    "swap_used_kib": None,
                    "development_only": True,
                    "development_scope": probe.DEVELOPMENT_SCOPE,
                })
                state[field] = value
                self.save_recovery_fixture(state_dir, state)
                with mock.patch.object(probe, "_validate_state_dir"), \
                        mock.patch.object(
                            probe, "inspect_target_identity_for_recovery") as inspect, \
                        mock.patch.object(probe, "_run") as command:
                    with self.assertRaisesRegex(
                            probe.ProbeError,
                            "canonical_inactive_development_state"):
                        probe.recover(
                            state_dir, state["device_arg"], state["device_arg"])
                inspect.assert_not_called()
                command.assert_not_called()

    def test_current_run_directory_is_same_boot_for_dev_and_qualified(self):
        run_id = "abcdef0123456789abcdef0123456789"
        expected = self.recovery_base / f"swapz-physical-{run_id}"
        for development_only in (True, False):
            with self.subTest(development_only=development_only):
                self.assertEqual(
                    probe._select_run_directory(
                        None, run_id, development_only), expected)
                self.assertEqual(
                    probe._select_run_directory(
                        expected, run_id, development_only), expected)
        with self.assertRaisesRegex(
                probe.ProbeError, "fixed under /run"):
            probe._select_run_directory(
                probe.RECOVERY_BASE / f"swapz-physical-{run_id}",
                run_id, False)

    def test_current_runtime_state_requires_tmpfs(self):
        with tempfile.TemporaryDirectory() as directory:
            run_root = Path(directory) / "run"
            parent = run_root / "swapz"
            base = parent / "algorithm-physical"
            base.mkdir(parents=True, mode=0o700)
            parent.chmod(0o700)
            run_root.chmod(0o755)
            original_lstat = probe.Path.lstat

            def root_owned_lstat(path):
                info = original_lstat(path)
                fields = list(info)
                fields[4] = 0
                fields[0] = (
                    stat.S_IFDIR | (0o755 if path == run_root else 0o700))
                return os.stat_result(fields)

            def filesystem(kind):
                return subprocess.CompletedProcess(
                    [], 0, stdout=f"{kind}\n", stderr="")

            with mock.patch.object(probe, "ALGORITHM_RUNTIME_BASE", base), \
                    mock.patch.object(probe.Path, "lstat",
                                      new=root_owned_lstat), \
                    mock.patch.object(probe, "_run",
                                      return_value=filesystem("tmpfs")):
                self.assertEqual(REAL_ALGORITHM_RUNTIME_BASE(), base)
            with mock.patch.object(probe, "ALGORITHM_RUNTIME_BASE", base), \
                    mock.patch.object(probe.Path, "lstat",
                                      new=root_owned_lstat), \
                    mock.patch.object(probe, "_run",
                                      return_value=filesystem("ext4")):
                with self.assertRaisesRegex(
                        probe.ProbeError, "must be backed by tmpfs"):
                    REAL_ALGORITHM_RUNTIME_BASE()

    def test_development_final_observations_require_inactive_target(self):
        run_id = "fedcba9876543210fedcba9876543210"
        header = b"H" * probe.PAGE_BYTES
        state = {
            "partuuid": "deadbeef-01", "run_id": run_id,
            "dm_name": "swapz-demo-physical-1234567890abcdef",
            "dm_uuid": "SWAPZ-TEST-PHYSICAL-1234567890abcdef",
            "stage": "COMPLETE", "development_only": True,
            "swap_was_active": False,
        }
        target = {"device": "/dev/synthetic", "major": 8, "minor": 1}
        inventory = {
            "other_mapper_count": 0,
            "other_mapper_sha256": hashlib.sha256(b"[]").hexdigest(),
        }
        (self.recovery_base / f"consumed-{run_id}.json").write_text("{}")
        results = {
            "original_header_sha256": hashlib.sha256(header).hexdigest(),
            "start_timestamp": "2026-11-04T00:00:00Z",
            "dm_inventory_before": inventory,
        }
        healthy_kernel = {
            "available": True, "time_filter_applied": True,
            "truncated": False, "messages": "",
        }
        with mock.patch.object(probe, "_read_block0", return_value=header), \
                mock.patch.object(probe, "_active_swap_for",
                                  side_effect=[None,
                                               probe.ProbeError(
                                                   "malformed final swap inventory"),
                                               None]), \
                mock.patch.object(probe, "_block_stat_snapshot",
                                  return_value={"available": False}), \
                mock.patch.object(probe, "_kernel_swapz_messages",
                                  return_value=healthy_kernel), \
                mock.patch.object(probe, "_mapper_exists", return_value=False), \
                mock.patch.object(probe, "_dm_inventory_snapshot",
                                  return_value=inventory), \
                mock.patch.object(probe.Path, "exists", return_value=False), \
                mock.patch.object(probe, "_save_results"):
            probe._final_observations(
                results, self.recovery_base, state, target)
            self.assertTrue(results["restored_swap_verified"])
            self.assertTrue(results["target_remains_inactive"])
            probe._final_observations(
                results, self.recovery_base, state, target)
            self.assertFalse(results["restored_swap_verified"])
            self.assertFalse(results["target_remains_inactive"])
            probe._final_observations(
                results, self.recovery_base, state, target)

        self.assertFalse(results["restored_swap_verified"])
        self.assertFalse(results["target_remains_inactive"])
        self.assertIn("malformed final swap inventory", results["final_swap_error"])
        self.assertTrue(results["run_claim_consumed"])
        self.assertIsNone(results["approval_consumed"])
        self.assertFalse(results["active_partition_marker_present"])
        self.assertTrue(results["unrelated_mapper_inventory_unchanged"])

    def test_dm_inventory_still_tracks_unrelated_mappers(self):
        inventory = "swapz-physical-owned SWAPZ-TEST-PHYSICAL-owned\nother-map other-uuid\n"
        with mock.patch.object(
                probe, "_run",
                return_value=subprocess.CompletedProcess(
                    args=[], returncode=0, stdout=inventory, stderr="")):
            actual = probe._dm_inventory_snapshot(
                "swapz-physical-owned", "SWAPZ-TEST-PHYSICAL-owned")
        expected_rows = [["other-map", "other-uuid"]]
        self.assertEqual(actual, {
            "other_mapper_count": 1,
            "other_mapper_sha256": hashlib.sha256(json.dumps(
                expected_rows, separators=(",", ":")).encode()).hexdigest(),
        })

    def test_colon_delimited_dm_info_identity_cannot_be_mistaken_for_absence(self):
        token = "88a2b96d81d81254"
        name = f"swapz-demo-physical-{token}"
        uuid = f"SWAPZ-TEST-PHYSICAL-{token}"
        state = {"dm_name": name, "dm_uuid": uuid}
        for output, present in (
            (f"{name}:{uuid}\n", True),
            (f"{name} {uuid}\n", True),
            ("No devices found\n", False),
        ):
            with self.subTest(output=output), mock.patch.object(
                    probe, "_run", return_value=subprocess.CompletedProcess(
                        args=[], returncode=0, stdout=output, stderr="")):
                self.assertEqual(probe._mapper_exists(state), present)

    def test_dm_parser_fail_closed_on_bad_fields_or_substituted_uuid(self):
        token = "88a2b96d81d81254"
        name = f"swapz-demo-physical-{token}"
        uuid = f"SWAPZ-TEST-PHYSICAL-{token}"
        state = {"dm_name": name, "dm_uuid": uuid}
        for output in (
            f"{name}:SWAPZ-TEST-PHYSICAL-ffffffffffffffff\n",
            f"unrelated:{uuid}\n",
            f"{name}:{uuid}:another-field\n",
            "No devices found\nother-map:other-uuid\n",
            "name:uuid:major:minor\n",
        ):
            with self.subTest(output=output), mock.patch.object(
                    probe, "_run", return_value=subprocess.CompletedProcess(
                        args=[], returncode=0, stdout=output, stderr="")):
                with self.assertRaises(probe.ProbeError):
                    probe._mapper_exists(state)
        with mock.patch.object(
                probe, "_run", return_value=subprocess.CompletedProcess(
                    args=[], returncode=1, stdout=f"{name}:{uuid}\n",
                    stderr="device-mapper failed")):
            with self.assertRaises(probe.ProbeError):
                probe._mapper_exists(state)

    def test_colon_delimited_unrelated_mapper_inventory_preserves_identity(self):
        token = "88a2b96d81d81254"
        name = f"swapz-demo-physical-{token}"
        uuid = f"SWAPZ-TEST-PHYSICAL-{token}"
        output = f"{name}:{uuid}\nunrelated:other-uuid\n"
        with mock.patch.object(
                probe, "_run", return_value=subprocess.CompletedProcess(
                    args=[], returncode=0, stdout=output, stderr="")):
            result = probe._dm_inventory_snapshot(name, uuid)
        expected_rows = [["unrelated", "other-uuid"]]
        self.assertEqual(result, {
            "other_mapper_count": 1,
            "other_mapper_sha256": hashlib.sha256(json.dumps(
                expected_rows, separators=(",", ":")).encode()).hexdigest(),
        })
        with mock.patch.object(
                probe, "_run", return_value=subprocess.CompletedProcess(
                    args=[], returncode=0,
                    stdout=f"{name}:wrong-uuid\n", stderr="")):
            with self.assertRaisesRegex(probe.ProbeError, "UUID"):
                probe._dm_inventory_snapshot(name, uuid)

    def test_mapper_name_allocation_sees_colon_delimited_existing_identity(self):
        token = "88a2b96d81d81254"
        old_name = f"swapz-demo-physical-{token}"
        old_uuid = f"SWAPZ-TEST-PHYSICAL-{token}"
        output = f"{old_name}:{old_uuid}\n"
        with mock.patch.object(
                probe, "_run", return_value=subprocess.CompletedProcess(
                    args=[], returncode=0, stdout=output, stderr="")), \
                mock.patch.object(probe.secrets, "token_hex",
                                  side_effect=[token, "abcdef0123456789"]):
            self.assertEqual(probe._allocate_dm_identity(), (
                "swapz-demo-physical-abcdef0123456789",
                "SWAPZ-TEST-PHYSICAL-abcdef0123456789"))
        with mock.patch.object(
                probe, "_run", return_value=subprocess.CompletedProcess(
                    args=[], returncode=1, stdout=output, stderr="error")):
            with self.assertRaises(probe.ProbeError):
                probe._allocate_dm_identity()

    def test_only_supported_4k_linux_swap_header_is_accepted(self):
        header = bytearray(probe.PAGE_BYTES)
        header[-len(probe.SWAP_SIGNATURE):] = probe.SWAP_SIGNATURE
        self.assertTrue(probe.swap_signature_valid(bytes(header)))
        self.assertFalse(probe.swap_signature_valid(bytes(header), 65536))
        self.assertFalse(probe.swap_signature_valid(bytes(header[:-1])))
        header[-1] ^= 1
        self.assertFalse(probe.swap_signature_valid(bytes(header)))

    def test_swap_geometry_rejects_more_bad_pages_than_declared_pages(self):
        device_bytes = 16 * 1024 * 1024
        header = build_swap_header(
            device_bytes, last_page=3, bad_pages=(1, 1, 1, 1))
        with self.assertRaisesRegex(
                probe.ProbeError, "bad-page count"):
            probe._swapz_backing_geometry(header, device_bytes)

    def test_swap_inventory_requires_exact_header_and_numeric_fields(self):
        valid = (
            "Filename Type Size Used Priority\n"
            "/dev/test partition 16777212 0 -1\n"
        )
        self.assertEqual(probe.parse_swap_rows(valid)[0]["used_kib"], 0)
        self.assertEqual(probe.parse_swap_rows(valid)[0]["priority"], -1)
        with self.assertRaisesRegex(probe.ProbeError, "header"):
            probe.parse_swap_rows("Name Type Size Used Priority\n")
        with self.assertRaisesRegex(probe.ProbeError, "numeric"):
            probe.parse_swap_rows(
                "Filename Type Size Used Priority\n/dev/test partition x 0 -1\n")
        with self.assertRaisesRegex(probe.ProbeError, "capacity"):
            probe.parse_swap_rows(
                "Filename Type Size Used Priority\n/dev/test partition 10 -1 -1\n")

    def test_regular_files_are_never_block_devices(self):
        with tempfile.NamedTemporaryFile() as regular:
            with self.assertRaisesRegex(probe.ProbeError, "not a block device"):
                probe.block_identity(regular.name)

    def test_physical_target_requires_repeated_stable_uuid_path(self):
        with self.assertRaisesRegex(probe.ProbeError, "match exactly"):
            probe.inspect_target("/dev/disk/by-uuid/a", "/dev/disk/by-uuid/b")
        with self.assertRaisesRegex(probe.ProbeError, "by-partuuid"):
            probe.inspect_target("/dev/sda4", "/dev/sda4")
        with self.assertRaisesRegex(probe.ProbeError, "by-partuuid"):
            probe.inspect_target("/dev/disk/by-partuuid/a/../b",
                                 "/dev/disk/by-partuuid/a/../b")

    def test_review_record_is_bound_to_helper_source_and_device(self):
        artifact_digests = {key: str(index) * 64 for index, (key, _, _)
                            in enumerate(probe.PHYSICAL_ARTIFACTS, start=1)}
        evidence = {
            "source_sha": "a" * 40,
            "head": "b" * 40,
            "helper_sha256": hashlib.sha256(SCRIPT.read_bytes()).hexdigest(),
            "artifact_digests": artifact_digests,
        }
        header = bytearray(probe.PAGE_BYTES)
        header[-len(probe.SWAP_SIGNATURE):] = probe.SWAP_SIGNATURE
        target = {"major": 8, "minor": 4, "partuuid": "deadbeef-04",
                  "size_bytes": 16 * 1024 * 1024 * 1024,
                  "device_arg": "/dev/disk/by-uuid/test-swap",
                  "header": bytes(header)}
        review = {
            **artifact_digests,
            "approved": True,
            "approval_mode": "verbal",
            "approval_text": probe.VERBAL_APPROVAL_TEXT,
            "reviewer": probe.VERBAL_REVIEWER,
            "scope": probe.EXPECTED_SCOPE,
            "source_sha": evidence["source_sha"],
            "helper_git_sha": evidence["head"],
            "device_major_minor": "8:4",
            "device_partuuid": "deadbeef-04",
            "device_size_bytes": target["size_bytes"],
            "original_header_sha256": hashlib.sha256(target["header"]).hexdigest(),
            "device_uuid_path": target["device_arg"],
            "run_id": "0123456789abcdef0123456789abcdef",
            "helper_sha256": evidence["helper_sha256"],
        }
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "review.json"
            path.write_text(json.dumps(review))
            with mock.patch.dict(os.environ, {"SUDO_USER": "keivan", "USER": "root"}):
                self.assertEqual(
                    probe.validate_review(path, evidence, target),
                    {"reviewer": probe.VERBAL_REVIEWER,
                     "run_id": review["run_id"], "approval_mode": "verbal"})
                review["device_major_minor"] = "8:3"
                path.write_text(json.dumps(review))
                with self.assertRaisesRegex(probe.ProbeError, "does not match"):
                    probe.validate_review(path, evidence, target)
                review["device_major_minor"] = "8:4"
                review["device_partuuid"] = "cafebabe-04"
                path.write_text(json.dumps(review))
                with self.assertRaisesRegex(probe.ProbeError, "does not match"):
                    probe.validate_review(path, evidence, target)
                review["device_partuuid"] = "deadbeef-04"
                review["module_sha256"] = "f" * 64
                path.write_text(json.dumps(review))
                with self.assertRaisesRegex(probe.ProbeError, "binary artifacts"):
                    probe.validate_review(path, evidence, target)
                review["module_sha256"] = artifact_digests["module_sha256"]
                for field, bad_value in (
                        ("approval_mode", "ssh-signature"),
                        ("approval_text", "approval wording changed"),
                        ("reviewer", "different-reviewer"),
                        ("helper_git_sha", "c" * 40)):
                    changed = dict(review, **{field: bad_value})
                    path.write_text(json.dumps(changed))
                    with self.assertRaises(probe.ProbeError):
                        probe.validate_review(path, evidence, target)
                duplicate = json.dumps(review)[:-1] + \
                    ',"reviewer":"duplicate-reviewer"}'
                path.write_text(duplicate)
                with self.assertRaisesRegex(
                        probe.ProbeError, "duplicate JSON key"):
                    probe.validate_review(path, evidence, target)

    def test_physical_artifact_snapshot_binds_reviewed_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            sources = {}
            with mock.patch.object(probe, "ROOT", root):
                for key, relative, executable in probe.PHYSICAL_ARTIFACTS:
                    source = root / relative
                    source.parent.mkdir(parents=True, exist_ok=True)
                    source.write_bytes((key + "-reviewed").encode())
                    source.chmod(0o700 if executable else 0o600)
                    sources[key] = source
                expected = probe._artifact_digests()
                first_state = root / "state-one"
                first_state.mkdir(mode=0o700)
                snapshots = probe._snapshot_reviewed_artifacts(
                    first_state, expected)
                for key, source in sources.items():
                    self.assertEqual(snapshots[key].read_bytes(),
                                     source.read_bytes())
                    self.assertEqual(snapshots[key].stat().st_mode & 0o777,
                                     0o400 if key == "module_sha256" else 0o500)

                # Mutating a build artifact after review cannot enter the trial.
                sources["module_sha256"].write_bytes(b"replaced module bytes")
                second_state = root / "state-two"
                second_state.mkdir(mode=0o700)
                with self.assertRaisesRegex(probe.ProbeError, "review"):
                    probe._snapshot_reviewed_artifacts(second_state, expected)
                self.assertFalse((second_state / "dm-swapz.ko").exists())

                # No-follow source validation also excludes symlink substitution
                # without disclosing the synthetic/private source path.
                sources["module_sha256"].unlink()
                sources["module_sha256"].symlink_to(sources["formatter_sha256"])
                with self.assertRaisesRegex(
                        probe.ProbeError,
                        "physical_artifact.module_sha256 "
                        "expected=readable_no_follow_file observed=errno_"
                        ) as blocked:
                    probe._artifact_digests()
                self.assertNotIn(directory, str(blocked.exception))

    def test_review_rejects_the_operator_as_reviewer(self):
        evidence = {"source_sha": "b" * 40, "head": "c" * 40,
                    "helper_sha256": hashlib.sha256(
                        SCRIPT.read_bytes()).hexdigest(),
                    "artifact_digests": {
                        key: str(index) * 64 for index, (key, _, _) in
                        enumerate(probe.PHYSICAL_ARTIFACTS, start=1)}}
        target = {"major": 8, "minor": 4, "partuuid": "deadbeef-04"}
        review = {
            "approved": True,
            "reviewer": "keivan",
            "approval_mode": "verbal",
            "approval_text": probe.VERBAL_APPROVAL_TEXT,
            "scope": probe.EXPECTED_SCOPE,
            "source_sha": evidence["source_sha"],
            "helper_git_sha": evidence["head"],
            "device_major_minor": "8:4",
            "device_partuuid": "deadbeef-04",
            "device_size_bytes": 1024,
            "original_header_sha256": "a" * 64,
            "device_uuid_path": "/dev/disk/by-uuid/test",
            "run_id": "0123456789abcdef0123456789abcdef",
            "helper_sha256": evidence["helper_sha256"],
            **evidence["artifact_digests"],
        }
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "review.json"
            path.write_text(json.dumps(review))
            with mock.patch.dict(os.environ, {"SUDO_USER": "keivan", "USER": "root"}):
                with self.assertRaisesRegex(probe.ProbeError, "separate"):
                    probe.validate_review(path, evidence, target)

    def test_recovery_refuses_a_different_confirmed_partition(self):
        state = {"device_arg": "/dev/disk/by-uuid/original"}
        with self.assertRaisesRegex(probe.ProbeError, "exact originally confirmed"):
            probe.inspect_target_identity_for_recovery(
                state, "/dev/disk/by-uuid/other", "/dev/disk/by-uuid/other")

    def test_recovery_only_accepts_its_generated_mapper_identity(self):
        token = "1234567890abcdef"
        probe._validate_owned_mapper_identity({
            "dm_name": f"swapz-demo-physical-{token}",
            "dm_uuid": f"SWAPZ-TEST-PHYSICAL-{token}",
        })
        with self.assertRaisesRegex(probe.ProbeError, "owned mapper"):
            probe._validate_owned_mapper_identity({
                "dm_name": "unrelated-mapper",
                "dm_uuid": f"SWAPZ-TEST-PHYSICAL-{token}",
            })
        with self.assertRaisesRegex(probe.ProbeError, "tokens"):
            probe._validate_owned_mapper_identity({
                "dm_name": f"swapz-demo-physical-{token}",
                "dm_uuid": f"SWAPZ-TEST-PHYSICAL-{'0' * 16}",
            })

    def test_recovery_verifies_header_before_reenabling_original_swap(self):
        events = []
        with tempfile.TemporaryDirectory() as temp:
            state_dir = Path(temp) / "state"
            state, header = self.make_recovery_state(state_dir)
            state["stage"] = "ORACLE_PASS"
            self.save_recovery_fixture(state_dir, state)
            active = {"path": state["device"], "priority": -1,
                      "size_kib": state["swap_size_kib"], "used_kib": 0}

            def run(args, **kwargs):
                del kwargs
                events.append(("run", tuple(args)))
                if args[:2] == ["dmsetup", "info"]:
                    return subprocess.CompletedProcess(
                        args, 0, stdout="No devices found\n", stderr="")
                return subprocess.CompletedProcess(args, 0, stdout="", stderr="")

            def read_header(_device, _target):
                events.append(("header-read",))
                return header

            with mock.patch.object(probe, "_validate_state_dir"), \
                    mock.patch.object(
                        probe, "inspect_target_identity_for_recovery",
                        return_value={"device": state["device"], "major": 8,
                                      "minor": 4, "size_bytes": state["size_bytes"],
                                      "partuuid": state["partuuid"]}), \
                    mock.patch.object(probe, "_run", side_effect=run), \
                    mock.patch.object(probe, "_holder_names", return_value=[]), \
                    mock.patch.object(probe, "_mountinfo_has_device",
                                      return_value=False), \
                    mock.patch.object(probe, "_verify_target_identity") as verified, \
                    mock.patch.object(probe, "_read_block0",
                                      side_effect=read_header), \
                    mock.patch.object(probe, "_write_block0") as write_header, \
                    mock.patch.object(probe, "_active_swap_for",
                                      side_effect=[None, None, active]):
                recovered = probe.recover(
                    state_dir, state["device_arg"], state["device_arg"])

        self.assertEqual(recovered["stage"], "COMPLETE")
        verified.assert_called()
        write_header.assert_not_called()
        header_read = next(i for i, event in enumerate(events)
                           if event[0] == "header-read")
        swapon_event = next(i for i, event in enumerate(events)
                            if event[0] == "run" and event[1][0] == "swapon")
        self.assertLess(header_read, swapon_event)
        self.assertEqual(events[swapon_event][1], ("swapon", state["device"]))
    def test_recovery_never_writes_header_when_original_swap_is_already_active(self):
        with tempfile.TemporaryDirectory() as temp:
            state_dir = Path(temp) / "state"
            state, header = self.make_recovery_state(state_dir)
            state["stage"] = "ORACLE_PASS"
            self.save_recovery_fixture(state_dir, state)
            active = {"path": state["device"], "used_kib": 0,
                      "size_kib": state["swap_size_kib"],
                      "priority": state["swap_priority"]}
            commands = []

            def run(args, **kwargs):
                del kwargs
                commands.append(tuple(args))
                return subprocess.CompletedProcess(
                    args, 0,
                    stdout=("No devices found\n" if args[:2] == ["dmsetup", "info"]
                            else ""),
                    stderr="")

            with mock.patch.object(probe, "_validate_state_dir"), \
                    mock.patch.object(
                        probe, "inspect_target_identity_for_recovery",
                        return_value={"device": state["device"], "major": 8,
                                      "minor": 4, "size_bytes": state["size_bytes"],
                                      "partuuid": state["partuuid"]}) as inspected, \
                    mock.patch.object(probe, "_run", side_effect=run), \
                    mock.patch.object(probe, "_holder_names", return_value=[]), \
                    mock.patch.object(probe, "_mountinfo_has_device",
                                      return_value=False), \
                    mock.patch.object(probe, "_verify_target_identity"), \
                    mock.patch.object(probe, "_read_block0",
                                      return_value=header), \
                    mock.patch.object(probe, "_write_block0") as write_header, \
                    mock.patch.object(probe, "_active_swap_for",
                                      return_value=active):
                recovered = probe.recover(
                    state_dir, state["device_arg"], state["device_arg"])

        self.assertEqual(recovered["stage"], "COMPLETE")
        inspected.assert_called_once()
        self.assertEqual(inspected.call_args.args[0]["run_id"], state["run_id"])
        self.assertEqual(inspected.call_args.args[1:],
                         (state["device_arg"], state["device_arg"]))
        write_header.assert_not_called()
        self.assertFalse(any(call[0] == "swapon" for call in commands))
    def test_legacy_journal_is_refused_before_device_access(self):
        with tempfile.TemporaryDirectory() as temp:
            state_dir = Path(temp) / "state"
            state, _ = self.make_recovery_state(state_dir)
            del state["raw_header_preservation_required"]
            self.save_recovery_fixture(state_dir, state)

            with mock.patch.object(probe, "_validate_state_dir"), \
                    mock.patch.object(
                        probe, "inspect_target_identity_for_recovery") as inspect, \
                    mock.patch.object(probe, "_run") as run, \
                    mock.patch.object(probe, "_write_block0") as write_header:
                with self.assertRaisesRegex(
                        probe.ProbeError,
                        "legacy pre-migration recovery journal requires "
                        "read-only manual recovery"):
                    probe.recover(
                        state_dir, state["device_arg"], state["device_arg"])

        inspect.assert_not_called()
        run.assert_not_called()
        write_header.assert_not_called()
    def test_recovery_refuses_malformed_original_swap_evidence_before_device_access(self):
        # A damaged saved active-swap flag previously skipped swapon, marked
        # COMPLETE and released ownership even with the original swap absent.
        cases = (
            ("inactive", "swap_was_active", False,
             "recovery_original_swap_active expected=true observed=false"),
            ("missing_active", "swap_was_active", None,
             "recovery_original_swap_active expected=true observed=missing"),
            ("truthy_integer", "swap_was_active", 1,
             "recovery_original_swap_active expected=true observed=invalid"),
            ("zero_size", "swap_size_kib", 0,
             "recovery_original_swap_size_kib expected=positive_integer observed=invalid"),
            ("string_size", "swap_size_kib", "16777212",
             "recovery_original_swap_size_kib expected=positive_integer observed=invalid"),
            ("missing_priority", "swap_priority", None,
             "recovery_original_swap_priority expected=integer observed=missing"),
            ("boolean_priority", "swap_priority", True,
             "recovery_original_swap_priority expected=integer observed=invalid"),
            ("oversize_capacity", "swap_size_kib", "oversize_capacity",
             "recovery_original_swap_size_kib expected=within_saved_device "
             "observed=exceeds_saved_device"),
            ("priority_above_restorable_range", "swap_priority", 32768,
             "recovery_original_swap_priority expected=negative_auto_or_0..32767 "
             "observed=out_of_range"),
        )
        for case, field, value, diagnostic in cases:
            with self.subTest(case=case), tempfile.TemporaryDirectory() as temporary:
                state_dir = Path(temporary) / "state"
                state, backup = self.make_recovery_state(state_dir)
                if value is None:
                    state.pop(field)
                elif value == "oversize_capacity":
                    state[field] = state["size_bytes"] // 1024 + 1
                else:
                    state[field] = value
                state_path = state_dir / probe.STATE_NAME
                state_path.write_text(json.dumps(state))
                original_record = state_path.read_bytes()
                marker_path = (
                    self.recovery_base / f"partition-{state['partuuid']}.active")
                consumed_path = (
                    self.recovery_base / f"consumed-{state['run_id']}.json")
                original_marker = marker_path.read_bytes()
                original_consumption = consumed_path.read_bytes()
                with mock.patch.object(probe, "_validate_state_dir"), \
                        mock.patch.object(
                            probe, "inspect_target_identity_for_recovery") as inspect, \
                        mock.patch.object(probe, "_mapper_exists") as mapper, \
                        mock.patch.object(probe, "_active_swap_for") as active, \
                        mock.patch.object(probe, "_read_block0",
                                          return_value=backup) as header_read, \
                        mock.patch.object(probe, "_run") as command, \
                        mock.patch.object(probe, "_write_block0") as header_write:
                    with self.assertRaises(probe.ProbeError) as rejected:
                        probe.recover(
                            state_dir, state["device_arg"], state["device_arg"])
                    self.assertIn(diagnostic, str(rejected.exception))
                    self.assertIn(
                        "restoration_stage=not_attempted "
                        "ownership_marker_action=not_attempted; "
                        "manual recovery required", str(rejected.exception))
                    inspect.assert_not_called()
                    mapper.assert_not_called()
                    active.assert_not_called()
                    header_read.assert_not_called()
                    command.assert_not_called()
                    header_write.assert_not_called()
                self.assertEqual(state_path.read_bytes(), original_record)
                self.assertEqual(marker_path.read_bytes(), original_marker)
                self.assertEqual(consumed_path.read_bytes(), original_consumption)

    def test_recovery_refuses_to_remove_mapper_with_a_different_uuid(self):
        with tempfile.TemporaryDirectory() as temp:
            state_dir = Path(temp) / "state"
            state, _ = self.make_recovery_state(state_dir)
            calls = []

            def run(args, **kwargs):
                del kwargs
                calls.append(tuple(args))
                columns = " 253 0" if "major,minor" in args else ""
                return subprocess.CompletedProcess(
                    args, 0, stdout=state["dm_name"] +
                    " SWAPZ-TEST-PHYSICAL-ffffffffffffffff" + columns +
                    "\n", stderr="")

            with mock.patch.object(probe, "_validate_state_dir"), \
                    mock.patch.object(
                        probe, "inspect_target_identity_for_recovery",
                        return_value={"device": state["device"], "major": 8,
                                      "minor": 4, "size_bytes": state["size_bytes"]}), \
                    mock.patch.object(probe, "_run", side_effect=run), \
                    mock.patch.object(probe, "_write_block0") as write_header:
                with self.assertRaisesRegex(probe.ProbeError, "UUID|substituted|mapper"):
                    probe.recover(
                        state_dir, state["device_arg"], state["device_arg"])

        # The exact name/UUID mismatch now fails on the first inventory
        # query, before any destructive recovery command is considered.
        self.assertGreaterEqual(len(calls), 1)
        self.assertEqual(calls[0][:2], ("dmsetup", "info"))
        write_header.assert_not_called()

    def test_remote_branch_check_uses_sudo_invoking_users_ssh_identity(self):
        sha = "c" * 40
        result = subprocess.CompletedProcess(
            [], 0, stdout=f"{sha}\trefs/heads/main\n", stderr="")
        with mock.patch.dict(os.environ, {
                    "SUDO_USER": "keivan", "GIT_DIR": "/malicious",
                    "GIT_CONFIG_PARAMETERS": "url.bad.insteadOf=github.com"
                }), \
                mock.patch.object(probe.os, "geteuid", return_value=0), \
                mock.patch.object(probe.shutil, "which",
                                   return_value="/usr/sbin/runuser"), \
                mock.patch.object(probe, "_run", return_value=result) as run:
            self.assertEqual(probe._remote_main_sha(), sha)
        args = run.call_args.args[0]
        self.assertEqual(args[:4], [
            "/usr/sbin/runuser", "--user", "keivan", "--"])
        self.assertEqual(args[4:], [
            "git", "ls-remote", probe.CANONICAL_MAIN_REMOTE, "refs/heads/main"])
        self.assertEqual(run.call_args.kwargs["cwd"], "/")
        environment = run.call_args.kwargs["env"]
        self.assertEqual(environment["GIT_CONFIG_NOSYSTEM"], "1")
        self.assertEqual(environment["GIT_CONFIG_GLOBAL"], os.devnull)
        self.assertNotIn("GIT_DIR", environment)
        self.assertNotIn("GIT_CONFIG_PARAMETERS", environment)

    def test_partition_identity_uses_primary_partuuid_grammar(self):
        size_bytes = 1024 * 1024 * 1024
        for partuuid in (
                "--------", "-deadbeef", "deadbeef-",
                "deadbeef--01", "1234-567", "deadbeef.01"):
            with self.subTest(partuuid=partuuid), \
                    mock.patch.object(
                        probe, "_run",
                        return_value=subprocess.CompletedProcess(
                            args=[], returncode=0,
                            stdout=json.dumps({"blockdevices": [{
                                "type": "part", "partuuid": partuuid,
                                "size": size_bytes}]}),
                            stderr="")):
                with self.assertRaisesRegex(
                        probe.ProbeError, "stable PARTUUID"):
                    probe._partition_identity("/dev/test-partition")

        with mock.patch.object(
                probe, "_run",
                return_value=subprocess.CompletedProcess(
                    args=[], returncode=0,
                    stdout=json.dumps({"blockdevices": [{
                        "type": "part", "partuuid": "DEADBEEF-01",
                        "size": size_bytes}]}),
                    stderr="")), \
                mock.patch.object(
                    probe, "block_identity", return_value=(8, 1)):
            self.assertEqual(
                probe._partition_identity("/dev/test-partition"),
                ("deadbeef-01", size_bytes))

    def test_partition_identity_kernel_fallback_requires_matching_device(self):
        """The kernel PARTUUID survives a changed swap header and udev gap."""
        size_bytes = 1024 * 1024 * 1024

        def lsblk(partuuid):
            return subprocess.CompletedProcess(
                [], 0, stdout=json.dumps({"blockdevices": [{
                    "type": "part", "partuuid": partuuid,
                    "size": size_bytes}]}), stderr="")

        with tempfile.TemporaryDirectory() as directory:
            partition_dir = Path(directory) / "8:1"
            partition_dir.mkdir()
            uevent = partition_dir / "uevent"
            good = ("MAJOR=8\nMINOR=1\nDEVNAME=sda1\n"
                    "DEVTYPE=partition\nPARTN=1\nPARTUUID=DEADBEEF-01\n")
            real_os_open = os.open

            def redirect_kernel_uevent(path, flags, *args, **kwargs):
                if str(path) == "/sys/dev/block/8:1/uevent":
                    path = str(uevent)
                return real_os_open(path, flags, *args, **kwargs)

            with mock.patch.object(probe, "block_identity",
                                   return_value=(8, 1)), \
                 mock.patch.object(probe.os, "open",
                                   side_effect=redirect_kernel_uevent):
                uevent.write_text(good, encoding="ascii")
                for missing in (None, ""):
                    with self.subTest(missing=missing), \
                         mock.patch.object(probe, "_run",
                                           return_value=lsblk(missing)):
                        self.assertEqual(
                            probe._partition_identity("/dev/test-partition"),
                            ("deadbeef-01", size_bytes))

                # Do not silently replace an explicit malformed udev value.
                with mock.patch.object(probe, "_run",
                                       return_value=lsblk("invalid::uuid")):
                    with self.assertRaisesRegex(
                            probe.ProbeError, "stable PARTUUID"):
                        probe._partition_identity("/dev/test-partition")

                for malformed in (
                        good.replace("MAJOR=8", "MAJOR=9"),
                        good.replace("DEVTYPE=partition", "DEVTYPE=disk"),
                        good.replace("PARTUUID=DEADBEEF-01\n", ""),
                        good + "MAJOR=8\n"):
                    uevent.write_text(malformed, encoding="ascii")
                    with self.subTest(uevent=malformed), \
                         mock.patch.object(probe, "_run",
                                           return_value=lsblk(None)):
                        with self.assertRaises(probe.ProbeError):
                            probe._partition_identity("/dev/test-partition")

    def test_recovery_survives_removed_original_swap_uuid_symlink(self):
        """Formatting invalidates /dev/disk/by-uuid, not the saved PARTUUID."""
        state = {
            "device_arg": "/dev/disk/by-uuid/original-swap",
            "device": "/dev/nvme0n1p3",
            "major": 259, "minor": 3,
            "size_bytes": 1024 * 1024 * 1024,
            "partuuid": "deadbeef-03",
        }
        completed = subprocess.CompletedProcess(
            [], 0, stdout=str(state["size_bytes"]) + "\n", stderr="")
        with mock.patch.object(probe, "block_identity", return_value=(259, 3)), \
                mock.patch.object(
                    probe, "_partition_identity",
                    return_value=("deadbeef-03", state["size_bytes"])), \
                mock.patch.object(probe, "_physical_parent_identity",
                                  return_value="259:0"), \
                mock.patch.object(probe, "_run", return_value=completed), \
                mock.patch.object(
                    probe.Path, "resolve",
                    side_effect=AssertionError("old swap UUID link was removed")):
            target = probe.inspect_target_identity_for_recovery(
                state, state["device_arg"], state["device_arg"])
        self.assertEqual(target["device"], state["device"])
        self.assertEqual(target["partuuid"], state["partuuid"])

    def test_recovery_refuses_repurposed_partition(self):
        state = {
            "device_arg": "/dev/disk/by-uuid/old",
            "device": "/dev/sdb2",
            "major": 8, "minor": 18,
            "size_bytes": 1024 * 1024 * 1024,
            "partuuid": "deadbeef-02",
        }
        completed = subprocess.CompletedProcess(
            [], 0, stdout=str(state["size_bytes"]) + "\n", stderr="")
        with mock.patch.object(probe, "block_identity", return_value=(8, 18)), \
                mock.patch.object(
                    probe, "_partition_identity",
                    return_value=("cafebabe-02", state["size_bytes"])), \
                mock.patch.object(probe, "_run", return_value=completed):
            with self.assertRaisesRegex(
                    probe.ProbeError, "recovery_partuuid_size"):
                probe.inspect_target_identity_for_recovery(
                    state, state["device_arg"], state["device_arg"])

    def test_recovery_preserves_bound_counter_source_without_root_admission_flags(self):
        state = {"device_arg": "/dev/disk/by-partuuid/deadbeef-03",
                 "device": "/dev/nvme0n1p3", "major": 259, "minor": 3,
                 "size_bytes": 1024 * 1024 * 1024, "partuuid": "deadbeef-03",
                 "parent_major_minor": "259:0", "lower_io_major_minor": "259:3"}
        result = subprocess.CompletedProcess([], 0, stdout=str(state["size_bytes"]))
        with mock.patch.object(probe, "block_identity", return_value=(259, 3)), \
                mock.patch.object(probe, "_partition_identity",
                                  return_value=("deadbeef-03", state["size_bytes"])), \
                mock.patch.object(probe, "_physical_parent_identity", return_value="259:0"), \
                mock.patch.object(probe, "_run", return_value=result):
            target = probe.inspect_target_identity_for_recovery(
                state, state["device_arg"], state["device_arg"])
            self.assertEqual(probe._lower_io_major_minor(target), "259:3")
            # Old journals retain their original parent accounting, not the
            # new trial's selected-partition evidence policy.
            legacy = {key: value for key, value in state.items() if key != "lower_io_major_minor"}
            old_target = probe.inspect_target_identity_for_recovery(
                legacy, state["device_arg"], state["device_arg"])
            self.assertEqual(probe._lower_io_major_minor(old_target), "259:0")
            for value in (None, True, "259:9", "/private/KEEP_PRIVATE"):
                with self.subTest(value=value), self.assertRaisesRegex(
                        probe.ProbeError, "recovery_lower_counter_identity"):
                    probe.inspect_target_identity_for_recovery(
                        {**state, "lower_io_major_minor": value},
                        state["device_arg"], state["device_arg"])

    def test_counter_binding_is_immutable_and_matches_recovery_results(self):
        with tempfile.TemporaryDirectory() as directory:
            state_dir = Path(directory) / "run"
            state, _header = self.make_recovery_state(state_dir)
            results = json.loads((state_dir / probe.RESULTS_NAME).read_text())
        counter = f"{state['major']}:{state['minor']}"
        state["lower_io_major_minor"] = counter
        results.update(lower_io_major_minor=counter,
                       lower_io_source=f"/sys/dev/block/{counter}/stat")
        probe._require_recovery_results_binding(state, results)
        self.assertTrue(probe._recovery_state_identity_matches(state, dict(state)))
        for value in (None, True, state["parent_major_minor"], "8:99"):
            with self.subTest(value=value):
                changed = {**state, "lower_io_major_minor": value}
                self.assertFalse(probe._recovery_state_identity_matches(state, changed))
                with self.assertRaisesRegex(probe.ProbeError, "lower_counter_identity"):
                    probe._require_recovery_results_binding(changed, results)
        missing = {key: value for key, value in state.items() if key != "lower_io_major_minor"}
        self.assertFalse(probe._recovery_state_identity_matches(state, missing))
        with self.assertRaisesRegex(probe.ProbeError, "lower_counter_identity"):
            probe._require_recovery_results_binding(missing, results)
        for changed_results in (
                {key: value for key, value in results.items() if key != "lower_io_major_minor"},
                {**results, "lower_io_source": f"/sys/dev/block/{state['parent_major_minor']}/stat"}):
            with self.assertRaisesRegex(probe.ProbeError, "lower_counter_identity"):
                probe._require_recovery_results_binding(state, changed_results)

    def test_new_raw_header_preservation_claim_is_immutable(self):
        # Historical journals lack the flag on both sides. Once a new run
        # records it, later recovery snapshots may not remove or weaken it.
        original = {field: "same" for field, _ in probe.RECOVERY_RECORD_BINDINGS}
        self.assertTrue(probe._recovery_state_identity_matches(
            original, dict(original)))
        original["raw_header_preservation_required"] = True
        self.assertTrue(probe._recovery_state_identity_matches(
            original, dict(original)))
        for altered in (False, None, "true"):
            observed = dict(original)
            observed["raw_header_preservation_required"] = altered
            self.assertFalse(probe._recovery_state_identity_matches(
                original, observed))
        observed = dict(original)
        del observed["raw_header_preservation_required"]
        self.assertFalse(probe._recovery_state_identity_matches(
            original, observed))
        historical = dict(observed)
        self.assertFalse(probe._recovery_state_identity_matches(
            historical, original))
        self.assertTrue(probe._recovery_state_identity_matches(
            historical, dict(historical)))

        current = dict(original)
        current["unrelated_swapfiles_deactivated_by_run"] = False
        self.assertTrue(probe._recovery_state_identity_matches(
            current, dict(current)))
        for altered in (True, None, 0, 1, "false"):
            observed = dict(current)
            observed["unrelated_swapfiles_deactivated_by_run"] = altered
            self.assertFalse(probe._recovery_state_identity_matches(
                current, observed))
        observed = dict(current)
        del observed["unrelated_swapfiles_deactivated_by_run"]
        self.assertFalse(probe._recovery_state_identity_matches(
            current, observed))

    def test_git_evidence_runs_as_the_sudo_operator(self):
        completed = subprocess.CompletedProcess([], 0, stdout="ok\n", stderr="")
        with mock.patch.object(probe.os, "geteuid", return_value=0), \
                mock.patch.dict(os.environ, {"SUDO_USER": "keivan"}), \
                mock.patch.object(probe.shutil, "which",
                                  return_value="/usr/sbin/runuser"), \
                mock.patch.object(probe, "_run",
                                  return_value=completed) as run:
            self.assertEqual(probe._git("status", "--porcelain"), "ok")
        args = run.call_args.args[0]
        self.assertEqual(
            args[:5],
            ["/usr/sbin/runuser", "--user", "keivan", "--", "git"])
        self.assertEqual(args[5:], ["status", "--porcelain"])
        self.assertEqual(run.call_args.kwargs["cwd"], probe.ROOT)

    def test_untracked_preconsent_inventory_is_private_and_fail_closed(self):
        """Exercise the actual unprivileged helper in the official rootless suite."""
        script = ROOT / "tools/algorithm-physical.py"
        specification = importlib.util.spec_from_file_location(
            "physical_source_inventory_fixture", script)
        self.assertIsNotNone(specification)
        self.assertIsNotNone(specification.loader)
        subject = importlib.util.module_from_spec(specification)
        specification.loader.exec_module(subject)
        with tempfile.TemporaryDirectory() as directory:
            checkout = Path(directory)
            private_directory = checkout / "build/tests"
            private_directory.mkdir(parents=True)
            private_name = "private/owner\nfilename.txt"
            names = [private_name] + [
                f"private/other-{index}" for index in range(68)]
            fake_probe = mock.Mock()
            fake_probe._git_result.return_value = SimpleNamespace(
                stdout="\0".join(names) + "\0")
            output = io.StringIO()
            with mock.patch.object(subject, "ROOT", checkout), \
                    mock.patch("sys.stdout", output):
                subject._emit_private_untracked_checkout_inventory(fake_probe)
            files = list(private_directory.glob(
                "source-untracked-*.private.json"))
            self.assertEqual(len(files), 1)
            self.assertEqual(stat.S_IMODE(files[0].stat().st_mode), 0o600)
            record = json.loads(files[0].read_text())
            self.assertEqual(record["schema"],
                             "swapz-private-untracked-inventory-v1")
            self.assertEqual(record["total_count"], len(names))
            self.assertEqual(record["paths"], names[:64])
            self.assertTrue(record["truncated"])
            self.assertIn("owner-only mode 0600", output.getvalue())
            self.assertNotIn(private_name, output.getvalue())
            fake_probe._git_result.assert_called_once_with(
                "ls-files", "--others", "--exclude-standard", "-z")
            fake_probe._git_result.return_value = SimpleNamespace(
                stdout="malformed without NUL")
            output = io.StringIO()
            with mock.patch.object(subject, "ROOT", checkout), \
                    mock.patch("sys.stdout", output):
                subject._emit_private_untracked_checkout_inventory(fake_probe)
            self.assertIn("inventory unavailable", output.getvalue())
            self.assertEqual(len(list(private_directory.glob(
                "source-untracked-*.private.json"))), 1)

            # An attacker-substituted output directory is not writable proof.
            # A symlink must not redirect the private inventory elsewhere.
            retained_directory = checkout / "build/retained-tests"
            private_directory.rename(retained_directory)
            private_directory.symlink_to(
                retained_directory, target_is_directory=True)
            fake_probe._git_result.return_value = SimpleNamespace(
                stdout="private/owner.txt\0")
            output = io.StringIO()
            with mock.patch.object(subject, "ROOT", checkout), \
                    mock.patch("sys.stdout", output):
                subject._emit_private_untracked_checkout_inventory(fake_probe)
            self.assertIn("inventory unavailable", output.getvalue())
            self.assertEqual(len(list(retained_directory.glob(
                "source-untracked-*.private.json"))), 1)

        # Git provenance remains denied even when the private inventory works.
        fake_probe._git.side_effect = lambda *arguments: (
            "main" if arguments[0] == "symbolic-ref" else
            "?? private/owner" if arguments[0] == "status" else "a" * 40)
        fake_probe._has_non_report_worktree_changes.return_value = True
        fake_probe._development_dirty_worktree_kinds.return_value = "untracked"
        fake_specification = SimpleNamespace(loader=mock.Mock())
        with mock.patch.object(
                subject.importlib.util, "spec_from_file_location",
                return_value=fake_specification), \
                mock.patch.object(
                    subject.importlib.util, "module_from_spec",
                    return_value=fake_probe), \
                mock.patch.object(
                    subject, "_emit_private_untracked_checkout_inventory"
                    ) as inventory:
            self.assertEqual(subject._canonical_source_preflight(
                ["--algorithm-ram-evidence", "/private/evidence",
                 "--algorithm-ram-nonce", "a" * 32]),
                "local_checkout_changed_kind_untracked")
            inventory.assert_called_once_with(fake_probe)
            fake_probe._read_algorithm_ram_development_evidence.assert_not_called()
            fake_probe._require_development_canonical_main.assert_not_called()

    def test_generated_report_does_not_dirty_physical_source_checkout(self):
        # Exercise the real Git pathspec: only the root report is excluded,
        # including when staged. Nested names and all other changes still fail.
        with tempfile.TemporaryDirectory() as directory:
            checkout = Path(directory)

            def git(*arguments):
                result = subprocess.run(
                    ["git", "-C", str(checkout), *arguments],
                    capture_output=True, text=True, check=False, timeout=HANG_GUARD_SECONDS)
                self.assertEqual(result.returncode, 0, result.stderr)
                return result.stdout.strip()

            git("init", "-q", "-b", "main")
            git("config", "user.name", "Swapz Fixture")
            git("config", "user.email", "fixture@example.invalid")
            (checkout / "src").mkdir()
            source = checkout / "src" / "test_results.json"
            source.write_text("source bytes\n")
            report = checkout / "test_results.json"
            report.write_text('{"status":"old"}\n')
            git("add", ".")
            git("commit", "-q", "-m", "baseline")
            with mock.patch.object(probe, "ROOT", checkout):
                self.assertFalse(probe._has_non_report_worktree_changes())
                report.write_text('{"status":"new"}\n')
                self.assertFalse(probe._has_non_report_worktree_changes())
                git("add", "test_results.json")
                self.assertFalse(probe._has_non_report_worktree_changes())
                source.write_text("different source bytes\n")
                self.assertTrue(probe._has_non_report_worktree_changes())
                source.write_text("source bytes\n")
                self.assertFalse(probe._has_non_report_worktree_changes())
                (checkout / "private-note.txt").write_text("not admitted\n")
                self.assertTrue(probe._has_non_report_worktree_changes())
                (checkout / "private-note.txt").unlink()
                self.assertFalse(probe._has_non_report_worktree_changes())
                source.write_text("staged source bytes\n")
                git("add", "src/test_results.json")
                source.write_text("source bytes\n")
                self.assertTrue(probe._has_non_report_worktree_changes())

    def test_dirty_development_worktree_classifies_without_exposing_paths(self):
        # Diagnostics never allow admission or print source/report contents.
        source_query = ("status", "--porcelain", "--untracked-files=no",
                        "--", ".", ":(exclude)test_results.json")
        report_query = ("status", "--porcelain", "--untracked-files=no",
                        "--", "test_results.json")
        untracked_query = ("ls-files", "--others", "--exclude-standard")
        for changed_source, changed_report, untracked, expected in (
                (True, False, False, "tracked_source"),
                (False, True, False, "generated_report"),
                (False, False, True, "untracked"),
                (True, True, True, "tracked_source,generated_report,untracked"),
                (False, False, False, "unclassified")):
            with self.subTest(expected=expected):
                outputs = {
                    source_query: " M private/source.c" if changed_source else "",
                    report_query: " M test_results.json" if changed_report else "",
                    untracked_query: "private/untracked" if untracked else "",
                }
                with mock.patch.object(
                        probe, "_git",
                        side_effect=lambda *arguments: outputs[arguments]) as git:
                    self.assertEqual(
                        probe._development_dirty_worktree_kinds(), expected)
                self.assertEqual(git.call_count, 3)
                self.assertNotIn("private", expected)

    def test_physical_host_gate_rejects_vm_container_and_unknown(self):
        with mock.patch.object(probe.shutil, "which",
                               return_value="/usr/bin/systemd-detect-virt"), \
                mock.patch.object(probe, "_run", side_effect=[
                    subprocess.CompletedProcess([], 1, stdout="none\n", stderr=""),
                    subprocess.CompletedProcess([], 1, stdout="none\n", stderr=""),
                ]) as run:
            probe._require_physical_host()
        self.assertEqual([call.args[0][1] for call in run.call_args_list],
                         ["--vm", "--container"])

        for output, code in (("kvm\n", 0), ("podman\n", 0), ("", 2)):
            with self.subTest(output=output, code=code), \
                    mock.patch.object(probe.shutil, "which",
                                      return_value="/usr/bin/systemd-detect-virt"), \
                    mock.patch.object(probe, "_run", return_value=
                                      subprocess.CompletedProcess(
                                          [], code, stdout=output,
                                          stderr="detection error")):
                with self.assertRaisesRegex(probe.ProbeError,
                                            "not allowed|cannot establish"):
                    probe._require_physical_host()

        with mock.patch.object(probe.shutil, "which", return_value=None):
            with self.assertRaisesRegex(probe.ProbeError,
                                        "systemd-detect-virt is required"):
                probe._require_physical_host()

    def test_virtual_development_io_source_is_vm_scoped(self):
        target = {
            "major": 259, "minor": 3,
            "parent_major_minor": "259:0",
            "virtual_device_only": True,
        }
        self.assertEqual(probe._lower_io_major_minor(target), "259:3")
        target["virtual_device_only"] = False
        self.assertEqual(probe._lower_io_major_minor(target), "259:0")

    def test_shared_root_trial_samples_partition_not_busy_root_parent(self):
        target = {"major": 8, "minor": 4, "parent_major_minor": "8:0",
                  "root_same_physical_parent": True}
        values = [0] * probe.MIN_BLOCK_STAT_FIELDS
        reads = []
        def read_stat(path, *_args, **_kwargs):
            reads.append(str(path))
            if str(path) == "/sys/dev/block/8:0/stat":
                values[0] += 1
                values[2] += 8
                values[4] += 1
                values[6] += 8
            return " ".join(map(str, values))
        with mock.patch.object(probe.Path, "read_text", read_stat):
            before = probe._block_stat_snapshot(target)
            after = probe._block_stat_snapshot(target)
        self.assertEqual(reads, ["/sys/dev/block/8:4/stat"] * 2)
        self.assertEqual(before["device_major_minor"], "8:4")
        self.assertTrue(all(value == 0 for value in probe._lower_io_delta(before, after).values()))
        for fields in ({"major": True}, {"minor": None}, {"major": -1}):
            with self.subTest(fields=fields):
                self.assertIsNone(probe._lower_io_major_minor({**target, **fields}))

    def test_initial_block_oracle_requires_positive_lower_reads_and_writes(self):
        _events, state, _target = self.simulate_physical_run(zero_lower_activity=True)
        phase = state["_test_results"]["physical_oracle_phases"][0]
        self.assertEqual(phase["status"], "FAIL")
        self.assertEqual(phase["failure_kind"], "unproven_lower_read_write")
        self.assertEqual(state["stage"], "COMPLETE")

    def test_shared_root_trial_final_gate_rechecks_partition_counter_binding(self):
        _events, state, target = self.simulate_physical_run(
            development_only=True, shared_root=True)
        self.assertEqual(state["_test_results"]["oracle_suite"], "PASS")
        self.assertEqual(state["_test_results"]["lower_io_source"],
                         f"/sys/dev/block/{target['major']}:{target['minor']}/stat")
        self.assertIn("partition", state["_test_results"]["lower_io_claim_boundary"])
        for fault in ("zero_lower_activity", "shared_parent_counter_substitution"):
            with self.subTest(fault=fault):
                _events, failed, _target = self.simulate_physical_run(
                    development_only=True, shared_root=True,
                    teardown_oracle_metadata=fault)
                self.assertTrue(failed["_test_final_evidence_rejected"])

    def test_vm_host_requires_explicit_virtual_lane(self):
        def status(args, **_kwargs):
            if args[-1] == "--vm":
                return subprocess.CompletedProcess(args, 0, stdout="vmware\n")
            return subprocess.CompletedProcess(args, 1, stdout="none\n")

        with mock.patch.object(probe.shutil, "which",
                               return_value="/usr/bin/systemd-detect-virt"), \
             mock.patch.object(probe, "_run", side_effect=status):
            self.assertTrue(probe._require_physical_host(allow_virtual=True))
            with self.assertRaisesRegex(probe.ProbeError, "not allowed in a vm"):
                probe._require_physical_host()
        with mock.patch.object(probe.shutil, "which",
                               return_value="/usr/bin/systemd-detect-virt"), \
             mock.patch.object(probe, "_run", return_value=(
                 subprocess.CompletedProcess([], 1, stdout="none\n"))):
            with self.assertRaisesRegex(probe.ProbeError, "requires a verified VM"):
                probe._require_physical_host(allow_virtual=True)

    def test_verbal_approval_is_bound_to_exact_reviewer_wording(self):
        self.assertEqual(
            probe.VERBAL_APPROVAL_TEXT,
            "Approved for one bounded physical swap-partition correctness round-trip only, "
            "provided the exact qualified artifacts remain unchanged, the current "
            "helper-policy commit passes its non-privileged CI, the selected partition "
            "passes every read-only identity/safety check, its SWAPSPACE2 header remains "
            "byte-exact and immutable, and same-boot root-owned runtime state tracks the "
            "owned mapper transition. Only the mapper may be formatted. Any mismatch, "
            "unexpected state, or ownership uncertainty voids this approval and requires "
            "the run to stop.")

    def test_kernel_evidence_keeps_only_bounded_swapz_messages(self):
        output = "unrelated kernel detail\n" + "\n".join(
            f"kernel: dm-swapz warning {index}" for index in range(40))
        with mock.patch.object(probe.shutil, "which",
                               return_value="/usr/bin/journalctl"), \
                mock.patch.object(probe, "_run", return_value=
                                  subprocess.CompletedProcess(
                                      [], 0, stdout=output, stderr="")) as run:
            record = probe._kernel_swapz_messages("2026-11-02T12:00:00Z")
        self.assertTrue(record["available"])
        self.assertEqual(record["matching_line_count"], 40)
        self.assertNotIn("unrelated kernel detail", record["messages"])
        self.assertLessEqual(len(record["messages"]),
                             probe.MAX_RECORDED_OUTPUT_CHARS)
        self.assertIn("--since=2026-11-02T12:00:00Z",
                      run.call_args.args[0])

    def test_recovery_observations_use_durable_original_swap_parameters(self):
        header = b"S" * probe.PAGE_BYTES
        state = {
            "partuuid": "deadbeef-04",
            "run_id": "0123456789abcdef0123456789abcdef",
            "dm_name": "swapz-demo-physical-1234567890abcdef",
            "dm_uuid": "SWAPZ-TEST-PHYSICAL-1234567890abcdef",
            "stage": "COMPLETE",
            "swap_was_active": True,
            "swap_size_kib": 16777212,
            "swap_priority": -1,
        }
        # Standalone recovery supplies only identity fields, not swap capacity
        # or priority. Post-swapon usage may become nonzero immediately.
        target = {"device": "/dev/sda4", "major": 8, "minor": 4,
                  "size_bytes": 17179869184, "partuuid": "deadbeef-04"}
        expected_inventory = {"other_mapper_count": 0,
                              "other_mapper_sha256": hashlib.sha256(b"[]").hexdigest()}
        cases = (
            ({"kind": "partition", "size_kib": 16777212,
              "priority": -1, "used_kib": 720900}, True),
            ({"kind": "partition", "size_kib": 16777211,
              "priority": -1, "used_kib": 0}, False),
            ({"kind": "partition", "size_kib": 16777212,
              "priority": 1, "used_kib": 0}, False),
            (None, False),
        )
        with mock.patch.object(probe, "_read_block0", return_value=header), \
                mock.patch.object(probe, "_block_stat_snapshot",
                                  return_value={"available": False}), \
                mock.patch.object(probe, "_kernel_swapz_messages",
                                  return_value={"available": False}), \
                mock.patch.object(probe, "_mapper_exists",
                                  return_value=False), \
                mock.patch.object(probe, "_dm_inventory_snapshot",
                                  return_value=expected_inventory), \
                mock.patch.object(probe, "_save_results") as saved:
            for active_row, expected in cases:
                with self.subTest(row=active_row), mock.patch.object(
                        probe, "_active_swap_for", return_value=active_row):
                    results = {
                        "original_header_sha256": hashlib.sha256(
                            header).hexdigest(),
                        "start_timestamp": "2026-11-02T16:00:00Z",
                        "dm_inventory_before": expected_inventory,
                    }
                    probe._final_observations(
                        results, self.recovery_base, state, target)
                    self.assertEqual(results["restored_swap_verified"], expected)
                    self.assertEqual(results["final_swap_row"], active_row)
            self.assertEqual(saved.call_count, len(cases))
        missing_state = {**state, "swap_priority": None}
        with mock.patch.object(probe, "_read_block0", return_value=header), \
                mock.patch.object(probe, "_block_stat_snapshot",
                                  return_value={"available": False}), \
                mock.patch.object(probe, "_kernel_swapz_messages",
                                  return_value={"available": False}), \
                mock.patch.object(probe, "_mapper_exists",
                                  return_value=False), \
                mock.patch.object(probe, "_dm_inventory_snapshot",
                                  return_value=expected_inventory), \
                mock.patch.object(probe, "_active_swap_for",
                                  return_value=cases[0][0]), \
                mock.patch.object(probe, "_save_results"):
            results = {"original_header_sha256": hashlib.sha256(header).hexdigest(),
                       "dm_inventory_before": expected_inventory}
            probe._final_observations(
                results, self.recovery_base, missing_state, target)
            self.assertFalse(results["restored_swap_verified"])

    def test_kernel_log_falls_back_without_attributing_old_dmesg_to_run(self):
        def tool_path(command):
            return {"journalctl": "/usr/bin/journalctl",
                    "dmesg": "/usr/bin/dmesg"}.get(command)

        commands = []
        def run(command, **kwargs):
            del kwargs
            commands.append(tuple(command))
            if command[0] == "/usr/bin/journalctl":
                return subprocess.CompletedProcess(
                    command, 1, stdout="",
                    stderr="journalctl: journal unavailable")
            return subprocess.CompletedProcess(
                command, 0, stdout=(
                    "unrelated previous boot message\n"
                    "kernel: dm-swapz lower or mapping error -5 [old]\n"
                    "kernel: dm-swapz loaded\n"), stderr="")

        with mock.patch.object(probe.shutil, "which",
                               side_effect=tool_path), \
                mock.patch.object(probe, "_run", side_effect=run):
            record = probe._kernel_swapz_messages("2026-11-02T16:00:00Z")
        self.assertTrue(record["available"])
        self.assertEqual(record["source"], "dmesg")
        self.assertFalse(record["time_filter_applied"])
        self.assertEqual(record["matching_line_count"], 2)
        self.assertIn("journal unavailable", record["journalctl_error"])
        self.assertIn("lower or mapping error -5", record["messages"])
        self.assertEqual(len(commands), 2)
        self.assertIn("--dmesg", commands[0])
        self.assertIn("--since=2026-11-02T16:00:00Z", commands[0])
        self.assertIn("--time-format=iso", commands[1])

    def test_failed_kernel_log_fallback_is_not_reported_as_available(self):
        def tool_path(command):
            return {"journalctl": "/usr/bin/journalctl",
                    "dmesg": "/usr/bin/dmesg"}.get(command)
        with mock.patch.object(probe.shutil, "which",
                               side_effect=tool_path), \
                mock.patch.object(probe, "_run", return_value=
                    subprocess.CompletedProcess(
                        [], 1, stdout="", stderr="unsupported option")):
            record = probe._kernel_swapz_messages("2026-11-02T16:00:00Z")
        self.assertFalse(record["available"])
        self.assertEqual(record["source"], "dmesg")
        self.assertEqual(record["return_code"], 1)
        self.assertFalse(record["time_filter_applied"])
        self.assertIn("unsupported option", record["journalctl_error"])

    def test_live_host_identity_uses_canonical_v2_digest_and_fails_closed(self):
        product_uuid = b"A1B2C3D4-E5F6-1234-ABCD-ABCDEF123456"
        machine_id = b"ABCDEF0123456789ABCDEF0123456789"
        fixture_dir = self.recovery_base / "host-records"
        fixture_dir.mkdir()
        dmi_file = fixture_dir / "product_uuid"
        installation_file = fixture_dir / "machine-id"
        file_paths = {
            "/sys/class/dmi/id/product_uuid": dmi_file,
            "/etc/machine-id": installation_file,
        }
        real_open = os.open
        real_fstat = os.fstat
        stable_fields = (
            "st_dev", "st_ino", "st_mode", "st_uid", "st_gid", "st_nlink",
            "st_size", "st_mtime_ns", "st_ctime_ns",
        )

        def calculate_identity(dmi_value, machine_value, metadata_fault=None):
            for path, value in ((dmi_file, dmi_value),
                                (installation_file, machine_value)):
                if value is None:
                    path.unlink(missing_ok=True)
                else:
                    path.write_bytes(value)
                    # The production identity reader rejects writable group
                    # or other bits; fixture mode must not depend on umask.
                    path.chmod(0o600)
            if metadata_fault == "symlink":
                dmi_file.unlink()
                dmi_file.symlink_to(installation_file)
            metadata_reads = 0

            def open_record(path, flags):
                self.assertIn(path, file_paths)
                self.assertTrue(flags & os.O_NOFOLLOW)
                self.assertTrue(flags & os.O_CLOEXEC)
                return real_open(file_paths[path], flags)

            def stat_record(file_descriptor):
                nonlocal metadata_reads
                metadata_reads += 1
                observed = real_fstat(file_descriptor)
                trusted = {field: getattr(observed, field)
                           for field in stable_fields}
                # The private fixture is unprivileged; only its fstat owner is
                # simulated as root. All actual descriptor I/O stays private.
                trusted["st_uid"] = 0
                if metadata_fault == "untrusted_owner":
                    trusted["st_uid"] = 1000
                elif metadata_fault == "hard_link":
                    trusted["st_nlink"] = 2
                elif metadata_fault == "group_writable":
                    trusted["st_mode"] |= 0o020
                elif metadata_fault == "world_writable":
                    trusted["st_mode"] |= 0o002
                elif metadata_fault == "changed_during_read" and metadata_reads == 2:
                    trusted["st_size"] += 1
                return SimpleNamespace(**trusted)

            with mock.patch.object(probe.os, "open", side_effect=open_record), \
                    mock.patch.object(probe.os, "fstat",
                                      side_effect=stat_record), \
                    mock.patch.object(probe.platform, "machine",
                                      return_value="x86_64"):
                return probe.live_host_identity()

        identity = calculate_identity(product_uuid + b"\n", machine_id + b"\n")
        self.assertEqual(identity, {
            # The report importer still requires this existing schema label.
            "schema": "swapz-host-v1",
            "architecture": "x86_64",
            "id_sha256": hashlib.sha256(
                b"swapz-host-v2\0" + product_uuid.lower() +
                machine_id.lower()).hexdigest(),
        })
        self.assertNotEqual(identity["id_sha256"], hashlib.sha256(
            b"swapz-host\0" + machine_id.lower()).hexdigest())
        self.assertEqual(identity, calculate_identity(
            product_uuid.lower(), machine_id.lower()))
        self.assertNotIn(product_uuid.decode(), json.dumps(identity))
        self.assertNotIn(machine_id.decode(), json.dumps(identity))

        other_product = calculate_identity(
            b"B1B2C3D4-E5F6-1234-ABCD-ABCDEF123456", machine_id)
        other_installation = calculate_identity(
            product_uuid, b"BBCDEF0123456789ABCDEF0123456789")
        self.assertNotEqual(identity["id_sha256"], other_product["id_sha256"])
        self.assertNotEqual(identity["id_sha256"],
                            other_installation["id_sha256"])
        report = {
            "overall": "PASS", "source_sha": "a" * 40,
            "tested_commit_sha": "a" * 40,
            "stages": [
                {"name": name, "status": "PASS", "exit_code": 0}
                for name in probe.QUALIFICATION_STAGE_NAMES
            ],
            "qualified_artifacts": {
                "status": "AVAILABLE",
                **{key: "a" * 64 for key, _, _ in probe.PHYSICAL_ARTIFACTS},
            },
            "host_identity": identity,
        }
        self.assertTrue(probe._report_is_owner_pass(report, identity))
        self.assertFalse(probe._report_is_owner_pass(report, other_product))
        self.assertFalse(probe._report_is_owner_pass(
            report, other_installation))

        for name, dmi_value, machine_value, metadata_fault in (
                ("malformed_dmi", b"not-a-uuid", machine_id, None),
                ("zero_dmi", b"00000000-0000-0000-0000-000000000000",
                 machine_id, None),
                ("missing_dmi", None, machine_id, None),
                ("whitespace", product_uuid + b" ", machine_id, None),
                ("extra_newline", product_uuid + b"\n\n", machine_id, None),
                ("malformed_machine", product_uuid, b"not-a-machine-id", None),
                ("zero_machine", product_uuid, b"0" * 32, None),
                ("missing_machine", product_uuid, None, None),
                ("untrusted_owner", product_uuid, machine_id,
                 "untrusted_owner"),
                ("hard_link", product_uuid, machine_id, "hard_link"),
                ("group_writable", product_uuid, machine_id,
                 "group_writable"),
                ("world_writable", product_uuid, machine_id,
                 "world_writable"),
                ("oversized_dmi", product_uuid + b"ABCD", machine_id, None),
                ("changed_during_read", product_uuid, machine_id,
                 "changed_during_read"),
                ("symlink", product_uuid, machine_id, "symlink")):
            with self.subTest(name=name):
                with self.assertRaises(probe.ProbeError) as rejected:
                    calculate_identity(dmi_value, machine_value,
                                       metadata_fault=metadata_fault)
                self.assertEqual(
                    str(rejected.exception),
                    "cannot identify the current host for physical smoke")
                self.assertTrue(rejected.exception.__suppress_context__)
                self.assertNotIn(product_uuid.decode(),
                                 str(rejected.exception))
                self.assertNotIn(machine_id.decode(),
                                 str(rejected.exception))

    def test_live_host_gate_and_identical_artifact_history(self):
        source = "a" * 40
        earlier_source = "0" * 40
        head = "b" * 40
        local_host = {"schema": "swapz-host-v1", "architecture": "x86_64",
                      "id_sha256": "1" * 64}
        artifact_digests = {
            key: str(index) * 64 for index, (key, _, _) in
            enumerate(probe.PHYSICAL_ARTIFACTS, start=1)}
        changed_artifacts = {
            key: str(index + 3) * 64 for index, (key, _, _) in
            enumerate(probe.PHYSICAL_ARTIFACTS, start=1)}

        def report(report_source, *, duration=1, host=None, artifacts=None,
                   blocked=False):
            stages = [{"name": name, "status": "PASS", "exit_code": 0}
                      for name in probe.QUALIFICATION_STAGE_NAMES]
            if blocked:
                stages[-1]["status"] = "BLOCKED"
            return {
                "overall": "PASS" if not blocked else "BLOCKED",
                "tested_commit_sha": report_source,
                "source_sha": report_source,
                "host_identity": dict(host if host is not None else local_host),
                "qualified_artifacts": {
                    "status": "AVAILABLE",
                    **(artifacts if artifacts is not None else artifact_digests),
                },
                "stages": stages,
                "duration": duration,
            }

        current = report(source, duration=3)
        histories = {
            "latest": current,
            "earlier": report(earlier_source, duration=1),
            "duplicate": report(earlier_source, duration=1),
            "different-artifacts": report(
                earlier_source, duration=2, artifacts=changed_artifacts),
            "foreign-host": report(
                earlier_source, duration=4,
                host=dict(local_host, id_sha256="2" * 64)),
            "blocked": report(earlier_source, duration=5, blocked=True),
        }
        commits = ["policy-one", "policy-two"]
        changed_paths = {
            "policy-one": "tests/tools/physical-swap-probe.py",
            "policy-two": "docs/testing_standards.md",
        }
        publications = ["latest", "earlier", "duplicate",
                        "different-artifacts", "foreign-host", "blocked"]

        def git(*args, **kwargs):
            del kwargs
            if args[0] == "symbolic-ref":
                return "main"
            if args[0] == "status":
                return ""
            if args[0] == "rev-parse":
                return head
            if args[0] == "rev-list" and args[1:3] == (
                    "--reverse", "--first-parent"):
                return "\n".join(commits)
            if args[0] == "rev-list" and args[1:4] == (
                    "--parents", "-n", "1"):
                commit = args[4]
                parent = source if commit == "policy-one" else "policy-one"
                return f"{commit} {parent}"
            if args[0] == "diff-tree":
                return changed_paths[args[-1]]
            if args[0] == "log":
                self.assertIn("--first-parent", args)
                self.assertEqual(args[3], head)
                return "\n".join(publications)
            raise AssertionError(args)

        def git_result(*args, **kwargs):
            del kwargs
            if args[0] == "merge-base":
                child = args[2]
                parent = args[3]
                status = 0 if child in (source, earlier_source) and \
                    parent in (source, head) else 1
                return subprocess.CompletedProcess(args, status, stdout="", stderr="")
            if args[0] == "show":
                name = args[1].split(":")[0]
                return subprocess.CompletedProcess(
                    args, 0, stdout=json.dumps(histories[name]), stderr="")
            raise AssertionError(args)

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "test_results.json").write_text(json.dumps(current))
            patches = (
                mock.patch.object(probe, "ROOT", root),
                mock.patch.object(probe.platform, "machine", return_value="x86_64"),
                mock.patch.object(probe, "_git", side_effect=git),
                mock.patch.object(probe, "_git_result", side_effect=git_result),
                mock.patch.object(probe, "_remote_main_sha", return_value=head),
                mock.patch.object(probe, "_require_physical_host"),
                mock.patch.object(probe, "live_host_identity", return_value=local_host),
            )
            with ExitStack() as stack:
                for patch in patches:
                    stack.enter_context(patch)
                evidence = probe.current_source_evidence()
                self.assertEqual(evidence["latest_source_reports"], 1)
                self.assertEqual(evidence["prior_matching_reports"], 1)
                self.assertEqual(evidence["pass_reports"], 2)
                self.assertEqual(evidence["artifact_digests"], artifact_digests)

                changed_paths["policy-two"] = "src/kernel/dm-target.c"
                with self.assertRaisesRegex(probe.ProbeError,
                                            "can affect qualified artifacts"):
                    probe.current_source_evidence()
                changed_paths["policy-two"] = "docs/testing_standards.md"
                histories["latest"] = report(source, blocked=True)
                (root / "test_results.json").write_text(
                    json.dumps(histories["latest"]))
                with self.assertRaisesRegex(probe.ProbeError, "five-stage"):
                    probe.current_source_evidence()
                histories["latest"] = report(source, duration=3)
                (root / "test_results.json").write_text(json.dumps(
                    report(source, duration=3,
                           host=dict(local_host, id_sha256="2" * 64))))
                with self.assertRaisesRegex(probe.ProbeError, "this qualified host"):
                    probe.current_source_evidence()

    def test_merge_after_qualified_source_blocks_physical_admission(self):
        def git(*args, **kwargs):
            del kwargs
            if args[1] == "--reverse":
                return "merge-commit"
            if args[1] == "--parents":
                return "merge-commit first-parent second-parent"
            raise AssertionError(args)

        with mock.patch.object(probe, "_git_result",
                               return_value=subprocess.CompletedProcess([], 0)), \
                mock.patch.object(probe, "_git", side_effect=git):
            with self.assertRaisesRegex(probe.ProbeError, "merge commits"):
                probe._check_post_qualification_paths("a" * 40, "b" * 40)

    def test_probe_is_not_wired_into_make_test_and_never_swapons_mapper(self):
        runner = (ROOT / "tools/run-tests.py").read_text()
        makefile = (ROOT.parent / "Makefile").read_text()
        script = SCRIPT.read_text()
        # Diagnostic source-frame matching may mention the probe filename.
        # Only a physical-probe execution command would violate the gate.
        invocation_calls = [
            node for node in ast.walk(ast.parse(runner))
            if isinstance(node, ast.Call) and (
                isinstance(node.func, ast.Name) and
                node.func.id == "run_stage" or
                isinstance(node.func, ast.Attribute) and
                node.func.attr in {"run", "Popen"})
        ]
        self.assertTrue(invocation_calls)
        self.assertFalse(any(
            "physical-swap-probe.py" in ast.dump(
                call, include_attributes=False)
            for call in invocation_calls))
        self.assertNotIn("physical-swap-probe.py", makefile)
        self.assertIn('["swapon", target["device"]]', script)
        self.assertNotIn('["swapon", mapper]', script)
        self.assertNotIn('"--force"', script)
        # Real-swap opt-in may format only its exact owned mapper, using
        # ordinary mkswap refusal rules rather than bypassing them.
        self.assertIn('["mkswap", "--", mapper]', script)
        with self.assertRaisesRegex(
                probe.ProbeError, "requires development-only admission"):
            probe.run_probe(
                "/dev/disk/by-uuid/inactive", "/dev/disk/by-uuid/inactive",
                None, None, algorithm_real_swap=True)
        self.assertNotIn("ssh-keygen", script)
        self.assertNotIn("allowed_signers", script)
        self.assertNotIn("REVIEW_NAMESPACE", script)
        self.assertIn("PROCEDURAL_NOT_CRYPTOGRAPHIC", script)



    def test_algorithm_real_swap_transaction_order_is_fail_closed(self):
        script = SCRIPT.read_text()
        run_start = script.index("def run_probe(")
        run_end = script.index("\ndef plan(", run_start)
        run = script[run_start:run_end]
        quiesce = run.index("_quiesce_development_swap_inventory(")
        header_verify = run.index(
            'if _read_block0(target["device"], target) != target["header"]:',
            quiesce)
        verify_swapfiles = run.index("_restore_development_swapfiles(state)")
        module_load = run.index('["modprobe", "dm_mod"]')
        self.assertLess(quiesce, header_verify)
        self.assertLess(header_verify, verify_swapfiles)
        self.assertLess(verify_swapfiles, module_load)
        quiesce_start = script.index(
            "def _quiesce_development_swap_inventory(")
        quiesce_end = script.index("\ndef ", quiesce_start + 5)
        quiesce_body = script[quiesce_start:quiesce_end]
        self.assertIn(
            '["swapoff", "--", target["device"]]', quiesce_body)
        self.assertNotIn('["swapoff", "--", saved["path"]]', quiesce_body)
        self.assertNotIn(
            "require_development_formatter_inventory_clear", script)
        self.assertNotIn("formatter_inventory", script)
        self.assertIn(
            'state.get("unrelated_swapfiles_deactivated_by_run") is not False',
            quiesce_body)
        self.assertNotIn("_write_block0(", run)
        self.assertNotIn('formatter, "format"', run)
        self.assertNotIn("_virtual_development_header(", run)

        oracle_pass = run.index('state["stage"] = "ORACLE_PASS"')
        keep_prompt = run.index(
            "_operator_keep_swapz_active_after_pass()", oracle_pass)
        cleanup = run.index("if partition_claim_attempted:", keep_prompt)
        self.assertLess(oracle_pass, keep_prompt)
        self.assertLess(keep_prompt, cleanup)
        keep_verify = run.index("_verify_kept_swapz_active(", keep_prompt)
        keep_stage = run.index('state["stage"] = "KEPT_ACTIVE"', keep_verify)
        keep_return = run.index("\n                    return", keep_stage)
        self.assertLess(keep_prompt, keep_verify)
        self.assertLess(keep_verify, keep_stage)
        self.assertLess(keep_stage, keep_return)
        self.assertLess(keep_return, cleanup)
        self.assertIn('results["kept_swapz_active"] = True', run)
        self.assertIn('results["operator_choice"] = "KEEP_SWAPZ_ACTIVE"', run)
        self.assertNotIn("KEEP_SWAPZ_BLOCKED_NO_DURABLE_OWNER", run)

        recovery_start = script.index("def recover(")
        recovery_end = script.index(
            "\ndef inspect_target_identity_for_recovery(", recovery_start)
        recovery = script[recovery_start:recovery_end]
        self.assertIn("RUNTIME_OWNERSHIP_PHASE", recovery)
        self.assertIn("mapper_present", recovery)
        self.assertIn("_verify_owned_mapper(state, target)", recovery)
        self.assertIn("runtime module ownership lost its mapper continuity",
                      recovery)
        restore_fallback = recovery.index(
            "_restore_development_swapfiles(state)")
        target_reactivation = recovery.index(
            '["swapon", target["device"]]')
        self.assertLess(restore_fallback, target_reactivation)

    def test_successful_real_swap_keep_choice_defaults_to_restore(self):
        with mock.patch("builtins.input", return_value="yes"):
            self.assertTrue(probe._operator_keep_swapz_active_after_pass())
        with mock.patch("builtins.input", return_value=""):
            self.assertFalse(probe._operator_keep_swapz_active_after_pass())
        with mock.patch("builtins.input", side_effect=EOFError):
            self.assertFalse(probe._operator_keep_swapz_active_after_pass())

    def test_full_capacity_mapper_geometry_allows_post_pass_retention(self):
        device_bytes = 64 * 1024 * 1024 * 1024
        header = build_swap_header(device_bytes)
        geometry = probe._swapz_backing_geometry(header, device_bytes)
        self.assertGreater(geometry["swapz_logical_bytes"], 16 * 1024 * 1024)
        self.assertLess(geometry["swapz_logical_bytes"], device_bytes)
        self.assertTrue(probe._keep_active_capacity_supported(geometry))
        for invalid in (None, False, "1", 0, -1):
            with self.subTest(invalid=invalid):
                self.assertFalse(probe._keep_active_capacity_supported({
                    "swapz_logical_sectors": invalid,
                    "swapz_linux_swap_kib": 1,
                }))
        run_source = SCRIPT.read_text()
        self.assertIn(
            "if (not compare_raw and _keep_active_capacity_supported(target) and\n"
            "                        _operator_keep_swapz_active_after_pass()):",
            run_source)
        # The comparison always restores the original raw device and must
        # never offer the separate keep-active development choice.
        self.assertIn(
            "if not compare_raw and not _keep_active_capacity_supported(target):",
            run_source)

    def test_keep_active_verification_requires_exact_owned_swap(self):
        # Purely mocked: these checks must never activate a host swap device.
        device_bytes = 64 * 1024 * 1024
        header = build_swap_header(device_bytes)
        target = {
            "device": "/dev/synthetic-part", "header": header,
            "major": 8, "minor": 17, "size_bytes": device_bytes,
            **probe._swapz_backing_geometry(header, device_bytes),
        }
        state = {"module_ownership": "MODULE_OWNED"}
        mapper = "/dev/mapper/owned-swapz"
        healthy = {
            "priority": 32767, "used_kib": 0,
            "size_kib": target["swapz_linux_swap_kib"],
        }
        with mock.patch.object(probe, "_verify_target_identity") as verify, \
             mock.patch.object(probe, "_read_block0",
                               return_value=target["header"]) as header, \
             mock.patch.object(probe, "_verify_owned_mapper",
                               return_value=mapper) as owned, \
             mock.patch.object(probe, "block_identity",
                               return_value=(253, 4)) as mapper_identity, \
             mock.patch.object(probe, "_active_swap_for",
                               side_effect=[None, healthy]) as inventory, \
             mock.patch.object(probe.Path, "is_dir", return_value=True):
            self.assertEqual(
                probe._verify_kept_swapz_active(state, target, mapper),
                healthy)
            verify.assert_called_once_with(target)
            header.assert_called_once_with(target["device"], target)
            owned.assert_called_once_with(state, target)
            mapper_identity.assert_called_once_with(mapper)
            self.assertEqual(inventory.call_args_list, [
                mock.call(8, 17), mock.call(253, 4)])

        scenarios = (
            ("modified backing signature", {"header": b"x" * probe.PAGE_BYTES},
             "header changed"),
            ("raw partition reactivated", {"raw_swap": healthy},
             "raw swap partition became active"),
            ("mapper identity substituted", {"owned": "/dev/mapper/other"},
             "owned swapz mapper changed"),
            ("mapper swap deactivated", {"mapper_swap": None},
             "not active swap"),
            ("mapper priority replaced", {"mapper_swap": {**healthy,
                                                           "priority": -1}},
             "size or priority changed"),
            ("mapper size replaced", {"mapper_swap": {**healthy,
                                                       "size_kib": healthy["size_kib"] - 4}},
             "size or priority changed"),
            ("unowned module", {"module_ownership": "NOT_STARTED"},
             "module is unavailable"),
            ("module absent", {"module_loaded": False},
             "module is unavailable"),
        )
        for label, mutation, message in scenarios:
            with self.subTest(label=label):
                observed_header = mutation.get("header", target["header"])
                raw_swap = mutation.get("raw_swap")
                active_mapper_swap = mutation.get("mapper_swap", healthy)
                owner = mutation.get("owned", mapper)
                checked_state = {
                    "module_ownership":
                        mutation.get("module_ownership", "MODULE_OWNED")
                }

                def active_swap(major, minor):
                    return raw_swap if (major, minor) == (8, 17) else (
                        active_mapper_swap if (major, minor) == (253, 4)
                        else None)

                with mock.patch.object(probe, "_verify_target_identity"), \
                     mock.patch.object(probe, "_read_block0",
                                       return_value=observed_header), \
                     mock.patch.object(probe, "_verify_owned_mapper",
                                       return_value=owner), \
                     mock.patch.object(probe, "block_identity",
                                       return_value=(253, 4)), \
                     mock.patch.object(probe, "_active_swap_for",
                                       side_effect=active_swap), \
                     mock.patch.object(
                         probe.Path, "is_dir",
                         return_value=mutation.get("module_loaded", True)):
                    with self.assertRaisesRegex(probe.ProbeError, message):
                        probe._verify_kept_swapz_active(
                            checked_state, target, mapper)

    def test_keep_swapz_active_requires_exact_verified_swap_ownership(self):
        # Rootless evidence only: no block device, mapper or module is touched.
        mapper = "/dev/mapper/swapz-demo-physical-test"
        device_bytes = 8 * 1024 * 1024
        original_header = build_swap_header(device_bytes)
        state = {"module_ownership": "MODULE_OWNED"}
        target = {
            "device": "/dev/synthetic", "header": original_header,
            "major": 8, "minor": 4, "size_bytes": device_bytes,
            **probe._swapz_backing_geometry(original_header, device_bytes),
        }
        active_mapper = {
            "priority": 32767, "size_kib": target["swapz_linux_swap_kib"]}

        def verify(*, header=None, raw_swap=None, owned_mapper=None,
                   mapper_swap=None, module_owned=True, module_present=True):
            observed_header = original_header if header is None else header
            observed_mapper = mapper if owned_mapper is None else owned_mapper
            observed_swap = active_mapper if mapper_swap is None else mapper_swap
            observation = [raw_swap, observed_swap]
            current_state = dict(state)
            if not module_owned:
                current_state["module_ownership"] = "MODULE_PENDING"
            with mock.patch.object(probe, "_verify_target_identity") as identity, \
                 mock.patch.object(probe, "_read_block0",
                                   return_value=observed_header), \
                 mock.patch.object(probe, "_active_swap_for",
                                   side_effect=observation) as swaps, \
                 mock.patch.object(probe, "_verify_owned_mapper",
                                   return_value=observed_mapper), \
                 mock.patch.object(probe, "block_identity",
                                   return_value=(253, 11)) as mapper_identity, \
                 mock.patch.object(probe.Path, "is_dir",
                                   return_value=module_present):
                result = probe._verify_kept_swapz_active(
                    current_state, target, mapper)
                identity.assert_called_once_with(target)
                mapper_identity.assert_called_once_with(mapper)
                self.assertEqual(swaps.call_args_list, [
                    mock.call(8, 4), mock.call(253, 11)])
                return result

        self.assertIs(verify(), active_mapper)
        for name, changes, expected_error in (
                ("changed backing header", {"header": b"X" * probe.PAGE_BYTES},
                 "SWAPSPACE2 header changed"),
                ("reactivated raw swap", {"raw_swap": active_mapper},
                 "raw swap partition became active"),
                ("wrong mapper", {"owned_mapper": "/dev/mapper/foreign"},
                 "owned swapz mapper changed"),
                ("wrong mapper priority",
                 {"mapper_swap": {"priority": 1}}, "size or priority changed"),
                ("wrong mapper size",
                 {"mapper_swap": {**active_mapper,
                                  "size_kib": active_mapper["size_kib"] - 4}},
                 "size or priority changed"),
                ("unowned module", {"module_owned": False},
                 "dm_swapz module is unavailable"),
                ("missing module", {"module_present": False},
                 "dm_swapz module is unavailable")):
            with self.subTest(name=name):
                with self.assertRaisesRegex(probe.ProbeError, expected_error):
                    verify(**changes)

        # None means absent active swap, unlike an empty-but-active mapping.
        with mock.patch.object(probe, "_verify_target_identity"), \
             mock.patch.object(probe, "_read_block0",
                               return_value=original_header), \
             mock.patch.object(probe, "_active_swap_for",
                               side_effect=[None, None]), \
             mock.patch.object(probe, "_verify_owned_mapper",
                               return_value=mapper), \
             mock.patch.object(probe, "block_identity",
                               return_value=(253, 11)):
            with self.assertRaisesRegex(
                    probe.ProbeError, "not active swap after successful test"):
                probe._verify_kept_swapz_active(state, target, mapper)

    def simulate_root_owned_directories(self, *directories):
        """Model root ownership in rootless CI; never chown host paths."""
        owned = {str(directory) for directory in directories}
        real_stat, real_lstat = probe.Path.stat, probe.Path.lstat

        def as_root(info):
            fields = list(info)
            fields[4] = 0  # st_uid in the os.stat_result tuple
            return os.stat_result(fields)

        def simulated_stat(path, *args, **kwargs):
            info = real_stat(path, *args, **kwargs)
            return as_root(info) if str(path) in owned else info

        def simulated_lstat(path, *args, **kwargs):
            info = real_lstat(path, *args, **kwargs)
            return as_root(info) if str(path) in owned else info

        stack = ExitStack()
        stack.enter_context(mock.patch.object(probe.Path, "stat", simulated_stat))
        stack.enter_context(mock.patch.object(probe.Path, "lstat", simulated_lstat))
        return stack

    def reviewed_device_fixture(self):
        """Build an immutable synthetic state to mutate verbal review fields."""
        size_bytes = 16 * 1024 * 1024 * 1024
        header = build_swap_header(size_bytes)
        target = {
            "major": 8, "minor": 4, "partuuid": "deadbeef-04",
            "size_bytes": size_bytes,
            "device_arg": "/dev/disk/by-uuid/test-swap",
            "header": header,
            **probe._swapz_backing_geometry(header, size_bytes),
        }
        evidence = {
            "source_sha": "a" * 40,
            "head": "b" * 40,
            "helper_sha256": hashlib.sha256(SCRIPT.read_bytes()).hexdigest(),
            "artifact_digests": {
                key: str(index) * 64 for index, (key, _, _) in
                enumerate(probe.PHYSICAL_ARTIFACTS, start=1)},
        }
        review = {
            **evidence["artifact_digests"],
            "approved": True,
            "approval_mode": "verbal",
            "approval_text": probe.VERBAL_APPROVAL_TEXT,
            "reviewer": probe.VERBAL_REVIEWER,
            "scope": probe.EXPECTED_SCOPE,
            "source_sha": evidence["source_sha"],
            "helper_git_sha": evidence["head"],
            "device_major_minor": "8:4",
            "device_partuuid": target["partuuid"],
            "device_size_bytes": target["size_bytes"],
            "original_header_sha256": hashlib.sha256(target["header"]).hexdigest(),
            "device_uuid_path": target["device_arg"],
            "run_id": "0123456789abcdef0123456789abcdef",
            "helper_sha256": evidence["helper_sha256"],
        }
        return target, evidence, review

    def test_verbal_review_rejects_changed_device_state_or_run_id(self):
        target, evidence, review = self.reviewed_device_fixture()
        with tempfile.TemporaryDirectory() as directory, \
                mock.patch.dict(os.environ, {"SUDO_USER": "operator"}):
            review_path = Path(directory) / "review.json"
            review_path.write_text(json.dumps(review))
            self.assertEqual(probe.validate_review(review_path, evidence, target),
                             {"reviewer": review["reviewer"],
                              "run_id": review["run_id"],
                              "approval_mode": "verbal"})
            for field, replacement in (
                ("device_size_bytes", target["size_bytes"] + 4096),
                ("device_major_minor", "8:5"),
                ("device_partuuid", "deadbeef-05"),
                ("helper_sha256", "f" * 64),
                ("source_sha", "f" * 40),
                ("formatter_sha256", "f" * 64),
                ("module_sha256", "f" * 64),
                ("oracle_sha256", "f" * 64),
                ("original_header_sha256", "f" * 64),
                ("device_uuid_path", "/dev/disk/by-uuid/substituted"),
                ("approval_text", "approval text was modified"),
                ("helper_git_sha", "c" * 40),
                ("run_id", "f" * 31),
                ("run_id", "A" * 32),
                ("run_id", "g" * 32),
                ("run_id", ""),
            ):
                with self.subTest(field=field, replacement=replacement):
                    changed = dict(review, **{field: replacement})
                    review_path.write_text(json.dumps(changed))
                    with self.assertRaises(probe.ProbeError):
                        probe.validate_review(review_path, evidence, target)
            for missing in ("device_size_bytes", "original_header_sha256",
                            "device_uuid_path", "run_id", "approval_text",
                            "approval_mode", "helper_git_sha",
                            "helper_sha256", "formatter_sha256",
                            "module_sha256", "oracle_sha256"):
                with self.subTest(missing=missing):
                    changed = dict(review)
                    del changed[missing]
                    review_path.write_text(json.dumps(changed))
                    with self.assertRaises(probe.ProbeError):
                        probe.validate_review(review_path, evidence, target)

    def physical_preparation_fixture(self):
        target, evidence, _ = self.reviewed_device_fixture()
        target.update({
            "device": "/dev/synthetic-physical-partition",
            "parent_major_minor": "8:0",
            "parent_model": "synthetic-card",
            "parent_transport": "usb",
            "parent_size_bytes": 128 << 20,
            "parent_removable": True,
            "card_identity_sha256": "a" * 64,
            "swap_was_active": True,
            "swap_path": target["device_arg"], "swap_priority": -1,
            "swap_size_kib": target["raw_linux_swap_kib"],
            "swap_used_kib": 0,
        })
        evidence["pass_reports"] = 2
        evidence["latest_source_reports"] = 1
        evidence["prior_matching_reports"] = 1
        return target, evidence

    def test_current_trial_uses_runtime_state_without_recovery_parent(self):
        target = {"major": 8, "minor": 4, "parent_major_minor": "8:0"}
        with mock.patch.object(
                probe, "_algorithm_runtime_base",
                return_value=self.recovery_base), \
             mock.patch.object(
                 probe, "_legacy_recovery_base",
                 side_effect=AssertionError(
                     "current admission consulted persistent recovery")):
            self.assertEqual(REAL_RUNTIME_STATE_BASE(target), self.recovery_base)
            target["parent_major_minor"] = "259:0"
            self.assertEqual(REAL_RUNTIME_STATE_BASE(target), self.recovery_base)

    def test_legacy_recovery_base_is_explicit_and_persistent_only(self):
        if not Path("/dev/shm").is_dir():
            self.skipTest("no known tmpfs location available")
        with tempfile.TemporaryDirectory(dir="/dev/shm") as directory:
            base = Path(directory)
            base.chmod(0o700)
            original_lstat = probe.Path.lstat

            def fake_lstat(path):
                info = original_lstat(path)
                fields = list(info)
                fields[4] = 0
                if path != base:
                    fields[0] = stat.S_IFDIR | 0o755
                return os.stat_result(fields)

            def fake_run(args, **kwargs):
                del kwargs
                self.assertEqual(args[0], "findmnt")
                return subprocess.CompletedProcess(
                    args, 0, stdout="tmpfs\n", stderr="")

            with mock.patch.object(probe, "RECOVERY_BASE", base), \
                    mock.patch.object(probe.Path, "lstat", fake_lstat), \
                    mock.patch.object(probe, "_run", side_effect=fake_run):
                with self.assertRaisesRegex(
                        probe.ProbeError, "legacy recovery base.*nonpersistent"):
                    REAL_LEGACY_RECOVERY_BASE()

    def test_parent_entry_fsync_failure_prevents_state_admission(self):
        target, evidence = self.physical_preparation_fixture()
        _, _, review = self.reviewed_device_fixture()
        with tempfile.TemporaryDirectory() as directory, \
                mock.patch.object(probe, "_allocate_dm_identity",
                    return_value=("swapz-demo-physical-1234567890abcdef",
                                  "SWAPZ-TEST-PHYSICAL-1234567890abcdef")), \
                mock.patch.object(probe, "_verify_target_identity"), \
                mock.patch.object(probe, "_read_block0",
                                  return_value=target["header"]):
            base = Path(directory)
            state_dir = base / "attempt"
            base.chmod(0o700)
            events = []

            def directory_sync(path):
                events.append(path)
                if path == base:
                    raise OSError("injected parent-entry fsync failure")

            with self.simulate_root_owned_directories(base, state_dir), \
                    mock.patch.object(probe, "_fsync_directory",
                                      side_effect=directory_sync):
                with self.assertRaisesRegex(Exception,
                                            "parent-entry fsync failure"):
                    probe._prepare_state(target, state_dir, evidence, review)
            self.assertIn(base, events)
            self.assertFalse((state_dir / probe.STATE_NAME).exists())

    def test_development_manifest_binds_source_helper_and_original_header(self):
        target, evidence = self.physical_preparation_fixture()
        target.update({
            "root_same_physical_parent": True,
            "swap_was_active": False,
            "swap_path": None,
            "swap_size_kib": None,
            "swap_priority": None,
            "swap_used_kib": None,
        })
        evidence.update({"source_sha": evidence["head"],
                         "development_only": True,
                         "scope": probe.DEVELOPMENT_SCOPE})
        review = {"run_id": "0123456789abcdef0123456789abcdef",
                  "reviewer": None}
        with tempfile.TemporaryDirectory() as directory:
            state_dir = Path(directory) / "run"
            with self.simulate_root_owned_directories(state_dir), \
                    mock.patch.object(probe, "_allocate_dm_identity",
                                      return_value=(
                                          "swapz-demo-physical-1234567890abcdef",
                                          "SWAPZ-TEST-PHYSICAL-1234567890abcdef")), \
                    mock.patch.object(probe, "_verify_target_identity"), \
                    mock.patch.object(probe, "_read_block0",
                                      return_value=target["header"]):
                state, saved_dir = probe._prepare_state(
                    target, state_dir, evidence, review)
            manifest = probe._load_unique_json(
                (state_dir / probe.STATE_NAME).read_bytes())
            self.assertEqual(saved_dir, state_dir)
            self.assertEqual(manifest, state)
            for key, expected in (
                    ("source_sha", evidence["source_sha"]),
                    ("lower_io_major_minor", f"{target['major']}:{target['minor']}"),
                    ("helper_git_sha", evidence["head"]),
                    ("helper_sha256", evidence["helper_sha256"]),
                    ("run_id", review["run_id"]),
                    ("partuuid", target["partuuid"]),
                    ("card_identity_sha256", target["card_identity_sha256"]),
                    ("header_sha256",
                     hashlib.sha256(target["header"]).hexdigest()),
                    ("raw_header_preservation_required", True),
                    ("development_only", True),
                    ("development_scope", probe.DEVELOPMENT_SCOPE),
                    ("swap_was_active", False),
                    ("swap_path", None),
                    ("swap_size_kib", None),
                    ("swap_priority", None),
                    ("swap_used_kib", None),
                    ("unrelated_swapfiles", []),
                    ("unrelated_swapfiles_deactivated_by_run", False)):
                self.assertEqual(manifest[key], expected, key)
            self.assertEqual((manifest["major"], manifest["minor"]),
                             (target["major"], target["minor"]))
            self.assertEqual(manifest["stage"], "PREPARED")
            self.assertEqual(
                manifest["ownership_phase"], probe.RUNTIME_OWNERSHIP_PHASE)
            self.assertFalse((state_dir / "block0.bin").exists())

    def test_original_header_read_refuses_unverified_regular_descriptor(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "lookalike-partition"
            path.write_bytes(b"\0" * probe.PAGE_BYTES)
            with self.assertRaisesRegex(probe.ProbeError,
                                        "block|descriptor|identity|major:minor"):
                probe._read_block0(str(path), {"major": 8, "minor": 4,
                                              "size_bytes": probe.PAGE_BYTES})

    def simulate_physical_run(self, wrong_mapper=False, mapper_fault=None,
                              identity_failure_at=None,
                              oracle_failure_at=None,
                              missing_lower_after_at=None,
                              truncated_oracle_at=None,
                              teardown_missing_gate=False,
                              teardown_not_complete=False,
                              teardown_fabricated_lower=False,
                              development_only=False,
                              source_drift=None,
                              helper_sha_mismatch=False,
                              artifact_drift_before_mutation=False,
                              recovery_failure=False,
                              teardown_oracle_metadata=None,
                              oracle_evidence_fault=None,
                              recovery_state_save_failure=False,
                              recovery_results_save_failure=False,
                              recovery_record_substitution=None,
                              workload_failure=None,
                              workload_results_save_failure=False,
                              shared_root=False, zero_lower_activity=False):
        """Use actual helper checks with only device/command interfaces mocked."""
        target, evidence = self.physical_preparation_fixture()
        target["root_same_physical_parent"] = shared_root
        if development_only:
            target.update({
                "swap_was_active": False,
                "swap_path": None,
                "swap_size_kib": None,
                "swap_priority": None,
                "swap_used_kib": None,
            })
            evidence.update({
                "source_sha": evidence["head"],
                "development_only": True,
                "scope": probe.DEVELOPMENT_SCOPE,
                "development_evidence": {
                    "outcome": "FAST_TEST_PASS",
                    "preflight": {
                        "status": "PASS", "check": "complete"},
                    "native_status": "PASS",
                    "fast_test_status": "PASS",
                },
            })
        if helper_sha_mismatch:
            evidence["helper_sha256"] = "f" * 64
        token = "1234567890abcdef"
        fault = mapper_fault or ("uuid" if wrong_mapper else None)
        state = {
            "dm_name": f"swapz-demo-physical-{token}",
            "dm_uuid": f"SWAPZ-TEST-PHYSICAL-{token}",
            "stage": "PREPARED", "module_ownership": "NOT_STARTED",
            "ownership_phase": probe.RUNTIME_OWNERSHIP_PHASE,
            "raw_header_preservation_required": True,
            "unrelated_swapfiles_deactivated_by_run": False,
        }
        review = {
            "reviewer": None if development_only else probe.VERBAL_REVIEWER,
            "approval_mode": ("standing-owner-development"
                              if development_only else "verbal"),
            "run_id": "0123456789abcdef0123456789abcdef",
        }
        state.update({
            "run_id": review["run_id"], "partuuid": target["partuuid"],
            "major": target["major"], "minor": target["minor"],
            "device_arg": target["device_arg"],
            "device": target["device"], "size_bytes": target["size_bytes"],
            "swapz_logical_sectors": target["swapz_logical_sectors"],
            "swapz_linux_swap_kib": target["swapz_linux_swap_kib"],
            "swapz_physical_blocks": target["swapz_physical_blocks"],
            "parent_major_minor": target["parent_major_minor"],
            "parent_model": target["parent_model"],
            "parent_transport": target["parent_transport"],
            "parent_size_bytes": target["parent_size_bytes"],
            "parent_removable": target["parent_removable"],
            "card_identity_sha256": target["card_identity_sha256"],
            "header_sha256": hashlib.sha256(target["header"]).hexdigest(),
            "swap_was_active": target["swap_was_active"],
            "swap_path": target["swap_path"],
            "swap_size_kib": target["swap_size_kib"],
            "swap_priority": target["swap_priority"],
            "swap_used_kib": target["swap_used_kib"],
            "unrelated_swapfiles": target.get("unrelated_swapfiles", []),
            "development_only": development_only,
            "development_scope": (
                probe.DEVELOPMENT_SCOPE if development_only else None),
            "source_sha": evidence["source_sha"],
            "helper_git_sha": evidence["head"],
            "helper_sha256": evidence["helper_sha256"],
            "host_report_count": evidence.get("pass_reports"),
            "reviewer": review["reviewer"],
        })
        mapper = f"/dev/mapper/{state['dm_name']}"
        events = []
        # Model actual block-zero bytes, rather than inferring a write from
        # the number of reads. A second read before a write must be identical.
        observed_block_zero = target["header"]
        identity_verifications = 0
        oracle_invocations = 0
        counter_reads = 0
        artifact_samples = 0

        def checked_git(*args):
            if args[:2] == ("rev-parse", "HEAD") and source_drift == "local":
                return "c" * 40
            if args[:2] == ("rev-parse", "origin/main") and source_drift == "origin":
                return "c" * 40
            if args[0] == "status" and source_drift == "dirty":
                return " M tests/runtime/native/physical-swap-probe-test.py"
            return evidence["head"] if args[0] == "rev-parse" else ""

        def artifact_digests():
            nonlocal artifact_samples
            artifact_samples += 1
            if artifact_drift_before_mutation and artifact_samples > 1:
                return {**evidence["artifact_digests"], "oracle_sha256": "f" * 64}
            return evidence["artifact_digests"]

        def verify_target(_target):
            nonlocal identity_verifications
            identity_verifications += 1
            events.append(("verify", identity_verifications))
            # The post-map, pre-oracle identity check must remain testable
            # without relying on a swapoff-dependent call count. Inactive
            # development backing skips the swapoff identity check.
            before_mapper_create = (
                identity_failure_at == "before_mapper_create" and
                state["stage"] == "MODULE_OWNED")
            before_first_oracle = (
                identity_failure_at == "before_first_oracle" and
                state["stage"] == "MAPPED" and oracle_invocations == 0)
            if (identity_failure_at == identity_verifications or
                    before_mapper_create or before_first_oracle):
                raise probe.ProbeError(
                    f"injected identity change at boundary {identity_verifications}")

        def run(command, **kwargs):
            nonlocal oracle_invocations
            del kwargs
            arguments = tuple(str(value) for value in command)
            events.append(("command", arguments))
            if arguments[0] == "/reviewed/device-roundtrip":
                oracle_invocations += 1
                if oracle_invocations == oracle_failure_at:
                    return subprocess.CompletedProcess(
                        command, 1, stdout="FAIL injected physical phase\n",
                        stderr="injected phase failure\n")
                if oracle_invocations == truncated_oracle_at:
                    return subprocess.CompletedProcess(
                        command, 0,
                        stdout="TRACE" * probe.MAX_RECORDED_OUTPUT_CHARS,
                        stderr="")
                # Model the actual C oracle's affirmative line independently;
                # zero exit with no comparison line cannot prove exact I/O.
                if command[2] == "--expect-dm-uuid":
                    oracle_stdout = (
                        "PASS: owned V3 DM 128-page direct I/O, flush, "
                        "full readback, overwrite\n")
                else:
                    labels = {
                        "--delta64-write-series": "delta64-write",
                        "--delta64-verify-series": "delta64-verify",
                        "--segmented-write-series": "segmented write",
                        "--segmented-verify-series": "segmented verify",
                        "--write-series": "write",
                        "--verify-series": "verify",
                        "--thp-write-series": "THP compound-folio write",
                        "--thp-verify-series": "THP compound-folio verify",
                    }
                    oracle_stdout = (
                        f"PASS: owned swapz direct {labels[command[2]]} "
                        f"series count={command[3]} round={command[4]}\n")
                if oracle_evidence_fault == "missing":
                    oracle_stdout = ""
                elif oracle_evidence_fault == "contradictory":
                    oracle_stdout = "FAIL: forged result despite exit zero\n"
                elif oracle_evidence_fault == "wrong_count":
                    oracle_stdout = oracle_stdout.replace("128-page", "0-page")
                    oracle_stdout = oracle_stdout.replace("count=128", "count=0")
                return subprocess.CompletedProcess(
                    command, 0, stdout=oracle_stdout, stderr="")
            if command[:2] == ["dmsetup", "info"]:
                if command == ["dmsetup", "info", "-c", "--noheadings",
                               "-o", "name,uuid"]:
                    # The simulated host has no unrelated mapper devices.
                    # Match dmsetup's exact successful empty-inventory output;
                    # blank stdout is intentionally rejected by the helper.
                    output = "No devices found\n"
                    return subprocess.CompletedProcess(
                        command, 0, stdout=output, stderr="")
                if "name,uuid,major,minor" not in command:
                    return subprocess.CompletedProcess(
                        command, 0, stdout="", stderr="")
                wrong_uuid = fault == "uuid" or (fault == "substitution" and
                         sum(event[0] == "command" and
                             event[1][:2] == ("dmsetup", "info")
                             for event in events) >= 2)
                uuid = ("SWAPZ-TEST-PHYSICAL-ffffffffffffffff"
                        if wrong_uuid else state["dm_uuid"])
                output = f"{state['dm_name']}:{uuid}:253:0\n"
            elif command[:2] == ["dmsetup", "table"]:
                table = probe._expected_dm_table(target)
                if fault == "table":
                    table = table[:-1] + ("1" if table[-1] != "1" else "0")
                output = table + "\n"
            elif command[:2] == ["dmsetup", "status"]:
                output = f"0 {target["swapz_logical_sectors"]} swapz failed=0 error=0\n"
            else:
                output = ""
            return subprocess.CompletedProcess(command, 0,
                                               stdout=output, stderr="")

        def read_text(path, *args, **kwargs):
            nonlocal counter_reads
            value = str(path)
            if value.endswith("/parameters/allow_physical_backing"):
                return "Y\n"
            if value.endswith("/dm/name"):
                return state["dm_name"] + "\n"
            if value.endswith("/dm/uuid"):
                return state["dm_uuid"] + "\n"
            if value.endswith("/size"):
                return str(target["swapz_logical_sectors"] - (8 if fault == "size" else 0)) + "\n"
            if value.endswith("/slaves/synthetic/dev"):
                return f"{target['major']}:{target['minor'] + (1 if fault == 'lower' else 0)}\n"
            if value.endswith("/stat"):
                counter_reads += 1
                if counter_reads == missing_lower_after_at:
                    return "0 0 0\n"  # Missing required kernel counters.
                values = [0] * probe.MIN_BLOCK_STAT_FIELDS
                if not zero_lower_activity:
                    # Positive synthetic I/O, not a claim about host storage.
                    for index, amount in ((0, 1), (2, 8), (4, 1), (6, 8)):
                        values[index] = counter_reads * amount
                return " ".join(map(str, values)) + "\n"
            return REAL_PATH_READ_TEXT(path, *args, **kwargs)

        def is_file(path):
            return str(path).endswith("/parameters/allow_physical_backing")

        def read_block0(_device, _target):
            return observed_block_zero

        def write_block0(*_args, **_kwargs):
            raise AssertionError("new SWAPSPACE2 trial must never write block zero")

        def iter_directory(path):
            if str(path) == "/sys/dev/block/253:0/slaves":
                return iter([Path("/sys/dev/block/253:0/slaves/synthetic")])
            raise AssertionError(f"unexpected sysfs listing: {path}")

        def remove_test_objects(saved_state, saved_state_dir):
            nonlocal observed_block_zero

            if teardown_not_complete:
                saved_state["stage"] = "ORACLE_PASS"
            else:
                # The raw Linux swap header was never modified. A positive
                # completion verifies it, rather than simulating a write.
                if observed_block_zero != target["header"]:
                    raise probe.ProbeError("original swap header changed")
                events.append(("header_verified",))
                saved_state["stage"] = "COMPLETE"
            probe._release_partition_ownership(saved_state)
            result_path = Path(saved_state_dir) / probe.RESULTS_NAME
            saved_results = json.loads(result_path.read_text())
            inventory_after = probe._dm_inventory_snapshot(
                saved_state["dm_name"], saved_state["dm_uuid"])
            inventory_before = saved_results["dm_inventory_before"]
            # Synthetic normal teardown: never invent a physical measurement.
            saved_results["block_stats_after"] = probe._block_stat_snapshot(target)
            saved_results["lower_io_delta"] = probe._lower_io_delta(
                saved_results["block_stats_before"],
                saved_results["block_stats_after"])
            saved_results["lower_io_evidence_gate"] = "AVAILABLE"
            if teardown_fabricated_lower:
                # A serialized AVAILABLE label must not override missing raw
                # counters when run_probe performs its final revalidation.
                saved_results["block_stats_after"] = {
                    "available": False, "error": "injected missing lower stat"}
            saved_results["kernel_swapz_messages"] = {
                "available": True, "time_filter_applied": True,
                "truncated": False, "matching_line_count": 0, "messages": "",
            }
            saved_results["kernel_diagnostics_gate"] = (
                "BLOCKED" if teardown_missing_gate else "AVAILABLE")
            saved_results.update({
                "final_block0_sha256": saved_results[
                    "original_header_sha256"],
                "original_header_matches_final": True,
                "final_swap_row": (None if development_only else {
                    "kind": "partition",
                    "size_kib": target["swap_size_kib"],
                    "priority": target["swap_priority"],
                }),
                "restored_swap_verified": True,
                "final_mapper_present": False,
                "final_module_present": False,
                "mapper_removal_succeeded": True,
                "module_cleanup_succeeded": True,
                "unrelated_swapfiles_restored": True,
                "active_partition_marker_present": False,
                "approval_consumed": None if development_only else True,
                "run_claim_consumed": True,
                "target_remains_inactive": development_only,
                "final_recovery_state": saved_state["stage"],
                "dm_inventory_after": inventory_after,
                "unrelated_mapper_inventory_unchanged": (
                    inventory_before["other_mapper_count"] ==
                    inventory_after["other_mapper_count"] and
                    inventory_before["other_mapper_sha256"] ==
                    inventory_after["other_mapper_sha256"]),
                "end_timestamp": probe._utc_timestamp(),
            })
            # Corrupt *durable evidence* only after synthetic cleanup proves
            # exact 4 KiB restoration; header recovery cannot prove I/O.
            if teardown_oracle_metadata == "missing_phase":
                saved_results["physical_oracle_phases"] = []
            elif teardown_oracle_metadata == "incomplete_phase":
                saved_results["physical_oracle_phases"][0]["status"] = "RUNNING"
            elif teardown_oracle_metadata == "source_manifest":
                saved_results["source_commit_sha"] = "f" * 40
            elif teardown_oracle_metadata == "helper_binding":
                saved_results["helper_sha256"] = "f" * 64
            elif teardown_oracle_metadata == "artifact_binding":
                saved_results["artifact_sha256"] = {
                    **saved_results["artifact_sha256"],
                    "oracle_sha256": "f" * 64,
                }
            elif teardown_oracle_metadata == "target_identity":
                saved_results["major_minor"] = "8:99"
            elif teardown_oracle_metadata == "stale_approval":
                saved_results["approval_consumed"] = False
            elif teardown_oracle_metadata == "missing_cleanup":
                saved_results["final_mapper_present"] = True
            elif teardown_oracle_metadata == "final_swap_inventory_error":
                # Contradictory raw error must defeat a forged true summary.
                saved_results["final_swap_error"] = "malformed /proc/swaps"
            elif teardown_oracle_metadata == "final_block0_error":
                saved_results["final_block0_error"] = "short final header read"
            elif teardown_oracle_metadata == "final_mapper_error":
                saved_results["final_mapper_error"] = "mapper inventory failed"
            elif teardown_oracle_metadata == "dm_inventory_error":
                saved_results["dm_inventory_error"] = "dm inventory failed"
            elif teardown_oracle_metadata == "invalid_phase_count":
                saved_results["physical_oracle_phases"][0]["stdout"] = (
                    "PASS: owned V3 DM 0-page direct I/O, flush, "
                    "full readback, overwrite\n")
            elif teardown_oracle_metadata == "development_promotion":
                saved_results["production_qualification"] = True
            elif teardown_oracle_metadata == "development_scope":
                saved_results["scope"] = probe.EXPECTED_SCOPE
            elif teardown_oracle_metadata == "qualified_source_manifest":
                saved_results["qualified_production_source_sha"] = "f" * 40
            elif teardown_oracle_metadata == "qualified_artifact_binding":
                saved_results["qualified_artifact_sha256"] = {
                    **saved_results["qualified_artifact_sha256"],
                    "oracle_sha256": "f" * 64,
                }
            elif teardown_oracle_metadata == "live_artifact_before_run":
                saved_results["live_artifact_sha256_before_run"] = {
                    **saved_results["live_artifact_sha256_before_run"],
                    "oracle_sha256": "f" * 64,
                }
            elif teardown_oracle_metadata == "device_path":
                saved_results["device_uuid_path"] = (
                    "/dev/disk/by-uuid/synthetic-other")
            elif teardown_oracle_metadata == "original_swap_row":
                saved_results["original_swap_row"] = None
            elif teardown_oracle_metadata == "development_evidence":
                saved_results["development_test_evidence"] = {
                    "outcome": "FAST_TEST_PASS",
                    "preflight": {"status": "BLOCKED", "check": "complete"},
                    "native_status": "PASS",
                    "fast_test_status": "PASS",
                }
            elif teardown_oracle_metadata == "state_swap_activity":
                saved_state["swap_was_active"] = False
            elif teardown_oracle_metadata == "state_card_identity":
                saved_state["card_identity_sha256"] = "f" * 64
            elif teardown_oracle_metadata == "result_mapper_identity":
                saved_results["dm_uuid"] = (
                    "SWAPZ-TEST-PHYSICAL-ffffffffffffffff")
            elif teardown_oracle_metadata == "state_mapper_identity":
                saved_state["dm_uuid"] = (
                    "SWAPZ-TEST-PHYSICAL-ffffffffffffffff")
            elif teardown_oracle_metadata == "state_host_report_count":
                saved_state["host_report_count"] = 999
            elif teardown_oracle_metadata == "mapper_inventory_raw":
                saved_results["dm_inventory_after"] = {
                    **saved_results["dm_inventory_after"],
                    "other_mapper_sha256": "f" * 64,
                }
                # Deliberately retain the old summary to prove the terminal
                # decision revalidates raw evidence instead of trusting it.
                saved_results["unrelated_mapper_inventory_unchanged"] = True
            elif teardown_oracle_metadata == "lower_parent_identity":
                saved_results["lower_io_source"] = (
                    "/sys/dev/block/8:99/stat")
                for field in ("block_stats_before", "block_stats_after"):
                    saved_results[field] = {
                        **saved_results[field],
                        "device_major_minor": "8:99",
                    }
            elif teardown_oracle_metadata == "zero_lower_activity":
                phase = saved_results["physical_oracle_phases"][0]
                phase["block_stats_after"] = dict(phase["block_stats_before"])
                phase["lower_io_delta"] = probe._lower_io_delta(
                    phase["block_stats_before"], phase["block_stats_after"])
            elif teardown_oracle_metadata == "shared_parent_counter_substitution":
                parent = target["parent_major_minor"]
                saved_results["lower_io_source"] = f"/sys/dev/block/{parent}/stat"
                for record in (saved_results, *saved_results["physical_oracle_phases"]):
                    for key in ("block_stats_before", "block_stats_after"):
                        record[key] = {**record[key], "device_major_minor": parent}
            saved_state["_test_results"] = saved_results
            probe._save_results(saved_state_dir, saved_results)
            return saved_state

        def checked_recovery(saved_state, saved_state_dir):
            events.append(("recover",))
            if recovery_record_substitution is not None:
                record_name = (probe.STATE_NAME
                               if recovery_record_substitution == "state"
                               else probe.RESULTS_NAME)
                record_path = saved_state_dir / record_name
                substituted = json.loads(record_path.read_text())
                substituted["run_id"] = "f" * 32
                record_path.write_text(json.dumps(substituted))
                raise probe.ProbeError("injected substituted recovery record")
            if recovery_failure:
                raise probe.ProbeError("injected recovery uncertainty")
            return remove_test_objects(saved_state, saved_state_dir)

        actual_save_state = probe._save_state

        def record_state_save(_state_dir, saved_state):
            events.append(("save", saved_state["stage"]))
            if (recovery_state_save_failure and
                    saved_state["stage"] == "RECOVERY_REQUIRED"):
                raise OSError(errno.ENOSPC, "injected recovery fsync failure")
            return actual_save_state(_state_dir, saved_state)

        def prepare_fake_state(*_args):
            actual_save_state(state_directory, state)
            self.assertFalse((state_directory / "block0.bin").exists())
            return state, state_directory

        actual_save_results = probe._save_results
        attempted_recovery_results = []

        def record_results_save(saved_state_dir, saved_results):
            nonlocal workload_results_save_failure
            if workload_results_save_failure and "first_workload_failure" in saved_results:
                workload_results_save_failure = False
                raise OSError(errno.EIO, "injected first workload results failure")
            if (recovery_results_save_failure and
                    saved_results.get("final_recovery_state") ==
                    "RECOVERY_REQUIRED"):
                attempted_recovery_results.append(dict(saved_results))
                raise OSError(errno.EIO, "injected results fsync failure")
            return actual_save_results(saved_state_dir, saved_results)

        # Isolate each synthetic attempt from one-use approvals claimed earlier.
        # Otherwise, an approval-replay failure can mask a mapper-identity bug.
        # ExitStack avoids Python's limit on statically nested with-blocks.
        with tempfile.TemporaryDirectory() as directory:
            runtime_base = Path(directory)
            state_directory = runtime_base / f"swapz-physical-{review['run_id']}"
            state_directory.mkdir(mode=0o700)
            patches = (
                mock.patch.object(probe, "_algorithm_runtime_base",
                                  return_value=runtime_base),
                mock.patch.object(probe, "_runtime_state_base",
                                  return_value=runtime_base),
                mock.patch.object(probe.os, "geteuid", return_value=0),
                mock.patch.object(probe, "current_source_evidence",
                                  return_value=evidence),
                mock.patch.object(probe, "current_development_evidence",
                                  return_value=evidence),
                mock.patch.object(probe.secrets, "token_hex",
                                  return_value=review["run_id"]),
                mock.patch.object(probe, "_git", side_effect=checked_git),
                mock.patch.object(
                    probe, "_require_development_canonical_main",
                    side_effect=(probe.ProbeError(
                        "main or the bound helper changed before physical execution")
                        if source_drift == "remote" else None)),
                mock.patch.object(
                    probe, "_remote_main_sha",
                    return_value=("c" * 40 if source_drift == "remote"
                                  else evidence["head"])),
                mock.patch.object(probe, "inspect_target", return_value=target),
                # Simulate the qualified real-swap lifecycle without touching a
                # host partition. The direct-I/O oracle remains exercised by
                # the run; its separate Linux pageout oracle is mocked here.
                mock.patch.object(probe, "_development_swap_inventory_plan",
                                  return_value=(None, [])),
                mock.patch.object(probe, "_require_shared_root_development_plan"),
                mock.patch.object(probe, "_algorithm_real_swap_workload_preflight"),
                mock.patch.object(probe, "_algorithm_real_swap_workload",
                                  return_value=self.algorithm_workload_fixture()[:2]),
                mock.patch.object(probe, "_run_algorithm_live_swap_oracle",
                                  side_effect=workload_failure,
                                  return_value=probe._algorithm_real_swap_summary(
                                      self.algorithm_workload_fixture()[2],
                                      self.algorithm_workload_fixture()[1],
                                      evidence["artifact_digests"]["oracle_sha256"])),
                mock.patch.object(probe, "_operator_keep_swapz_active_after_pass",
                                  return_value=False),
                mock.patch.object(probe, "_artifact_digests",
                                  side_effect=artifact_digests),
                mock.patch.object(
                    probe, "_kernel_swapz_messages",
                    return_value={
                        "available": True, "source": "journalctl",
                        "time_filter_applied": True, "truncated": False,
                        "matching_line_count": 0, "messages": "",
                    }),
                mock.patch.object(probe, "validate_review", return_value=review),
                mock.patch.object(probe.shutil, "which", return_value="/usr/bin/mock"),
                mock.patch.object(probe.Path, "exists", return_value=False),
                mock.patch.object(probe, "_module_loaded_from_sysfs",
                                  return_value=False),
                mock.patch.object(probe.Path, "is_file", is_file),
                mock.patch.object(probe.Path, "read_text", read_text),
                mock.patch.object(probe.Path, "iterdir", iter_directory),
                mock.patch.object(probe, "block_identity",
                                  return_value=(253, 1 if fault == "node" else 0)),
                mock.patch.object(probe, "_prepare_state",
                                  side_effect=prepare_fake_state),
                mock.patch.object(probe, "_snapshot_reviewed_artifacts",
                                  return_value={
                                      "formatter_sha256": "/reviewed/swapzctl",
                                      "module_sha256": "/reviewed/dm-swapz.ko",
                                      "oracle_sha256": Path(
                                          "/reviewed/device-roundtrip"),
                                  }),
                mock.patch.object(probe, "_verify_target_identity",
                                  side_effect=verify_target),
                mock.patch.object(
                    probe, "_active_swap_for",
                    side_effect=([None, None, None] if development_only else [{
                        "used_kib": 0,
                        "size_kib": target["swap_size_kib"],
                        "priority": target["swap_priority"],
                    }, None, None])),
                mock.patch.object(probe, "_write_block0",
                                  side_effect=write_block0),
                mock.patch.object(probe, "_read_block0",
                                  side_effect=read_block0),
                mock.patch.object(probe, "_save_state",
                                  side_effect=record_state_save),
                mock.patch.object(probe, "_save_results",
                                  side_effect=record_results_save),
                mock.patch.object(probe, "_remove_test_objects",
                                  side_effect=checked_recovery),
                mock.patch.object(probe, "_run", side_effect=run),
            )
            with ExitStack() as active_patches:
                for patch in patches:
                    active_patches.enter_context(patch)

                def execute():
                    probe.run_probe(
                        target["device_arg"], target["device_arg"],
                        None if development_only else state_directory,
                        None if development_only else "/reviewed/review.json",
                        development_only=development_only,
                        algorithm_real_swap=development_only)

                if teardown_not_complete:
                    with self.assertRaises(probe.ProbeError) as rejected:
                        execute()
                    state["_test_failure_type"] = type(rejected.exception)
                    self.assertEqual(
                        str(rejected.exception),
                        "partition ownership release refused: "
                        "restoration_stage expected='COMPLETE' "
                        "observed='ORACLE_PASS'; "
                        "ownership_marker_action=not_attempted")
                    # Read the durable failure record, not a synthetic PASS.
                    state["_test_results"] = json.loads(
                        (state_directory / probe.RESULTS_NAME).read_text())
                elif teardown_oracle_metadata is not None:
                    # The reusable simulator must return enough state for the
                    # outer subtest to diagnose every forged-evidence case.
                    # Do not assert here: unittest subTest can suppress an
                    # assertion before the caller's tuple assignment completes.
                    state["_test_final_evidence_rejected"] = False
                    try:
                        execute()
                    except probe.ProbeError as rejected:
                        state["_test_first_failure"] = str(rejected)
                        state["_test_failure_type"] = type(rejected)
                        state["_test_final_evidence_rejected"] = True
                elif fault or identity_failure_at is not None or \
                        oracle_failure_at is not None or \
                        missing_lower_after_at is not None or \
                        zero_lower_activity or \
                        truncated_oracle_at is not None or \
                        teardown_missing_gate or teardown_fabricated_lower or \
                        source_drift is not None or helper_sha_mismatch or \
                        artifact_drift_before_mutation or recovery_failure or \
                        recovery_record_substitution is not None or \
                        workload_failure is not None or \
                        oracle_evidence_fault is not None:
                    with self.assertRaisesRegex(
                            probe.ProbeError,
                            "mapper|UUID|identity|table|backing|injected|phase failed|oracle phase .* failed|restoration/evidence|final_recovery_state|main or the bound helper changed|qualified artifacts changed") as rejected:
                        execute()
                    state["_test_first_failure"] = str(rejected.exception)
                    state["_test_failure_type"] = type(rejected.exception)
                else:
                    execute()
                if (source_drift is not None or helper_sha_mismatch or
                        artifact_drift_before_mutation or recovery_failure or
                        recovery_record_substitution is not None):
                    state["_test_results"] = json.loads(
                        (state_directory / probe.RESULTS_NAME).read_text())
                if ((recovery_failure or teardown_not_complete) and
                        not recovery_state_save_failure):
                    # Recovery reopens the durable state and may rebind its
                    # local dictionary. Observe that committed record rather
                    # than the simulator's pre-recovery in-memory alias.
                    saved_state = json.loads(
                        (state_directory / probe.STATE_NAME).read_text())
                    for key in ("stage", "stage_before_recovery",
                                "recovery_error"):
                        if key in saved_state:
                            state[key] = saved_state[key]
                if state.get("stage") == "COMPLETE":
                    # The producer commits oracle_suite=PASS only after final
                    # restoration/evidence validation; the teardown snapshot
                    # predates that decision and cannot be used as final proof.
                    state["_test_results"] = json.loads(
                        (state_directory / probe.RESULTS_NAME).read_text())
                state["_test_observed_header"] = observed_block_zero
                state["_test_owner_marker"] = os.path.isfile(
                    Path(directory) / f"partition-{target['partuuid']}.active")
                state["_test_consumed_claim"] = os.path.isfile(
                    Path(directory) / f"consumed-{review['run_id']}.json")
                state["_test_attempted_recovery_results"] = (
                    attempted_recovery_results)
                if recovery_record_substitution is not None:
                    record_name = (probe.STATE_NAME
                                   if recovery_record_substitution == "state"
                                   else probe.RESULTS_NAME)
                    state["_test_substituted_record"] = json.loads(
                        (state_directory / record_name).read_text())
        return events, state, target

    def test_raw_header_writer_is_permanently_disabled(self):
        original = b"H" * probe.PAGE_BYTES
        with mock.patch.object(probe.os, "open") as opened, \
                mock.patch.object(probe.os, "pwrite") as written, \
                mock.patch.object(probe.os, "fsync") as synced:
            with self.assertRaisesRegex(
                    probe.ProbeError, "raw block-zero writes are forbidden"):
                probe._write_block0(
                    "/dev/mock", bytes(probe.PAGE_BYTES), {},
                    expected_current=original)
        opened.assert_not_called()
        written.assert_not_called()
        synced.assert_not_called()
    def test_legacy_header_recovery_is_read_only_manual_only(self):
        with tempfile.TemporaryDirectory() as directory:
            saved_dir = Path(directory) / "state"
            state, _ = self.make_recovery_state(saved_dir)
            del state["raw_header_preservation_required"]
            state["stage"] = "HEADER_CLEAR_PENDING"
            self.save_recovery_fixture(saved_dir, state)
            owner_marker = (
                self.recovery_base /
                f"partition-{state['partuuid']}.active")
            before_state = (saved_dir / probe.STATE_NAME).read_bytes()

            with mock.patch.object(probe, "_validate_state_dir"), \
                    mock.patch.object(
                        probe, "inspect_target_identity_for_recovery") as inspect, \
                    mock.patch.object(probe, "_write_block0") as write:
                with self.assertRaisesRegex(
                        probe.ProbeError,
                        "legacy pre-migration recovery journal requires "
                        "read-only manual recovery"):
                    probe.recover(
                        saved_dir, state["device_arg"], state["device_arg"])

            inspect.assert_not_called()
            write.assert_not_called()
            self.assertEqual(
                (saved_dir / probe.STATE_NAME).read_bytes(), before_state)
            self.assertTrue(owner_marker.exists())
            self.assertTrue(
                (self.recovery_base /
                 f"consumed-{state['run_id']}.json").exists())
    def test_modern_recovery_refuses_changed_header_without_raw_write(self):
        with tempfile.TemporaryDirectory() as directory:
            state_dir = Path(directory) / "state"
            state, _ = self.make_recovery_state(state_dir)
            state.update({
                "stage": "ORACLE_PASS",
                "swap_was_active": False,
                "swap_path": None,
                "swap_size_kib": None,
                "swap_priority": None,
                "swap_used_kib": None,
                "development_only": True,
                "development_scope": probe.DEVELOPMENT_SCOPE,
            })
            self.save_recovery_fixture(state_dir, state)
            target = {
                "device": state["device"], "major": state["major"],
                "minor": state["minor"], "size_bytes": state["size_bytes"],
                "partuuid": state["partuuid"],
            }
            owner_marker = (
                self.recovery_base /
                f"partition-{state['partuuid']}.active")

            with ExitStack() as stack:
                stack.enter_context(mock.patch.object(
                    probe, "_validate_state_dir"))
                stack.enter_context(mock.patch.object(
                    probe, "inspect_target_identity_for_recovery",
                    return_value=target))
                stack.enter_context(mock.patch.object(
                    probe, "_mapper_exists", return_value=False))
                stack.enter_context(mock.patch.object(
                    probe, "_active_swap_for", return_value=None))
                stack.enter_context(mock.patch.object(
                    probe, "_read_block0", return_value=bytes(probe.PAGE_BYTES)))
                stack.enter_context(mock.patch.object(
                    probe, "_holder_names", return_value=[]))
                stack.enter_context(mock.patch.object(
                    probe, "_mountinfo_has_device", return_value=False))
                stack.enter_context(mock.patch.object(
                    probe.Path, "exists", return_value=False))
                write = stack.enter_context(mock.patch.object(
                    probe, "_write_block0"))
                with self.assertRaisesRegex(
                        probe.ProbeError,
                        "ordinary SWAPSPACE2 header changed"):
                    probe.recover(
                        state_dir, state["device_arg"], state["device_arg"])

            write.assert_not_called()
            self.assertTrue(owner_marker.exists())
    def test_owner_marker_is_restored_when_release_sync_fails(self):
        target, _, review = self.reviewed_device_fixture()
        probe._consume_review(target, review["run_id"])
        marker_path = (
            self.recovery_base /
            f"partition-{target['partuuid']}.active")
        consumed_path = (
            self.recovery_base /
            f"consumed-{review['run_id']}.json")
        state = {
            "stage": "COMPLETE",
            "run_id": review["run_id"],
            "partuuid": target["partuuid"],
            "major": target["major"],
            "minor": target["minor"],
        }
        with mock.patch.object(
                probe, "_fsync_directory",
                side_effect=[OSError(errno.EIO, "injected release fsync"), None]):
            with self.assertRaisesRegex(
                    probe.ProbeError,
                    "first_errno=5 owner_marker=retained"):
                probe._release_partition_ownership(state)
        self.assertTrue(marker_path.exists())
        self.assertTrue(consumed_path.exists())
        marker = probe._load_unique_json(marker_path.read_bytes())
        self.assertEqual(marker["run_id"], state["run_id"])

        probe._release_partition_ownership(state)
        self.assertFalse(marker_path.exists())
        self.assertTrue(consumed_path.exists())

    def test_persistence_cleanup_does_not_mask_first_fsync_errno(self):
        for function, filename in (
                (probe._save_state, probe.STATE_NAME),
                (probe._save_results, probe.RESULTS_NAME)):
            with self.subTest(function=function.__name__), \
                    tempfile.TemporaryDirectory() as directory:
                state_dir = Path(directory)
                real_close = os.close

                def close_after_kernel_release(fd):
                    real_close(fd)
                    raise OSError(errno.EIO, "injected close failure")

                with mock.patch.object(
                        probe.os, "fsync",
                        side_effect=OSError(errno.ENOSPC,
                                           "injected first fsync failure")), \
                        mock.patch.object(
                            probe.os, "close",
                            side_effect=close_after_kernel_release):
                    with self.assertRaises(OSError) as rejected:
                        function(state_dir, {"stage": "BACKED_UP"})
                self.assertEqual(rejected.exception.errno, errno.ENOSPC)
                self.assertFalse((state_dir / filename).exists())

    def test_recovery_refuses_unbound_pair_and_wrong_input_before_device_access(self):
        # A partial clear is not authority to replay an unbound recovery.
        cases = (
            ("run", "run_id", "f" * 32, "binding mismatch: run_id"),
            ("source", "source_commit_sha", "f" * 40,
             "binding mismatch: source_commit_sha"),
            ("device", "canonical_device", "/dev/foreign",
             "binding mismatch: canonical_device"),
            ("parent", "parent_major_minor", "8:99",
             "binding mismatch: parent_major_minor"),
            ("header", "original_header_sha256", "f" * 64,
             "binding mismatch: original_header_sha256"),
            ("logical-sectors", "swapz_logical_sectors", -1,
             "binding mismatch: swapz_logical_sectors"),
            ("linux-swap-kib", "swapz_linux_swap_kib", -1,
             "binding mismatch: swapz_linux_swap_kib"),
            ("physical-blocks", "swapz_physical_blocks", -1,
             "binding mismatch: swapz_physical_blocks"),
            ("mapper", "dm_uuid", "SWAPZ-FOREIGN",
             "binding mismatch: dm_uuid"),
            ("claim", "ownership_phase", "FOREIGN_RECOVERY_OWNERSHIP",
             "binding mismatch: ownership_phase"),
            ("stage", "final_recovery_state", "RECOVERY_REQUIRED",
             "publication phases disagree"),
            ("missing", None, None, "missing or unreadable"),
            ("wrong-input", None, None, "exact originally confirmed"),
            ("incomplete-origin", None, None, "origin is incomplete"),
        )
        for label, field, value, expected in cases:
            with self.subTest(label=label), tempfile.TemporaryDirectory() as directory:
                state_dir = Path(directory) / "state"
                state, _ = self.make_recovery_state(state_dir)
                state["stage"] = "ORACLE_PASS"
                self.save_recovery_fixture(state_dir, state)
                results_path = state_dir / probe.RESULTS_NAME
                if field is not None:
                    results = json.loads(results_path.read_text())
                    results[field] = value
                    results_path.write_text(json.dumps(results))
                elif label == "missing":
                    results_path.unlink()
                elif label == "incomplete-origin":
                    state["stage"] = "RECOVERY_REQUIRED"
                    self.save_recovery_fixture(state_dir, state)
                    results = json.loads(results_path.read_text())
                    results["final_recovery_state"] = "RECOVERY_REQUIRED"
                    results_path.write_text(json.dumps(results))

                owner_path = (self.recovery_base /
                              f"partition-{state['partuuid']}.active")
                owner_before = owner_path.read_bytes()
                device_arg = ("/dev/disk/by-uuid/wrong" if label == "wrong-input"
                              else state["device_arg"])
                with mock.patch.object(probe, "_validate_state_dir"), \
                        mock.patch.object(
                            probe, "inspect_target_identity_for_recovery"
                        ) as inspect, \
                        mock.patch.object(probe, "_mapper_exists") as mapper, \
                        mock.patch.object(probe, "_write_block0") as write:
                    with self.assertRaisesRegex(probe.ProbeError, expected):
                        probe.recover(state_dir, device_arg, device_arg)
                inspect.assert_not_called()
                mapper.assert_not_called()
                write.assert_not_called()
                self.assertEqual(owner_path.read_bytes(), owner_before)

    def test_recovery_publication_faults_preserve_exact_file_and_owner(self):
        # Before rename: old bytes remain. After rename but failed directory
        # sync: either durable generation is possible, so inspect only.
        cases = (
            ("state", "file_fsync", errno.ENOSPC, False),
            ("state", "rename", errno.EIO, False),
            ("state", "directory_fsync", errno.EIO, True),
            ("results", "file_fsync", errno.ENOSPC, False),
            ("results", "rename", errno.EIO, False),
            ("results", "directory_fsync", errno.EIO, True),
        )
        failure_records = []
        for record_type, phase, injected_errno, replaced in cases:
            with self.subTest(record_type=record_type, phase=phase), \
                    tempfile.TemporaryDirectory() as directory:
                state_dir = Path(directory) / "state"
                state, _ = self.make_recovery_state(state_dir)
                state["stage"] = "ORACLE_PASS"
                self.save_recovery_fixture(state_dir, state)
                owner_path = (self.recovery_base /
                              f"partition-{state['partuuid']}.active")
                owner_before = owner_path.read_bytes()
                filename = (probe.STATE_NAME if record_type == "state"
                            else probe.RESULTS_NAME)
                record_path = state_dir / filename
                previous_bytes = record_path.read_bytes()
                if record_type == "state":
                    new_record = {
                        **state,
                        "stage": "RECOVERY_REQUIRED",
                        "stage_before_recovery": "ORACLE_PASS",
                    }
                    publish = lambda: probe._save_state(state_dir, new_record)
                else:
                    new_record = json.loads(previous_bytes)
                    new_record["final_recovery_state"] = "RECOVERY_REQUIRED"
                    publish = lambda: probe._save_results(state_dir, new_record)

                with ExitStack() as stack:
                    if phase == "rename":
                        stack.enter_context(mock.patch.object(
                            probe.os, "replace",
                            side_effect=OSError(injected_errno, "rename fault")))
                    elif phase == "file_fsync":
                        stack.enter_context(mock.patch.object(
                            probe.os, "fsync",
                            side_effect=OSError(injected_errno, "file sync fault")))
                    elif record_type == "results":
                        stack.enter_context(mock.patch.object(
                            probe, "_fsync_directory",
                            side_effect=OSError(injected_errno, "directory sync fault")))
                    else:
                        real_fsync = os.fsync
                        sync_calls = 0

                        def fail_second_sync(file_descriptor):
                            nonlocal sync_calls
                            sync_calls += 1
                            if sync_calls == 2:
                                raise OSError(injected_errno, "directory sync fault")
                            return real_fsync(file_descriptor)

                        stack.enter_context(mock.patch.object(
                            probe.os, "fsync", side_effect=fail_second_sync))
                    with self.assertRaises(OSError) as rejected:
                        publish()
                self.assertEqual(rejected.exception.errno, injected_errno)
                published_bytes = record_path.read_bytes()
                self.assertEqual(published_bytes == previous_bytes, not replaced)
                actual_state = json.loads(
                    (state_dir / probe.STATE_NAME).read_bytes())["stage"]
                self.assertEqual(
                    actual_state,
                    "RECOVERY_REQUIRED" if record_type == "state" and replaced
                    else "ORACLE_PASS")
                self.assertEqual(owner_path.read_bytes(), owner_before)
                failure_records.append({
                    "record_type": record_type,
                    "original_errno_or_exit": injected_errno,
                    "publication_phase": (
                        "post_rename_directory_sync" if replaced
                        else "pre_rename"),
                    "header_bytes_possibly_changed": 0,
                    "exact_recovery_state": actual_state,
                    "owner_marker_retained": (
                        owner_path.read_bytes() == owner_before),
                    "safe_next_step": "inspect_owner_state_results_header_read_only",
                })
        self.assertEqual(len(failure_records), len(cases))
        self.assertTrue(all(
            record["safe_next_step"].endswith("_read_only") and
            record["header_bytes_possibly_changed"] == 0 and
            record["owner_marker_retained"] is True
            for record in failure_records))

    def test_cleanup_keeps_substituted_state_or_results_instead_of_rewriting(self):
        for record_type in ("state", "results"):
            with self.subTest(record_type=record_type):
                events, state, _ = self.simulate_physical_run(
                    development_only=True, oracle_failure_at=1,
                    recovery_record_substitution=record_type)
                self.assertEqual(
                    state["_test_substituted_record"]["run_id"], "f" * 32)
                self.assertIs(
                    state["_test_failure_type"], probe.RecoveryRequiredError)
                self.assertIn("physical oracle phase", state["_test_first_failure"])
                self.assertTrue(state["_test_owner_marker"])
                self.assertTrue(state["_test_consumed_claim"])
                self.assertEqual(
                    [event for event in events if event[0] == "write0"], [])

    def test_terminal_status_separates_failure_block_and_recovery(self):
        self.assertEqual(
            probe._terminal_error_status(probe.ProbeError("blocked")),
            ("BLOCKED", 2))
        self.assertEqual(
            probe._terminal_error_status(probe.ProbeFailure("failed")),
            ("FAIL", 1))
        self.assertEqual(
            probe._terminal_error_status(
                probe.RecoveryRequiredError("recovery")),
            ("RECOVERY_REQUIRED", 3))

        _, failed, _ = self.simulate_physical_run(
            development_only=True, oracle_failure_at=1)
        self.assertIs(failed["_test_failure_type"], probe.ProbeFailure)

        _, recovery, _ = self.simulate_physical_run(
            development_only=True, oracle_failure_at=1,
            recovery_failure=True)
        self.assertIs(
            recovery["_test_failure_type"], probe.RecoveryRequiredError)

        _, blocked, _ = self.simulate_physical_run(
            development_only=True, source_drift="local")
        self.assertIs(blocked["_test_failure_type"], probe.ProbeError)

    def test_cleanup_persistence_failure_does_not_mask_oracle_failure(self):
        with mock.patch("builtins.print") as printed:
            events, state, _ = self.simulate_physical_run(
                development_only=True, oracle_failure_at=1,
                recovery_failure=True, recovery_state_save_failure=True,
                recovery_results_save_failure=True)
        result = state["_test_attempted_recovery_results"][-1]
        self.assertIn("physical oracle phase", state["_test_first_failure"])
        self.assertEqual(result["physical_oracle_phases"][0]["return_code"], 1)
        self.assertEqual(result["physical_oracle_phases"][0]["status"], "FAIL")
        self.assertEqual(result["recovery_state_durability"], "UNCERTAIN")
        self.assertEqual(result["recovery_state_save_errno"], errno.ENOSPC)
        self.assertEqual(result["final_recovery_state"], "RECOVERY_REQUIRED")
        self.assertEqual(result["recovery_failure_audit"], {
            "first_errno": "unavailable",
            "first_oracle_exit": 1,
            "recovery_errno": "unavailable",
            "publication_phase": "MAPPED",
            "header_bytes_possibly_changed": 0,
            "requested_recovery_state": "RECOVERY_REQUIRED",
            "last_readable_saved_state": "MAPPED",
            "state_durability": "UNCERTAIN",
            "safe_next_step": "inspect_owner_state_results_header_read_only",
        })
        diagnostic = "\n".join(
            str(call.args[0]) for call in printed.call_args_list
            if call.args)
        self.assertIn(
            "RECOVERY_STATE_DURABILITY=UNCERTAIN first_errno=unavailable "
            "recovery_errno=28", diagnostic)
        self.assertIn(
            "PHYSICAL_RESULTS_DURABILITY=UNCERTAIN first_errno=unavailable "
            "results_errno=5", diagnostic)
        self.assertNotIn("original_errno=28", diagnostic)
        self.assertNotIn("original_errno=5", diagnostic)
        self.assertTrue(state["_test_owner_marker"])
        self.assertTrue(state["_test_consumed_claim"])
        self.assertEqual(
            [event for event in events if event[0] == "write0"], [])
        self.assertNotIn(("header_verified",), events)
        self.assertEqual(
            sum(event[0] == "command" and event[1][0] ==
                "/reviewed/device-roundtrip" for event in events), 1)
        self.assertFalse(any(
            call.args and str(call.args[0]).startswith(
                "PHYSICAL_DEVELOPMENT_SMOKE=PASS")
            for call in printed.call_args_list))

    def test_development_oracle_outcome_requires_executed_comparison(self):
        events, complete, target = self.simulate_physical_run(
            development_only=True)
        results = complete["_test_results"]
        oracle_calls = [event[1] for event in events if
                        event[0] == "command" and
                        event[1][0] == "/reviewed/device-roundtrip"]
        self.assertEqual(len(oracle_calls), 1)
        self.assertEqual(oracle_calls[0][2:],
                         ("--expect-dm-uuid", complete["dm_uuid"],
                          str(target["swapz_logical_bytes"])))
        self.assertEqual([phase["status"] for phase in
                          results["physical_oracle_phases"]], ["PASS"])
        self.assertTrue(all(
            phase["argv"][-1] == str(target["swapz_logical_bytes"])
            for phase in results["physical_oracle_phases"]))
        self.assertEqual(results["oracle_suite"], "PASS")
        self.assertEqual(complete["stage"], "COMPLETE")
        self.assertEqual(results["final_recovery_state"], "COMPLETE")
        self.assertEqual(results["source_commit_sha"], results["current_git_head"])
        self.assertEqual(results["source_commit_sha"], complete["source_sha"])
        self.assertEqual(results["helper_git_sha"], results["current_git_head"])
        self.assertEqual(results["helper_git_sha"], complete["helper_git_sha"])
        self.assertEqual(results["helper_sha256"], complete["helper_sha256"])
        self.assertEqual(results["helper_sha256"],
                         hashlib.sha256(SCRIPT.read_bytes()).hexdigest())
        self.assertEqual(results["artifact_sha256"],
                         results["live_artifact_sha256_before_mutation"])
        self.assertEqual(results["run_id"], complete["run_id"])
        self.assertEqual(results["partuuid"], target["partuuid"])
        self.assertEqual(results["major_minor"], "8:4")
        self.assertEqual(complete["header_sha256"],
                         results["original_header_sha256"])
        self.assertEqual(complete["card_identity_sha256"],
                         target["card_identity_sha256"])
        self.assertFalse(complete["swap_was_active"])
        for field in ("swap_path", "swap_size_kib",
                      "swap_priority", "swap_used_kib"):
            self.assertIsNone(complete[field], field)
        self.assertEqual(complete["_test_observed_header"], target["header"])
        self.assertTrue(results["original_header_matches_final"])
        self.assertIsNone(results["final_swap_row"])
        self.assertTrue(results["target_remains_inactive"])
        self.assertTrue(complete["_test_consumed_claim"])
        self.assertFalse(complete["_test_owner_marker"])
        self.assertFalse(any(event[0] == "command" and
                             event[1][0] in {"swapon", "swapoff"}
                             for event in events))
        self.assertEqual(results["evidence_class"],
                         "DEVELOPMENT_ONLY_NOT_PHYSICAL_QUALIFICATION")

        events, zero_phase, target = self.simulate_physical_run(
            development_only=True, identity_failure_at="before_first_oracle")
        results = zero_phase["_test_results"]
        oracle_calls = [event[1] for event in events if
                        event[0] == "command" and
                        event[1][0] == "/reviewed/device-roundtrip"]
        self.assertEqual(oracle_calls, [])
        self.assertEqual(results["physical_oracle_phases"], [])
        self.assertNotIn("oracle_suite", results)
        self.assertEqual(zero_phase["stage"], "COMPLETE")
        self.assertEqual(results["final_recovery_state"], "COMPLETE")
        self.assertEqual(zero_phase["_test_observed_header"], target["header"])
        self.assertTrue(results["original_header_matches_final"])
        self.assertIn("injected identity change",
                      zero_phase["_test_first_failure"])
        self.assertFalse(zero_phase["_test_owner_marker"])
        self.assertTrue(zero_phase["_test_consumed_claim"])

        events, failed, target = self.simulate_physical_run(
            development_only=True, oracle_failure_at=1)
        results = failed["_test_results"]
        self.assertEqual([phase["status"] for phase in
                          results["physical_oracle_phases"]], ["FAIL"])
        self.assertNotEqual(results.get("oracle_suite"), "PASS")
        self.assertEqual(failed["stage"], "COMPLETE")
        self.assertEqual(failed["_test_observed_header"], target["header"])
        self.assertTrue(results["original_header_matches_final"])
        self.assertIn("physical oracle phase", failed["_test_first_failure"])
        self.assertFalse(failed["_test_owner_marker"])
        self.assertTrue(failed["_test_consumed_claim"])

        events, uncertain, _ = self.simulate_physical_run(
            development_only=True, oracle_failure_at=1,
            recovery_failure=True)
        results = uncertain["_test_results"]
        self.assertEqual(uncertain["stage"], "RECOVERY_REQUIRED")
        self.assertEqual(results["final_recovery_state"], "RECOVERY_REQUIRED")
        self.assertNotEqual(results.get("oracle_suite"), "PASS")
        self.assertIn("physical oracle phase", uncertain["_test_first_failure"])
        self.assertEqual(results["physical_oracle_phases"][0]["return_code"], 1)
        self.assertEqual(results["physical_oracle_phases"][0]["status"], "FAIL")
        self.assertIn("injected recovery uncertainty", results["recovery_error"])
        self.assertTrue(uncertain["_test_owner_marker"])
        self.assertTrue(uncertain["_test_consumed_claim"])
        self.assertNotIn(("header_verified",), events)

        _, uncertain, _ = self.simulate_physical_run(
            development_only=True, recovery_failure=True)
        self.assertNotEqual(
            uncertain["_test_results"].get("oracle_suite"), "PASS",
            "phase=recovery target_identity_proof=matching "
            "source_helper_artifact_binding=matching "
            "first_errno_or_exit=worker_exit_0 "
            "restored_header_proof=not_completed "
            "oracle_evidence_status=phases_passed_recovery_uncertain "
            "retained_recovery=RECOVERY_REQUIRED "
            "safe_action=inspect_results_read_only")
        self.assertEqual(uncertain["stage"], "RECOVERY_REQUIRED")
        self.assertTrue(uncertain["_test_owner_marker"])
        self.assertTrue(uncertain["_test_consumed_claim"])

    def test_zero_exit_without_valid_oracle_comparison_cannot_pass(self):
        for invalid_evidence in ("missing", "contradictory", "wrong_count"):
            with self.subTest(invalid_evidence=invalid_evidence), \
                    mock.patch("builtins.print") as printed:
                events, state, target = self.simulate_physical_run(
                    development_only=True,
                    oracle_evidence_fault=invalid_evidence)
                results = state["_test_results"]
                first_phase = results["physical_oracle_phases"][0]
                self.assertEqual(first_phase["return_code"], 0)
                self.assertEqual(first_phase["status"], "FAIL")
                self.assertIn("oracle_output_error", first_phase)
                self.assertNotEqual(results.get("oracle_suite"), "PASS")
                self.assertEqual(state["stage"], "COMPLETE")
                self.assertEqual(state["_test_observed_header"], target["header"])
                self.assertTrue(state["_test_consumed_claim"])
                self.assertFalse(state["_test_owner_marker"])
                self.assertFalse(any(
                    call.args and str(call.args[0]).startswith(
                        "PHYSICAL_DEVELOPMENT_SMOKE=PASS")
                    for call in printed.call_args_list))
                self.assertFalse(any(
                    event[0] == "command" and event[1][0] in {"swapon", "swapoff"}
                    for event in events))

    def test_complete_restoration_cannot_certify_misbound_oracle_evidence(self):
        # The synthetic COMPLETE/header match is deliberately true for every
        # case; only final oracle/provenance/approval evidence is corrupted.
        cases = (
            ("missing_phase", True, "matching", "matching", "not_applicable"),
            ("incomplete_phase", True, "matching", "matching", "not_applicable"),
            ("source_manifest", True, "matching",
             "source_manifest_mismatch", "not_applicable"),
            ("helper_binding", True, "matching",
             "helper_sha256_mismatch", "not_applicable"),
            ("artifact_binding", True, "matching",
             "artifact_sha256_mismatch", "not_applicable"),
            ("target_identity", True, "major_minor_mismatch",
             "matching", "not_applicable"),
            ("stale_approval", False, "matching", "matching", "stale"),
            ("missing_cleanup", True, "matching", "matching", "not_applicable"),
            ("final_swap_inventory_error", True, "matching",
             "matching", "not_applicable"),
            ("final_block0_error", True, "matching",
             "matching", "not_applicable"),
            ("final_mapper_error", True, "matching",
             "matching", "not_applicable"),
            ("dm_inventory_error", True, "matching",
             "matching", "not_applicable"),
            ("invalid_phase_count", True, "matching", "matching", "not_applicable"),
            ("development_promotion", True, "matching", "matching", "not_applicable"),
            ("development_scope", True, "matching", "matching", "not_applicable"),
            ("qualified_source_manifest", False, "matching",
             "qualified_source_mismatch", "not_applicable"),
            ("qualified_artifact_binding", False, "matching",
             "qualified_artifact_mismatch", "not_applicable"),
            ("live_artifact_before_run", True, "matching",
             "live_artifact_mismatch", "not_applicable"),
            ("device_path", True, "device_path_mismatch",
             "matching", "not_applicable"),
            ("original_swap_row", False, "matching",
             "matching", "not_applicable"),
            ("development_evidence", True, "matching",
             "development_evidence_mismatch", "not_applicable"),
            ("state_swap_activity", False, "matching",
             "saved_swap_activity_mismatch", "not_applicable"),
            ("state_card_identity", True, "card_identity_mismatch",
             "matching", "not_applicable"),
            ("result_mapper_identity", True, "matching",
             "mapper_result_mismatch", "not_applicable"),
            ("state_mapper_identity", True, "matching",
             "saved_mapper_mismatch", "not_applicable"),
            ("state_host_report_count", False, "matching",
             "saved_report_count_mismatch", "not_applicable"),
            ("mapper_inventory_raw", True, "matching",
             "mapper_inventory_mismatch", "not_applicable"),
            ("lower_parent_identity", True, "lower_parent_mismatch",
             "matching", "not_applicable"),
        )
        for (damaged_field, development_only, target_identity_proof,
             source_helper_artifact_binding, approval_proof) in cases:
            with self.subTest(damaged_field=damaged_field), \
                    mock.patch("builtins.print") as printed:
                _, state, target = self.simulate_physical_run(
                    development_only=development_only,
                    teardown_oracle_metadata=damaged_field)
                results = state["_test_results"]
                diagnostic = (
                    "phase=final_oracle_evidence "
                    f"target_identity_proof={target_identity_proof} "
                    "source_helper_artifact_binding="
                    f"{source_helper_artifact_binding} "
                    "first_errno_or_exit=worker_exit_0 "
                    "restored_header_proof=4096_bytes_matched "
                    f"oracle_evidence_status={damaged_field} "
                    f"approval_proof={approval_proof} "
                    f"retained_recovery={state['stage']} "
                    "safe_action=inspect_results_read_only"
                )
                self.assertEqual(state["stage"], "COMPLETE", diagnostic)
                self.assertEqual(
                    state["_test_observed_header"], target["header"], diagnostic)
                self.assertTrue(
                    results["original_header_matches_final"], diagnostic)
                self.assertTrue(state["_test_consumed_claim"], diagnostic)
                self.assertFalse(state["_test_owner_marker"], diagnostic)
                self.assertNotEqual(
                    results.get("oracle_suite"), "PASS", diagnostic)
                self.assertTrue(
                    state["_test_final_evidence_rejected"], diagnostic)
                success_prefix = (
                    "PHYSICAL_DEVELOPMENT_SMOKE=PASS"
                    if development_only else
                    "PHYSICAL_SMOKE=BOUNDED_POSITIVE_CORRECTNESS_ONLY")
                self.assertFalse(any(
                    call.args and str(call.args[0]).startswith(success_prefix)
                    for call in printed.call_args_list), diagnostic)

    def test_development_post_evidence_drift_is_pre_destructive(self):
        # A post-fast_test source change must retain its original refusal,
        # even when final identity checks observe an unchanged synthetic header.
        for drift in ("local", "origin", "dirty", "remote"):
            with self.subTest(drift=drift):
                events, state, target = self.simulate_physical_run(
                    development_only=True, source_drift=drift)
                self.assert_pre_destructive_source_refusal(
                    events, state, target, "main or the bound helper changed")

        for failure, options, reason in (
                ("helper", {"helper_sha_mismatch": True},
                 "main or the bound helper changed"),
                ("artifact", {"artifact_drift_before_mutation": True},
                 "qualified artifacts changed")):
            with self.subTest(failure=failure):
                events, state, target = self.simulate_physical_run(
                    development_only=True, **options)
                self.assert_pre_destructive_source_refusal(
                    events, state, target, reason)

    def assert_pre_destructive_source_refusal(self, events, state, target, reason):
        results = state["_test_results"]
        self.assertEqual(state["stage"], "PRE_DESTRUCTIVE_FAILED")
        self.assertEqual(results["final_recovery_state"],
                         "PRE_DESTRUCTIVE_FAILED")
        self.assertIn(reason, results["recovery_error"])
        self.assertEqual(state["_test_first_failure"],
                         results["recovery_error"])
        self.assertEqual(results["physical_oracle_phases"], [])
        self.assertNotIn("oracle_suite", results)
        self.assertEqual(
            results["original_header_sha256"],
            hashlib.sha256(target["header"]).hexdigest())
        self.assertTrue(results["original_header_matches_final"])
        self.assertEqual(state["_test_observed_header"], target["header"])
        self.assertNotIn(("write0",), events)
        self.assertFalse(any(event[0] == "recover" for event in events))
        commands = [event[1] for event in events if event[0] == "command"]
        self.assertFalse(any(
            command[0] in {"swapoff", "swapon", "insmod", "modprobe",
                           "/reviewed/swapzctl", "/reviewed/device-roundtrip"} or
            command[:2] == ("dmsetup", "create") for command in commands),
            f"physical command executed after source refusal: {commands}")

    def test_run_probe_never_fabricates_missing_swap_activity(self):
        target, evidence = self.physical_preparation_fixture()
        del target["swap_was_active"]

        with mock.patch.object(probe.os, "geteuid", return_value=0), \
                mock.patch.object(probe, "current_source_evidence",
                                  return_value=evidence), \
                mock.patch.object(probe, "inspect_target",
                                  return_value=target), \
                mock.patch.object(probe, "_runtime_state_base") as recovery, \
                mock.patch.object(probe, "_write_block0") as write:
            with self.assertRaisesRegex(
                    probe.ProbeError,
                    "operation=inspect_target phase=preflight .*"
                    "expected=swap_was_active_true observed=missing .*"
                    "safe_next_step=rerun_read_only_preflight"):
                probe.run_probe(
                    target["device_arg"], target["device_arg"],
                    "/synthetic/recovery", "/synthetic/review.json")
        recovery.assert_not_called()
        write.assert_not_called()

    def test_plain_development_smoke_refuses_before_any_side_effect(self):
        # The old path could claim the partition and mark MODULE_PENDING
        # before inevitably refusing loaded-RAM qualification.
        with ExitStack() as stack:
            stack.enter_context(mock.patch.object(probe.os, "geteuid", return_value=0))
            forbidden = [
                stack.enter_context(mock.patch.object(
                    probe, name, side_effect=AssertionError(name)))
                for name in ("current_development_evidence", "inspect_target",
                             "_runtime_state_base", "_artifact_digests",
                             "_consume_review", "_prepare_state", "_run",
                             "_write_block0")
            ]
            with self.assertRaisesRegex(
                    probe.ProbeError,
                    "physical run requires current-source loaded RAM qualification; "
                    "phase=preflight mutation=not_started"):
                probe.run_probe(
                    "/dev/disk/by-partuuid/synthetic",
                    "/dev/disk/by-partuuid/synthetic", None, None,
                    development_only=True)
            for operation in forbidden:
                operation.assert_not_called()

    def test_development_artifact_mismatch_blocks_before_recovery_or_write(self):
        # A fresh development PASS cannot authorize substituted build bytes.
        target, evidence = self.physical_preparation_fixture()
        target["swap_was_active"] = False
        evidence["development_only"] = True
        evidence["scope"] = probe.DEVELOPMENT_SCOPE
        changed_artifacts = dict(evidence["artifact_digests"])
        changed_artifacts["oracle_sha256"] = "f" * 64
        with mock.patch.object(probe.os, "geteuid", return_value=0), \
                mock.patch.object(
                    probe, "current_development_evidence",
                    return_value=evidence) as development, \
                mock.patch.object(
                    probe, "inspect_target", return_value=target) as inspect, \
                mock.patch.object(
                    probe, "_development_swap_inventory_plan",
                    return_value=(None, [])), \
                mock.patch.object(
                    probe, "_artifact_digests",
                    return_value=changed_artifacts), \
                mock.patch.object(probe, "_prepare_state") as prepare, \
                mock.patch.object(probe, "_write_block0") as write:
            with self.assertRaisesRegex(
                    probe.ProbeError,
                    "current build artifacts differ from admitted evidence"):
                probe.run_probe(
                    target["device_arg"], target["device_arg"], None, None,
                    development_only=True, algorithm_real_swap=True)
        # This test is about the artifact boundary, not where the helper
        # chooses to generate its fresh development nonce.
        development.assert_called_once()
        inspect.assert_called_once_with(
            target["device_arg"], target["device_arg"],
            allow_inactive_swap=True, allow_shared_root=True,
            virtual_device_only=False)
        prepare.assert_not_called()
        write.assert_not_called()

    def test_algorithm_real_swap_inventory_accepts_target_and_regular_swapfile(self):
        with tempfile.NamedTemporaryFile() as swapfile:
            target = {
                "major": 8, "minor": 17, "swap_was_active": True,
                "swap_size_kib": 121863164, "swap_priority": -1,
            }
            inventory = (
                "Filename Type Size Used Priority\n"
                "/dev/sdb1 partition 121863164 4 -1\n"
                f"{swapfile.name} file 524284 4 -1\n"
            )
            with mock.patch.object(probe.Path, "read_text",
                                   return_value=inventory), \
                    mock.patch.object(probe, "block_identity",
                                      return_value=(8, 17)):
                target_row, swapfiles = probe._development_swap_inventory_plan(
                    target)
            self.assertEqual(target_row["used_kib"], 4)
            self.assertEqual(len(swapfiles), 1)
            self.assertEqual(swapfiles[0]["path"], swapfile.name)
            self.assertEqual(swapfiles[0]["priority"], -1)
            self.assertGreater(swapfiles[0]["st_ino"], 0)

    def test_algorithm_real_swap_inventory_rejects_unrelated_block_swap(self):
        target = {
            "major": 8, "minor": 17, "swap_was_active": True,
            "swap_size_kib": 121863164, "swap_priority": -1,
        }
        inventory = (
            "Filename Type Size Used Priority\n"
            "/dev/sdb1 partition 121863164 4 -1\n"
            "/dev/sdc1 partition 1048572 0 -2\n"
        )

        def identity(path):
            return (8, 17) if path == "/dev/sdb1" else (8, 33)

        with mock.patch.object(probe.Path, "read_text",
                               return_value=inventory), \
                mock.patch.object(probe, "block_identity",
                                  side_effect=identity):
            with self.assertRaisesRegex(
                    probe.ProbeError, "unrelated active block swap"):
                probe._development_swap_inventory_plan(target)

    def test_algorithm_real_swap_headroom_tracks_only_selected_target(self):
        target_row = {"used_kib": 128 * 1024}
        enough = "MemAvailable:        2097152 kB\n"
        with mock.patch.object(probe.Path, "read_text", return_value=enough):
            probe._require_selected_swapoff_headroom(target_row)
        low = "MemAvailable:         900000 kB\n"
        with mock.patch.object(probe.Path, "read_text", return_value=low):
            with self.assertRaisesRegex(
                    probe.ProbeError,
                    "insufficient host memory headroom.*target swapoff"):
                probe._require_selected_swapoff_headroom(target_row)

        # Empty/inactive target swap needs no migration and no meminfo read.
        with mock.patch.object(
                probe.Path, "read_text",
                side_effect=AssertionError("unexpected meminfo read")):
            probe._require_selected_swapoff_headroom({"used_kib": 0})
            probe._require_selected_swapoff_headroom(None)

    def test_algorithm_real_swap_quiesces_only_target_and_preserves_swapfile(self):
        target = {"device": "/dev/sdb1", "major": 8, "minor": 17}
        target_row = {
            "path": "/dev/sdb1", "kind": "partition",
            "size_kib": 121863164, "used_kib": 4, "priority": -1,
        }
        saved = {
            "path": "/swapfile", "size_kib": 524284,
            "used_kib": 4, "priority": -1, "st_dev": 8, "st_ino": 12345,
        }
        state = {
            "unrelated_swapfiles": [dict(saved)],
            "unrelated_swapfiles_deactivated_by_run": False,
            "stage": "BACKED_UP",
        }
        current = dict(saved)
        current["used_kib"] = 8
        active_file = {
            "path": "/swapfile", "kind": "file",
            "size_kib": 524284, "used_kib": 8, "priority": -1,
        }
        with mock.patch.object(
                probe, "_development_swap_inventory_plan",
                return_value=(target_row, [current])), \
                mock.patch.object(
                    probe, "_require_selected_swapoff_headroom") as headroom, \
                mock.patch.object(probe, "_verify_target_identity"), \
                mock.patch.object(probe, "_active_swap_for",
                                  return_value=None), \
                mock.patch.object(probe, "_active_swapfile_for",
                                  return_value=active_file), \
                mock.patch.object(probe, "_save_state") as save_state, \
                mock.patch.object(probe, "_run") as command:
            probe._quiesce_development_swap_inventory(
                state, target, Path("/recovery/run"))
        headroom.assert_called_once_with(target_row)
        self.assertEqual(
            [call.args[0] for call in command.call_args_list],
            [["swapoff", "--", "/dev/sdb1"]])
        self.assertEqual(state["stage"], "SWAP_OFF")
        save_state.assert_called_once()

    def test_algorithm_real_swap_preserved_swapfile_is_never_reactivated(self):
        saved = {
            "path": "/swapfile", "size_kib": 524284,
            "used_kib": 4, "priority": -1, "st_dev": 8, "st_ino": 12345,
        }
        active = {
            "path": "/swapfile", "kind": "file",
            "size_kib": 524284, "used_kib": 0, "priority": -1,
        }
        state = {
            "unrelated_swapfiles": [saved],
            "unrelated_swapfiles_deactivated_by_run": False,
        }
        with mock.patch.object(probe, "_active_swapfile_for",
                               return_value=active), \
                mock.patch.object(probe, "_run") as command:
            self.assertTrue(probe._restore_development_swapfiles(state))
        command.assert_not_called()

        malformed = {
            "unrelated_swapfiles": [],
            "unrelated_swapfiles_deactivated_by_run": 1,
        }
        with self.assertRaisesRegex(
                probe.ProbeError, "ownership state is malformed"):
            probe._restore_development_swapfiles(malformed)

    def test_legacy_algorithm_trial_restores_helper_owned_swapfile(self):
        saved = {
            "path": "/swapfile", "size_kib": 524284,
            "used_kib": 4, "priority": -1, "st_dev": 8, "st_ino": 12345,
        }
        active = {
            "path": "/swapfile", "kind": "file",
            "size_kib": 524284, "used_kib": 0, "priority": -1,
        }
        with mock.patch.object(probe, "_active_swapfile_for",
                               side_effect=[None, active]), \
                mock.patch.object(probe, "_run") as command:
            self.assertTrue(probe._restore_development_swapfiles(
                {"unrelated_swapfiles": [saved]}))
        command.assert_called_once_with(
            ["swapon", "--", "/swapfile"], timeout=60)

    def test_development_preflight_has_no_global_swap_inventory_gate(self):
        script = SCRIPT.read_text()
        run_start = script.index("def run_probe(")
        run_end = script.index("\ndef plan(", run_start)
        run = script[run_start:run_end]
        self.assertNotIn(
            "require_development_formatter_inventory_clear", script)
        self.assertNotIn("formatter_inventory", script)
        self.assertNotIn("swapoff -a", run)
        self.assertIn(
            "Current trials are scoped to the selected ordinary swap partition",
            run)

    def test_formatter_and_oracle_use_exact_reviewed_identity_arguments(self):
        events, state, target = self.simulate_physical_run()
        commands = [event[1] for event in events if event[0] == "command"]
        self.assertFalse(any(
            command[:2] == ("/reviewed/swapzctl", "format")
            for command in commands))
        self.assertNotIn(("write0",), events)
        self.assertEqual(state["_test_observed_header"], target["header"])
        oracle = "/reviewed/device-roundtrip"
        mapper = f"/dev/mapper/{state['dm_name']}"
        oracle_commands = [command for command in commands
                           if command[0] == oracle]
        self.assertEqual(oracle_commands, [
            (oracle, mapper, "--expect-dm-uuid", state["dm_uuid"],
             str(target["swapz_logical_bytes"])),
            (oracle, mapper, "--delta64-write-series", "128", "1", str(target["swapz_logical_bytes"])),
            (oracle, mapper, "--delta64-verify-series", "128", "1", str(target["swapz_logical_bytes"])),
            (oracle, mapper, "--segmented-write-series", "128", "5", str(target["swapz_logical_bytes"])),
            (oracle, mapper, "--segmented-verify-series", "128", "5", str(target["swapz_logical_bytes"])),
            (oracle, mapper, "--verify-series", "128", "5", str(target["swapz_logical_bytes"])),
            (oracle, mapper, "--write-series", "128", "6", str(target["swapz_logical_bytes"])),
            (oracle, mapper, "--segmented-verify-series", "128", "6", str(target["swapz_logical_bytes"])),
            (oracle, mapper, "--thp-write-series", "128", "7", str(target["swapz_logical_bytes"])),
            (oracle, mapper, "--thp-verify-series", "128", "7", str(target["swapz_logical_bytes"])),
            (oracle, mapper, "--verify-series", "128", "7", str(target["swapz_logical_bytes"])),
        ])
        phases = state["_test_results"]["physical_oracle_phases"]
        self.assertEqual([entry["status"] for entry in phases], ["PASS"] * 11)
        empty_inventory = {
            "other_mapper_count": 0,
            "other_mapper_sha256": hashlib.sha256(b"[]").hexdigest(),
        }
        self.assertEqual(state["_test_results"]["dm_inventory_before"],
                         empty_inventory)
        self.assertEqual(state["_test_results"]["dm_inventory_after"],
                         empty_inventory)
        self.assertTrue(state["_test_results"][
            "unrelated_mapper_inventory_unchanged"])
        inventory_command = (
            "dmsetup", "info", "-c", "--noheadings", "-o", "name,uuid")
        self.assertEqual(commands.count(inventory_command), 2)
        for entry in phases:
            self.assertIn("dmsetup_status_before", entry)
            self.assertIn("dmsetup_status_after", entry)
            self.assertIn("block_stats_before", entry)
            self.assertIn("block_stats_after", entry)
        self.assertFalse(any(command[0] == "swapon" and
                             "swapz-demo" in " ".join(command)
                             for command in commands))
        self.assertFalse(any("--force" in command for command in commands))
        # An interrupted insmod must find the conservative pending state on disk.
        inserted = next(index for index, event in enumerate(events)
                        if event[0] == "command" and event[1][0] == "insmod")
        pending = events.index(("save", "MODULE_PENDING"))
        owned = events.index(("save", "MODULE_OWNED"))
        self.assertLess(pending, inserted)
        self.assertLess(inserted, owned)

    def test_failed_oracle_phase_stops_later_phases_and_recovers(self):
        events, state, _ = self.simulate_physical_run(oracle_failure_at=2)
        commands = [event[1] for event in events if event[0] == "command"]
        oracle_commands = [command for command in commands
                           if command[0] == "/reviewed/device-roundtrip"]
        self.assertEqual(len(oracle_commands), 2)
        phases = state["_test_results"]["physical_oracle_phases"]
        self.assertEqual([entry["status"] for entry in phases], ["PASS", "FAIL"])
        self.assertEqual(state["_test_results"]["final_recovery_state"],
                         "COMPLETE")
        self.assertNotEqual(state["_test_results"].get("oracle_suite"), "PASS")
        self.assertIn(("header_verified",), events)

    def test_completed_byte_oracle_with_uncertain_recovery_is_not_physical_pass(self):
        # Completed synthetic mapper I/O and successful restoration are
        # independent claims. Recovery failure must never print a smoke PASS.
        events, state, _ = self.simulate_physical_run(recovery_failure=True)
        results = state["_test_results"]
        self.assertIn(("recover",), events)
        self.assertNotIn(("header_verified",), events)
        self.assertEqual(state["stage"], "RECOVERY_REQUIRED")
        self.assertEqual(results["final_recovery_state"], "RECOVERY_REQUIRED")
        self.assertNotEqual(
            results.get("oracle_suite"), "PASS",
            "phase=recovery target_identity_proof=matching "
            "source_helper_artifact_binding=matching "
            "first_errno_or_exit=worker_exit_0 "
            "restored_header_proof=not_completed "
            "oracle_evidence_status=phases_passed_recovery_uncertain "
            "retained_recovery=RECOVERY_REQUIRED "
            "safe_action=inspect_results_read_only")
        self.assertEqual(len(results["physical_oracle_phases"]), 11)
        self.assertTrue(all(phase["status"] == "PASS"
                            for phase in results["physical_oracle_phases"]))
        self.assertIn("injected recovery uncertainty",
                      results["recovery_error"])

    def test_swap_identity_is_rechecked_after_swapoff_before_mapping(self):
        events, state, target = self.simulate_physical_run()
        inactive = events.index(("save", "EXISTING_SWAP_READY"))
        mapper = next(index for index, event in enumerate(events)
                      if event[0] == "command" and
                      event[1][:2] == ("dmsetup", "create"))
        self.assertTrue(any(event[0] == "verify"
                            for event in events[inactive + 1:mapper]),
                        "partition identity must be rechecked before mapping")
        self.assertEqual(state["_test_observed_header"], target["header"])
        self.assertFalse(any(event[0] == "write0" for event in events))
        self.assertFalse(any(event[0] == "command" and
                             event[1][:2] == ("/reviewed/swapzctl", "format")
                             for event in events))

    def test_identity_changes_at_late_boundaries_stop_before_next_action(self):
        cases = (
            (2, "swapoff"),
            ("before_mapper_create", "dmsetup-create"),
            ("before_first_oracle", "/reviewed/device-roundtrip"),
        )
        for boundary, forbidden in cases:
            with self.subTest(boundary=boundary):
                events, _, _ = self.simulate_physical_run(
                    identity_failure_at=boundary)
                commands = [event[1] for event in events
                            if event[0] == "command"]
                if forbidden == "dmsetup-create":
                    reached = any(command[:2] == ("dmsetup", "create")
                                  for command in commands)
                else:
                    reached = any(command[0] == forbidden
                                  for command in commands)
                self.assertFalse(
                    reached,
                    f"identity failure at boundary {boundary} reached {forbidden}")

    def test_wrong_created_mapper_identity_never_reaches_oracle(self):
        events, _, _ = self.simulate_physical_run(wrong_mapper=True)
        commands = [event[1] for event in events if event[0] == "command"]
        self.assertTrue(any(command[:2] == ("dmsetup", "info")
                            for command in commands),
                        "no post-create mapper identity query was attempted")
        self.assertFalse(any(command[0] == "/reviewed/device-roundtrip"
                             for command in commands),
                         "oracle ran after wrong mapper identity")

    def test_consumed_review_remains_consumed_after_partition_release(self):
        target, _, review = self.reviewed_device_fixture()
        probe._check_review_unconsumed(target, review["run_id"])
        probe._consume_review(target, review["run_id"])
        with self.assertRaisesRegex(probe.ProbeError, "consumed|outstanding"):
            probe._check_review_unconsumed(target, review["run_id"])
        state = {
            "stage": "COMPLETE", "run_id": review["run_id"],
            "partuuid": target["partuuid"], "major": target["major"],
            "minor": target["minor"],
        }
        probe._release_partition_ownership(state)
        self.assertFalse((self.recovery_base /
            f"partition-{target['partuuid']}.active").exists())
        with self.assertRaisesRegex(probe.ProbeError, "consumed"):
            probe._check_review_unconsumed(target, review["run_id"])
        with self.assertRaisesRegex(probe.ProbeError, "consumed"):
            probe._consume_review(target, review["run_id"])
        self.assertFalse((self.recovery_base /
            f"partition-{target['partuuid']}.active").exists())

    def test_wrong_mapper_table_size_lower_node_and_late_substitution(self):
        for mismatch in ("table", "size", "lower", "node", "substitution"):
            with self.subTest(mismatch=mismatch):
                events, _, _ = self.simulate_physical_run(mapper_fault=mismatch)
                commands = [event[1] for event in events
                            if event[0] == "command"]
                self.assertFalse(any(command[0] ==
                    "/reviewed/device-roundtrip" for command in commands),
                    "oracle reached after mapper substitution or geometry mismatch")

    def test_opened_header_fd_identity_and_geometry_checks(self):
        target = {"major": 8, "minor": 4,
                  "size_bytes": 16 * 1024 * 1024 * 1024}
        device_size = struct.pack("=Q", target["size_bytes"])

        def device_info(major, minor):
            return SimpleNamespace(st_mode=stat.S_IFBLK | 0o600,
                                   st_rdev=os.makedev(major, minor))

        with mock.patch.object(probe.os, "fstat",
                               return_value=device_info(8, 4)), \
                mock.patch.object(probe.fcntl, "ioctl",
                                  return_value=device_size):
            probe._verify_open_block_device(123, target)
        for major, minor, size in (
                (8, 5, target["size_bytes"]),
                (8, 4, target["size_bytes"] - probe.PAGE_BYTES)):
            with self.subTest(major=major, minor=minor, bytes=size), \
                    mock.patch.object(probe.os, "fstat",
                                      return_value=device_info(major, minor)), \
                    mock.patch.object(probe.fcntl, "ioctl",
                                      return_value=struct.pack("=Q", size)):
                with self.assertRaisesRegex(probe.ProbeError,
                                            "major:minor|geometry"):
                    probe._verify_open_block_device(123, target)

    def test_failed_state_file_fsync_never_publishes_recovery_state(self):
        with tempfile.TemporaryDirectory() as directory:
            state_dir = Path(directory)
            with mock.patch.object(probe.os, "fsync",
                    side_effect=OSError("injected state fsync failure")):
                with self.assertRaisesRegex(OSError, "state fsync failure"):
                    probe._save_state(state_dir, {"stage": "BACKED_UP"})
            self.assertFalse((state_dir / probe.STATE_NAME).exists())

    def test_interrupted_module_load_requires_manual_recovery(self):
        with tempfile.TemporaryDirectory() as directory:
            state_dir = Path(directory) / "state"
            state, _ = self.make_recovery_state(state_dir)
            state["module_ownership"] = "MODULE_PENDING"
            state["stage"] = "MODULE_PENDING"
            self.save_recovery_fixture(state_dir, state)
            with mock.patch.object(probe, "_validate_state_dir"), \
                    mock.patch.object(
                        probe, "inspect_target_identity_for_recovery",
                        return_value={"device": state["device"], "major": 8,
                                      "minor": 4, "size_bytes": state["size_bytes"]}), \
                    mock.patch.object(probe.Path, "exists", return_value=True), \
                    mock.patch.object(probe, "_write_block0") as write:
                with self.assertRaisesRegex(
                        probe.ProbeError, "module load interrupted|manual recovery"):
                    probe.recover(state_dir, state["device_arg"],
                                  state["device_arg"])
                write.assert_not_called()

    def test_recovery_removes_owned_mapper_without_force_and_swapons_partition(self):
        with tempfile.TemporaryDirectory() as directory:
            state_dir = Path(directory) / "state"
            state, backup = self.make_recovery_state(state_dir)
            active = {
                "path": state["device"], "used_kib": 0,
                "size_kib": state["swap_size_kib"],
                "priority": state["swap_priority"],
            }
            commands = []

            def run(command, **kwargs):
                del kwargs
                commands.append(tuple(command))
                return subprocess.CompletedProcess(
                    command, 0, stdout="", stderr="")

            with mock.patch.object(probe, "_validate_state_dir"), \
                    mock.patch.object(
                        probe, "inspect_target_identity_for_recovery",
                        return_value={
                            "device": state["device"], "major": 8, "minor": 4,
                            "size_bytes": state["size_bytes"],
                            "partuuid": state["partuuid"],
                        }), \
                    mock.patch.object(probe.Path, "exists",
                                      return_value=False), \
                    mock.patch.object(probe, "_mapper_exists",
                                      side_effect=[True, False]), \
                    mock.patch.object(probe, "_verify_owned_mapper",
                                      return_value=f"/dev/mapper/{state['dm_name']}"), \
                    mock.patch.object(probe, "_run", side_effect=run), \
                    mock.patch.object(probe, "_holder_names", return_value=[]), \
                    mock.patch.object(probe, "_mountinfo_has_device",
                                      return_value=False), \
                    mock.patch.object(probe, "_read_block0",
                                      return_value=backup), \
                    mock.patch.object(probe, "_verify_target_identity"), \
                    mock.patch.object(
                        probe, "_active_swap_for",
                        side_effect=[None, None, active]), \
                    mock.patch.object(probe, "_save_state"), \
                    mock.patch.object(probe, "_release_partition_ownership"):
                recovered = probe.recover(
                    state_dir, state["device_arg"], state["device_arg"])

            self.assertEqual(recovered["stage"], "COMPLETE")
            self.assertIn(("dmsetup", "remove", state["dm_name"]), commands)
            self.assertFalse(any("--force" in command for command in commands))
            self.assertIn(("swapon", state["device"]), commands)
            mapper = f"/dev/mapper/{state['dm_name']}"
            self.assertFalse(any(command[0] == "swapon" and mapper in command
                                 for command in commands))


    def test_pre_destructive_failures_burn_run_and_prevent_replay(self):
        target, evidence = self.physical_preparation_fixture()
        original_exists = probe.Path.exists

        def is_present(path):
            if str(path) == "/sys/module/dm_swapz":
                return False
            return original_exists(path)

        for phase, run_id in (("prepare", "0" * 32), ("snapshot", "1" * 32)):
            with self.subTest(phase=phase):
                # New trials use the exact root-only same-boot run-id directory.
                # A differently named recovery directory is legacy-only.
                state_dir = self.recovery_base / f"swapz-physical-{run_id}"
                state_dir.mkdir(mode=0o700)
                review = {"reviewer": probe.VERBAL_REVIEWER,
                          "run_id": run_id, "approval_mode": "verbal"}
                state = {"stage": "BACKED_UP",
                         "dm_name": "swapz-demo-physical-1234567890abcdef",
                         "dm_uuid": "SWAPZ-TEST-PHYSICAL-1234567890abcdef",
                         "run_id": run_id,
                         "partuuid": target["partuuid"],
                         "major": target["major"],
                         "minor": target["minor"],
                         "device": target["device"],
                         "device_arg": target["device_arg"],
                         "size_bytes": target["size_bytes"],
                         "swap_size_kib": target["swap_size_kib"],
                         "swap_priority": target["swap_priority"],
                         # Mirror the immutable fields that run_probe uses
                         # before synthetic snapshot failure admission.
                         "parent_major_minor": target["parent_major_minor"],
                         "parent_model": target["parent_model"],
                         "parent_transport": target["parent_transport"],
                         "parent_size_bytes": target["parent_size_bytes"],
                         "parent_removable": target["parent_removable"],
                         "card_identity_sha256":
                             target["card_identity_sha256"],
                         "swap_was_active": target["swap_was_active"],
                         "ownership_phase": probe.RUNTIME_OWNERSHIP_PHASE}
                prepare = mock.Mock(
                    return_value=(state, state_dir),
                    side_effect=(probe.ProbeError("injected prepare failure")
                                 if phase == "prepare" else None))
                snapshot = mock.Mock(
                    side_effect=probe.ProbeError("injected snapshot failure"))
                with ExitStack() as stack:
                    patches = (
                        mock.patch.object(probe.os, "geteuid", return_value=0),
                        mock.patch.object(probe.Path, "exists", autospec=True,
                                          side_effect=is_present),
                        mock.patch.object(probe, "_module_loaded_from_sysfs",
                                          return_value=False),
                        mock.patch.object(probe, "current_source_evidence",
                                          return_value=evidence),
                        mock.patch.object(probe, "inspect_target",
                                          return_value=target),
                        mock.patch.object(probe, "_artifact_digests",
                                          return_value=evidence["artifact_digests"]),
                        mock.patch.object(probe, "validate_review",
                                          return_value=review),
                        mock.patch.object(probe, "_dm_inventory_snapshot",
                                          return_value={
                                              "other_mapper_count": 0,
                                              "other_mapper_sha256": "a" * 64}),
                        mock.patch.object(
                            probe, "_block_stat_snapshot",
                            return_value={
                                "available": True,
                                "values": [0] * probe.MIN_BLOCK_STAT_FIELDS,
                                "device_major_minor":
                                    target["parent_major_minor"],
                                "sector_bytes": 512,
                            }),
                        mock.patch.object(probe, "_read_block0",
                                          return_value=target["header"]),
                        mock.patch.object(probe, "_active_swap_for",
                                          return_value={
                                              "kind": "partition",
                                              "size_kib": target["swap_size_kib"],
                                              "priority": target["swap_priority"]}),
                        mock.patch.object(probe, "_mapper_exists",
                                          return_value=False),
                        mock.patch.object(probe, "_kernel_swapz_messages",
                                          return_value={
                                              "available": True,
                                              "source": "journalctl",
                                              "time_filter_applied": True,
                                              "truncated": False,
                                              "matching_line_count": 0,
                                              "messages": ""}),
                        mock.patch.object(probe.shutil, "which",
                                          return_value="/usr/bin/mock"),
                        mock.patch.object(probe, "_prepare_state", prepare),
                        mock.patch.object(probe, "_snapshot_reviewed_artifacts",
                                          snapshot),
                        mock.patch.object(probe, "_run"),
                    )
                    for patch in patches:
                        stack.enter_context(patch)
                    external_commands = probe._run
                    for attempt in range(2):
                        with self.assertRaisesRegex(
                                probe.ProbeError,
                                "injected" if attempt == 0 else "consumed"):
                            probe.run_probe(target["device_arg"],
                                            target["device_arg"], str(state_dir),
                                            "/reviewed/signed-review.json")
                    external_commands.assert_not_called()
                    prepare.assert_called_once()
                    if phase == "prepare":
                        snapshot.assert_not_called()
                    else:
                        snapshot.assert_called_once()
                    consumed = self.recovery_base / f"consumed-{run_id}.json"
                    active = self.recovery_base / (
                        f"partition-{target['partuuid']}.active")
                    self.assertEqual(json.loads(consumed.read_text()),
                                     probe._review_consumption_record(target, run_id))
                    self.assertFalse(active.exists())
                    state_path = state_dir / probe.STATE_NAME
                    if phase == "snapshot":
                        self.assertEqual(json.loads(state_path.read_text())["stage"],
                                         "PRE_DESTRUCTIVE_FAILED")
                    else:
                        self.assertFalse(state_path.exists())

    def test_unverifiable_swap_entry_blocks_recovery(self):
        swaps = ("Filename Type Size Used Priority\n"
                 "/dev/unverifiable partition 4096 0 -1\n")
        with mock.patch.object(probe.Path, "read_text", return_value=swaps), \
                mock.patch.object(probe, "block_identity",
                                  side_effect=probe.ProbeError("unresolvable")):
            with self.assertRaisesRegex(
                    probe.ProbeError, "cannot verify active swap block identity"):
                probe._active_swap_for(8, 4)

    def test_unrelated_verified_swapfile_is_allowed(self):
        with tempfile.NamedTemporaryFile() as swapfile:
            inventory = ("Filename Type Size Used Priority\n"
                         f"{swapfile.name} file 4096 0 -1\n")
            with mock.patch.object(probe.Path, "read_text",
                                   return_value=inventory), \
                    mock.patch.object(probe, "block_identity") as block_lookup:
                self.assertIsNone(probe._active_swap_for(8, 4))
                block_lookup.assert_not_called()

    def test_module_continuity_prevents_standalone_unload(self):
        with tempfile.TemporaryDirectory() as directory:
            state_dir = Path(directory) / "state"
            state, backup = self.make_recovery_state(state_dir)
            state["stage"] = "MODULE_OWNED"
            state["module_ownership"] = "MODULE_OWNED"
            self.save_recovery_fixture(state_dir, state)
            target = {"device": state["device"], "major": 8, "minor": 4,
                      "size_bytes": state["size_bytes"],
                      "partuuid": state["partuuid"]}
            active = {"path": state["device"], "used_kib": 0,
                      "size_kib": state["swap_size_kib"],
                      "priority": state["swap_priority"]}
            executed = []

            def run(command, **kwargs):
                del kwargs
                executed.append(tuple(command))
                if command == ["rmmod", "dm_swapz"]:
                    module_loaded[0] = False
                return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

            module_loaded = [True]
            real_exists = Path.exists
            real_is_file = Path.is_file

            def module_exists(path):
                if str(path) == "/sys/module/dm_swapz":
                    return module_loaded[0]
                return real_exists(path)

            def module_is_file(path):
                if str(path).endswith(
                        "/parameters/allow_physical_backing"):
                    return True
                return real_is_file(path)

            with ExitStack() as stack:
                patches = (
                    mock.patch.object(probe, "_validate_state_dir"),
                    mock.patch.object(
                        probe, "inspect_target_identity_for_recovery",
                        return_value=target),
                    mock.patch.object(probe.Path, "exists", autospec=True,
                                      side_effect=module_exists),
                    mock.patch.object(probe.Path, "is_file", autospec=True,
                                      side_effect=module_is_file),
                    mock.patch.object(probe.Path, "read_text", return_value="Y"),
                    mock.patch.object(probe, "_mapper_exists", return_value=False),
                    mock.patch.object(probe, "_holder_names", return_value=[]),
                    mock.patch.object(probe, "_mountinfo_has_device",
                                      return_value=False),
                    mock.patch.object(probe, "_read_block0", return_value=backup),
                    mock.patch.object(probe, "_verify_target_identity"),
                    mock.patch.object(probe, "_active_swap_for",
                                      side_effect=[None, None, active]),
                    mock.patch.object(probe, "_save_state"),
                    mock.patch.object(probe, "_release_partition_ownership"),
                    mock.patch.object(probe, "_run", side_effect=run),
                    mock.patch.object(probe, "_write_block0"),
                )
                for patch in patches:
                    stack.enter_context(patch)
                header_write = probe._write_block0
                with self.assertRaisesRegex(
                        probe.ProbeError, "mapper continuity|manual review"):
                    probe.recover(state_dir, state["device_arg"],
                                  state["device_arg"])
                self.assertEqual(executed, [])
                header_write.assert_not_called()
                restored = probe.recover(
                    state_dir, state["device_arg"], state["device_arg"],
                    lock_held=True, module_owned_by_process=True)
                self.assertEqual(restored["stage"], "COMPLETE")
                self.assertEqual(
                    [command for command in executed if command[0] == "rmmod"],
                    [("rmmod", "dm_swapz")])
                self.assertFalse(any("--force" in command for command in executed))

    def test_recovery_rejects_wrong_restored_swap_capacity_and_priority(self):
        with tempfile.TemporaryDirectory() as directory:
            state_dir = Path(directory) / "state"
            state, backup = self.make_recovery_state(state_dir)
            state["swap_size_kib"] = state["size_bytes"] // 1024 - 4
            self.save_recovery_fixture(state_dir, state)
            active = {"path": state["device"], "used_kib": 0,
                      "size_kib": state["swap_size_kib"] - 8,
                      "priority": state["swap_priority"] + 1}
            commands = []

            def run(command, **kwargs):
                del kwargs
                commands.append(tuple(command))
                return subprocess.CompletedProcess(command, 0,
                    stdout=state["dm_uuid"] + "\n" if command[:2] ==
                    ["dmsetup", "info"] else "", stderr="")

            with mock.patch.object(probe, "_validate_state_dir"), \
                    mock.patch.object(probe, "inspect_target_identity_for_recovery",
                                      return_value={"device": state["device"],
                                        "major": 8, "minor": 4,
                                        "size_bytes": state["size_bytes"]}), \
                    mock.patch.object(probe, "_run", side_effect=run), \
                    mock.patch.object(probe, "_holder_names", return_value=[]), \
                    mock.patch.object(probe, "_mountinfo_has_device",
                                      return_value=False), \
                    mock.patch.object(probe, "_read_block0", return_value=backup), \
                    mock.patch.object(probe, "_active_swap_for",
                                      side_effect=[None, active, active]), \
                    mock.patch.object(probe, "_save_state") as save:
                with self.assertRaisesRegex(probe.ProbeError,
                                            "priority|capacity|size"):
                    probe.recover(state_dir, state["device_arg"],
                                  state["device_arg"])
            # Cleanup state is durably recorded before original swap geometry
            # is checked, so this path must save once before failing closed.
            save.assert_called_once()
            self.assertFalse(any(command[0] == "swapon" and
                                 "swapz-demo" in " ".join(command)
                                 for command in commands))

    def test_recovery_refuses_ambiguous_module_owner_before_cleanup(self):
        with tempfile.TemporaryDirectory() as directory:
            state_dir = Path(directory) / "state"
            state, backup = self.make_recovery_state(state_dir)
            state["module_loaded_by_us"] = False
            self.save_recovery_fixture(state_dir, state)
            with mock.patch.object(probe, "_validate_state_dir"), \
                    mock.patch.object(probe, "inspect_target_identity_for_recovery",
                                      return_value={"device": state["device"],
                                        "major": 8, "minor": 4,
                                        "size_bytes": state["size_bytes"]}), \
                    mock.patch.object(probe, "_run", return_value=
                                      subprocess.CompletedProcess([], 1,
                                          stdout="", stderr="")), \
                    mock.patch.object(probe.Path, "exists",
                                      return_value=True), \
                    mock.patch.object(probe, "_holder_names", return_value=[]), \
                    mock.patch.object(probe, "_mountinfo_has_device",
                                      return_value=False), \
                    mock.patch.object(probe, "_read_block0",
                                      return_value=bytes(probe.PAGE_BYTES)), \
                    mock.patch.object(probe, "_active_swap_for",
                                      return_value=None), \
                    mock.patch.object(probe, "_write_block0") as write:
                with self.assertRaisesRegex(probe.ProbeError,
                                            "module|owner|manual"):
                    probe.recover(state_dir, state["device_arg"],
                                  state["device_arg"])
            write.assert_not_called()


    def test_concurrent_attempts_cannot_claim_one_partition(self):
        """A second claim fails while another FD owns the real advisory lock."""
        target, _ = self.physical_preparation_fixture()
        real_fstat = probe.os.fstat

        def root_owned_fstat(descriptor):
            fields = list(real_fstat(descriptor))
            fields[4] = 0
            return os.stat_result(fields)

        with mock.patch.object(probe, "_partition_lock",
                               REAL_PARTITION_LOCK), \
                mock.patch.object(probe.os, "fstat",
                                  side_effect=root_owned_fstat):
            first = probe._partition_lock(target["partuuid"])
            try:
                with ThreadPoolExecutor(max_workers=1) as executor:
                    future = executor.submit(probe._partition_lock,
                                             target["partuuid"])
                    with self.assertRaisesRegex(
                            probe.ProbeError, "owns this partition"):
                        future.result()
            finally:
                os.close(first)
            second = probe._partition_lock(target["partuuid"])
            os.close(second)

    def test_failed_backup_fsync_cannot_publish_saved_state(self):
        target, evidence = self.physical_preparation_fixture()
        _, _, review = self.reviewed_device_fixture()
        with tempfile.TemporaryDirectory() as directory, \
                mock.patch.object(probe, "_allocate_dm_identity",
                    return_value=("swapz-demo-physical-1234567890abcdef",
                                  "SWAPZ-TEST-PHYSICAL-1234567890abcdef")), \
                mock.patch.object(probe, "_verify_target_identity"), \
                mock.patch.object(probe, "_read_block0",
                                  return_value=target["header"]), \
                mock.patch.object(probe, "_fsync_directory"):
            base = Path(directory)
            state_dir = base / "attempt"
            base.chmod(0o700)
            with self.simulate_root_owned_directories(base, state_dir), \
                    mock.patch.object(probe.os, "fsync",
                        side_effect=OSError("injected backup fsync failure")):
                with self.assertRaisesRegex(Exception, "backup fsync failure"):
                    probe._prepare_state(target, state_dir, evidence, review)
            self.assertFalse((state_dir / probe.STATE_NAME).exists(),
                             "unflushed backup cannot authorize swapoff")


    def test_parent_topology_wrong_parent_and_missing_disk_are_blocked(self):
        # The fixture contains no real /dev access or sysfs dependency.
        with tempfile.TemporaryDirectory() as directory:
            disk = Path(directory) / "sdb"
            partition = disk / "sdb1"
            partition.mkdir(parents=True)
            (partition / "partition").write_text("1\n")
            (disk / "dev").write_text("8:16\n")
            (disk / "device").mkdir()
            # A real SD parent can be removable; identity must still match.
            (disk / "removable").write_text("1\n")
            original_resolve = probe.Path.resolve

            def resolve(path, *args, **kwargs):
                if str(path) == "/sys/dev/block/8:17":
                    return partition
                if str(path) == "/sys/dev/block/8:16":
                    return disk
                return original_resolve(path, *args, **kwargs)

            with mock.patch.object(probe.Path, "resolve", resolve):
                self.assertEqual(
                    probe._physical_parent_identity(8, 17), "8:16")
                (disk / "dev").write_text("8:18\n")
                with self.assertRaisesRegex(
                        probe.ProbeError,
                        "parent_topology|parent_major_minor.*expected"):
                    probe._physical_parent_identity(8, 17)
                (disk / "dev").write_text("8:16\n")
                (disk / "device").rmdir()
                with self.assertRaisesRegex(
                        probe.ProbeError,
                        "parent_topology expected=one physical disk "
                        "observed=missing_parent_device") as blocked:
                    probe._physical_parent_identity(8, 17)
                self.assertNotIn(directory, str(blocked.exception))

    def test_virtual_parent_name_is_not_physical_topology(self):
        with tempfile.TemporaryDirectory() as directory:
            disk = Path(directory) / "nbd0"
            partition = disk / "nbd0p1"
            partition.mkdir(parents=True)
            (partition / "partition").write_text("1\n")
            (disk / "dev").write_text("43:0\n")
            (disk / "device").mkdir()
            original_resolve = probe.Path.resolve

            def resolve(path, *args, **kwargs):
                if str(path) == "/sys/dev/block/43:1":
                    return partition
                if str(path) == "/sys/dev/block/43:0":
                    return disk
                return original_resolve(path, *args, **kwargs)

            with mock.patch.object(probe.Path, "resolve", resolve):
                with self.assertRaisesRegex(
                        probe.ProbeError,
                        "parent_topology expected=one physical disk"):
                    probe._physical_parent_identity(43, 1)

    def test_stale_swap_uuid_and_changed_device_block_preflight(self):
        probe._require_matching_swap_uuid(
            "/dev/disk/by-uuid/deadbeef-01", "DEADBEEF-01")
        with self.assertRaisesRegex(
                probe.ProbeError,
                "swap_uuid expected='deadbeef-01' observed='other'"):
            probe._require_matching_swap_uuid(
                "/dev/disk/by-uuid/deadbeef-01", "other")

        target = {"device": "/dev/synthetic-part", "major": 8,
                  "minor": 17, "parent_major_minor": "8:16",
                  "partuuid": "deadbeef-01", "size_bytes": 16 << 20}
        with mock.patch.object(probe, "block_identity", return_value=(8, 18)):
            with self.assertRaisesRegex(
                    probe.ProbeError,
                    "block identity changed.*selected_major_minor "
                    "expected=8:17 observed=8:18"):
                probe._verify_target_identity(target)
        with mock.patch.object(probe, "block_identity",
                               return_value=(8, 17)), \
                mock.patch.object(probe, "_run",
                    return_value=subprocess.CompletedProcess(
                        [], 0, stdout=str(target["size_bytes"]), stderr="")), \
                mock.patch.object(probe, "_partition_identity",
                    return_value=(target["partuuid"], target["size_bytes"])), \
                mock.patch.object(probe, "_physical_parent_identity",
                    return_value="8:32"):
            with self.assertRaisesRegex(
                    probe.ProbeError,
                    "parent_major_minor expected='8:16' observed='8:32'"):
                probe._verify_target_identity(target)

        # Do not substitute a partition with unchanged major:minor/geometry.
        with mock.patch.object(probe, "block_identity",
                               return_value=(8, 17)), \
                mock.patch.object(probe, "_run",
                    return_value=subprocess.CompletedProcess(
                        [], 0, stdout=str(target["size_bytes"]), stderr="")), \
                mock.patch.object(probe, "_partition_identity",
                    return_value=("changed-partuuid", target["size_bytes"])):
            with self.assertRaisesRegex(
                    probe.ProbeError,
                    "persistent_identity expected=.*observed=.*changed-partuuid"):
                probe._verify_target_identity(target)

    def test_saved_parent_card_fingerprint_is_rechecked(self):
        target = {
            "device": "/dev/synthetic-part", "major": 8, "minor": 17,
            "parent_major_minor": "8:16", "parent_model": "synthetic-card",
            "parent_transport": "usb", "card_identity_sha256": "a" * 64,
            "partuuid": "deadbeef-01", "size_bytes": 16 << 20,
        }
        with mock.patch.object(probe, "block_identity", return_value=(8, 17)), \
                mock.patch.object(
                    probe, "_run",
                    return_value=subprocess.CompletedProcess(
                        [], 0, stdout=str(target["size_bytes"]), stderr="")), \
                mock.patch.object(probe, "_partition_identity",
                                  return_value=(target["partuuid"],
                                                target["size_bytes"])), \
                mock.patch.object(probe, "_physical_parent_identity",
                                  return_value="8:16"), \
                mock.patch.object(
                    probe, "_campaign_card_identity",
                    return_value={
                        "sha256": "b" * 64,
                        "model": target["parent_model"],
                        "transport": target["parent_transport"],
                    }):
            with self.assertRaisesRegex(
                    probe.ProbeError,
                    "parent_card_identity changed during the operation"):
                probe._verify_target_identity(target)

    def test_partuuid_selector_accepts_existing_swap_without_uuid(self):
        # The swap signature is a format proof, not an identity token.
        # A valid SWAPSPACE2 area can have its filesystem UUID cleared.
        selector = "/dev/disk/by-partuuid/deadbeef-01"
        size_bytes = 64 << 20
        row = {"type": "part", "fstype": "swap", "uuid": None,
               "size": size_bytes}
        lsblk = subprocess.CompletedProcess(
            [], 0, stdout=json.dumps({"blockdevices": [row]}), stderr="")
        card = {"model": "synthetic-reader", "transport": "usb",
                "parent_removable": True, "parent_size_bytes": size_bytes,
                "sha256": "a" * 64}
        with mock.patch.object(probe.Path, "resolve",
                               return_value=Path("/dev/synthetic-part")), \
             mock.patch.object(probe.Path, "is_file", return_value=True), \
             mock.patch.object(probe.Path, "iterdir", return_value=iter(())), \
             mock.patch.object(probe, "block_identity",
                               return_value=(8, 17)), \
             mock.patch.object(probe, "_physical_parent_identity",
                               return_value="8:16"), \
             mock.patch.object(probe, "_mountinfo_has_device",
                               return_value=False), \
             mock.patch.object(probe, "_require_root_not_on_target",
                               return_value=False), \
             mock.patch.object(probe, "_run", return_value=lsblk), \
             mock.patch.object(probe, "_partition_identity",
                               return_value=("deadbeef-01", size_bytes)), \
             mock.patch.object(probe, "_active_swap_for",
                               return_value=None), \
             mock.patch.object(probe, "_read_block0",
                               return_value=build_swap_header(size_bytes)), \
             mock.patch.object(probe, "swap_signature_valid",
                               return_value=True), \
             mock.patch.object(probe, "_campaign_card_identity",
                               return_value=card):
            target = probe.inspect_target(
                selector, selector, allow_inactive_swap=True)
            self.assertEqual(target["partuuid"], "deadbeef-01")
            self.assertIsNone(target["uuid"])
            self.assertFalse(target["swap_was_active"])
            # Media transport/removability are retained as authenticated
            # parent identity, not a device-type admission restriction.
            for transport in ("sata", "nvme"):
                with self.subTest(transport=transport):
                    card["transport"] = transport
                    card["parent_removable"] = False
                    internal_target = probe.inspect_target(
                        selector, selector, allow_inactive_swap=True)
                    self.assertEqual(internal_target["parent_transport"],
                                     transport)
                    self.assertFalse(internal_target["parent_removable"])
            with self.assertRaisesRegex(
                    probe.ProbeError, "PARTUUID selector does not match"):
                probe.inspect_target(
                    "/dev/disk/by-partuuid/deadcafe-01",
                    "/dev/disk/by-partuuid/deadcafe-01",
                    allow_inactive_swap=True)

    def test_selected_swap_usage_is_observed_not_an_admission_blocker(self):
        # Live pages are migrated by the owned swapoff transition after the
        # current RAM-headroom gate; preflight must not require Used == 0.
        device_arg = "/dev/disk/by-uuid/deadbeef-01"
        size_bytes = 64 << 20
        row = {"type": "part", "fstype": "swap", "uuid": "deadbeef-01",
               "size": size_bytes}
        lsblk = subprocess.CompletedProcess(
            [], 0, stdout=json.dumps({"blockdevices": [row]}), stderr="")
        active = {"path": device_arg, "kind": "partition", "size_kib": 65532,
                  "used_kib": 128, "priority": -1}
        header = build_swap_header(size_bytes)
        card = {
            "model": "synthetic", "transport": "usb",
            "parent_size_bytes": size_bytes, "parent_removable": True,
            "sha256": "a" * 64,
        }
        with mock.patch.object(probe.Path, "resolve",
                               return_value=Path("/dev/synthetic-part")), \
                mock.patch.object(probe.Path, "is_file", return_value=True), \
                mock.patch.object(probe.Path, "iterdir", return_value=iter(())), \
                mock.patch.object(probe, "block_identity",
                                  return_value=(8, 17)), \
                mock.patch.object(probe, "_physical_parent_identity",
                                  return_value="8:16"), \
                mock.patch.object(probe, "_mountinfo_has_device",
                                  return_value=False), \
                mock.patch.object(probe, "_require_root_not_on_target"), \
                mock.patch.object(probe, "_run", return_value=lsblk), \
                mock.patch.object(probe, "_partition_identity",
                                  return_value=("deadbeef-01", size_bytes)), \
                mock.patch.object(probe, "_active_swap_for",
                                  return_value=active), \
                mock.patch.object(probe, "_read_block0",
                                  return_value=header), \
                mock.patch.object(probe, "_campaign_card_identity",
                                  return_value=card):
            target = probe.inspect_target(device_arg, device_arg)
            self.assertEqual(target["swap_used_kib"], 128)
            active["used_kib"] = active["size_kib"] + 1
            with self.assertRaisesRegex(
                    probe.ProbeError, "usage is outside its capacity"):
                probe.inspect_target(device_arg, device_arg)
            active["used_kib"] = 0
            active["priority"] = -2
            target = probe.inspect_target(device_arg, device_arg)
            self.assertEqual(target["swap_priority"], -2)
            self.assertTrue(probe._swap_priority_restored(-2, -7))
            self.assertFalse(probe._swap_priority_restored(-2, 0))
            self.assertTrue(probe._swap_priority_restored(12, 12))
            self.assertFalse(probe._swap_priority_restored(12, 11))
            active["priority"] = -1
            active["size_kib"] = size_bytes // 1024 + 1
            with self.assertRaisesRegex(
                    probe.ProbeError, "capacity exceeds.*partition geometry"):
                probe.inspect_target(device_arg, device_arg)

    def test_lower_stat_parsing_is_strict_and_host_visible_only(self):
        target = {"parent_major_minor": "8:16"}
        good_values = [0] * probe.MIN_BLOCK_STAT_FIELDS
        for index, value in ((0, 4), (2, 8), (4, 5), (6, 10), (15, 2)):
            good_values[index] = value
        good = " ".join(str(value) for value in good_values) + "\n"
        with mock.patch.object(probe.Path, "read_text", return_value=good):
            snapshot = probe._block_stat_snapshot(target)
        self.assertTrue(snapshot["available"])
        self.assertEqual(snapshot["device_major_minor"], "8:16")
        self.assertEqual(snapshot["sector_bytes"], 512)
        self.assertEqual(len(snapshot["values"]), probe.MIN_BLOCK_STAT_FIELDS)

        negative = list(good_values)
        negative[2] = -1
        nonnumeric = list(good_values)
        nonnumeric[2] = "nan"
        counter_overflow = list(good_values)
        counter_overflow[0] = 2 ** 64
        sector_overflow = list(good_values)
        sector_overflow[2] = 2 ** 64 // 512
        for values, expected in (
                ([0] * 15,
                 "lower_flush_requests expected=field_16 observed=missing "
                 "field_count=15"),
                ([0] * 16, "lower_stat_fields expected=17 observed=16"),
                ([0] * 18, "lower_stat_fields expected=17 observed=18"),
                (negative, "lower_stat\\[2\\]"),
                (nonnumeric, "lower_stat\\[2\\]"),
                (counter_overflow, "uint64_max"),
                (sector_overflow, "uint64_max/512"),
        ):
            contents = " ".join(str(value) for value in values) + "\n"
            with self.subTest(contents=contents), mock.patch.object(
                    probe.Path, "read_text", return_value=contents):
                failed = probe._block_stat_snapshot(target)
                self.assertFalse(failed["available"])
                self.assertRegex(failed["error"], expected)
        self.assertFalse(probe._block_stat_snapshot({})["available"])

    def test_lower_delta_rejects_reset_wrap_substitution_and_unavailable(self):
        def snapshot(read_requests=3, read_sectors=4, write_requests=5,
                     write_sectors=6, flush_requests=7, parent="8:16"):
            values = [0] * probe.MIN_BLOCK_STAT_FIELDS
            for index, value in (
                    (0, read_requests), (2, read_sectors),
                    (4, write_requests), (6, write_sectors),
                    (15, flush_requests)):
                values[index] = value
            return {"available": True, "values": values,
                    "device_major_minor": parent, "sector_bytes": 512}
        before = snapshot()
        after = snapshot(4, 6, 8, 10, 9)
        self.assertEqual(probe._lower_io_delta(before, after), {
            "lower_read_requests": 1, "lower_read_bytes": 1024,
            "lower_write_requests": 3, "lower_write_bytes": 2048,
            "lower_flush_requests": 2,
        })
        for changed, expected in (
                (snapshot(2, 6, 8, 10, 9),
                 "lower_read_requests.*reset_or_wrap"),
                (snapshot(4, 3, 8, 10, 9),
                 "lower_read_sectors.*reset_or_wrap"),
                (snapshot(4, 6, 8, 5, 9),
                 "lower_write_sectors.*reset_or_wrap"),
                (snapshot(4, 6, 8, 10, 6),
                 "lower_flush_requests.*reset_or_wrap"),
                (snapshot(4, 6, 8, 10, 9, "8:32"), "lower_io_device"),
                ({**after, "values": [-1] + [0] * 16}, "uint64"),
                ({**after, "values": [2**64] + [0] * 16}, "uint64"),
                ({**after, "values": after["values"][:16]},
                 "expected=17_uint64_counters"),
                ({**after, "values": after["values"] + [0]},
                 "expected=17_uint64_counters"),
                ({"available": False, "error": "missing stat"},
                 "lower_io_after.*missing stat"),
        ):
            with self.subTest(expected=expected), self.assertRaisesRegex(
                    probe.ProbeError, expected):
                probe._lower_io_delta(before, changed)

    def test_unavailable_lower_io_and_truncated_oracle_cannot_pass(self):
        for argument in ("missing_lower_after_at", "truncated_oracle_at"):
            with self.subTest(argument=argument):
                injection_index = 3 if argument == "missing_lower_after_at" else 1
                events, state, _ = self.simulate_physical_run(
                    **{argument: injection_index})
                self.assertEqual(state["_test_results"]["physical_oracle_phases"][
                    0]["status"], "FAIL")
                first_phase = state["_test_results"]["physical_oracle_phases"][0]
                self.assertIn(
                    "lower_io_error" if argument == "missing_lower_after_at"
                    else "trace_error", first_phase)
                self.assertFalse(any(
                    event[0] == "command" and event[1][0] == "swapon" and
                    "swapz-demo" in " ".join(event[1]) for event in events))

    def test_normal_teardown_with_missing_diagnostics_cannot_report_success(self):
        events, state, _ = self.simulate_physical_run(
            teardown_missing_gate=True)
        self.assertEqual(state["_test_results"]["final_recovery_state"],
                         "COMPLETE")
        self.assertEqual(state["_test_results"]["kernel_diagnostics_gate"],
                         "BLOCKED")
        self.assertIn(("recover",), events)

    def test_dm_status_health_cannot_be_fabricated_from_missing_or_clipped_trace(self):
        logical_sectors = 65536
        healthy = ("0 " + str(logical_sectors) +
                   " swapz some_counter=1 failed=0 error=0\n")
        def record(contents):
            return {"return_code": 0, "stdout": contents, "stderr": "",
                    "timed_out": False,
                    "stdout_truncated": False, "stderr_truncated": False}
        self.assertTrue(probe._swapz_status_healthy(record(healthy), logical_sectors))
        for contents in (
                "", "0 " + str(logical_sectors) + " swapz\n",
                healthy.replace("failed=0", "failed=1"),
                healthy.replace("error=0", "error=-5"),
                healthy + healthy,
                healthy.replace("swapz", "linear"),
                healthy.replace("failed=0", "failed=0 failed=0"),
        ):
            with self.subTest(contents=contents):
                self.assertFalse(probe._swapz_status_healthy(record(contents), logical_sectors))
        self.assertFalse(probe._swapz_status_healthy({
            **record(healthy), "stdout_truncated": True}, logical_sectors))
        with mock.patch.object(probe, "_run",
            return_value=subprocess.CompletedProcess(
                [], 0, stdout=healthy + "x" * probe.MAX_STATUS_OUTPUT_CHARS,
                stderr="")):
            truncated = probe._captured_command(["dmsetup", "status", "owned"])
        self.assertTrue(truncated["stdout_truncated"])
        self.assertFalse(probe._swapz_status_healthy(
            truncated, logical_sectors))

    def test_serialized_available_lower_gate_cannot_hide_missing_counters(self):
        events, state, _ = self.simulate_physical_run(
            teardown_fabricated_lower=True)
        results = state["_test_results"]
        self.assertEqual(results["lower_io_evidence_gate"], "AVAILABLE")
        self.assertFalse(results["block_stats_after"]["available"])
        self.assertIn(("recover",), events)

    def test_incomplete_normal_teardown_never_publishes_smoke_pass(self):
        with mock.patch("builtins.print") as printed:
            events, state, _ = self.simulate_physical_run(
                teardown_not_complete=True)
        self.assertEqual(state["stage"], "RECOVERY_REQUIRED")
        self.assertEqual(state["stage_before_recovery"], "ORACLE_PASS")
        self.assertEqual(state["_test_results"]["final_recovery_state"],
                         "RECOVERY_REQUIRED")
        self.assertEqual(
            state["_test_results"]["recovery_error"],
            "partition ownership release refused: "
            "restoration_stage expected='COMPLETE' observed='ORACLE_PASS'; "
            "ownership_marker_action=not_attempted")
        self.assertIn(("recover",), events)
        self.assertIn(("save", "RECOVERY_REQUIRED"), events)
        self.assertFalse(any(
            call.args and str(call.args[0]).startswith("PHYSICAL_SMOKE=")
            for call in printed.call_args_list))

    def test_incomplete_restoration_cannot_release_partition_owner(self):
        target, _, review = self.reviewed_device_fixture()
        probe._consume_review(target, review["run_id"])
        owner_marker = (
            self.recovery_base / f"partition-{target['partuuid']}.active")
        consumed_review = (
            self.recovery_base / f"consumed-{review['run_id']}.json")
        state = {
            "run_id": review["run_id"],
            "partuuid": target["partuuid"],
            "major": target["major"],
            "minor": target["minor"],
        }
        for stage, observed in (
                ("ORACLE_PASS", "ORACLE_PASS"),
                ("/private/source/secret-" + "x" * 4096,
                 "invalid_or_unknown")):
            with self.subTest(stage=observed):
                state["stage"] = stage
                with self.assertRaises(probe.ProbeError) as rejected:
                    probe._release_partition_ownership(state)
                self.assertEqual(
                    str(rejected.exception),
                    "partition ownership release refused: "
                    "restoration_stage expected='COMPLETE' "
                    f"observed={observed!r}; "
                    "ownership_marker_action=not_attempted")
                self.assertTrue(owner_marker.is_file())
                self.assertTrue(consumed_review.is_file())

        # The stage gate runs before marker validation. Do not claim that an
        # active marker exists when damaged persisted state has already lost it.
        owner_marker.unlink()
        state["stage"] = "ORACLE_PASS"
        with self.assertRaises(probe.ProbeError) as rejected:
            probe._release_partition_ownership(state)
        self.assertEqual(
            str(rejected.exception),
            "partition ownership release refused: "
            "restoration_stage expected='COMPLETE' observed='ORACLE_PASS'; "
            "ownership_marker_action=not_attempted")
        self.assertFalse(owner_marker.exists())
        self.assertTrue(consumed_review.is_file())

    def test_read_only_plan_blocks_missing_lower_counters(self):
        target, _, _ = self.reviewed_device_fixture()
        target["parent_major_minor"] = "8:0"
        with mock.patch.object(probe, "inspect_target", return_value=target), \
                mock.patch.object(probe, "_block_stat_snapshot",
                    return_value={"available": False,
                                  "error": "lower_stat_fields expected=17 observed=0"}), \
                mock.patch.object(probe, "current_source_evidence",
                                  side_effect=AssertionError(
                                      "source evidence should not be consulted")):
            with self.assertRaisesRegex(
                    probe.ProbeError,
                    "preflight_lower_io expected=available.*lower_stat_fields"):
                probe.plan(target["device_arg"], target["device_arg"])

    def test_missing_lower_and_incomplete_kernel_evidence_block_final_gate(self):
        target = {"device": "/dev/synthetic", "major": 8, "minor": 17,
                  "size_bytes": 64 << 20, "parent_major_minor": "8:16"}
        state = {"partuuid": "deadbeef-01", "run_id": "a" * 32,
                 "stage": "COMPLETE", "swap_was_active": True,
                 "swap_size_kib": 65532, "swap_priority": -1,
                 "dm_name": "swapz-demo-physical-1234567890abcdef",
                 "dm_uuid": "SWAPZ-TEST-PHYSICAL-1234567890abcdef"}
        header = b"Z" * probe.PAGE_BYTES
        result = {"original_header_sha256": hashlib.sha256(header).hexdigest(),
                  "block_stats_before": {"available": False,
                                         "error": "counter device unavailable"}}
        with mock.patch.object(probe, "_read_block0", return_value=header), \
                mock.patch.object(probe, "_active_swap_for", return_value={
                    "kind": "partition", "size_kib": 65532,
                    "priority": -1}), \
                mock.patch.object(probe, "_block_stat_snapshot",
                                  return_value={"available": False,
                                                "error": "stat missing"}), \
                mock.patch.object(probe, "_kernel_swapz_messages",
                                  return_value={"available": True,
                                                "time_filter_applied": True,
                                                "truncated": True}), \
                mock.patch.object(probe, "_mapper_exists", return_value=False), \
                mock.patch.object(probe, "_dm_inventory_snapshot",
                                  return_value={"other_mapper_count": 0,
                                                "other_mapper_sha256": "x"}), \
                mock.patch.object(probe, "_save_results"):
            probe._final_observations(result, self.recovery_base, state, target)
        self.assertEqual(result["lower_io_evidence_gate"], "BLOCKED")
        self.assertIn("counter device unavailable",
                      result["lower_io_evidence_error"])
        self.assertEqual(result["kernel_diagnostics_gate"], "BLOCKED")
        self.assertIn("complete", result["kernel_diagnostics_error"])

    def test_final_evidence_blocker_is_sticky_across_teardown_reobservation(self):
        target = {
            "device": "/dev/synthetic", "major": 8, "minor": 17,
            "size_bytes": 64 << 20, "parent_major_minor": "8:16",
        }
        state = {
            "partuuid": "deadbeef-01", "run_id": "a" * 32,
            "stage": "COMPLETE", "swap_was_active": True,
            "swap_size_kib": 65532, "swap_priority": -1,
            "dm_name": "swapz-demo-physical-1234567890abcdef",
            "dm_uuid": "SWAPZ-TEST-PHYSICAL-1234567890abcdef",
        }
        header = b"Z" * probe.PAGE_BYTES
        values = [0] * probe.MIN_BLOCK_STAT_FIELDS
        available = {
            "available": True, "values": values,
            "device_major_minor": "8:16", "sector_bytes": 512,
        }
        unavailable = {"available": False, "error": "first stat missing",
                       "device_major_minor": "8:16"}
        truncated = {
            "available": True, "source": "journalctl",
            "time_filter_applied": True, "truncated": True,
            "matching_line_count": 0, "messages": "",
        }
        healthy = {
            "available": True, "source": "journalctl",
            "time_filter_applied": True, "truncated": False,
            "matching_line_count": 0, "messages": "",
        }
        inventory = {
            "other_mapper_count": 0,
            "other_mapper_sha256": hashlib.sha256(b"[]").hexdigest(),
        }
        result = {
            "original_header_sha256": hashlib.sha256(header).hexdigest(),
            "block_stats_before": available,
            "dm_inventory_before": inventory,
        }
        with mock.patch.object(probe, "_read_block0", return_value=header), \
                mock.patch.object(probe, "_active_swap_for", return_value={
                    "kind": "partition", "size_kib": 65532,
                    "priority": -1}), \
                mock.patch.object(
                    probe, "_block_stat_snapshot",
                    side_effect=[unavailable, available]), \
                mock.patch.object(
                    probe, "_kernel_swapz_messages",
                    side_effect=[truncated, healthy]), \
                mock.patch.object(probe, "_mapper_exists", return_value=False), \
                mock.patch.object(
                    probe, "_dm_inventory_snapshot", return_value=inventory), \
                mock.patch.object(probe.Path, "exists", return_value=False), \
                mock.patch.object(probe, "_save_results"):
            probe._final_observations(
                result, self.recovery_base, state, target)
            probe._final_observations(
                result, self.recovery_base, state, target)
        self.assertEqual(result["lower_io_evidence_gate"], "BLOCKED")
        self.assertIn("first stat missing", result["lower_io_evidence_error"])
        self.assertEqual(result["kernel_diagnostics_gate"], "BLOCKED")
        self.assertIn("complete", result["kernel_diagnostics_error"])
        self.assertIsNone(result["lower_io_delta"])
        self.assertEqual(result["block_stats_after"], unavailable)
        self.assertEqual(result["kernel_swapz_messages"], truncated)

    def test_kernel_diagnostics_rejects_failure_warning_and_unusable_trace(self):
        base = {
            "available": True, "source": "journalctl",
            "time_filter_applied": True, "truncated": False,
            "matching_line_count": 1,
        }
        self.assertIsNone(probe._kernel_diagnostics_error(
            {**base, "messages": "device-mapper: swapz alpha loaded"}))
        for changed, expected in (
                ({**base, "messages":
                  "device-mapper: swapz: terminal failure errno=-5"},
                 "no_swapz_failure_or_warning"),
                ({**base, "messages":
                  "kernel: WARNING: swapz invariant warning"},
                 "no_swapz_failure_or_warning"),
                ({**base, "truncated": True, "messages": ""},
                 "expected=complete"),
                ({**base, "time_filter_applied": False, "messages": ""},
                 "expected=time_filtered"),
                ({"available": False, "error": "journal unavailable"},
                 "expected=available"),
        ):
            with self.subTest(changed=changed):
                self.assertRegex(
                    probe._kernel_diagnostics_error(changed), expected)

    def test_campaign_quiescence_rejects_any_selected_card_active_swap(self):
        target = {
            "device": "/dev/synthetic", "major": 8, "minor": 17,
            "parent_major_minor": "8:16", "partuuid": "deadbeef-01",
            "card_identity_sha256": "a" * 64,
            "size_bytes": 64 << 20,
        }
        active = {
            "path": "/dev/disk/by-partuuid/deadbeef-01",
            "kind": "partition", "size_kib": 65532,
            "used_kib": 0, "priority": -1,
        }
        with mock.patch.object(probe, "_verify_target_identity"), \
                mock.patch.object(
                    probe, "_campaign_card_identity",
                    return_value={
                        "sha256": "a" * 64,
                        "model": "synthetic-card",
                        "transport": "usb",
                    }), \
                mock.patch.object(probe, "_holder_names", return_value=[]), \
                mock.patch.object(probe, "_mountinfo_has_device",
                                  return_value=False), \
                mock.patch.object(probe, "_active_swap_for",
                                  return_value=active):
            with self.assertRaisesRegex(
                    probe.ProbeError,
                    "campaign_active_swap expected=absent.*used_kib=0") as blocked:
                probe._require_campaign_target_quiescent(target)
            self.assertNotIn(active["path"], str(blocked.exception))

    def test_campaign_quiescence_rejects_holder_and_mount(self):
        target = {
            "device": "/dev/synthetic", "major": 8, "minor": 17,
            "parent_major_minor": "8:16", "partuuid": "deadbeef-01",
            "card_identity_sha256": "a" * 64,
            "size_bytes": 64 << 20,
        }
        card_identity = {
            "sha256": "a" * 64,
            "model": "synthetic-card",
            "transport": "usb",
        }
        cases = (
            (["dm-7"], False, "campaign_holders expected=\\[\\]"),
            ([], True, "campaign_mount expected=absent observed=8:17"),
        )
        for holders, mounted, expected in cases:
            with self.subTest(holders=holders, mounted=mounted), \
                    mock.patch.object(probe, "_verify_target_identity"), \
                    mock.patch.object(
                        probe, "_campaign_card_identity",
                        return_value=card_identity), \
                    mock.patch.object(
                        probe, "_holder_names", return_value=holders), \
                    mock.patch.object(
                        probe, "_mountinfo_has_device",
                        return_value=mounted), \
                    mock.patch.object(
                        probe, "_active_swap_for",
                        side_effect=AssertionError(
                            "holder/mount blocker must stop before swap claim")):
                with self.assertRaisesRegex(probe.ProbeError, expected) as blocked:
                    probe._require_campaign_target_quiescent(target)
                if holders:
                    self.assertIn("observed=holder_count_1", str(blocked.exception))
                    self.assertNotIn(holders[0], str(blocked.exception))

    def test_campaign_exact_partuuid_path_rejects_stale_card_identity(self):
        with self.assertRaisesRegex(
                probe.ProbeError,
                "device_partuuid_path expected='deadbeef-01' "
                "observed='cafebabe-01'"):
            probe.inspect_campaign_target(
                "/dev/disk/by-partuuid/cafebabe-01",
                "/dev/disk/by-partuuid/cafebabe-01",
                "deadbeef-01")

    def campaign_preflight_fixture(self):
        target = {
            "device": "/dev/synthetic", "major": 8, "minor": 17,
            "parent_major_minor": "8:16", "partuuid": "deadbeef-01",
            "parent_model": "synthetic-card",
            "parent_transport": "usb",
            "parent_size_bytes": 128 << 20,
            "card_identity_sha256": "c" * 64,
            "size_bytes": 64 << 20,
        }
        source_sha = "a" * 40
        evidence = {
            "head": source_sha, "source_sha": source_sha,
            "helper_sha256": "d" * 64,
            "artifact_digests": {
                key: str(index) * 64 for index, (key, _, _) in
                enumerate(probe.PHYSICAL_ARTIFACTS, start=1)},
        }
        values = [0] * probe.MIN_BLOCK_STAT_FIELDS
        lower = {
            "available": True, "values": values,
            "device_major_minor": target["parent_major_minor"],
            "sector_bytes": 512,
        }
        inventory = {
            "other_mapper_count": 0,
            "other_mapper_sha256": hashlib.sha256(b"[]").hexdigest(),
        }
        diagnostics = {
            "available": True, "source": "journalctl",
            "time_filter_applied": True, "truncated": False,
            "matching_line_count": 0, "messages": "",
        }
        return target, source_sha, evidence, lower, inventory, diagnostics

    def test_optional_serial_and_wwid_sysfs_absence_is_narrowly_tolerated(self):
        unsupported = (errno.EINVAL, errno.ENXIO, errno.EOPNOTSUPP)
        for name in ("serial", "wwid"):
            for error in unsupported:
                with self.subTest(name=name, errno=error), \
                        mock.patch.object(
                            probe.Path, "read_text",
                            side_effect=OSError(error, "unsupported sysfs id")):
                    self.assertIsNone(probe._optional_card_identity_text(
                        f"/sys/synthetic/device/{name}"))

        with mock.patch.object(
                probe.Path, "read_text",
                side_effect=OSError(errno.EIO, "sysfs read failure")):
            with self.assertRaisesRegex(
                    probe.ProbeError,
                    "card_identity_wwid expected=readable observed=errno_5"):
                probe._optional_card_identity_text(
                    "/sys/synthetic/device/wwid")

        with mock.patch.object(
                probe.Path, "read_text",
                side_effect=OSError(errno.ENXIO, "device unavailable")):
            with self.assertRaisesRegex(
                    probe.ProbeError,
                    "card_identity_model expected=readable observed=errno_6"):
                probe._optional_card_identity_text(
                    "/sys/synthetic/device/model")

    def test_campaign_card_identity_fingerprint_detects_stale_card(self):
        with tempfile.TemporaryDirectory() as directory:
            card = Path(directory) / "mmcblk0"
            (card / "device").mkdir(parents=True)
            (card / "dev").write_text("179:0\n")
            (card / "size").write_text("262144\n")
            (card / "removable").write_text("1\n")
            (card / "device/model").write_text("SD-A\n")
            (card / "device/serial").write_text("serial-a\n")
            (card / "device/wwid").write_text("wwid-a\n")
            original_resolve = probe.Path.resolve

            def resolve(path, *args, **kwargs):
                if str(path) == "/sys/dev/block/179:0":
                    return card
                return original_resolve(path, *args, **kwargs)

            lsblk = subprocess.CompletedProcess(
                [], 0, stdout="mmc\n", stderr="")
            commands = []

            def fake_run(command, **kwargs):
                del kwargs
                commands.append(tuple(command))
                return lsblk

            with mock.patch.object(probe.Path, "resolve", resolve), \
                    mock.patch.object(probe, "_run", side_effect=fake_run):
                first = probe._campaign_card_identity(
                    "/dev/synthetic", "179:0")
                self.assertEqual(first["model"], "SD-A")
                self.assertEqual(first["transport"], "mmc")
                self.assertEqual(first["parent_size_bytes"], 262144 * 512)
                self.assertTrue(first["parent_removable"])
                self.assertTrue(first["serial_present"])
                self.assertTrue(first["wwid_present"])
                (card / "removable").write_text("0\n")
                second = probe._campaign_card_identity(
                    "/dev/synthetic", "179:0")
                (card / "removable").write_text("1\n")
                (card / "device/model").write_text("SD-B\n")
                third = probe._campaign_card_identity(
                    "/dev/synthetic", "179:0")
            self.assertEqual(commands, [
                ("lsblk", "-dnro", "TRAN", "/dev/block/179:0"),
            ] * 3)
            self.assertNotEqual(first["sha256"], second["sha256"])
            self.assertNotEqual(first["sha256"], third["sha256"])

    def test_campaign_card_identity_rejects_unverifiable_removable_state(self):
        with tempfile.TemporaryDirectory() as directory:
            card = Path(directory) / "mmcblk0"
            (card / "device").mkdir(parents=True)
            (card / "dev").write_text("179:0\n")
            (card / "size").write_text("262144\n")
            (card / "removable").write_text("unknown\n")
            original_resolve = probe.Path.resolve

            def resolve(path, *args, **kwargs):
                if str(path) == "/sys/dev/block/179:0":
                    return card
                return original_resolve(path, *args, **kwargs)

            with mock.patch.object(probe.Path, "resolve", resolve):
                with self.assertRaisesRegex(
                        probe.ProbeError,
                        "card_parent_removable expected=0_or_1 "
                        "observed=invalid_format"):
                    probe._campaign_card_identity(
                        "/dev/synthetic", "179:0")

    def test_campaign_changed_removable_parent_blocks_before_quiescence(self):
        target = {
            "device": "/dev/synthetic", "major": 8, "minor": 17,
            "parent_major_minor": "8:16", "partuuid": "deadbeef-01",
            "parent_removable": True,
            "card_identity_sha256": "a" * 64,
            "size_bytes": 64 << 20,
        }
        with mock.patch.object(probe, "_verify_target_identity"), \
                mock.patch.object(
                    probe, "_campaign_card_identity",
                    return_value={
                        "sha256": "b" * 64,
                        "model": "replacement-card",
                        "transport": "usb",
                        "parent_removable": False,
                    }), \
                mock.patch.object(
                    probe, "_holder_names",
                    side_effect=AssertionError(
                        "removable-state change must block before holders")):
            with self.assertRaisesRegex(
                    probe.ProbeError,
                    "campaign_parent_removable expected=True observed=False"):
                probe._require_campaign_target_quiescent(target)

    def test_campaign_stale_card_identity_blocks_before_quiescence_claim(self):
        target = {
            "device": "/dev/synthetic", "major": 8, "minor": 17,
            "parent_major_minor": "8:16", "partuuid": "deadbeef-01",
            "card_identity_sha256": "a" * 64,
            "size_bytes": 64 << 20,
        }
        with mock.patch.object(probe, "_verify_target_identity"), \
                mock.patch.object(
                    probe, "_campaign_card_identity",
                    return_value={
                        "sha256": "b" * 64,
                        "model": "replacement-card",
                        "transport": "usb",
                    }), \
                mock.patch.object(
                    probe, "_holder_names",
                    side_effect=AssertionError(
                        "stale card must block before quiescence claim")):
            with self.assertRaisesRegex(
                    probe.ProbeError,
                    "campaign_card_identity expected='a{64}' "
                    "observed='b{64}'") as blocked:
                probe._require_campaign_target_quiescent(target)
            self.assertNotIn("replacement-card", str(blocked.exception))


    def test_campaign_alias_and_identity_errors_hide_private_paths(self):
        for alias in (
                "/dev/disk/by-partuuid/../by-partuuid/deadbeef-01",
                "/dev/disk/by-partuuid/other/deadbeef-01"):
            with self.subTest(alias=alias), self.assertRaisesRegex(
                    probe.ProbeError,
                    "campaign_device_path expected=exact_by_partuuid_alias "
                    "observed=noncanonical_alias") as blocked:
                probe.inspect_campaign_target(alias, alias, "deadbeef-01")
            self.assertNotIn(alias, str(blocked.exception))

        # Permission errors may include sysfs paths and raw identifier text.
        private = Path("/private/session/serial")
        denied = PermissionError(13, "secret-serial-contents", str(private))
        with mock.patch.object(probe.Path, "read_text", side_effect=denied):
            with self.assertRaisesRegex(
                    probe.ProbeError,
                    "card_identity_serial expected=readable observed=errno_13"
                    ) as blocked:
                probe._optional_card_identity_text(private)
        self.assertNotIn("secret-serial-contents", str(blocked.exception))
        self.assertNotIn(str(private), str(blocked.exception))

    def test_warning_rejection_does_not_echo_private_kernel_line(self):
        trace = {
            "available": True, "time_filter_applied": True,
            "truncated": False,
            "messages": "swapz WARNING: WWID=secret-wwid /private/disk",
        }
        failure = probe._kernel_diagnostics_error(trace)
        self.assertIn(
            "kernel_trace_health expected=no_swapz_failure_or_warning "
            "observed='warning'", failure)
        self.assertNotIn("secret-wwid", failure)
        self.assertNotIn("/private/disk", failure)
        unavailable = {
            "available": False,
            "error": "secret-wwid stored at /private/disk",
        }
        failure = probe._kernel_diagnostics_error(unavailable)
        self.assertEqual(
            failure, "kernel_trace expected=available observed=unavailable")
        self.assertNotIn("secret-wwid", failure)

    def test_campaign_plan_source_trace_and_lower_evidence_fail_closed(self):
        target, source_sha, evidence, lower, inventory, diagnostics = (
            self.campaign_preflight_fixture())
        cases = (
            ("source", {
                "current_source_evidence": {
                    **evidence, "head": "b" * 40},
            }, "campaign_source_sha"),
            ("truncated", {
                "kernel": {**diagnostics, "truncated": True},
            }, "campaign_kernel_diagnostics.*expected=complete"),
            ("missing-lower", {
                "lower": {"available": False, "error": "stat missing"},
            }, "campaign_lower_io_before.*stat missing"),
            ("changed-artifact", {
                "artifact_digests": {
                    **evidence["artifact_digests"],
                    "module_sha256": "f" * 64,
                },
            }, "campaign_artifacts.module_sha256 "
               "expected=qualified_sha256 observed=changed_sha256"),
        )
        for name, changes, expected in cases:
            with self.subTest(name=name):
                source_evidence = changes.get(
                    "current_source_evidence", evidence)
                kernel = changes.get("kernel", diagnostics)
                first_lower = changes.get("lower", lower)
                with mock.patch.object(
                        probe, "inspect_campaign_target",
                        return_value=target), \
                        mock.patch.object(
                            probe, "_block_stat_snapshot",
                            side_effect=[first_lower, lower]), \
                        mock.patch.object(
                            probe, "_module_mapper_preflight",
                            return_value=inventory), \
                        mock.patch.object(
                            probe, "_kernel_swapz_messages",
                            return_value=kernel), \
                        mock.patch.object(
                            probe, "current_source_evidence",
                            return_value=source_evidence), \
                        mock.patch.object(
                            probe, "_artifact_digests",
                            return_value=changes.get(
                                "artifact_digests", evidence["artifact_digests"])), \
                        mock.patch.object(
                            probe, "_require_campaign_target_quiescent"):
                    with self.assertRaisesRegex(probe.ProbeError, expected):
                        probe.campaign_plan(
                            "/dev/disk/by-partuuid/deadbeef-01",
                            "/dev/disk/by-partuuid/deadbeef-01",
                            "deadbeef-01", source_sha)

    def test_campaign_plan_rechecks_source_and_artifacts_before_ready(self):
        target, source_sha, evidence, lower, inventory, diagnostics = (
            self.campaign_preflight_fixture())
        changed_artifacts = {
            **evidence["artifact_digests"],
            "module_sha256": "f" * 64,
        }
        cases = (
            (
                "source",
                [evidence, {**evidence, "head": "b" * 40}],
                [evidence["artifact_digests"], evidence["artifact_digests"]],
                "campaign_source_sha",
            ),
            (
                "artifact",
                [evidence, evidence],
                [evidence["artifact_digests"], changed_artifacts],
                "campaign_artifacts.module_sha256 "
                "expected=qualified_sha256 observed=changed_sha256",
            ),
        )
        for name, source_samples, artifact_samples, expected in cases:
            with self.subTest(name=name), ExitStack() as stack:
                stack.enter_context(mock.patch.object(
                    probe, "inspect_campaign_target", return_value=target))
                stack.enter_context(mock.patch.object(
                    probe, "_block_stat_snapshot",
                    side_effect=[lower, lower]))
                stack.enter_context(mock.patch.object(
                    probe, "_module_mapper_preflight",
                    return_value=inventory))
                stack.enter_context(mock.patch.object(
                    probe, "_kernel_swapz_messages",
                    return_value=diagnostics))
                stack.enter_context(mock.patch.object(
                    probe, "current_source_evidence",
                    side_effect=source_samples))
                stack.enter_context(mock.patch.object(
                    probe, "_artifact_digests",
                    side_effect=artifact_samples))
                stack.enter_context(mock.patch.object(
                    probe, "_require_campaign_target_quiescent"))
                printed = stack.enter_context(mock.patch("builtins.print"))
                with self.assertRaisesRegex(probe.ProbeError, expected):
                    probe.campaign_plan(
                        "/dev/disk/by-partuuid/deadbeef-01",
                        "/dev/disk/by-partuuid/deadbeef-01",
                        "deadbeef-01", source_sha)
                self.assertFalse(any(
                    "CAMPAIGN_PREFLIGHT=READY_READ_ONLY" in str(call.args[0])
                    for call in printed.call_args_list))

    def test_campaign_plan_counter_reset_and_required_work_stay_not_run(self):
        target, source_sha, evidence, lower, inventory, diagnostics = (
            self.campaign_preflight_fixture())
        before = {**lower, "values": list(lower["values"])}
        after = {**lower, "values": list(lower["values"])}
        before["values"][0] = 2
        after["values"][0] = 1
        def campaign_patches():
            return (
                mock.patch.object(probe, "inspect_campaign_target",
                                  return_value=target),
                mock.patch.object(probe, "_module_mapper_preflight",
                                  return_value=inventory),
                mock.patch.object(probe, "_kernel_swapz_messages",
                                  return_value=diagnostics),
                mock.patch.object(probe, "current_source_evidence",
                                  return_value=evidence),
                mock.patch.object(probe, "_artifact_digests",
                                  return_value=evidence["artifact_digests"]),
                mock.patch.object(probe, "_require_campaign_target_quiescent"),
            )
        with ExitStack() as stack:
            for patch in campaign_patches():
                stack.enter_context(patch)
            stack.enter_context(mock.patch.object(
                probe, "_block_stat_snapshot",
                side_effect=[before, after]))
            with self.assertRaisesRegex(
                    probe.ProbeError,
                    "lower_read_requests reset_or_wrap expected>=2 observed=1"):
                probe.campaign_plan(
                    "/dev/disk/by-partuuid/deadbeef-01",
                    "/dev/disk/by-partuuid/deadbeef-01",
                    "deadbeef-01", source_sha)

        with ExitStack() as stack:
            for patch in campaign_patches():
                stack.enter_context(patch)
            stack.enter_context(mock.patch.object(
                probe, "_block_stat_snapshot",
                side_effect=[lower, lower]))
            printed = stack.enter_context(mock.patch("builtins.print"))
            probe.campaign_plan(
                "/dev/disk/by-partuuid/deadbeef-01",
                "/dev/disk/by-partuuid/deadbeef-01",
                "deadbeef-01", source_sha)
        output = "\n".join(
            str(call.args[0]) for call in printed.call_args_list)
        self.assertIn("CAMPAIGN_PREFLIGHT=READY_READ_ONLY", output)
        self.assertNotIn("CAMPAIGN_PREFLIGHT=PASS", output)
        self.assertNotIn("CAMPAIGN_MODULE_MAPPER_GATE=PASS", output)
        self.assertNotIn("CAMPAIGN_KERNEL_DIAGNOSTICS_GATE=PASS", output)
        self.assertNotIn("CAMPAIGN_LOWER_IO_GATE=PASS", output)
        self.assertIn("PAIRED_RAW_VS_SWAPZ=NOT_RUN", output)
        self.assertIn("HIGH_OCCUPANCY_3600S=NOT_RUN", output)
        self.assertIn("ANONYMOUS_LINUX_SWAP=NOT_RUN", output)
        self.assertIn(probe.LOWER_IO_CLAIM_BOUNDARY, output)

    def test_module_mapper_preflight_rejects_missing_module_provenance(self):
        denied = PermissionError(13, "private module inventory", "/sys/module")
        with mock.patch.object(probe.os, "scandir", side_effect=denied), \
                mock.patch.object(
                    probe, "_dm_inventory_snapshot",
                    side_effect=AssertionError(
                        "missing module provenance must stop before DM claim")):
            with self.assertRaisesRegex(
                    probe.ProbeError,
                    "module_provenance expected=readable_module_inventory "
                    "observed=unavailable_errno_13") as blocked:
                probe._module_mapper_preflight()
        self.assertNotIn("private module inventory", str(blocked.exception))
        self.assertNotIn("/sys/module", str(blocked.exception))

    def test_module_mapper_preflight_rejects_swapz_namespaced_inventory(self):
        completed = subprocess.CompletedProcess(
            [], 0,
            stdout="swapz-stale:SWAPZ-FOREIGN-0123456789abcdef\n",
            stderr="")
        with mock.patch.object(
                probe, "_module_loaded_from_sysfs", return_value=False), \
                mock.patch.object(probe, "_run", return_value=completed):
            with self.assertRaisesRegex(
                    probe.ProbeError,
                    "mapper_provenance expected=no_swapz_namespace "
                    "observed=name_namespace_collision") as blocked:
                probe._module_mapper_preflight()
            self.assertNotIn("SWAPZ-FOREIGN", str(blocked.exception))

    def test_module_and_kernel_preflight_block_before_review_or_device_write(self):
        target, evidence = self.physical_preparation_fixture()
        review = {
            "reviewer": probe.VERBAL_REVIEWER,
            "approval_mode": "verbal",
            "run_id": "0123456789abcdef0123456789abcdef",
        }
        lower_values = [0] * probe.MIN_BLOCK_STAT_FIELDS
        lower = {
            "available": True, "values": lower_values,
            "device_major_minor": target["parent_major_minor"],
            "sector_bytes": 512,
        }
        for module_error, kernel, expected in (
                (probe.ProbeError(
                    "module_provenance expected=dm_swapz_absent observed=loaded"),
                 None, "module_provenance"),
                (None, {"available": False, "error": "journal unavailable"},
                 "preflight_kernel_diagnostics.*expected=available"),
        ):
            with self.subTest(expected=expected), tempfile.TemporaryDirectory() as directory:
                module = mock.Mock(
                    side_effect=module_error,
                    return_value={
                        "other_mapper_count": 0,
                        "other_mapper_sha256": "a" * 64,
                    })
                kernel_record = kernel or {
                    "available": True, "source": "journalctl",
                    "time_filter_applied": True, "truncated": False,
                    "matching_line_count": 0, "messages": "",
                }
                with mock.patch.object(probe.os, "geteuid", return_value=0), \
                        mock.patch.object(probe, "current_source_evidence",
                                          return_value=evidence), \
                        mock.patch.object(probe, "inspect_target",
                                          return_value=target), \
                        mock.patch.object(probe, "_algorithm_runtime_base",
                                          return_value=Path(directory)), \
                        mock.patch.object(probe, "_artifact_digests",
                                          return_value=evidence["artifact_digests"]), \
                        mock.patch.object(probe, "validate_review",
                                          return_value=review), \
                        mock.patch.object(probe, "_check_review_unconsumed"), \
                        mock.patch.object(probe.shutil, "which",
                                          return_value="/usr/bin/mock"), \
                        mock.patch.object(probe, "_module_mapper_preflight",
                                          module), \
                        mock.patch.object(probe, "_kernel_swapz_messages",
                                          return_value=kernel_record), \
                        mock.patch.object(probe, "_block_stat_snapshot",
                                          return_value=lower), \
                        mock.patch.object(probe, "_burn_review") as burn, \
                        mock.patch.object(probe, "_write_block0") as write:
                    with self.assertRaisesRegex(probe.ProbeError, expected):
                        probe.run_probe(
                            target["device_arg"], target["device_arg"],
                            Path(directory) / f"swapz-physical-{review['run_id']}",
                            "/reviewed/review.json")
                burn.assert_not_called()
                write.assert_not_called()

    def test_source_sha_mismatch_never_grants_review(self):
        target, evidence, review = self.reviewed_device_fixture()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "review.json"
            review["source_sha"] = "f" * 40
            path.write_text(json.dumps(review))
            with self.assertRaisesRegex(
                    probe.ProbeError, "source, helper and device"):
                probe.validate_review(path, evidence, target)


    def test_paired_block_sampler_is_observational_and_bounded(self):
        target = {"major": 8, "minor": 4, "parent_major_minor": "8:0",
                  "root_same_physical_parent": False}
        stat_line = "1 0 2 3 4 0 5 6 7 8 9 0 0 0 0 0 0"
        with mock.patch.object(probe.Path, "read_text", return_value=stat_line):
            with mock.patch.object(probe.time, "monotonic_ns",
                                   side_effect=[1_000_000_000, 1_100_000_000,
                                                1_300_000_000, 1_500_000_000]):
                monitor = probe._PairedBlockIoSampler(target)
                monitor.sample()
                monitor.sample()
                monitor.sample()
                report = monitor.report()
        self.assertEqual(set(report["devices"]),
                         {"swap_partition", "parent_disk"})
        self.assertEqual(len(report["samples"]), 3)
        self.assertEqual(report["samples"][0]["devices"]
                         ["swap_partition"]["write_requests"], 4)
        self.assertEqual(report["metric_kind"],
                         "aggregate_sysfs_not_per_request_latency")


    def test_independent_sampler_records_while_workload_guard_is_blocked(self):
        # Simulate a guard unable to return for multiple sample periods.
        # The monitoring thread must continue independently of the guard.
        target = {"major": 8, "minor": 4, "parent_major_minor": "8:0",
                  "root_same_physical_parent": False}
        stat_line = "1 0 2 3 4 0 5 6 7 8 9 0 0 0 0 0 0"
        with mock.patch.object(probe.Path, "read_text",
                               return_value=stat_line):
            monitor = probe._PairedBlockIoSampler(target)
            with monitor:
                # The workload's main thread does not invoke sample().
                time.sleep(0.80)
            report = monitor.report()
        self.assertEqual(report["sampling_mode"], "independent_thread")
        self.assertTrue(report["sampler_thread_stopped"])
        self.assertFalse(report["sampler_failed"])
        self.assertGreaterEqual(len(report["samples"]), 4)
        self.assertIsNotNone(
            report["samples"][-2]["devices"]["swap_partition"])
        self.assertFalse(monitor._sampler_thread.is_alive())

    def test_independent_sampler_stops_after_workload_failure(self):
        target = {"major": 8, "minor": 4, "parent_major_minor": "8:0",
                  "root_same_physical_parent": False}
        stat_line = "1 0 2 3 4 0 5 6 7 8 9 0 0 0 0 0 0"
        with mock.patch.object(probe.Path, "read_text",
                               return_value=stat_line):
            monitor = probe._PairedBlockIoSampler(target)
            with self.assertRaisesRegex(
                    probe.ProbeError, "synthetic workload refusal"):
                with monitor:
                    raise probe.ProbeError("synthetic workload refusal")
            report = monitor.report()
        self.assertTrue(report["sampler_thread_stopped"])
        self.assertFalse(monitor._sampler_thread.is_alive())

    def test_independent_sampler_cannot_be_reused_after_shutdown(self):
        target = {"major": 8, "minor": 4, "parent_major_minor": "8:0",
                  "root_same_physical_parent": False}
        stat_line = "1 0 2 3 4 0 5 6 7 8 9 0 0 0 0 0 0"
        with mock.patch.object(probe.Path, "read_text",
                               return_value=stat_line):
            monitor = probe._PairedBlockIoSampler(target)
            with monitor:
                pass
            with self.assertRaisesRegex(
                    probe.ProbeError, "cannot be reused"):
                with monitor:
                    pass

    def test_independent_sampler_startup_signal_joins_worker(self):
        target = {"major": 8, "minor": 4, "parent_major_minor": "8:0",
                  "root_same_physical_parent": False}
        stat_line = "1 0 2 3 4 0 5 6 7 8 9 0 0 0 0 0 0"
        with mock.patch.object(probe.Path, "read_text",
                               return_value=stat_line), \
                mock.patch.object(probe.threading, "Thread") as thread:
            worker = thread.return_value
            worker.start.side_effect = KeyboardInterrupt()
            worker.is_alive.side_effect = [True, False]
            sampler = probe._PairedBlockIoSampler(target)
            with self.assertRaises(KeyboardInterrupt):
                sampler.__enter__()
            worker.join.assert_called_once_with(timeout=2.0)
            self.assertTrue(sampler._sampler_stopped)

    def test_unjoined_sampler_cannot_report_clean_shutdown(self):
        target = {"major": 8, "minor": 4, "parent_major_minor": "8:0",
                  "root_same_physical_parent": False}
        stat_line = "1 0 2 3 4 0 5 6 7 8 9 0 0 0 0 0 0"
        with mock.patch.object(probe.Path, "read_text",
                               return_value=stat_line), \
                mock.patch.object(probe.threading, "Thread") as thread:
            worker = thread.return_value
            worker.is_alive.return_value = True
            sampler = probe._PairedBlockIoSampler(target)
            with self.assertRaisesRegex(
                    probe.ProbeError, "did not terminate before recovery"):
                with sampler:
                    pass
            report = sampler.report()
            worker.join.assert_called_once_with(timeout=2.0)
        self.assertFalse(report["sampler_thread_stopped"])
        self.assertEqual(report["samples"], [])

    def test_independent_sampler_worker_failure_is_fail_closed(self):
        target = {"major": 8, "minor": 4, "parent_major_minor": "8:0",
                  "root_same_physical_parent": False}
        stat_line = "1 0 2 3 4 0 5 6 7 8 9 0 0 0 0 0 0"
        # Two entry sysfs samples succeed; an unexpected worker exception
        # cannot mark an otherwise successful comparison as PASS.
        with mock.patch.object(probe.Path, "read_text",
                               side_effect=[stat_line, stat_line,
                                            RuntimeError("internal read")]):
            monitor = probe._PairedBlockIoSampler(target)
            with self.assertRaisesRegex(
                    probe.ProbeError, "stopped on read failure"):
                with monitor:
                    time.sleep(0.35)
            report = monitor.report()
        self.assertTrue(report["sampler_thread_stopped"])
        self.assertTrue(report["sampler_failed"])

    def test_paired_sampler_retains_tail_after_long_raw_fill(self):
        # A 95-second fill previously consumed the first 256 observations
        # and lost the actual stall. Preserve the most recent 64 seconds.
        target = {"major": 8, "minor": 4, "parent_major_minor": "8:0",
                  "root_same_physical_parent": False}
        first_ns = 1_000_000_000
        interval_ns = 300_000_000
        total = 261  # 260 observations plus the final forced report
        timestamps = [first_ns + i * interval_ns for i in range(total)]
        stat_line = "1 0 2 3 4 0 5 6 7 8 9 0 0 0 0 0 0"
        with mock.patch.object(probe.Path, "read_text",
                               return_value=stat_line), \
                mock.patch.object(probe.time, "monotonic_ns",
                                  side_effect=timestamps):
            sampler = probe._PairedBlockIoSampler(target)
            for _ in range(total - 1):
                sampler.sample()
            report = sampler.report()
        self.assertEqual(len(report["samples"]), 256)
        self.assertEqual(report["samples_dropped"], 5)
        self.assertEqual(report["samples"][0]["monotonic_ns"], timestamps[5])
        self.assertEqual(report["samples"][-1]["monotonic_ns"], timestamps[-1])
        self.assertLess(report["samples"][0]["monotonic_ns"],
                        report["samples"][-1]["monotonic_ns"])

    def test_paired_raw_phase_reuses_oracle_without_switching_swap(self):
        raw = SimpleNamespace(
            device=(8, 4), type="partition", used_kib=0,
            priority=-1, size_kib=16 * 1024 * 1024)
        policy = {"workload_mib": 384, "resident_mib": 128,
                  "swap_limit_mib": 384, "timeout_seconds": 240}
        workload = SimpleNamespace(
            Blocked=ValueError, QualificationFailure=RuntimeError,
            read_swap_rows=mock.Mock(return_value=[raw]),
            _row_for_device=lambda rows, device: raw,
            require_expected_swap_priority=mock.Mock(),
            _swap_identity=lambda rows, excluded: set(),
            pin_real_swap_oracle=mock.Mock(return_value=(
                Path("/private/oracle.py"), "a" * 64)),
            _run_workload=mock.Mock(return_value={
                "slot_reuse_proven": True, "reuse_rounds": 2}))
        state = {"source_sha": "a" * 40, "run_id": "1" * 32}
        target = {"major": 8, "minor": 4, "swap_was_active": True,
                  "swap_used_kib": 0, "swap_priority": -1,
                  "device": "/dev/sda4", "header": b"known"}
        monitor = SimpleNamespace(sample=mock.Mock())
        with tempfile.TemporaryDirectory() as directory, ExitStack() as stack:
            stack.enter_context(mock.patch.object(
                probe, "_algorithm_real_swap_workload",
                return_value=(workload, policy)))
            stack.enter_context(mock.patch.object(
                probe, "_git_result", return_value=subprocess.CompletedProcess(
                    [], 0, stdout="source")))
            identity = stack.enter_context(mock.patch.object(
                probe, "_verify_target_identity"))
            stack.enter_context(mock.patch.object(
                probe, "block_identity", return_value=(8, 4)))
            header = stack.enter_context(mock.patch.object(
                probe, "_read_block0", return_value=b"known"))
            commands = stack.enter_context(mock.patch.object(probe, "_run"))
            output = probe._run_algorithm_raw_swap_comparison(
                state, target, Path(directory), monitor)
            self.assertEqual(identity.call_count, 2)
            self.assertEqual(header.call_count, 2)
        self.assertEqual(output["mode"], "raw_linux_swap")
        self.assertTrue(output["workload"]["slot_reuse_proven"])
        self.assertTrue(workload._run_workload.call_args.kwargs["raw_linux_swap"])
        self.assertTrue(workload._run_workload.call_args.kwargs[
                        "development_progress_aware_psi"])
        self.assertIn("raw-compare",
                      str(workload.pin_real_swap_oracle.call_args.args[1]))
        commands.assert_not_called()
        # The development bound never leaks into, or from, the frozen policy.
        self.assertEqual(workload._run_workload.call_args.args[6],
                         probe.DEVELOPMENT_ORACLE_TIMEOUT_SECONDS)
        frozen = json.loads(
            (Path(__file__).resolve().parents[3] /
             "docs/production-acceptance.json").read_text())
        self.assertEqual(frozen["primary_real_swap"]["timeout_seconds"], 240)


    def test_paired_raw_guard_samples_cheap_identity_without_subprocess_churn(self):
        raw = SimpleNamespace(
            device=(8, 4), type="partition", used_kib=0,
            priority=-1, size_kib=16 * 1024 * 1024)
        policy = {"workload_mib": 384, "resident_mib": 128,
                  "swap_limit_mib": 384, "timeout_seconds": 240}
        def run_workload(*_args, telemetry_check, **_kwargs):
            for _ in range(4):
                telemetry_check()
            return {"slot_reuse_proven": True, "reuse_rounds": 2}
        workload = SimpleNamespace(
            Blocked=ValueError, QualificationFailure=RuntimeError,
            read_swap_rows=mock.Mock(return_value=[raw]),
            _row_for_device=lambda rows, device: raw,
            require_expected_swap_priority=mock.Mock(),
            _swap_identity=lambda rows, excluded: set(),
            pin_real_swap_oracle=mock.Mock(return_value=(
                Path("/private/oracle.py"), "a" * 64)),
            _run_workload=mock.Mock(side_effect=run_workload))
        state = {"source_sha": "a" * 40, "run_id": "1" * 32}
        target = {"major": 8, "minor": 4, "swap_was_active": True,
                  "swap_used_kib": 0, "swap_priority": -1,
                  "device": "/dev/sda4", "header": b"known"}
        with tempfile.TemporaryDirectory() as directory, ExitStack() as stack:
            stack.enter_context(mock.patch.object(
                probe, "_algorithm_real_swap_workload",
                return_value=(workload, policy)))
            stack.enter_context(mock.patch.object(
                probe, "_git_result", return_value=subprocess.CompletedProcess(
                    [], 0, stdout="source")))
            stack.enter_context(mock.patch.object(
                probe.time, "monotonic_ns", side_effect=[
                    1_000_000_000, 1_100_000_000, 1_150_000_000,
                    2_400_000_000, 2_600_000_000, 2_700_000_000]))
            full_identity = stack.enter_context(mock.patch.object(
                probe, "_verify_target_identity"))
            cheap_identity = stack.enter_context(mock.patch.object(
                probe, "block_identity", return_value=(8, 4)))
            header = stack.enter_context(mock.patch.object(
                probe, "_read_block0", return_value=b"known"))
            stack.enter_context(mock.patch.object(probe, "_run"))
            result = probe._run_algorithm_raw_swap_comparison(
                state, target, Path(directory), mock.Mock())
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(cheap_identity.call_count, 6)
        self.assertEqual(full_identity.call_count, 3)
        self.assertEqual(header.call_count, 3)
        self.assertEqual(workload.read_swap_rows.call_count, 7)

    def test_paired_raw_pressure_failure_preserves_numeric_diagnostic(self):
        raw = SimpleNamespace(
            device=(8, 4), type="partition", used_kib=0,
            priority=-1, size_kib=16 * 1024 * 1024)
        policy = {"workload_mib": 384, "resident_mib": 128,
                  "swap_limit_mib": 384, "timeout_seconds": 240}
        refusal = RuntimeError(
            "sustained cgroup memory PSI full exceeded safe stop threshold")
        refusal.pressure_observation = {
            "window_usec": 5_000_000, "stalled_usec": 4_900_000,
            "limit_usec": 4_250_000, "workload_phase": "fill",
            "raw_swap_used_kib": 262_144,
            "raw_cgroup_swap_bytes": 262_144 * 1024,
            "raw_pswpout_delta": 0, "lower_write_sectors_delta": 0,
            "raw_swap_baseline_used_kib": 160,
            "raw_swap_used_after_kib": 262148,
            "raw_attribution_gap_bytes": 4096,
            "raw_recent_progress_window_usec": 3_500_000,
            "raw_recent_pswpout_delta": 0,
            "raw_recent_lower_write_sectors_delta": 0,
            "progress_sample_age_usec": 900_000,
            "private_path": "/private/do-not-print"}
        workload = SimpleNamespace(
            Blocked=ValueError, QualificationFailure=RuntimeError,
            read_swap_rows=mock.Mock(return_value=[raw]),
            _row_for_device=lambda rows, device: raw,
            require_expected_swap_priority=mock.Mock(),
            _swap_identity=lambda rows, excluded: set(),
            pin_real_swap_oracle=mock.Mock(return_value=(
                Path("/private/oracle.py"), "a" * 64)),
            _run_workload=mock.Mock(side_effect=refusal))
        state = {"source_sha": "a" * 40, "run_id": "1" * 32}
        target = {"major": 8, "minor": 4, "swap_was_active": True,
                  "swap_used_kib": 0, "swap_priority": -1,
                  "device": "/dev/sda4", "header": b"known"}
        stderr = io.StringIO()
        with tempfile.TemporaryDirectory() as directory, ExitStack() as stack:
            stack.enter_context(mock.patch.object(
                probe, "_algorithm_real_swap_workload",
                return_value=(workload, policy)))
            stack.enter_context(mock.patch.object(
                probe, "_git_result", return_value=subprocess.CompletedProcess(
                    [], 0, stdout="source")))
            stack.enter_context(mock.patch.object(
                probe, "block_identity", return_value=(8, 4)))
            stack.enter_context(mock.patch.object(
                probe, "_verify_target_identity"))
            stack.enter_context(mock.patch.object(
                probe, "_read_block0", return_value=b"known"))
            stack.enter_context(mock.patch.object(probe.sys, "stderr", stderr))
            with self.assertRaisesRegex(
                    probe.ProbeError, "bounded ordinary Linux swap comparison failed"
            ) as rejected:
                probe._run_algorithm_raw_swap_comparison(
                    state, target, Path(directory), mock.Mock())
        marker_lines = [line for line in stderr.getvalue().splitlines()
                        if line.startswith("PHYSICAL_ALGORITHM_DEBUG=")]
        self.assertEqual(len(marker_lines), 1)
        diagnostic = rejected.exception.workload_diagnostic
        self.assertEqual(diagnostic["phase"], "raw_linux_swap_workload")
        self.assertEqual(diagnostic["reason"], "memory_pressure")
        self.assertEqual(diagnostic["pressure"]["raw_pswpout_delta"], 0)
        self.assertEqual(diagnostic["pressure"]["progress_sample_age_usec"], 900_000)
        self.assertEqual(diagnostic["pressure"]["raw_swap_used_kib"], 262_144)
        self.assertEqual(diagnostic["pressure"]["raw_attribution_gap_bytes"], 4096)
        self.assertEqual(diagnostic["pressure"]["raw_recent_pswpout_delta"], 0)
        self.assertNotIn("do-not-print", stderr.getvalue())

    def test_paired_raw_phase_rejects_competing_equal_priority_swapfile(self):
        raw = SimpleNamespace(device=(8, 4), type="partition",
                              used_kib=0, priority=-1)
        foreign = SimpleNamespace(device=None, type="file", priority=-1)
        workload = SimpleNamespace(
            Blocked=ValueError, QualificationFailure=RuntimeError,
            read_swap_rows=mock.Mock(return_value=[raw, foreign]),
            _row_for_device=lambda rows, device: raw,
            require_expected_swap_priority=mock.Mock(
                side_effect=ValueError("equal priority")))
        target = {"major": 8, "minor": 4, "swap_was_active": True}
        with mock.patch.object(probe, "_algorithm_real_swap_workload",
                               return_value=(workload, {})):
            with self.assertRaisesRegex(
                    probe.ProbeError, "attribution cannot be proven"):
                probe._run_algorithm_raw_swap_comparison(
                    {"source_sha": "a" * 40}, target, Path("/private"),
                    mock.Mock())
        workload.require_expected_swap_priority.assert_called_once()

    def test_paired_raw_phase_requires_development_only_scope(self):
        with self.assertRaisesRegex(
                probe.ProbeError, "paired comparison requires development"):
            probe.run_probe("/dev/none", "/dev/none", None, None,
                            compare_raw=True)



    def test_exact_attribution_probe_first_error_and_strict_numbers(self):
        first = RuntimeError(
            "exact mapper usage and dedicated-cgroup swap charge differ; "
            "traffic attribution or mapper ownership is ambiguous")
        first.attribution_observation = {
            "round_index": 1, "classification": "sign_changed",
            "expected_baseline_used_kib": 12,
            "initial_cgroup_swap_bytes": 4096, "initial_mapper_used_kib": 20,
            "cgroup_swap_bytes": 8192, "mapper_used_kib": 16,
            "mapper_used_delta_kib": 4, "gap_bytes": -4096,
            "recheck_samples": 4, "recheck_elapsed_usec": 200_000,
            "private_path": "/root/SECRET"}
        wrapped = RuntimeError(
            str(first) + "; cleanup also failed: /root/SECRET")
        wrapped.__cause__ = first

        def emit():
            output = io.StringIO()
            with mock.patch.object(probe.sys, "stderr", output):
                result = probe._emit_algorithm_workload_failure(wrapped)
            self.assertNotIn("SECRET", output.getvalue())
            return result

        valid = emit()
        self.assertEqual(valid["reason"], "swap_attribution")
        self.assertIsNone(valid["original_errno"])
        self.assertEqual(valid["attribution"]["classification"], "sign_changed")
        self.assertNotIn("private_path", valid["attribution"])
        for mutation in (
                {"classification": "mapper_excess"},
                {"mapper_used_delta_kib": 5},
                {"gap_bytes": -4095},
                {"recheck_samples": True}, {"recheck_samples": -1},
                {"recheck_samples": 257},
                {"recheck_elapsed_usec": 30_000_001},
                {"initial_cgroup_swap_bytes": True},
                {"initial_mapper_used_kib": 1 << 64},
                {"round_index": False},
                {"expected_baseline_used_kib": -1},
                {"mapper_used_kib": 8},
                {"cgroup_swap_bytes": "/root/SECRET"}):
            with self.subTest(mutation=mutation):
                saved = first.attribution_observation
                try:
                    first.attribution_observation = {**saved, **mutation}
                    record = emit()
                    self.assertEqual(record["reason"], "swap_attribution")
                    self.assertNotIn("attribution", record)
                finally:
                    first.attribution_observation = saved

    def test_no_recheck_attribution_is_not_clean_or_release(self):
        first = RuntimeError(
            "exact mapper usage and dedicated-cgroup swap charge differ; "
            "traffic attribution or mapper ownership is ambiguous")
        first.attribution_observation = {
            "round_index": 2, "expected_baseline_used_kib": 12,
            "initial_cgroup_swap_bytes": 4096, "initial_mapper_used_kib": 20,
            "cgroup_swap_bytes": 4096, "mapper_used_kib": 20,
            "mapper_used_delta_kib": 8, "gap_bytes": 4096,
            "recheck_samples": 0, "recheck_elapsed_usec": 0}
        output = io.StringIO()
        with mock.patch.object(probe.sys, "stderr", output):
            record = probe._emit_algorithm_workload_failure(first)
        self.assertEqual(record["attribution"]["classification"],
                         "no_recheck_sample")
        self.assertNotIn("PASS", output.getvalue())
        self.assertNotIn("release", record)




if __name__ == "__main__":
    unittest.main()
