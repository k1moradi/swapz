#!/usr/bin/env python3
"""Rootless reporting regressions; reuse the existing systemd runtime-health fixture.

Execute directly after the standard systemd/package test. No physical operations.
"""

from __future__ import annotations

import runpy
import unittest
from pathlib import Path


SYSTEMD_TEST = Path(__file__).with_name("swapz-primary-systemd-test.py")
fixture_module = runpy.run_path(str(SYSTEMD_TEST), run_name="runtime_health_fixture")
RuntimeHealthFixture = fixture_module["RuntimeHealthTests"]


class RuntimeHealthDiagnosticTests(unittest.TestCase):
    def setUp(self) -> None:
        # Reuse the currently maintained rootless mocks without changing their owner.
        self.fixture = RuntimeHealthFixture("test_healthy_snapshot_reports_capacity_and_identity")
        self.fixture.setUp()

    def tearDown(self) -> None:
        self.fixture.tearDown()

    def assert_identity_redacted(self, result) -> None:
        partuuid = fixture_module["PARTUUID"]
        active_run_id = fixture_module["ACTIVE_RUN_ID"]
        for line in result.stderr.splitlines():
            if line.startswith("SWAPZ_RUNTIME_OBSERVER"):
                self.assertNotIn(partuuid, line)
                self.assertNotIn(active_run_id, line)
            if (line.startswith("SWAPZ_RUNTIME_HEALTH=") and
                    "SWAPZ_RUNTIME_HEALTH=HEALTHY" not in line):
                self.assertIn(
                    "partuuid=redacted backing=redacted mapper_uuid=redacted",
                    line,
                )
                self.assertNotIn(partuuid, line)
                self.assertNotIn(active_run_id, line)
                self.assertNotIn("backing=8:1", line)

    def assert_diagnostic(
        self, result, expected_status: int, health: str, reason: str, phase: str,
        check: str, next_action: str,
    ) -> None:
        self.assertEqual(result.returncode, expected_status, result.stderr)
        self.assertIn(f"SWAPZ_RUNTIME_HEALTH={health}", result.stderr)
        self.assertIn(reason, result.stderr)
        self.assertIn(f"phase={phase} expected=", result.stderr)
        self.assertIn(f"check={check} retained_state=unchanged", result.stderr)
        self.assertIn(f"next={next_action}", result.stderr)
        self.assert_identity_redacted(result)
        self.assertNotIn(str(self.fixture.recovery), result.stderr)
        self.assertNotIn(str(self.fixture.etc), result.stderr)
        self.assertNotIn("dmsetup remove", result.stderr)
        self.assertNotIn("swapoff", result.stderr)

    def test_success_has_no_new_failure_report(self) -> None:
        result = self.fixture.run_helper("once")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("SWAPZ_RUNTIME_HEALTH=HEALTHY", result.stderr)
        self.assertNotIn("SWAPZ_RUNTIME_OBSERVER", result.stderr)

    def test_missing_selected_device_has_presence_and_inspection_proof(self) -> None:
        partuuid = fixture_module["PARTUUID"]
        (self.fixture.dev / "disk" / "by-partuuid" / partuuid).unlink()
        result = self.fixture.run_helper("once")
        self.assert_diagnostic(result, 1, "FAIL", "backing_device_unavailable",
                               "selected_backing", "selected_device_presence",
                               "inspect_selected_partition_read_only")

    def test_incomplete_recovery_record_preserves_evidence(self) -> None:
        partuuid = fixture_module["PARTUUID"]
        (self.fixture.recovery / f"partition-{partuuid}.active").unlink()
        result = self.fixture.run_helper("once")
        self.assert_diagnostic(result, 1, "FAIL", "active_transaction_identity_invalid",
                               "active_transaction", "active_owner_claim",
                               "inspect_recovery_evidence_read_only")

    def test_missing_mapper_has_no_removal_advice(self) -> None:
        (self.fixture.dev / "mapper" / "swapz-primary").unlink()
        result = self.fixture.run_helper("once")
        self.assert_diagnostic(result, 1, "FAIL", "mapper_missing",
                               "mapper_presence", "mapper_device_presence",
                               "inspect_dmsetup_info_read_only")

    def test_stale_mapper_dm_name_has_identity_proof(self) -> None:
        (self.fixture.sys / "dev" / "block" / "253:0" / "dm" / "name").write_text(
            "stale-other-mapper\n", encoding="ascii"
        )
        result = self.fixture.run_helper("once")
        self.assert_diagnostic(result, 1, "FAIL", "mapper_device_identity_invalid",
                               "mapper_device_identity", "mapper_dm_name",
                               "inspect_dmsetup_info_read_only")

    def test_failed_unit_reports_originating_state(self) -> None:
        env = self.fixture.env.copy()
        env["MOCK_SYSTEMD_ACTIVE_STATE"] = "failed"
        result = self.fixture.run_helper("once", env)
        self.assert_diagnostic(result, 1, "FAIL", "mapper_service_not_active",
                               "mapper_service_state", "mapper_active_state",
                               "inspect_systemctl_show_read_only")
        self.assertIn("command=systemctl_show command_status=0", result.stderr)
        self.assertIn("service_state=observed", result.stderr)

    def test_failed_service_result_is_attributed(self) -> None:
        systemctl_mock = self.fixture.bin / "systemctl"
        original_mock = systemctl_mock.read_text(encoding="utf-8")
        self.assertIn("Result) echo success ;;", original_mock)
        systemctl_mock.write_text(
            original_mock.replace("Result) echo success ;;", "Result) echo failed ;;"),
            encoding="utf-8",
        )
        result = self.fixture.run_helper("once")
        self.assert_diagnostic(result, 1, "FAIL", "mapper_service_failed",
                               "mapper_service_result", "mapper_result",
                               "inspect_systemctl_show_read_only")
        self.assertIn("phase=passive_swap_unit_result expected=", result.stderr)

    def test_ambiguous_inventory_remains_degraded(self) -> None:
        existing = (self.fixture.proc / "swaps").read_text(encoding="ascii")
        (self.fixture.proc / "swaps").write_text(
            existing + "/dev/dm-7 partition 10000 500 -1\n", encoding="ascii"
        )
        result = self.fixture.run_helper("once")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("SWAPZ_RUNTIME_HEALTH=DEGRADED", result.stderr)
        self.assertIn("swap_block_identity_unavailable", result.stderr)
        self.assertIn("phase=swap_inventory expected=", result.stderr)
        self.assertIn("retained_state=unchanged", result.stderr)
        self.assert_identity_redacted(result)

    def test_incomplete_status_is_degraded_not_failed(self) -> None:
        env = self.fixture.env.copy()
        env["MOCK_DM_STATUS_UNAVAILABLE"] = "1"
        result = self.fixture.run_helper("once", env)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("SWAPZ_RUNTIME_HEALTH=DEGRADED", result.stderr)
        self.assertIn("mapper_status_unavailable", result.stderr)
        self.assertIn("phase=mapper_status expected=", result.stderr)
        self.assertIn("retained_state=unchanged", result.stderr)
        self.assert_identity_redacted(result)

    def test_kernel_warning_remains_warn(self) -> None:
        env = self.fixture.env.copy()
        env["MOCK_JOURNAL"] = "DM-SWAPZ: lower I/O error\n"
        result = self.fixture.run_helper("once", env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("SWAPZ_RUNTIME_HEALTH=WARN", result.stderr)
        self.assertIn("phase=kernel_log", result.stderr)
        self.assertIn("retained_state=unchanged", result.stderr)
        self.assert_identity_redacted(result)

    def test_errors_of_an_older_target_are_not_this_target(self) -> None:
        env = self.fixture.env.copy()
        env["MOCK_MAPPER_STARTED_US"] = "5000000000"
        old = "[ 4100.000001] kernel: device-mapper: swapz: terminal failure op=write\n"
        near = "[ 4950.000001] kernel: device-mapper: swapz: terminal failure op=write\n"
        new = "[ 5001.000001] kernel: device-mapper: swapz: terminal failure op=write\n"
        other = "[ 5002.000001] kernel: usb 1-1: reset\n"
        undated = "kernel: device-mapper: swapz: terminal failure op=write\n"
        for name, journal, started_exit, state in (
                ("only older", old + other, "0", "HEALTHY"),
                ("newer after older", old + new, "0", "WARN"),
                ("within the clock drift", near, "0", "WARN"),
                ("no timestamp", undated, "0", "WARN"),
                ("start time unknown", old, "1", "WARN")):
            with self.subTest(name):
                env["MOCK_JOURNAL"] = journal
                env["MOCK_MAPPER_STARTED_EXIT"] = started_exit
                result = self.fixture.run_helper("once", env)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(f"SWAPZ_RUNTIME_HEALTH={state} ", result.stderr)
        env["MOCK_MAPPER_STARTED_US"] = "never"
        env["MOCK_MAPPER_STARTED_EXIT"] = "0"
        env["MOCK_JOURNAL"] = old
        self.assertIn("SWAPZ_RUNTIME_HEALTH=WARN ",
                      self.fixture.run_helper("once", env).stderr)

    def slow_lsblk(self, pattern: str) -> dict[str, str]:
        lsblk = self.fixture.bin / "lsblk"
        original = lsblk.read_text(encoding="utf-8")
        head = "path=$4\n"
        self.assertIn(head, original)
        lsblk.write_text(original.replace(
            head, head + f'case "$path" in {pattern}) exec sleep 5 ;; esac\n'), encoding="utf-8")
        env = self.fixture.env.copy()
        env["SWAPZ_PRIMARY_TEST_COMMAND_TIMEOUT_SECONDS"] = "1"
        return env

    def assert_only_unobserved(self, env: dict[str, str], *reasons: str) -> None:
        result = self.fixture.run_helper("once", env, timeout=30)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("SWAPZ_RUNTIME_HEALTH=DEGRADED failures=none ", result.stderr)
        for reason in reasons:
            self.assertIn(reason, result.stderr)
        self.assert_identity_redacted(result)

    def test_slow_partition_probe_is_not_another_partition(self) -> None:
        env = self.slow_lsblk("*/disk/by-partuuid/*")
        self.assert_only_unobserved(env, "selected_target_identity_unavailable",
                                    "command=manager_target_identity command_status=124 ")

    def test_slow_manager_is_not_a_missing_target(self) -> None:
        manager = self.fixture.sbin / "swapzctl"
        manager.write_text("#!/bin/sh\nexec sleep 5\n", encoding="utf-8")
        env = self.fixture.env.copy()
        env["SWAPZ_PRIMARY_TEST_COMMAND_TIMEOUT_SECONDS"] = "1"
        self.assert_only_unobserved(env, "selected_target_identity_unavailable")

    def test_slow_mapper_probe_is_not_a_foreign_mapper(self) -> None:
        # /proc/swaps names the kernel device, so the row needs the same probe.
        (self.fixture.proc / "swaps").write_text(
            "Filename Type Size Used Priority\n"
            "/dev/dm-0 partition 108320764 1024 -1\n", encoding="ascii")
        lsblk = self.fixture.bin / "lsblk"
        text = lsblk.read_text(encoding="utf-8")
        row = '*/mapper/swapz-primary) ['
        self.assertIn(row, text)
        lsblk.write_text(text.replace(row, "/dev/dm-0|" + row), encoding="utf-8")
        self.assertEqual(self.fixture.run_helper("once").returncode, 0)
        original = lsblk.read_text(encoding="utf-8")
        for pattern in ("*/mapper/swapz-primary", "/dev/dm-0", "*"):
            with self.subTest(pattern):
                lsblk.write_text(original, encoding="utf-8")
                self.assert_only_unobserved(self.slow_lsblk(pattern),
                                            "swap_block_identity_unavailable")

    def test_slow_resume_probe_is_not_a_conflict_but_blocks_hibernation(self) -> None:
        (self.fixture.proc / "cmdline").write_text(
            "quiet resume=UUID=target\n", encoding="ascii")
        blkid = self.fixture.bin / "blkid"
        blkid.write_text("#!/bin/sh\nexec sleep 5\n", encoding="utf-8")
        env = self.fixture.env.copy()
        env["SWAPZ_PRIMARY_TEST_COMMAND_TIMEOUT_SECONDS"] = "1"
        self.assert_only_unobserved(env, "hibernation_resume_configuration_unavailable")
        refused = self.fixture.run_helper("hibernate-guard", env, timeout=30)
        self.assertEqual(refused.returncode, 1, refused.stderr)
        blkid.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        definite = self.fixture.run_helper("once", env, timeout=30)
        self.assertEqual(definite.returncode, 1, definite.stderr)
        self.assertIn("hibernation_resume_configuration_conflict", definite.stderr)

    def test_invalid_mapper_table_contract_is_attributed(self) -> None:
        dmsetup_mock = self.fixture.bin / "dmsetup"
        original_mock = dmsetup_mock.read_text(encoding="utf-8")
        valid_table = "0 216641536 swapz 8:1 0 64 0 2 0 1 0 0"
        self.assertIn(valid_table, original_mock)
        dmsetup_mock.write_text(
            original_mock.replace(valid_table, valid_table[:-1] + "1"),
            encoding="utf-8",
        )
        result = self.fixture.run_helper("once")
        self.assert_diagnostic(result, 1, "FAIL", "mapper_table_invalid",
                               "mapper_table", "mapper_table_contract",
                               "inspect_dmsetup_table_read_only")

    def test_mapper_backing_identity_mismatch_is_attributed(self) -> None:
        dmsetup_mock = self.fixture.bin / "dmsetup"
        original_mock = dmsetup_mock.read_text(encoding="utf-8")
        valid_table = "0 216641536 swapz 8:1 0 64 0 2 0 1 0 0"
        self.assertIn(valid_table, original_mock)
        dmsetup_mock.write_text(
            original_mock.replace(valid_table, valid_table.replace("8:1", "8:2")),
            encoding="utf-8",
        )
        result = self.fixture.run_helper("once")
        self.assert_diagnostic(result, 1, "FAIL", "mapper_backing_identity_mismatch",
                               "mapper_backing", "mapper_backing_identity",
                               "inspect_dmsetup_table_and_selected_identity_read_only")

    def test_gc_reserve_exhaustion_is_attributed(self) -> None:
        env = self.fixture.env.copy()
        env["MOCK_DM_STATUS"] = (
            "0 216641536 swapz failed=0 error=0 flush_err=0 "
            "segment_discards_failed=0 upper_write_completed_err=0 "
            "endio_write_seen_err=0 endio_write_forced_err=0 "
            "gc_victims=5 gc_pages=20 gc_no_headroom_skips=0 "
            "gc_reserve_segments_initial=2 gc_reserve_segments_current=0 "
            "gc_destination_advances=1 window_gc_pressure=1"
        )
        result = self.fixture.run_helper("once", env)
        self.assert_diagnostic(result, 1, "FAIL", "gc_reserve_exhausted",
                               "gc_reserve", "gc_reserve_roles",
                               "inspect_dmsetup_status_read_only")

    def test_missing_primary_swap_row_is_attributed(self) -> None:
        (self.fixture.proc / "swaps").write_text(
            "Filename Type Size Used Priority\n", encoding="ascii"
        )
        result = self.fixture.run_helper("once")
        self.assert_diagnostic(result, 1, "FAIL", "mapper_swap_inventory_invalid",
                               "swap_inventory", "primary_mapper_count",
                               "inspect_proc_swaps_and_sysfs_read_only")

    def test_systemctl_probe_status_survives_degraded_observation(self) -> None:
        systemctl_mock = self.fixture.bin / "systemctl"
        original_mock = systemctl_mock.read_text(encoding="utf-8")
        active_state_line = 'ActiveState) echo "${MOCK_SYSTEMD_ACTIVE_STATE:-active}" ;;'
        self.assertIn(active_state_line, original_mock)
        systemctl_mock.write_text(
            original_mock.replace(
                active_state_line,
                'ActiveState)\n'
                '    [ "${MOCK_ACTIVE_STATE_EXIT:-0}" = 0 ] || '
                'exit "$MOCK_ACTIVE_STATE_EXIT"\n'
                '    echo "${MOCK_SYSTEMD_ACTIVE_STATE:-active}" ;;',
            ),
            encoding="utf-8",
        )
        env = self.fixture.env.copy()
        env["MOCK_ACTIVE_STATE_EXIT"] = "7"
        result = self.fixture.run_helper("once", env)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("SWAPZ_RUNTIME_HEALTH=DEGRADED", result.stderr)
        self.assertIn("mapper_service_state_unavailable", result.stderr)
        self.assertIn(
            "phase=mapper_service_state expected=active_service "
            "observed=probe_failed command=systemctl_show command_status=7",
            result.stderr,
        )
        self.assertIn("retained_state=unchanged", result.stderr)
        self.assertNotIn("dmsetup remove", result.stderr)
        self.assertNotIn("swapoff", result.stderr)
        self.assert_identity_redacted(result)

    def test_swap_capacity_warning_has_read_only_inspection(self) -> None:
        primary_path = self.fixture.dev / "mapper" / "swapz-primary"
        (self.fixture.proc / "swaps").write_text(
            "Filename Type Size Used Priority\n"
            f"{primary_path} partition 108320764 100000000 -1\n",
            encoding="ascii",
        )
        result = self.fixture.run_helper("once")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("SWAPZ_RUNTIME_HEALTH=WARN", result.stderr)
        self.assertIn("swap_capacity_low", result.stderr)
        self.assertIn(
            "phase=swap_capacity expected=below_ninety_percent_occupancy "
            "observed=high_occupancy",
            result.stderr,
        )
        self.assertIn("next=inspect_proc_swaps_read_only", result.stderr)
        self.assertIn("retained_state=unchanged", result.stderr)
        self.assert_identity_redacted(result)

    def test_sustained_gc_stall_has_structured_stop_inspection(self) -> None:
        env = self.fixture.env.copy()
        env["MOCK_DM_STALL_COUNTER_FILE"] = str(self.fixture.root / "gc-stall-counter")
        env["SWAPZ_PRIMARY_TEST_MAX_POLLS"] = "4"
        env["SWAPZ_PRIMARY_TEST_STALL_POLLS"] = "3"
        result = self.fixture.run_helper("monitor", env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("SWAPZ_RUNTIME_HEALTH=FAIL", result.stderr)
        self.assertIn("failures=sustained_gc_stall", result.stderr)
        self.assertIn(
            "phase=gc_progress expected=pressure_has_forward_progress "
            "observed=sustained_stall",
            result.stderr,
        )
        self.assertIn("check=gc_stall_progress retained_state=unchanged", result.stderr)
        self.assertIn(
            "next=inspect_dmsetup_status_and_normal_primary_stop_read_only",
            result.stderr,
        )
        self.assertNotIn("dmsetup remove", result.stderr)
        self.assertNotIn("swapoff", result.stderr)
        self.assert_identity_redacted(result)

    def test_journal_probe_status_survives_degraded_observation(self) -> None:
        journalctl_mock = self.fixture.bin / "journalctl"
        journalctl_mock.write_text(
            '#!/bin/sh\nexit "${MOCK_JOURNAL_EXIT:-0}"\n',
            encoding="utf-8",
        )
        journalctl_mock.chmod(0o755)
        env = self.fixture.env.copy()
        env["MOCK_JOURNAL_EXIT"] = "9"
        result = self.fixture.run_helper("once", env)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("SWAPZ_RUNTIME_HEALTH=DEGRADED", result.stderr)
        self.assertIn("kernel_log_unavailable", result.stderr)
        self.assertIn(
            "phase=kernel_log expected=bounded_recent_kernel_errors "
            "observed=probe_failed command=journalctl command_status=9",
            result.stderr,
        )
        self.assertIn("check=kernel_log_observation retained_state=unchanged", result.stderr)
        self.assertIn("next=inspect_kernel_journal_read_only", result.stderr)
        self.assert_identity_redacted(result)

    def test_failed_latch_without_errno_is_not_reported_as_terminal_errno(self) -> None:
        env = self.fixture.env.copy()
        env["MOCK_DM_STATUS"] = (
            "0 216641536 swapz failed=1 error=0 flush_err=0 "
            "segment_discards_failed=0 upper_write_completed_err=0 "
            "endio_write_seen_err=0 endio_write_forced_err=0 "
            "gc_victims=5 gc_pages=20 gc_no_headroom_skips=0 "
            "gc_reserve_segments_initial=2 gc_reserve_segments_current=2 "
            "gc_destination_advances=0 window_gc_pressure=0"
        )
        result = self.fixture.run_helper("once", env)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("SWAPZ_RUNTIME_HEALTH=FAIL", result.stderr)
        self.assertIn("failures=target_failed", result.stderr)
        self.assertIn(
            "phase=target_failure_state expected=failed_zero "
            "observed=failed_latched command=dmsetup_status command_status=0",
            result.stderr,
        )
        self.assertIn("check=failed_latch retained_state=unchanged", result.stderr)
        self.assertNotIn("phase=target_terminal ", result.stderr)
        self.assert_identity_redacted(result)


if __name__ == "__main__":
    unittest.main(verbosity=2)
