#!/usr/bin/env python3
import copy
import hashlib
import importlib.util
import json
import subprocess
import sys
import unittest
from unittest import mock
from pathlib import Path
from tempfile import TemporaryDirectory

# Only against a hang: on a busy computer a helper program can start very late.
HANG_GUARD_SECONDS = 180

ROOT = Path(__file__).resolve().parents[3]
EVALUATOR_PATH = ROOT / "tests/tools/evaluate-production-readiness.py"
SPEC = importlib.util.spec_from_file_location("swapz_release_eval", EVALUATOR_PATH)
EVALUATOR = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(EVALUATOR)

SOURCE = "a" * 40
HOST_ID = "9" * 64
KERNEL_RELEASE = "6.8.0-48-generic"
ARTIFACTS = {
    "formatter_sha256": "1" * 64,
    "module_sha256": "2" * 64,
    "oracle_sha256": "3" * 64,
}
TARGET = {"partuuid": "f13428f6-01", "size_bytes": 124787884032}


def acceptance_policy():
    # Synthetic tests must exercise the tracked frozen manifest, not a
    # partial policy that could silently drift from production.
    return json.loads(
        (ROOT / "docs/production-acceptance.json").read_text(encoding="utf-8"))


def encoded(value):
    # Qualification consumes the frozen file's canonical bytes, not an
    # equivalent reserialization with a different artifact digest.
    if (isinstance(value, dict) and
            value.get("schema") == "swapz-production-acceptance-v1"):
        frozen_raw = (
            ROOT / "docs/production-acceptance.json").read_bytes()
        if EVALUATOR._same_json_value(value, json.loads(frozen_raw)):
            return frozen_raw
    return (json.dumps(
        value, sort_keys=True, separators=(",", ":")) + "\n").encode()


def cold_boot_arm_evidence_raw(**overrides):
    fields = {
        "schema": "swapz-primary-boot-arm-v1",
        "arm_boot_id": "11111111-1111-4111-8111-111111111111",
        "arm_kernel_release": KERNEL_RELEASE,
        "armed_epoch": "1",
        "expected_partuuid": TARGET["partuuid"],
        "expected_target_size_bytes": str(TARGET["size_bytes"]),
        "expected_target_model": "USB Multi-Card",
        "expected_target_serial": "reader-serial-1",
        "expected_target_wwn": "unavailable",
        "expected_target_transport": "usb",
        "expected_target_removable": "1",
        "expected_module_sha256": ARTIFACTS["module_sha256"],
        "expected_module_source_sha": SOURCE,
        "expected_module_source_clean": "1",
    }
    fields.update({key: str(value) for key, value in overrides.items()})
    return "".join(f"{key}={value}\n" for key, value in fields.items()).encode()


def cold_boot_evidence_raw(**overrides):
    fields = {
        "schema": "swapz-primary-cold-boot-v1",
        "status": "PASS",
        "cold_boot_observed": "yes",
        "kernel_adopted": "0",
        "boot_id": "22222222-2222-4222-8222-222222222222",
        "armed_boot_id": "11111111-1111-4111-8111-111111111111",
        "kernel_release": KERNEL_RELEASE,
        "selected_partuuid": TARGET["partuuid"],
        "selected_target_major_minor": "8:1",
        "selected_target_size_bytes": str(TARGET["size_bytes"]),
        "selected_target_parent": "sda",
        "selected_target_model": "USB Multi-Card",
        "selected_target_serial": "reader-serial-1",
        "selected_target_wwn": "unavailable",
        "selected_target_transport": "usb",
        "selected_target_removable": "1",
        "module_artifact": "/usr/local/libexec/swapz/dm-swapz.ko",
        "module_artifact_sha256": ARTIFACTS["module_sha256"],
        "module_build_source_sha": SOURCE,
        "module_build_source_clean": "1",
        "loaded_module_build_source_sha": SOURCE,
        "loaded_module_build_source_clean": "1",
        "active_transaction_run_id": "0123456789abcdef0123456789abcdef",
        "expected_dm_uuid":
            "SWAPZ-PRIMARY-0123456789abcdef0123456789abcdef",
        "dm_uuid": "SWAPZ-PRIMARY-0123456789abcdef0123456789abcdef",
        "mapper_sysfs_dm_name": "swapz-primary",
        "dm_table": "0 216641536 swapz 8:1 0 64 0 2 0 1 0 0",
        "dm_logical_sectors": "216641536",
        "expected_dm_logical_sectors": "216641536",
        "dm_logical_bytes": "110920466432",
        "dm_status_file": "/var/lib/swapz/boot/report.dm-status.txt",
        "swap_total_entries": "2",
        "swap_mapper_entries": "1",
        "swap_path": "/dev/mapper/swapz-primary",
        "swap_type": "partition",
        "swap_size_kib": "108320764",
        "swap_used_kib": "0",
        "swap_priority": "-1",
        "mapper_service_active_state": "active",
        "mapper_service_sub_state": "exited",
        "mapper_service_result": "success",
        "swap_unit_active_state": "active",
        "swap_unit_sub_state": "active",
        "swap_unit_result": "success",
        "swapz_failed": "0",
        "swapz_error": "0",
        "swapz_flush_err": "0",
        "swapz_segment_discards_failed": "0",
        "swapz_upper_write_completed_err": "0",
        "swapz_endio_write_seen_err": "0",
        "swapz_endio_write_forced_err": "0",
        "gc_victims": "0",
        "gc_pages": "0",
        "gc_no_headroom_skips": "0",
        "gc_reserve_segments_initial": "2",
        "gc_reserve_segments_current": "1",
        "gc_destination_advances": "0",
        "window_gc_pressure": "0",
        "kernel_error_count": "0",
        "kernel_error_log": "/var/lib/swapz/boot/report.kernel-errors.log",
        "failure_reasons": "",
        "incomplete_reasons": "",
    }
    fields.update({key: str(value) for key, value in overrides.items()})
    return "".join(f"{key}={value}\n" for key, value in fields.items()).encode()


def owner_report():
    return {
        "schema": "swapz-test-results-v1",
        "source_sha": SOURCE,
        "tested_commit_sha": SOURCE,
        "kernel_release": KERNEL_RELEASE,
        "host_identity": {
            "schema": "swapz-host-v1",
            "architecture": "x86_64",
            "id_sha256": HOST_ID,
        },
        "qualification": "RAM_BACKED_NULL_BLK_ONLY",
        "overall": "PASS",
        "qualified_artifacts": {
            "status": "AVAILABLE",
            **dict(ARTIFACTS),
        },
        "stages": [
            {"name": name, "status": "PASS", "exit_code": 0}
            for name in EVALUATOR.REQUIRED_STAGES
        ],
    }


def pass_record(**extra):
    return {
        "status": "PASS",
        "current": True,
        "source_sha": SOURCE,
        "observed_at_utc": "2026-11-03T00:00:12Z",
        **extra,
    }



def real_swap_control_inputs(policy_raw):
    authorization_snapshot_sha256 = hashlib.sha256(
        (ROOT / EVALUATOR.REAL_SWAP_DYNAMIC_CONTROL_INPUT).read_bytes()
    ).hexdigest()
    inputs = {}
    for relative_path in EVALUATOR.REAL_SWAP_CONTROL_INPUT_PATHS:
        if relative_path == EVALUATOR.REAL_SWAP_DYNAMIC_CONTROL_INPUT:
            inputs[relative_path] = authorization_snapshot_sha256
        elif relative_path == "docs/production-acceptance.json":
            inputs[relative_path] = hashlib.sha256(policy_raw).hexdigest()
        else:
            inputs[relative_path] = hashlib.sha256(
                (ROOT / relative_path).read_bytes()).hexdigest()
    return authorization_snapshot_sha256, inputs


def physical_workload_specs(policy_raw):
    policy = json.loads(policy_raw)
    amendment = json.loads(
        EVALUATOR.PHYSICAL_CAMPAIGN_AMENDMENT.read_text(encoding="utf-8"))
    return {
        **policy["physical_qualification"]["workloads"],
        **amendment["workloads"],
    }


def real_swap_workload(primary):
    # Rootless producer-shaped proof: two concurrent oracles, two complete
    # reuse rounds, independent swap/mapper/vmstat/lower-device counters.
    minimum_bytes = primary["minimum_swap_traffic_mib"] * 1048576
    page_bytes = primary["page_bytes"]
    verified_pages = primary["workload_mib"] * 1048576 // page_bytes
    worker_pages = verified_pages // 2
    worker_digests = ("1" * 64, "2" * 64)
    aggregate_digest = hashlib.sha256(b"".join(
        bytes.fromhex(value) for value in worker_digests)).hexdigest()
    verified = {
        "verified_pages": verified_pages,
        "verified_bytes": verified_pages * page_bytes,
        "mismatches": 0,
        "digest": aggregate_digest,
        "expected_digest": aggregate_digest,
    }
    physical_bytes = minimum_bytes // 2
    sectors = physical_bytes // 512
    rounds = []
    for round_index in (1, 2):
        worker_records = [{
            "pid": 101 + worker_index,
            "verified_pages": worker_pages,
            "verified_bytes": worker_pages * page_bytes,
            "mismatches": 0,
            "digest": digest,
            "expected_digest": digest,
        } for worker_index, digest in enumerate(worker_digests)]
        rounds.append({
            "round": round_index,
            "concurrent_workers": 2,
            "worker_pids": [101, 102],
            "worker_memory_mib": [primary["workload_mib"] // 2] * 2,
            "oracle_filled": [{
                "pid": record["pid"],
                "digest": record["digest"],
            } for record in worker_records],
            "oracle_verified": worker_records,
            "aggregate_verified": copy.deepcopy(verified),
            "cgroup_swap_current_bytes_after_fill": minimum_bytes,
            "cgroup_swap_peak_bytes": minimum_bytes,
            "mapper_used_start_kib": 0,
            "mapper_used_delta_kib": minimum_bytes // 1024,
            "swapz_logical_write_delta": minimum_bytes,
            "swapz_physical_write_delta": physical_bytes,
            "swapz_logical_read_delta": minimum_bytes,
            "swapz_physical_read_delta": physical_bytes,
            "lower_write_sector_delta": sectors,
            "lower_write_bytes_delta": sectors * 512,
            "lower_read_sector_delta": sectors,
            "lower_read_bytes_delta": sectors * 512,
            "pswpout_delta": minimum_bytes // page_bytes,
            "pswpin_delta": minimum_bytes // page_bytes,
            "oom_delta": 0,
            "oom_kill_delta": 0,
            "release_swap_current_bytes": 0,
            "mapper_used_released_kib": 0,
        })
    summed_fields = (
        "mapper_used_delta_kib",
        "swapz_logical_write_delta", "swapz_physical_write_delta",
        "swapz_logical_read_delta", "swapz_physical_read_delta",
        "lower_write_sector_delta", "lower_write_bytes_delta",
        "lower_read_sector_delta", "lower_read_bytes_delta",
        "pswpout_delta", "pswpin_delta", "oom_delta", "oom_kill_delta",
    )
    return {
        "concurrent_workers": 2,
        "reuse_rounds": 2,
        "slot_reuse_proven": True,
        "rounds": rounds,
        "cgroup_swap_peak_bytes": minimum_bytes,
        "cgroup_memory_pressure_some_usec": 0,
        **{name: sum(row[name] for row in rounds) for name in summed_fields},
    }


def real_swap_cycle(primary, index):
    run_id = f"{index + 1:032x}"
    return {
        "cycle": index + 1,
        "run_id": run_id,
        "mapper_uuid": "SWAPZ-PRIMARY-" + run_id,
        "mapper_device": "253:0",
        "linux_swap_uuid": f"00000000-0000-0000-0000-{index + 1:012x}",
        "swap_priority": -1,
        "loaded_module": {
            "build_source_sha": SOURCE,
            "build_source_clean": "1",
            "allow_physical_backing": "1",
        },
        "workload": real_swap_workload(primary),
        "cycle_telemetry": {
            "samples": 10,
            "started_monotonic_ns": (index + 1) * 1_000_000_000,
            "ended_monotonic_ns": (index + 1) * 1_000_000_000 + 500_000_000,
            "minimum_mem_available_mib":
                primary["minimum_mem_available_mib"] + 128,
            "memory_psi_some_usec_delta": 0,
            "pswpin_delta": 1,
            "pswpout_delta": 1,
        },
        "stop_order": {
            "initial_active": True,
            "swapoff_before_remove_witness": True,
            "final_absent": True,
            "samples": 42,
        },
        "fresh_mapper_used_kib": 0,
        "durable_final_stage": "COMPLETE",
    }


def real_swap_result(report_raw, policy_raw):
    policy = json.loads(policy_raw)
    primary = policy["primary_real_swap"]
    authorization_snapshot_sha256, control_inputs = (
        real_swap_control_inputs(policy_raw))
    return {
        "schema": "swapz-primary-real-swap-v1",
        "status": "PASS",
        "source_sha": SOURCE,
        "acceptance_manifest_sha256": hashlib.sha256(policy_raw).hexdigest(),
        "authorization_snapshot_sha256": authorization_snapshot_sha256,
        "physical_control_inputs_sha256": control_inputs,
        "helper_sha256": hashlib.sha256(
            EVALUATOR.REAL_SWAP_HELPER.read_bytes()).hexdigest(),
        "oracle_sha256": hashlib.sha256(
            EVALUATOR.REAL_SWAP_ORACLE.read_bytes()).hexdigest(),
        "qualification_report_sha256": hashlib.sha256(report_raw).hexdigest(),
        "qualified_installed_artifacts": dict(ARTIFACTS),
        "physical_execution_control_sha256": "4" * 64,
        "installed_control_privileged_execution_enabled": False,
        "partuuid": TARGET["partuuid"],
        "target_size_bytes": TARGET["size_bytes"],
        "target_device": "8:1",
        "cycles_requested": primary["cycles"],
        "cycles_passed": primary["cycles"],
        "workload_mib": primary["workload_mib"],
        "resident_limit_mib": primary["resident_mib"],
        "swap_limit_mib": primary["swap_limit_mib"],
        "timeout_seconds": primary["timeout_seconds"],
        "concurrent_oracles": 2,
        "reuse_rounds_per_cycle": 2,
        "evidence_path": "/var/lib/swapz/physical-recovery/test.json",
        "cycles": [
            real_swap_cycle(primary, index)
            for index in range(primary["cycles"])
        ],
    }


def real_swap_evidence(report_raw, policy_raw):
    result = real_swap_result(report_raw, policy_raw)
    envelope_keys = (
        "source_sha", "acceptance_manifest_sha256",
        "authorization_snapshot_sha256", "qualification_report_sha256",
        "helper_sha256", "oracle_sha256",
        "qualified_installed_artifacts", "physical_execution_control_sha256",
        "physical_control_inputs_sha256",
        "installed_control_privileged_execution_enabled",
        "partuuid", "target_size_bytes", "target_device",
        "cycles_requested", "workload_mib",
        "resident_limit_mib", "swap_limit_mib", "timeout_seconds",
        "concurrent_oracles", "reuse_rounds_per_cycle", "cycles",
    )
    return {
        "schema": "swapz-primary-real-swap-evidence-v1",
        "attempt_id": "f" * 32,
        "status": "PASS",
        "reason": None,
        "phase": "COMPLETE",
        "started_unix_ns": 1,
        "updated_unix_ns": 2,
        **{key: copy.deepcopy(result[key]) for key in envelope_keys},
        "result": result,
    }


def campaign_artifact(name, byte):
    return {
        "name": name,
        "size_bytes": 1,
        "sha256": byte * 64,
    }


def sampled_metadata_ram_trace(peak_ram_bytes=900 * 1024 * 1024):
    # Rootless fixture only. Real RAM must come from the serialized loaded host.
    if peak_ram_bytes % 1024:
        raise ValueError("synthetic RAM peak must be KiB-aligned")
    baseline_available_kib = 8 * 1024 * 1024
    baseline_s_unreclaim_kib = 100 * 1024
    baseline_vmalloc_kib = 200 * 1024
    phase_values = (
        ("baseline", [0] * 11, False),
        ("initialization", [200 * 1024, 400 * 1024], True),
        ("steady", [600 * 1024, 800 * 1024], True),
        ("gc", [peak_ram_bytes // 1024, 850 * 1024], True),
        ("teardown", [850 * 1024] + [0] * 21, None),
    )
    samples = []
    for phase, deltas_kib, mapper_present in phase_values:
        for phase_index, delta_kib in enumerate(deltas_kib):
            index = len(samples) + 1
            seconds, tenths = divmod(index, 10)
            present = (
                phase_index > 0 if phase == "initialization" else
                phase_index == 0 if phase == "teardown" else mapper_present)
            samples.append({
                "phase": phase,
                "monotonic_ns": index * 100_000_000,
                "timestamp_utc":
                    f"2026-11-03T00:00:{seconds:02d}.{tenths}Z",
                "mem_available_kib": baseline_available_kib - delta_kib,
                "s_unreclaim_kib": (
                    baseline_s_unreclaim_kib +
                    (delta_kib // 8 if present else 0)),
                "vmalloc_used_kib": (
                    baseline_vmalloc_kib +
                    (delta_kib // 16 if present else 0)),
                "mapper_present": present,
            })
    return {
        "schema": "swapz-metadata-ram-samples-v1",
        "capture": "serialized-loaded-host",
        "scope": "whole-host-conservative-metadata-and-target-ram",
        "source_sha": SOURCE,
        "mapper_uuid": "SWAPZ-PRIMARY-" + "f" * 32,
        "host_boot_id": "11111111-1111-4111-8111-111111111111",
        "sampling_interval_ns": 100_000_000,
        "meminfo_unit": "kB",
        "samples": samples,
    }

def reseal_synthetic_ram_trace_artifact(campaign):
    """Refresh only the synthetic trace digest; never impersonate host capture."""
    trace = campaign["capacity_and_ram"]["metadata_ram_trace"]
    canonical = (json.dumps(trace, indent=2, sort_keys=True) + "\n").encode()
    campaign["artifacts"]["metadata_ram_trace"] = {
        "name": "metadata-ram-trace.json",
        "size_bytes": len(canonical),
        "sha256": hashlib.sha256(canonical).hexdigest(),
    }


def physical_campaign_evidence(policy_raw):
    trace = sampled_metadata_ram_trace()
    ram_summary = EVALUATOR.RAM_TRACE_VALIDATOR[
        "validate_metadata_ram_trace"](
            trace, source_sha=SOURCE,
            mapper_uuid="SWAPZ-PRIMARY-" + "f" * 32,
            expected_peak_ram_bytes=900 * 1024 * 1024)
    workload_specs = physical_workload_specs(policy_raw)
    return {
        "schema": "swapz-performance-campaign-evidence-v1",
        "sealed_at_utc": "2026-11-03T00:00:11+00:00",
        "source_sha": SOURCE,
        "source_tree_sha": "b" * 40,
        "campaign_source_sha": SOURCE,
        "pair_source_shas": [SOURCE],
        "source_consistent": True,
        "arm_boot_consistent": True,
        "physical_evidence_audit": {
            "status": "PASS",
            "diagnostics": [],
            "omitted_diagnostic_count": 0,
            "qualification_status": "PASS",
            "first_failed_phase": None,
            "first_failed_evidence": None,
            "cohort_pair_counts": {
                workload: {
                    "required_pairs": specification["pairs"],
                    "attempted_pairs": specification["pairs"],
                    "accepted_pairs": specification["pairs"],
                }
                for workload, specification in workload_specs.items()
            },
            "admitted_source_sha": SOURCE,
            "admitted_target_partuuid": TARGET["partuuid"],
            "claim_boundary": json.loads(policy_raw)[
                "physical_qualification"]["claim_boundary"],
            "measurement_authority": "host-visible lower I/O, not NAND wear",
        },
        "campaign_status": "PASS",
        "qualification_status": "PASS",
        "evaluation_protocol": "v2",
        "target": {
            "partuuid": TARGET["partuuid"],
            "device_bytes": TARGET["size_bytes"],
        },
        "qualification_target_binding": {
            "status": "MATCH",
            "consistent": True,
            "expected": {
                "physical_partuuid": TARGET["partuuid"],
                "physical_device_bytes": TARGET["size_bytes"],
                "lower_major_minor": "8:1",
                "parent_major_minor": "8:0",
                "parent_model": "USB Multi-Card",
                "parent_transport": "usb",
            },
            "observed": {
                "physical_partuuid": TARGET["partuuid"],
                "physical_device_bytes": TARGET["size_bytes"],
                "lower_major_minor": "8:1",
                "parent_major_minor": "8:0",
                "parent_model": "USB Multi-Card",
                "parent_transport": "usb",
            },
        },
        "capacity_and_ram": {
            "page_bytes": 4096,
            "logical_pages": 27080192,
            "logical_capacity_bytes": 110920466432,
            "peak_ram_bytes": 900 * 1024 * 1024,
            "mapper_uuid": "SWAPZ-PRIMARY-" + "f" * 32,
            "metadata_ram_trace": trace,
            "metadata_ram_summary": ram_summary,
            "metadata_ram_arm_binding": {
                "arm_started_monotonic_ns": 1_300_000_000,
                "arm_finished_monotonic_ns": 1_700_000_000,
                "gc_activity_intervals": [{
                    "start_monotonic_ns": 1_500_000_000,
                    "end_monotonic_ns": 1_700_000_000,
                    "gc_wall_ns": 1,
                    "gc_victims": 1,
                    "gc_pages": 1,
                }],
            },
            "metadata_ram_host_binding": {
                "host_boot_id":
                    "11111111-1111-4111-8111-111111111111",
                "host_before_captured_at_utc":
                    "2026-11-03T00:00:00+00:00",
                "host_after_captured_at_utc":
                    "2026-11-03T00:00:10+00:00",
                "memory_total_bytes": 16 * 1024 * 1024 * 1024,
            },
        },
        "host_stability": {
            "status": "STABLE",
            "checks": {
                check: True
                for check in EVALUATOR.PHYSICAL_HOST_STABILITY_CHECKS
            },
            "failed_checks": [],
        },
        "admitted_device_boundary": {
            phase: {
                "major_minor": "8:1",
                "swap_rows": [],
                "mount_rows": [],
                "holders": [],
                "quiescent": True,
            }
            for phase in ("before", "after")
        },
        "policy": {
            "acceptance_manifest": {
                "name": "production-acceptance.json",
                "sha256": hashlib.sha256(policy_raw).hexdigest(),
            },
            "prospective_amendment": {
                "name": EVALUATOR.PHYSICAL_CAMPAIGN_AMENDMENT.name,
                "sha256": hashlib.sha256(
                    EVALUATOR.PHYSICAL_CAMPAIGN_AMENDMENT.read_bytes()
                ).hexdigest(),
            },
            "evaluator": {
                "name": EVALUATOR.PHYSICAL_CAMPAIGN_EVALUATOR.name,
                "sha256": hashlib.sha256(
                    EVALUATOR.PHYSICAL_CAMPAIGN_EVALUATOR.read_bytes()
                ).hexdigest(),
            },
            "evidence_sealer": {
                "name": EVALUATOR.PHYSICAL_CAMPAIGN_SEALER.name,
                "sha256": hashlib.sha256(
                    EVALUATOR.PHYSICAL_CAMPAIGN_SEALER.read_bytes()
                ).hexdigest(),
            },
            "metadata_ram_validator": {
                "name": EVALUATOR.METADATA_RAM_VALIDATOR.name,
                "sha256": hashlib.sha256(
                    EVALUATOR.METADATA_RAM_VALIDATOR.read_bytes()
                ).hexdigest(),
            },
        },
        "artifacts": {
            "metadata_ram_trace": {
                "name": "metadata-ram-trace.json",
                "size_bytes": len((
                    json.dumps(trace,
                               indent=2, sort_keys=True) + "\n").encode()),
                "sha256": hashlib.sha256((
                    json.dumps(trace,
                               indent=2, sort_keys=True) + "\n").encode()
                ).hexdigest(),
            },
            "host_before": campaign_artifact("host-before.json", "4"),
            "host_after": campaign_artifact("host-after.json", "5"),
            "qualification_summary": campaign_artifact("summary.json", "6"),
            "pairs": [
                {
                    "name": f"{workload}-{pair_index}.json",
                    "size_bytes": 1,
                    "sha256": hashlib.sha256(
                        f"{workload}:{pair_index}".encode("ascii")).hexdigest(),
                    "workload": workload,
                    "pair_id": f"{workload}-{pair_index}",
                    "pair_index": pair_index,
                    "order":
                        specification["counterbalanced_order"][pair_index - 1],
                    "status": "PASS",
                    "excluded": False,
                }
                for workload, specification in workload_specs.items()
                for pair_index in range(1, specification["pairs"] + 1)
            ],
        },
        "record_count": sum(
            specification["pairs"] for specification in workload_specs.values()),
    }


def physical_campaign_failure_evidence(policy_raw):
    """Rootless logic control modeling a current producer terminal arm FAIL."""
    campaign = physical_campaign_evidence(policy_raw)
    workload = "sd-service-balanced"
    pair_index = 1
    arm = "swapz"
    pair = next(
        row for row in campaign["artifacts"]["pairs"]
        if row["workload"] == workload and row["pair_index"] == pair_index)
    pair.update(
        status="EXCLUDED", excluded=True,
        sha256=hashlib.sha256(
            f"{workload}:{pair_index}:excluded".encode("ascii")).hexdigest())

    audit = campaign["physical_evidence_audit"]
    audit.update({
        "status": "FAIL",
        "diagnostics": [{
            "status": "FAIL",
            "metric": "arm.verdict",
            "expected": "PASS",
            "observed": None,
            "workload": workload,
            "pair_index": pair_index,
            "arm": arm,
            "reason": "authenticated physical producer terminal measurement failure",
            "producer_status": "FAIL",
            "failure_phase": "measure",
        }],
        "qualification_status": "FAIL_OR_INCOMPLETE",
        "first_failed_phase": "measure",
        "first_failed_evidence": {
            "workload": workload,
            "pair_index": pair_index,
            "arm": arm,
            "metric": "arm.verdict",
            "evidence_class": "FAIL",
        },
    })
    audit["cohort_pair_counts"][workload]["accepted_pairs"] -= 1
    campaign["campaign_status"] = "FAIL_OR_INCOMPLETE"
    campaign["qualification_status"] = "FAIL_OR_INCOMPLETE"
    return campaign


def physical_campaign_decision_failure_evidence(policy_raw):
    """Rootless logic control modeling a complete measured cohort FAIL."""
    campaign = physical_campaign_evidence(policy_raw)
    workload = "sd-service-balanced"
    audit = campaign["physical_evidence_audit"]
    audit.update({
        "status": "FAIL",
        "diagnostics": [{
            "status": "FAIL",
            "metric": "qualification.decision_status",
            "expected": "PASS",
            "observed": None,
            "workload": workload,
            "pair_index": None,
            "arm": None,
            "reason": "verified frozen measurements failed",
        }],
        "qualification_status": "FAIL_OR_INCOMPLETE",
        "first_failed_phase": "qualification",
        "first_failed_evidence": {
            "workload": workload,
            "pair_index": None,
            "arm": None,
            "metric": "qualification.decision_status",
            "evidence_class": "FAIL",
        },
    })
    campaign["campaign_status"] = "FAIL_OR_INCOMPLETE"
    campaign["qualification_status"] = "FAIL_OR_INCOMPLETE"
    return campaign


def current_evidence(
        report_raw, policy_raw, physical_raw=None, campaign_raw=None,
        cold_boot_arm_raw=None):
    policy_digest = hashlib.sha256(policy_raw).hexdigest()
    report_digest = hashlib.sha256(report_raw).hexdigest()
    if physical_raw is None:
        physical_raw = encoded(real_swap_evidence(report_raw, policy_raw))
    if campaign_raw is None:
        campaign_raw = encoded(physical_campaign_evidence(policy_raw))
    if cold_boot_arm_raw is None:
        cold_boot_arm_raw = cold_boot_arm_evidence_raw()
    return {
        "schema": "swapz-production-readiness-v2",
        "snapshot_kind": "CURRENT",
        "host": {
            "architecture": "x86_64",
            "kernel_release": KERNEL_RELEASE,
            "page_size_bytes": 4096,
        },
        "repository": {
            "branch": "main",
            "local_sha": SOURCE,
            "origin_main_sha": SOURCE,
            "production_source_sha": SOURCE,
            "synchronized": True,
        },
        "authorized_target": dict(TARGET),
        "release_evidence": {
            "production_source": pass_record(),
            "clean_build_state": pass_record(clean=True),
            "qualified_artifact_hashes": pass_record(
                qualified=True, hashes=dict(ARTIFACTS)),
            "required_ci": pass_record(runs=[
                {
                    "workflow": workflow,
                    "head_sha": SOURCE,
                    "result": "PASS",
                    "status": "completed",
                    "conclusion": "success",
                    "run_id": str(index + 1),
                }
                for index, workflow in enumerate(
                    EVALUATOR.REQUIRED_CI_WORKFLOWS)
            ]),
            "exact_source_owner_make_test": pass_record(
                overall="PASS",
                tested_source_sha=SOURCE,
                report_sha256=report_digest,
                hashes=dict(ARTIFACTS)),
            "owned_nullblk_qualification": pass_record(
                overall="PASS", evidence_sha256="5" * 64,
                hashes=dict(ARTIFACTS)),
            "unresolved_critical_issues": pass_record(
                count=0, issues=[]),
            "real_linux_swap": pass_record(
                policy_sha256=policy_digest,
                target=dict(TARGET),
                hashes=dict(ARTIFACTS),
                evidence_sha256=hashlib.sha256(physical_raw).hexdigest()),
            "maximum_capacity_and_ram": pass_record(
                policy_sha256=policy_digest,
                target=dict(TARGET),
                logical_capacity_bytes=110920466432,
                peak_ram_bytes=900 * 1024 * 1024,
                evidence_sha256=hashlib.sha256(campaign_raw).hexdigest()),
            "sustained_physical_performance": pass_record(
                policy_sha256=policy_digest,
                target=dict(TARGET),
                evidence_sha256=hashlib.sha256(campaign_raw).hexdigest()),
            "lifecycle_deployment_state": pass_record(
                target=dict(TARGET), overall="PASS",
                lifecycle="PASS", deployment="PASS",
                evidence_sha256="6" * 64),
            "installed_artifact_identity": pass_record(
                target=dict(TARGET),
                installed=True,
                hashes=dict(ARTIFACTS)),
            "cold_boot_harness": pass_record(
                target=dict(TARGET),
                armed=True,
                evidence_sha256=hashlib.sha256(
                    cold_boot_arm_raw).hexdigest()),
            "owner_observed_reboot": {
                "status": "BLOCKED",
                "current": True,
                "source_sha": SOURCE,
                "observed_at_utc": "2026-11-03T00:00:00Z",
                "target": dict(TARGET),
                "observed": False,
                "overall": "BLOCKED",
            },
        },
    }


_AUTO_ARM = object()


def evaluate(
        report=None, evidence=None, policy=None, physical=None,
        campaign=None, cold_boot_raw=None, cold_boot_arm_raw=_AUTO_ARM):
    report = owner_report() if report is None else report
    policy = acceptance_policy() if policy is None else policy
    report_raw = encoded(report)
    policy_raw = encoded(policy)
    physical = (
        real_swap_evidence(report_raw, policy_raw)
        if physical is None else physical)
    physical_raw = encoded(physical)
    campaign = (
        physical_campaign_evidence(policy_raw)
        if campaign is None else campaign)
    campaign_raw = encoded(campaign)
    if cold_boot_arm_raw is _AUTO_ARM:
        cold_boot_arm_raw = cold_boot_arm_evidence_raw()
    if evidence is None:
        evidence = current_evidence(
            report_raw, policy_raw, physical_raw, campaign_raw,
            cold_boot_arm_raw)
    cold_boot_arm = (
        None if cold_boot_arm_raw is None
        else EVALUATOR.parse_env_strict(cold_boot_arm_raw))
    cold_boot = (
        None if cold_boot_raw is None
        else EVALUATOR.parse_env_strict(cold_boot_raw))
    return EVALUATOR.evaluate_release(
        SOURCE, report, report_raw, evidence, policy, policy_raw,
        physical, physical_raw, campaign, campaign_raw,
        cold_boot, cold_boot_raw, cold_boot_arm, cold_boot_arm_raw)


# A real owner-authorized production-readiness snapshot is intentionally NOT
# a checked-in source artifact. The synthetic hash below is scoped to this
# rootless test module only; it cannot authorize any real physical operation.
ROOTLESS_READINESS_SNAPSHOT = (
    b'{"schema":"rootless-readiness-fixture","status":"BLOCKED"}\n')
_ORIGINAL_PATH_READ_BYTES = Path.read_bytes
_READINESS_PATH = ROOT / EVALUATOR.REAL_SWAP_DYNAMIC_CONTROL_INPUT


def _read_rootless_readiness_fixture(path):
    if path == _READINESS_PATH:
        return ROOTLESS_READINESS_SNAPSHOT
    return _ORIGINAL_PATH_READ_BYTES(path)


class ProductionReadinessEvaluatorTest(unittest.TestCase):
    def setUp(self):
        # Model the exact digest relationship of independent producer/consumer
        # fixtures without creating a fake authorization file on disk.
        patcher = mock.patch.object(
            Path, "read_bytes", _read_rootless_readiness_fixture)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_missing_real_authorization_remains_a_release_blocker(self):
        report = owner_report()
        policy = acceptance_policy()
        report_raw, policy_raw = encoded(report), encoded(policy)
        physical = real_swap_evidence(report_raw, policy_raw)
        evidence = current_evidence(
            report_raw, policy_raw, encoded(physical))

        def missing_authorization(path):
            if path == _READINESS_PATH:
                raise FileNotFoundError("authorization snapshot unavailable")
            return _ORIGINAL_PATH_READ_BYTES(path)

        with mock.patch.object(Path, "read_bytes", missing_authorization):
            result = evaluate(report, evidence, policy, physical=physical)
        self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertTrue(any(
            "current physical control source input is unreadable: "
            "artifact=docs/handoff/production-readiness.json" in blocker
            for blocker in result["code_blockers"]), result["code_blockers"])

    def test_complete_pre_reboot_evidence_passes_both_readiness_gates(self):
        result = evaluate()
        self.assertEqual(result["CODE_PRODUCTION_READY"], "PASS")
        self.assertEqual(result["DEPLOYMENT_PRODUCTION_READY"], "PASS")
        self.assertEqual(result["PRODUCTION_READY_FOR_OWNER_REBOOT"], "PASS")
        self.assertEqual(result["COLD_BOOT_HARNESS"], "ARMED")
        self.assertEqual(result["COLD_BOOT_OBSERVED"], "NO")
        self.assertEqual(result["release_verdict"], "BLOCKED")
        self.assertEqual(result["code_blockers"], [])
        self.assertEqual(result["deployment_blockers"], [])

    def test_release_kernel_must_match_owner_qualification(self):
        report = owner_report()
        report["kernel_release"] = "6.8.0-49-generic"
        result = evaluate(report=report)
        self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertIn(
            "release host kernel does not match owner qualification",
            result["code_blockers"])

    def test_release_host_platform_is_fail_closed(self):
        report = owner_report()
        policy = acceptance_policy()
        for page_size_bytes in (65536, 4096.0):
            with self.subTest(page_size_bytes=page_size_bytes):
                evidence = current_evidence(encoded(report), encoded(policy))
                evidence["host"]["page_size_bytes"] = page_size_bytes
                result = evaluate(report, evidence, policy)
                self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
                self.assertIn(
                    "release host page size is unsupported",
                    result["code_blockers"])

    def test_owner_reboot_readiness_requires_exact_durable_arm_record(self):
        report = owner_report()
        policy = acceptance_policy()
        evidence = current_evidence(encoded(report), encoded(policy))

        missing = evaluate(
            report, evidence, policy, cold_boot_arm_raw=None)
        self.assertEqual(
            missing["DEPLOYMENT_PRODUCTION_READY"], "BLOCKED")
        self.assertEqual(missing["PRODUCTION_READY_FOR_OWNER_REBOOT"], "NO")
        self.assertTrue(any(
            "persistent arm evidence is missing" in blocker
            for blocker in missing["deployment_blockers"]))

        wrong = cold_boot_arm_evidence_raw(
            expected_module_source_sha="b" * 40)
        evidence = current_evidence(
            encoded(report), encoded(policy), cold_boot_arm_raw=wrong)
        result = evaluate(
            report, evidence, policy, cold_boot_arm_raw=wrong)
        self.assertEqual(result["DEPLOYMENT_PRODUCTION_READY"], "BLOCKED")
        self.assertTrue(any(
            "arm module source binding is invalid" in blocker
            for blocker in result["deployment_blockers"]))

    def test_invalid_arm_cannot_authenticate_cold_boot_pass(self):
        report = owner_report()
        policy = acceptance_policy()
        invalid_arm_raw = cold_boot_arm_evidence_raw(
            expected_module_source_sha="b" * 40)
        cold_raw = cold_boot_evidence_raw()
        evidence = current_evidence(
            encoded(report), encoded(policy),
            cold_boot_arm_raw=invalid_arm_raw)
        evidence["release_evidence"]["owner_observed_reboot"].update(
            status="PASS", observed=True, overall="PASS",
            evidence_sha256=hashlib.sha256(cold_raw).hexdigest())
        result = evaluate(
            report, evidence, policy, cold_boot_raw=cold_raw,
            cold_boot_arm_raw=invalid_arm_raw)
        self.assertEqual(result["DEPLOYMENT_PRODUCTION_READY"], "BLOCKED")
        self.assertEqual(result["COLD_BOOT_OBSERVED"], "NO")
        self.assertEqual(result["release_verdict"], "BLOCKED")
        self.assertTrue(any(
            "no validated arm record" in blocker
            for blocker in result["cold_boot_blockers"]))

    def test_cold_boot_report_is_cross_bound_to_exact_arm_record(self):
        report = owner_report()
        policy = acceptance_policy()
        arm_raw = cold_boot_arm_evidence_raw()
        cold_raw = cold_boot_evidence_raw(
            armed_boot_id="33333333-3333-4333-8333-333333333333")
        evidence = current_evidence(
            encoded(report), encoded(policy), cold_boot_arm_raw=arm_raw)
        evidence["release_evidence"]["owner_observed_reboot"].update(
            status="PASS", observed=True, overall="PASS",
            evidence_sha256=hashlib.sha256(cold_raw).hexdigest())
        result = evaluate(
            report, evidence, policy, cold_boot_raw=cold_raw,
            cold_boot_arm_raw=arm_raw)
        self.assertEqual(result["release_verdict"], "BLOCKED")
        self.assertTrue(any(
            "not bound to the arm boot" in blocker
            for blocker in result["cold_boot_blockers"]))

    def test_owner_reboot_is_separate_from_code_and_deployment_readiness(self):
        report = owner_report()
        policy = acceptance_policy()
        evidence = current_evidence(encoded(report), encoded(policy))
        reboot = evidence["release_evidence"]["owner_observed_reboot"]
        cold_boot_raw = cold_boot_evidence_raw()
        reboot.update(
            status="PASS", observed=True, overall="PASS",
            evidence_sha256=hashlib.sha256(cold_boot_raw).hexdigest())
        result = evaluate(
            report, evidence, policy, cold_boot_raw=cold_boot_raw)
        self.assertEqual(result["CODE_PRODUCTION_READY"], "PASS")
        self.assertEqual(result["DEPLOYMENT_PRODUCTION_READY"], "PASS")
        self.assertEqual(result["COLD_BOOT_OBSERVED"], "PASS")
        self.assertEqual(result["cold_boot_blockers"], [])
        self.assertEqual(result["release_verdict"], "PASS")

        reboot.update(status="FAIL", observed=True, overall="FAIL")
        missing_failure = evaluate(report, evidence, policy)
        self.assertEqual(missing_failure["COLD_BOOT_OBSERVED"], "NO")
        self.assertEqual(missing_failure["release_verdict"], "BLOCKED")
        self.assertTrue(any(
            "persistent cold-boot failure evidence is missing" in blocker
            for blocker in missing_failure["cold_boot_blockers"]))

        failure_raw = cold_boot_evidence_raw(
            status="FAIL", swapz_error="5",
            failure_reasons="swapz_target_error")
        reboot["evidence_sha256"] = hashlib.sha256(failure_raw).hexdigest()
        result = evaluate(
            report, evidence, policy, cold_boot_raw=failure_raw)
        self.assertEqual(result["CODE_PRODUCTION_READY"], "PASS")
        self.assertEqual(result["DEPLOYMENT_PRODUCTION_READY"], "PASS")
        self.assertEqual(result["COLD_BOOT_OBSERVED"], "FAIL")
        self.assertEqual(result["release_verdict"], "FAIL")

    def test_current_owner_reboot_failure_dominates_stale_readiness(self):
        report = owner_report()
        policy = acceptance_policy()
        evidence = current_evidence(encoded(report), encoded(policy))
        evidence["release_evidence"]["installed_artifact_identity"][
            "installed"] = False
        failure_raw = cold_boot_evidence_raw(
            status="FAIL", swapz_error="5",
            failure_reasons="swapz_target_error")
        evidence["release_evidence"]["owner_observed_reboot"].update(
            status="FAIL", observed=True, overall="FAIL",
            evidence_sha256=hashlib.sha256(failure_raw).hexdigest())
        result = evaluate(
            report, evidence, policy, cold_boot_raw=failure_raw)
        self.assertEqual(result["CODE_PRODUCTION_READY"], "PASS")
        self.assertEqual(result["DEPLOYMENT_PRODUCTION_READY"], "BLOCKED")
        self.assertEqual(result["COLD_BOOT_OBSERVED"], "FAIL")
        self.assertEqual(result["release_verdict"], "FAIL")

    def test_owner_reboot_failure_requires_complete_exact_evidence(self):
        report = owner_report()
        policy = acceptance_policy()
        report_raw = encoded(report)
        policy_raw = encoded(policy)
        for label, overrides, expected_reason in (
                ("incomplete", {
                    "status": "INCOMPLETE",
                    "failure_reasons": "",
                    "incomplete_reasons": "kernel_log_unavailable",
                }, "not an observed FAIL"),
                ("wrong-source", {
                    "status": "FAIL",
                    "loaded_module_build_source_sha": "b" * 40,
                    "failure_reasons": "loaded_module_source_mismatch",
                }, "source/artifact identity is not exact"),
                ("mixed-incomplete", {
                    "status": "FAIL",
                    "swapz_error": "5",
                    "failure_reasons": "swapz_target_error",
                    "incomplete_reasons": "kernel_log_unavailable",
                }, "failure report is also incomplete")):
            with self.subTest(label=label):
                failure_raw = cold_boot_evidence_raw(**overrides)
                evidence = current_evidence(report_raw, policy_raw)
                evidence["release_evidence"]["owner_observed_reboot"].update(
                    status="FAIL", observed=True, overall="FAIL",
                    evidence_sha256=hashlib.sha256(failure_raw).hexdigest())
                result = evaluate(
                    report, evidence, policy, cold_boot_raw=failure_raw)
                self.assertEqual(result["COLD_BOOT_OBSERVED"], "NO")
                self.assertEqual(result["release_verdict"], "BLOCKED")
                self.assertTrue(any(
                    expected_reason in blocker
                    for blocker in result["cold_boot_blockers"]))

    def test_owner_reboot_pass_requires_persistent_cold_boot_evidence(self):
        report = owner_report()
        policy = acceptance_policy()
        evidence = current_evidence(encoded(report), encoded(policy))
        reboot = evidence["release_evidence"]["owner_observed_reboot"]
        cold_boot_raw = cold_boot_evidence_raw()
        reboot.update(
            status="PASS", observed=True, overall="PASS",
            evidence_sha256=hashlib.sha256(cold_boot_raw).hexdigest())

        missing = evaluate(report, evidence, policy)
        self.assertEqual(missing["CODE_PRODUCTION_READY"], "PASS")
        self.assertEqual(missing["DEPLOYMENT_PRODUCTION_READY"], "PASS")
        self.assertEqual(missing["COLD_BOOT_OBSERVED"], "NO")
        self.assertEqual(missing["release_verdict"], "BLOCKED")
        self.assertTrue(any(
            "persistent cold-boot evidence is missing" in blocker
            for blocker in missing["cold_boot_blockers"]))

        reboot["evidence_sha256"] = "f" * 64
        mismatched = evaluate(
            report, evidence, policy, cold_boot_raw=cold_boot_raw)
        self.assertEqual(mismatched["COLD_BOOT_OBSERVED"], "NO")
        self.assertEqual(mismatched["release_verdict"], "BLOCKED")
        self.assertTrue(any(
            "evidence digest mismatch" in blocker
            for blocker in mismatched["cold_boot_blockers"]))

    def test_reduced_test_scope_cannot_sign_off_the_code(self):
        policy = acceptance_policy()
        for tier, verdict in ((None, "PASS"), ("FULL_INTEGRATION_RAM_ONLY", "PASS"),
                              ("INSTALL_SAFETY_RAM_ONLY", "BLOCKED"),
                              ("ALGORITHM_PHYSICAL_PENDING", "BLOCKED")):
            with self.subTest(tier=tier):
                report = owner_report()
                if tier is not None:
                    report["qualification_tier"] = tier
                evidence = current_evidence(encoded(report), encoded(policy))
                result = evaluate(report, evidence, policy)
                self.assertEqual(result["CODE_PRODUCTION_READY"], verdict)

    def test_cold_boot_evidence_is_fail_closed_on_identity_and_errors(self):
        report = owner_report()
        policy = acceptance_policy()
        for label, overrides, reason in (
                ("source", {"loaded_module_build_source_sha": "b" * 40},
                 "module source binding"),
                ("target", {"selected_target_size_bytes":
                            str(TARGET["size_bytes"] + 4096)},
                 "authorized target identity"),
                ("capacity", {
                    "dm_logical_sectors": "216641528",
                    "expected_dm_logical_sectors": "216641528",
                    "dm_logical_bytes": "110920462336",
                    "swap_size_kib": "108320760",
                }, "capacity differs from authorized target"),
                ("errors", {"swapz_error": "5"}, "runtime error evidence"),
                ("kernel", {"kernel_adopted": "1"}, "only the RAM self-test"),
                ("mapper-sysfs", {"mapper_sysfs_dm_name": "wrong-mapper"},
                 "mapper sysfs identity"),
                ("gc-invalid", {"gc_pages": "unavailable"},
                 "GC telemetry is malformed"),
                ("gc-leading-zero", {"gc_pages": "00"},
                 "GC telemetry is malformed"),
                ("gc-reserve-zero", {"gc_reserve_segments_current": "0"},
                 "GC reserve telemetry is inconsistent"),
                ("gc-reserve-growth", {
                    "gc_reserve_segments_initial": "2",
                    "gc_reserve_segments_current": "3",
                }, "GC reserve telemetry is inconsistent")):
            with self.subTest(label=label):
                raw = cold_boot_evidence_raw(**overrides)
                evidence = current_evidence(encoded(report), encoded(policy))
                evidence["release_evidence"]["owner_observed_reboot"].update(
                    status="PASS", observed=True, overall="PASS",
                    evidence_sha256=hashlib.sha256(raw).hexdigest())
                result = evaluate(
                    report, evidence, policy, cold_boot_raw=raw)
                self.assertEqual(result["COLD_BOOT_OBSERVED"], "NO")
                self.assertEqual(result["release_verdict"], "BLOCKED")
                self.assertTrue(any(
                    reason in blocker
                    for blocker in result["cold_boot_blockers"]))

    def test_cold_boot_fixture_tracks_boot_verifier_report_fields(self):
        producer = (
            ROOT / "packaging/swapz-primary-boot-verify"
        ).read_text(encoding="utf-8")
        marker = 'cat > "$temporary" <<REPORT\n'
        self.assertEqual(producer.count(marker), 1)
        report_body = producer.split(marker, 1)[1].split("\nREPORT\n", 1)[0]
        producer_fields = {
            line.split("=", 1)[0]
            for line in report_body.splitlines()
            if "=" in line
        }
        fixture_fields = set(
            EVALUATOR.parse_env_strict(cold_boot_evidence_raw()))
        self.assertEqual(producer_fields, EVALUATOR.COLD_BOOT_REPORT_KEYS)
        self.assertEqual(fixture_fields, EVALUATOR.COLD_BOOT_REPORT_KEYS)

    def test_cold_boot_swap_inventory_cannot_contradict_mapper_witness(self):
        report = owner_report()
        policy = acceptance_policy()
        report_raw = encoded(report)
        policy_raw = encoded(policy)
        for label, overrides, expected_observation in (
                ("valid", {}, None),
                ("zero total entries", {"swap_total_entries": "0"},
                 "observed_total_entries=0"),
                ("invalid total entries", {"swap_total_entries": "unknown"},
                 "observed_total_entries=invalid"),
                ("impossible swap usage", {"swap_used_kib": "108320765"},
                 "observed_used_kib=108320765")):
            with self.subTest(label=label):
                raw = cold_boot_evidence_raw(**overrides)
                evidence = current_evidence(report_raw, policy_raw)
                evidence["release_evidence"]["owner_observed_reboot"].update(
                    status="PASS", observed=True, overall="PASS",
                    evidence_sha256=hashlib.sha256(raw).hexdigest())
                result = evaluate(
                    report, evidence, policy, cold_boot_raw=raw)
                if label == "valid":
                    self.assertEqual(result["COLD_BOOT_OBSERVED"], "PASS")
                    self.assertEqual(result["release_verdict"], "PASS")
                    continue
                self.assertEqual(result["COLD_BOOT_OBSERVED"], "NO")
                self.assertEqual(result["release_verdict"], "BLOCKED")
                diagnostics = "\n".join(result["cold_boot_blockers"])
                self.assertIn("first_failed_phase=active_swap", diagnostics)
                self.assertIn(expected_observation, diagnostics)
                self.assertIn(
                    "expected_source_identity_class=release_source",
                    diagnostics)
                self.assertIn(
                    "observed_source_identity_class=match", diagnostics)
                self.assertIn(
                    "expected_module_digest_class=owner_qualified_artifact",
                    diagnostics)
                self.assertIn(
                    "observed_module_digest_binding_class=match",
                    diagnostics)
                self.assertNotIn(SOURCE, diagnostics)
                self.assertNotIn(ARTIFACTS["module_sha256"], diagnostics)
                self.assertIn("verdict=BLOCKED", diagnostics)

    def test_cold_boot_evidence_parser_rejects_duplicate_keys(self):
        canonical_raw = cold_boot_evidence_raw()
        for key, suffix in (
                ("status", b"status=FAIL\n"),
                ("unrecognized_key",
                 b"unrecognized_key=1\nunrecognized_key=2\n")):
            with self.subTest(key=key):
                with self.assertRaises(EVALUATOR.EvidenceError) as rejected:
                    EVALUATOR.parse_env_strict(canonical_raw + suffix)
                self.assertEqual(
                    str(rejected.exception),
                    f"duplicate cold-boot evidence key: {key!r}")

    def test_cold_boot_evidence_parser_rejects_invalid_keys(self):
        canonical_raw = cold_boot_evidence_raw()
        line_number = canonical_raw.count(b"\n") + 1
        for suffix, reason in (
                (b"=value\n", "has invalid key"),
                (b"Status=value\n", "has invalid key"),
                (b"1status=value\n", "has invalid key"),
                (b"bad-key=value\n", "has invalid key"),
                (b"bad key=value\n", "has invalid key"),
                (b"bad/path=/private/source/secret\n", "has invalid key"),
                (b"bad\xc3\xa9=value\n", "has invalid key"),
                (b"bad\x00key=value\n", "has invalid key"),
                (b"missing_equals\n", "is malformed")):
            with self.subTest(suffix=suffix[:24]):
                with self.assertRaises(EVALUATOR.EvidenceError) as rejected:
                    EVALUATOR.parse_env_strict(canonical_raw + suffix)
                diagnostic = str(rejected.exception)
                self.assertEqual(
                    diagnostic, f"cold-boot evidence line {line_number} {reason}")
                self.assertNotIn("/private/source/secret", diagnostic)
                self.assertLess(len(diagnostic), 160)

    def test_cold_boot_evidence_parser_bounds_identifiers_and_errors(self):
        canonical_raw = cold_boot_evidence_raw()
        oversized_key = "unrecognized_" + "x" * 4096
        private_path = "/private/source/secret-evidence.txt"
        for suffix, expected in (
                (f"{oversized_key}=1\n{oversized_key}=2\n".encode("ascii"),
                 "duplicate cold-boot evidence key: "
                 f"{oversized_key[:80]!r} (truncated)"),
                (f"status={private_path}\n".encode("ascii"),
                 "duplicate cold-boot evidence key: 'status'")):
            with self.subTest(expected=expected):
                with self.assertRaises(EVALUATOR.EvidenceError) as rejected:
                    EVALUATOR.parse_env_strict(canonical_raw + suffix)
                diagnostic = str(rejected.exception)
                self.assertEqual(diagnostic, expected)
                self.assertLess(len(diagnostic), 160)
                self.assertNotIn(oversized_key[80:], diagnostic)
                self.assertNotIn(private_path, diagnostic)

        for invalid_input in (
                None, "", b"", bytearray(b"status=PASS\n"),
                memoryview(b"status=PASS\n")):
            with self.subTest(input_type=type(invalid_input).__name__):
                with self.assertRaises(EVALUATOR.EvidenceError) as rejected:
                    EVALUATOR.parse_env_strict(invalid_input)
                self.assertEqual(
                    str(rejected.exception),
                    "cold-boot evidence bytes are empty or invalid")

        with self.assertRaises(EVALUATOR.EvidenceError) as rejected:
            EVALUATOR.parse_env_strict(
                b"x" * (EVALUATOR.MAX_ENV_EVIDENCE_INPUT_BYTES + 1))
        self.assertEqual(
            str(rejected.exception),
            "cold-boot evidence exceeds 1048576-byte input bound")

    def test_cold_boot_report_rejects_missing_unknown_and_oversized_keys(self):
        report = owner_report()
        policy = acceptance_policy()
        canonical_raw = cold_boot_evidence_raw()
        for label, raw in (
                ("unknown", canonical_raw + b"unrecognized_key=PASS\n"),
                ("oversized", canonical_raw +
                 ("unrecognized_" + "x" * 4096 + "=PASS\n").encode("ascii")),
                ("missing", canonical_raw.replace(
                    b"swap_used_kib=0\n", b"", 1))):
            with self.subTest(label=label):
                evidence = current_evidence(encoded(report), encoded(policy))
                evidence["release_evidence"]["owner_observed_reboot"].update(
                    status="PASS", observed=True, overall="PASS",
                    evidence_sha256=hashlib.sha256(raw).hexdigest())
                result = evaluate(
                    report, evidence, policy, cold_boot_raw=raw)
                self.assertEqual(result["COLD_BOOT_OBSERVED"], "NO")
                self.assertEqual(result["release_verdict"], "BLOCKED")
                self.assertIn(
                    "owner_observed_reboot: persistent cold-boot report "
                    "field set is non-canonical",
                    result["cold_boot_blockers"])

    def test_cold_boot_report_field_set_and_dm_table_are_exact(self):
        report = owner_report()
        policy = acceptance_policy()
        for raw, reason in (
                (cold_boot_evidence_raw(unexpected="value"),
                 "field set is non-canonical"),
                (cold_boot_evidence_raw(
                    dm_table="0 216641536 swapz 8:2 0 64 0 2 0 1 0 0"),
                 "mapper table is inconsistent"),
                (cold_boot_evidence_raw(
                    selected_target_serial="unavailable",
                    selected_target_wwn="unavailable"),
                 "removable parent identity is invalid")):
            with self.subTest(reason=reason):
                evidence = current_evidence(encoded(report), encoded(policy))
                evidence["release_evidence"]["owner_observed_reboot"].update(
                    status="PASS", observed=True, overall="PASS",
                    evidence_sha256=hashlib.sha256(raw).hexdigest())
                result = evaluate(
                    report, evidence, policy, cold_boot_raw=raw)
                self.assertEqual(result["release_verdict"], "BLOCKED")
                self.assertTrue(any(
                    reason in blocker
                    for blocker in result["cold_boot_blockers"]))

    def test_historical_or_unsynchronized_source_cannot_pass(self):
        report = owner_report()
        policy = acceptance_policy()
        evidence = current_evidence(encoded(report), encoded(policy))
        evidence["snapshot_kind"] = "HISTORICAL"
        evidence["repository"]["origin_main_sha"] = "b" * 40
        result = evaluate(report, evidence, policy)
        self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertTrue(any(
            "historical" in blocker for blocker in result["code_blockers"]))
        self.assertTrue(any(
            "frozen on synchronized main" in blocker
            for blocker in result["code_blockers"]))

    def test_current_pass_records_require_auditable_utc_timestamp(self):
        report = owner_report()
        policy = acceptance_policy()
        evidence = current_evidence(encoded(report), encoded(policy))
        del evidence["release_evidence"]["clean_build_state"]["observed_at_utc"]
        result = evaluate(report, evidence, policy)
        self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertTrue(any(
            "observation timestamp" in blocker
            for blocker in result["code_blockers"]))

        evidence = current_evidence(encoded(report), encoded(policy))
        evidence["release_evidence"]["clean_build_state"][
            "observed_at_utc"] = "2026-11-03 00:00:00"
        result = evaluate(report, evidence, policy)
        self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")

    def test_required_ci_pass_requires_concrete_run_ids(self):
        report = owner_report()
        policy = acceptance_policy()
        evidence = current_evidence(encoded(report), encoded(policy))
        del evidence["release_evidence"]["required_ci"]["runs"][0]["run_id"]
        result = evaluate(report, evidence, policy)
        self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertTrue(any(
            "concrete run ID" in blocker
            for blocker in result["code_blockers"]))

    def test_required_ci_run_id_validation_is_nonthrowing_and_ascii(self):
        self.assertFalse(EVALUATOR._valid_run_id("0" * 5000))
        self.assertFalse(EVALUATOR._valid_run_id("9" * 5000))
        self.assertFalse(EVALUATOR._valid_run_id(1 << 63))
        self.assertFalse(EVALUATOR._valid_run_id("9223372036854775808"))
        self.assertFalse(EVALUATOR._valid_run_id("01"))
        self.assertFalse(EVALUATOR._valid_run_id("١"))
        self.assertTrue(EVALUATOR._valid_run_id("123456789"))
        self.assertTrue(EVALUATOR._valid_run_id((1 << 63) - 1))

    def test_cancelled_or_pending_ci_never_satisfies_release_readiness(self):
        report = owner_report()
        policy = acceptance_policy()
        for field, value in (
                ("status", "queued"),
                ("status", "in_progress"),
                ("status", "cancelled"),
                ("conclusion", "cancelled"),
                ("conclusion", "failure"),
                ("conclusion", None),
                ("status", None)):
            evidence = current_evidence(encoded(report), encoded(policy))
            evidence["release_evidence"]["required_ci"]["runs"][0][field] = value
            result = evaluate(report, evidence, policy)
            self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED",
                             (field, value, result))
            self.assertTrue(any(
                "completed-success" in blocker
                for blocker in result["code_blockers"]), (field, value))

    def test_required_ci_rejects_duplicate_run_ids_and_extra_rows(self):
        report = owner_report()
        policy = acceptance_policy()
        for mutation in ("shared_run_id", "extra_workflow", "malformed_row"):
            with self.subTest(mutation=mutation):
                evidence = current_evidence(encoded(report), encoded(policy))
                runs = evidence["release_evidence"]["required_ci"]["runs"]
                if mutation == "shared_run_id":
                    # Decimal text and integer identify the same Actions run.
                    runs[1]["run_id"] = 1
                elif mutation == "extra_workflow":
                    runs.append({
                        "workflow": "Optional unrelated workflow",
                        "head_sha": SOURCE, "result": "PASS",
                        "status": "completed", "conclusion": "success",
                        "run_id": "4",
                    })
                else:
                    runs.append(None)
                verdict = evaluate(report, evidence, policy)
                self.assertEqual(
                    verdict["CODE_PRODUCTION_READY"], "BLOCKED")
                self.assertTrue(any(
                    "required_ci:" in reason for reason
                    in verdict["code_blockers"]))

    def test_zero_critical_count_requires_an_empty_issue_list(self):
        report = owner_report()
        policy = acceptance_policy()
        evidence = current_evidence(encoded(report), encoded(policy))
        evidence["release_evidence"]["unresolved_critical_issues"][
            "issues"] = ["publication race"]
        result = evaluate(report, evidence, policy)
        self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertTrue(any(
            "count/list is inconsistent" in blocker
            for blocker in result["code_blockers"]))

    def test_deployment_pass_requires_retained_lifecycle_digest(self):
        report = owner_report()
        policy = acceptance_policy()
        evidence = current_evidence(encoded(report), encoded(policy))
        del evidence["release_evidence"]["lifecycle_deployment_state"][
            "evidence_sha256"]
        result = evaluate(report, evidence, policy)
        self.assertEqual(result["DEPLOYMENT_PRODUCTION_READY"], "BLOCKED")
        self.assertTrue(any(
            "lifecycle_deployment_state: evidence digest is invalid" in blocker
            for blocker in result["deployment_blockers"]))

    def test_owner_reboot_status_requires_timestamp_and_matching_overall(self):
        report = owner_report()
        policy = acceptance_policy()
        evidence = current_evidence(encoded(report), encoded(policy))
        reboot = evidence["release_evidence"]["owner_observed_reboot"]
        cold_boot_raw = cold_boot_evidence_raw()
        reboot.update(
            status="PASS", observed=True, overall="PASS",
            evidence_sha256=hashlib.sha256(cold_boot_raw).hexdigest())
        del reboot["observed_at_utc"]
        result = evaluate(
            report, evidence, policy, cold_boot_raw=cold_boot_raw)
        self.assertEqual(result["COLD_BOOT_OBSERVED"], "NO")

        evidence = current_evidence(encoded(report), encoded(policy))
        reboot = evidence["release_evidence"]["owner_observed_reboot"]
        reboot.update(
            status="PASS", observed=True, overall="BLOCKED",
            evidence_sha256=hashlib.sha256(cold_boot_raw).hexdigest())
        result = evaluate(
            report, evidence, policy, cold_boot_raw=cold_boot_raw)
        self.assertEqual(result["COLD_BOOT_OBSERVED"], "NO")

    def test_current_owner_failure_overrides_self_declared_pass_records(self):
        report = owner_report()
        report["overall"] = "FAIL"
        policy = acceptance_policy()
        evidence = current_evidence(encoded(report), encoded(policy))
        result = evaluate(report, evidence, policy)
        self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertTrue(any(
            "make test is not PASS" in blocker
            for blocker in result["code_blockers"]))

    def test_each_required_ci_workflow_must_pass_the_exact_source(self):
        report = owner_report()
        policy = acceptance_policy()
        evidence = current_evidence(encoded(report), encoded(policy))
        runs = evidence["release_evidence"]["required_ci"]["runs"]
        runs[0]["head_sha"] = "b" * 40
        result = evaluate(report, evidence, policy)
        self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertTrue(any(
            "required_ci:" in blocker and
            "Native kernel-C project-goal regressions" in blocker and
            "exact-source" in blocker
            for blocker in result["code_blockers"]))

    def test_systemd_package_workflow_is_a_required_release_gate(self):
        report = owner_report()
        policy = acceptance_policy()
        evidence = current_evidence(encoded(report), encoded(policy))
        runs = evidence["release_evidence"]["required_ci"]["runs"]
        runs[:] = [
            run for run in runs
            if run["workflow"] != "Systemd and package production-readiness"
        ]
        result = evaluate(report, evidence, policy)
        self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertTrue(any(
            "Systemd and package production-readiness" in blocker
            for blocker in result["code_blockers"]))

    def test_artifact_hash_mappings_are_cross_bound_independently(self):
        report = owner_report()
        policy = acceptance_policy()
        evidence = current_evidence(encoded(report), encoded(policy))
        qualified = evidence["release_evidence"]["qualified_artifact_hashes"]["hashes"]
        owner = evidence["release_evidence"]["exact_source_owner_make_test"]["hashes"]
        real_swap = evidence["release_evidence"]["real_linux_swap"]["hashes"]
        installed = evidence["release_evidence"]["installed_artifact_identity"]["hashes"]
        self.assertIsNot(qualified, owner)
        self.assertIsNot(owner, real_swap)
        self.assertIsNot(real_swap, installed)

        real_swap["module_sha256"] = "4" * 64
        self.assertEqual(owner["module_sha256"], ARTIFACTS["module_sha256"])
        result = evaluate(report, evidence, policy)
        self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertTrue(any(
            "installed artifact binding mismatch" in blocker
            for blocker in result["code_blockers"]))

    def test_lifecycle_deployment_requires_explicit_pass_components(self):
        report = owner_report()
        policy = acceptance_policy()
        for field in ("overall", "lifecycle", "deployment"):
            with self.subTest(field=field):
                evidence = current_evidence(encoded(report), encoded(policy))
                lifecycle = evidence["release_evidence"][
                    "lifecycle_deployment_state"]
                lifecycle[field] = "FAIL"
                result = evaluate(report, evidence, policy)
                self.assertEqual(
                    result["DEPLOYMENT_PRODUCTION_READY"], "BLOCKED")
                self.assertTrue(any(
                    "lifecycle/deployment result is not PASS" in blocker
                    for blocker in result["deployment_blockers"]))

    def test_owned_nullblk_pass_requires_lifecycle_result_digest_and_production_bytes(self):
        report = owner_report()
        policy = acceptance_policy()
        evidence = current_evidence(encoded(report), encoded(policy))
        nullblk = evidence["release_evidence"]["owned_nullblk_qualification"]

        nullblk["evidence_sha256"] = "not-a-digest"
        result = evaluate(report, evidence, policy)
        self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertTrue(any(
            "owned_nullblk_qualification: evidence digest is invalid" in blocker
            for blocker in result["code_blockers"]))

        nullblk["evidence_sha256"] = "5" * 64
        nullblk["hashes"]["formatter_sha256"] = "4" * 64
        result = evaluate(report, evidence, policy)
        self.assertEqual(result["CODE_PRODUCTION_READY"], "PASS", result)

        nullblk["hashes"]["module_sha256"] = "6" * 64
        result = evaluate(report, evidence, policy)
        self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertTrue(any(
            "owned_nullblk_qualification: module/oracle artifact binding mismatch"
            in blocker for blocker in result["code_blockers"]))

        nullblk["hashes"] = dict(ARTIFACTS)
        nullblk["overall"] = "FAIL"
        result = evaluate(report, evidence, policy)
        self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertTrue(any(
            "owned_nullblk_qualification: lifecycle result is not PASS" in blocker
            for blocker in result["code_blockers"]))

    def test_policy_and_target_bindings_are_exact(self):
        report = owner_report()
        policy = acceptance_policy()
        evidence = current_evidence(encoded(report), encoded(policy))
        evidence["release_evidence"]["maximum_capacity_and_ram"][
            "policy_sha256"] = "5" * 64
        evidence["release_evidence"]["sustained_physical_performance"][
            "target"]["size_bytes"] += 4096
        result = evaluate(report, evidence, policy)
        self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertTrue(any(
            "policy binding mismatch" in blocker
            for blocker in result["code_blockers"]))
        self.assertTrue(any(
            "target binding mismatch" in blocker
            for blocker in result["code_blockers"]))

    def test_release_target_partuuid_uses_production_selector_grammar(self):
        valid = {
            "partuuid": "550e8400-e29b-41d4-a716-446655440000",
            "size_bytes": TARGET["size_bytes"],
        }
        self.assertEqual(
            EVALUATOR._normalize_target(valid),
            (valid["partuuid"], valid["size_bytes"]))
        for partuuid in (
                "--------", "-f13428f6", "f13428f6-",
                "f13428f6--01", "1234-567", "F13428F6-01"):
            with self.subTest(partuuid=partuuid):
                self.assertIsNone(EVALUATOR._normalize_target({
                    "partuuid": partuuid,
                    "size_bytes": TARGET["size_bytes"],
                }))

        report = owner_report()
        policy = acceptance_policy()
        evidence = current_evidence(encoded(report), encoded(policy))
        evidence["authorized_target"]["partuuid"] = "f13428f6--01"
        result = evaluate(report, evidence, policy)
        self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertTrue(any(
            "canonical authorized target identity is invalid" in blocker
            for blocker in result["code_blockers"]))

    def test_cold_boot_capacity_ignores_subpage_device_tail(self):
        # The partition's exact bytes remain bound; only complete swap pages
        # contribute to usable physical geometry and mapper capacity.
        aligned_bytes = TARGET["size_bytes"]
        expected_sectors = EVALUATOR.maximum_logical_sectors(aligned_bytes)
        self.assertIsNotNone(expected_sectors)
        for trailing_bytes in (1, 2048, 4095):
            with self.subTest(trailing_bytes=trailing_bytes):
                self.assertEqual(
                    EVALUATOR.maximum_logical_sectors(
                        aligned_bytes + trailing_bytes),
                    expected_sectors)
        for invalid_bytes in (None, True, 4096, 8191, -1, 8192.0, 1 << 64):
            with self.subTest(invalid_bytes=invalid_bytes):
                self.assertIsNone(
                    EVALUATOR.maximum_logical_sectors(invalid_bytes))

    def test_full_capacity_peak_ram_must_fit_frozen_limit(self):
        report = owner_report()
        policy = acceptance_policy()
        evidence = current_evidence(encoded(report), encoded(policy))
        limit = policy["physical_qualification"]["acceptance"]["sustained"][
            "metadata_and_target_peak_ram_bytes_max"]
        evidence["release_evidence"]["maximum_capacity_and_ram"][
            "peak_ram_bytes"] = limit + 1
        result = evaluate(report, evidence, policy)
        self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertTrue(any(
            "peak exceeds frozen limit" in blocker
            for blocker in result["code_blockers"]))

    def test_capacity_and_ram_are_bound_to_sealed_campaign(self):
        report = owner_report()
        policy = acceptance_policy()
        report_raw = encoded(report)
        policy_raw = encoded(policy)
        physical = real_swap_evidence(report_raw, policy_raw)
        physical_raw = encoded(physical)
        campaign = physical_campaign_evidence(policy_raw)
        campaign_raw = encoded(campaign)
        evidence = current_evidence(
            report_raw, policy_raw, physical_raw, campaign_raw)

        evidence["release_evidence"]["maximum_capacity_and_ram"][
            "logical_capacity_bytes"] += 4096
        mismatch = EVALUATOR.evaluate_release(
            SOURCE, report, report_raw, evidence, policy, policy_raw,
            physical, physical_raw, campaign, campaign_raw)
        self.assertEqual(mismatch["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertTrue(any(
            "sealed campaign measurement mismatch" in blocker
            for blocker in mismatch["code_blockers"]))

        evidence = current_evidence(
            report_raw, policy_raw, physical_raw, campaign_raw)
        evidence["release_evidence"]["maximum_capacity_and_ram"][
            "evidence_sha256"] = "8" * 64
        digest_mismatch = EVALUATOR.evaluate_release(
            SOURCE, report, report_raw, evidence, policy, policy_raw,
            physical, physical_raw, campaign, campaign_raw)
        self.assertEqual(
            digest_mismatch["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertTrue(any(
            "campaign evidence digest binding mismatch" in blocker
            for blocker in digest_mismatch["code_blockers"]))

    def test_resealed_malformed_ram_trace_never_qualifies_release(self):
        report = owner_report()
        policy = acceptance_policy()
        report_raw = encoded(report)
        policy_raw = encoded(policy)
        physical = real_swap_evidence(report_raw, policy_raw)
        physical_raw = encoded(physical)

        changes = {
            "missing_trace": lambda capacity: capacity.pop("metadata_ram_trace"),
            "early_teardown": lambda capacity: capacity["metadata_ram_trace"][
                "samples"].pop(),
            "sample_peak_disagrees": lambda capacity: capacity[
                "metadata_ram_trace"]["samples"][15].update(
                    mem_available_kib=(
                        8 * 1024 * 1024 - 900 * 1024 - 1)),
            "source_mismatch": lambda capacity: capacity[
                "metadata_ram_trace"].update(source_sha="b" * 40),
            "summary_tamper": lambda capacity: capacity[
                "metadata_ram_summary"].update(sample_count=1),
            "arm_binding_tamper": lambda capacity: capacity[
                "metadata_ram_arm_binding"]["gc_activity_intervals"][0].update(
                    start_monotonic_ns=1_700_000_001),
            "host_binding_tamper": lambda capacity: capacity[
                "metadata_ram_host_binding"].update(
                    host_boot_id="22222222-2222-4222-8222-222222222222"),
            "short_capacity": lambda capacity: (
                capacity.update(logical_pages=27080191,
                                logical_capacity_bytes=27080191 * 4096)),
            "float_page_bytes": lambda capacity: capacity.update(
                page_bytes=4096.0),
        }
        for label, change in changes.items():
            with self.subTest(change=label):
                campaign = physical_campaign_evidence(policy_raw)
                change(campaign["capacity_and_ram"])
                campaign_raw = encoded(campaign)
                evidence = current_evidence(
                    report_raw, policy_raw, physical_raw, campaign_raw)
                result = EVALUATOR.evaluate_release(
                    SOURCE, report, report_raw, evidence, policy, policy_raw,
                    physical, physical_raw, campaign, campaign_raw)
                self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
                expected = (
                    "sealed campaign capacity/RAM evidence is invalid"
                    if label in ("short_capacity", "float_page_bytes") else
                    "sealed campaign RAM trace summary does not match"
                    if label == "summary_tamper" else
                    "sealed campaign RAM trace is invalid")
                self.assertTrue(
                    any(expected in blocker for blocker in result["code_blockers"]),
                    (label, result["code_blockers"]))

    def test_resealed_ram_trace_artifact_digest_mismatch_blocks_release(self):
        report = owner_report()
        policy = acceptance_policy()
        report_raw = encoded(report)
        policy_raw = encoded(policy)
        physical = real_swap_evidence(report_raw, policy_raw)
        physical_raw = encoded(physical)
        campaign = physical_campaign_evidence(policy_raw)
        campaign["artifacts"]["metadata_ram_trace"]["sha256"] = "f" * 64
        campaign_raw = encoded(campaign)
        evidence = current_evidence(
            report_raw, policy_raw, physical_raw, campaign_raw)
        result = EVALUATOR.evaluate_release(
            SOURCE, report, report_raw, evidence, policy, policy_raw,
            physical, physical_raw, campaign, campaign_raw)
        self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertTrue(any(
            "sealed campaign RAM trace artifact digest mismatch" in blocker
            for blocker in result["code_blockers"]))

    def test_host_sampled_full_capacity_over_limit_is_blocked(self):
        report = owner_report()
        policy = acceptance_policy()
        report_raw = encoded(report)
        policy_raw = encoded(policy)
        physical_raw = encoded(real_swap_evidence(report_raw, policy_raw))
        limit = policy["physical_qualification"]["acceptance"]["sustained"][
            "metadata_and_target_peak_ram_bytes_max"]
        observed_peak = limit + 1024
        campaign = physical_campaign_evidence(policy_raw)
        capacity = campaign["capacity_and_ram"]
        trace = sampled_metadata_ram_trace(observed_peak)
        capacity["metadata_ram_trace"] = trace
        capacity["metadata_ram_summary"] = EVALUATOR.RAM_TRACE_VALIDATOR[
            "validate_metadata_ram_trace"](
                trace, source_sha=SOURCE, mapper_uuid=capacity["mapper_uuid"],
                expected_peak_ram_bytes=observed_peak)
        capacity["peak_ram_bytes"] = observed_peak
        reseal_synthetic_ram_trace_artifact(campaign)
        campaign_raw = encoded(campaign)
        evidence = current_evidence(
            report_raw, policy_raw, physical_raw, campaign_raw)
        evidence["release_evidence"]["maximum_capacity_and_ram"][
            "peak_ram_bytes"] = observed_peak

        result = EVALUATOR.evaluate_release(
            SOURCE, report, report_raw, evidence, policy, policy_raw,
            json.loads(physical_raw), physical_raw, campaign, campaign_raw)
        self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertEqual(result["METADATA_RAM_MEASUREMENT"]["status"],
                         "MEASURED_OVER_LIMIT")
        self.assertEqual(
            result["METADATA_RAM_MEASUREMENT"]["observed_peak_ram_bytes"],
            observed_peak)
        self.assertTrue(any(
            f"observed={observed_peak} limit={limit}" in blocker
            for blocker in result["code_blockers"]))

    def test_resealed_adversarial_ram_samples_are_not_measured(self):
        report = owner_report()
        policy = acceptance_policy()
        report_raw = encoded(report)
        policy_raw = encoded(policy)
        physical = real_swap_evidence(report_raw, policy_raw)
        physical_raw = encoded(physical)

        def persistent_teardown_leak(trace):
            for sample in trace["samples"][-8:]:
                sample["mem_available_kib"] -= 1
                sample["s_unreclaim_kib"] += 1
                sample["vmalloc_used_kib"] += 1

        def duplicate_utc(trace):
            trace["samples"][16]["timestamp_utc"] = (
                trace["samples"][15]["timestamp_utc"])

        corruptions = {
            "missing_sample": lambda trace: trace["samples"].pop(14),
            "interrupted_teardown": lambda trace: trace["samples"].pop(),
            "duplicate_utc": duplicate_utc,
            "nonfinite_counter": lambda trace: trace["samples"][15].update(
                mem_available_kib=float("nan")),
            "infinite_counter": lambda trace: trace["samples"][15].update(
                mem_available_kib=float("inf")),
            "boolean_byte_counter": lambda trace: trace["samples"][15].update(
                mem_available_kib=True),
            "float_byte_counter": lambda trace: trace["samples"][15].update(
                mem_available_kib=float(8 * 1024 * 1024 - 900 * 1024)),
            "overflow_counter": lambda trace: trace["samples"][15].update(
                vmalloc_used_kib=1 << 64),
            "overflow_clock": lambda trace: trace["samples"][15].update(
                monotonic_ns=1 << 65),
            "float_sampling_interval": lambda trace: trace.update(
                sampling_interval_ns=100_000_000.0),
            "persistent_teardown_leak": persistent_teardown_leak,
            "recovered_but_mapper_reappeared": lambda trace: trace[
                "samples"][-1].update(mapper_present=True),
            "source_mismatch": lambda trace: trace.update(source_sha="b" * 40),
            "boot_mismatch": lambda trace: trace.update(
                host_boot_id="22222222-2222-4222-8222-222222222222"),
            "mapper_mismatch": lambda trace: trace.update(
                mapper_uuid="SWAPZ-PRIMARY-" + "e" * 32),
        }
        for name, damage in corruptions.items():
            with self.subTest(corruption=name):
                campaign = physical_campaign_evidence(policy_raw)
                damage(campaign["capacity_and_ram"]["metadata_ram_trace"])
                reseal_synthetic_ram_trace_artifact(campaign)
                campaign_raw = encoded(campaign)
                evidence = current_evidence(
                    report_raw, policy_raw, physical_raw, campaign_raw)
                result = EVALUATOR.evaluate_release(
                    SOURCE, report, report_raw, evidence, policy, policy_raw,
                    physical, physical_raw, campaign, campaign_raw)
                self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
                self.assertEqual(
                    result["METADATA_RAM_MEASUREMENT"]["status"],
                    "NOT_MEASURED", (name, result["code_blockers"]))
                self.assertEqual(
                    result["FULL_CAPACITY_LOADED_CONSTRUCTION"],
                    "NOT_MEASURED")
                expected_gap = (
                    "sealed campaign evidence bytes are malformed"
                    if name in {
                        "nonfinite_counter", "infinite_counter",
                        "overflow_counter", "overflow_clock",
                    }
                    else "sealed campaign RAM trace is invalid")
                self.assertTrue(any(
                    expected_gap in blocker
                    for blocker in result["code_blockers"]),
                    (name, result["code_blockers"]))
                identity_expectations = {
                    "source_mismatch": (
                        "metric=source_sha",
                        "observed_source_identity_class=mismatch",
                        (SOURCE, "b" * 40)),
                    "boot_mismatch": (
                        "metric=host_boot_id",
                        "observed_host_boot_identity_class=mismatch",
                        (campaign["capacity_and_ram"][
                            "metadata_ram_host_binding"]["host_boot_id"],
                         "22222222-2222-4222-8222-222222222222")),
                    "mapper_mismatch": (
                        "metric=mapper_uuid",
                        "observed_mapper_identity_class=mismatch",
                        (campaign["capacity_and_ram"]["mapper_uuid"],
                         "SWAPZ-PRIMARY-" + "e" * 32)),
                }
                if name in identity_expectations:
                    identity_metric, identity_class, protected_values = (
                        identity_expectations[name])
                    identity_diagnostics = "\n".join(
                        blocker for blocker in result["code_blockers"]
                        if "sealed campaign RAM trace is invalid" in blocker)
                    self.assertIn(identity_metric, identity_diagnostics)
                    self.assertIn(identity_class, identity_diagnostics)
                    for protected_value in protected_values:
                        self.assertNotIn(
                            protected_value, identity_diagnostics)
                if name == "recovered_but_mapper_reappeared":
                    self.assertTrue(any(
                        "metric=mapper_present observed=true" in blocker
                        for blocker in result["code_blockers"]),
                        result["code_blockers"])

    def test_missing_or_mismatched_capacity_provenance_never_passes(self):
        report = owner_report()
        policy = acceptance_policy()
        report_raw = encoded(report)
        policy_raw = encoded(policy)
        physical = real_swap_evidence(report_raw, policy_raw)
        physical_raw = encoded(physical)
        cases = {
            "missing_trace": lambda campaign: campaign[
                "capacity_and_ram"].pop("metadata_ram_trace"),
            "source_tree_identity": lambda campaign: campaign.update(
                campaign_source_sha="b" * 40),
            "arm_boot_mismatch": lambda campaign: campaign.update(
                arm_boot_consistent=False),
            "validator_artifact": lambda campaign: campaign["policy"][
                "metadata_ram_validator"].update(sha256="f" * 64),
            "ram_trace_artifact": lambda campaign: campaign["artifacts"][
                "metadata_ram_trace"].update(sha256="f" * 64),
        }
        for name, damage in cases.items():
            with self.subTest(case=name):
                campaign = physical_campaign_evidence(policy_raw)
                damage(campaign)
                campaign_raw = encoded(campaign)
                evidence = current_evidence(
                    report_raw, policy_raw, physical_raw, campaign_raw)
                result = EVALUATOR.evaluate_release(
                    SOURCE, report, report_raw, evidence, policy, policy_raw,
                    physical, physical_raw, campaign, campaign_raw)
                self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
                self.assertEqual(
                    result["METADATA_RAM_MEASUREMENT"]["status"],
                    "NOT_MEASURED")
                self.assertEqual(
                    result["FULL_CAPACITY_LOADED_CONSTRUCTION"],
                    "NOT_MEASURED")
                self.assertTrue(any(
                    "maximum_capacity_and_ram:" in blocker
                    for blocker in result["code_blockers"]))

    def test_capacity_report_identity_mismatch_cannot_claim_host_peak(self):
        report = owner_report()
        policy = acceptance_policy()
        policy_raw = encoded(policy)
        report_raw = encoded(report)
        physical = real_swap_evidence(report_raw, policy_raw)
        physical_raw = encoded(physical)
        campaign = physical_campaign_evidence(policy_raw)
        campaign_raw = encoded(campaign)
        modifications = {
            "record_source": lambda record: record.update(source_sha="b" * 40),
            "record_policy": lambda record: record.update(
                policy_sha256="f" * 64),
            "record_target": lambda record: record.update(
                target={"partuuid": "f13428f6-02",
                        "size_bytes": TARGET["size_bytes"]}),
            "record_digest": lambda record: record.update(
                evidence_sha256="f" * 64),
        }
        for name, damage in modifications.items():
            with self.subTest(case=name):
                evidence = current_evidence(
                    report_raw, policy_raw, physical_raw, campaign_raw)
                damage(evidence["release_evidence"]["maximum_capacity_and_ram"])
                result = EVALUATOR.evaluate_release(
                    SOURCE, report, report_raw, evidence, policy, policy_raw,
                    physical, physical_raw, campaign, campaign_raw)
                self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
                self.assertEqual(result["METADATA_RAM_MEASUREMENT"]["status"],
                                 "NOT_MEASURED", (name, result["code_blockers"]))
                self.assertEqual(result["FULL_CAPACITY_LOADED_CONSTRUCTION"],
                                 "NOT_MEASURED")

    def test_robust_ram_medians_accept_isolated_noise_without_new_gates(self):
        report = owner_report()
        policy = acceptance_policy()
        report_raw = encoded(report)
        policy_raw = encoded(policy)
        physical = real_swap_evidence(report_raw, policy_raw)
        physical_raw = encoded(physical)
        campaign = physical_campaign_evidence(policy_raw)
        capacity = campaign["capacity_and_ram"]
        trace = capacity["metadata_ram_trace"]
        trace["samples"][0]["mem_available_kib"] -= 1
        trace["samples"][-1]["mem_available_kib"] -= 1
        trace["samples"][-1]["s_unreclaim_kib"] += 1
        trace["samples"][-1]["vmalloc_used_kib"] += 1
        reseal_synthetic_ram_trace_artifact(campaign)
        campaign_raw = encoded(campaign)
        evidence = current_evidence(
            report_raw, policy_raw, physical_raw, campaign_raw)
        result = EVALUATOR.evaluate_release(
            SOURCE, report, report_raw, evidence, policy, policy_raw,
            physical, physical_raw, campaign, campaign_raw)
        measured = result["METADATA_RAM_MEASUREMENT"]
        self.assertEqual(measured["status"], "MEASURED_WITHIN_LIMIT",
                         result["code_blockers"])
        self.assertEqual(measured["observed_peak_ram_bytes"],
                         900 * 1024 * 1024)
        self.assertEqual(measured["initialization_peak_ram_bytes"],
                         400 * 1024 * 1024)
        self.assertEqual(measured["initialization_samples"], 2)
        self.assertEqual(measured["steady_peak_ram_bytes"],
                         800 * 1024 * 1024)
        self.assertEqual(measured["steady_samples"], 2)
        self.assertEqual(measured["gc_peak_ram_bytes"],
                         900 * 1024 * 1024)
        self.assertEqual(measured["gc_samples"], 2)
        self.assertEqual(measured["teardown_recovery"],
                         "MEASURED_RECOVERED")
        self.assertEqual(measured["teardown_recovery_samples"], 11)
        self.assertEqual(measured["teardown_recovery_span_ns"],
                         1_000_000_000)
        estimate = result["CAPACITY_INDEX_ESTIMATE"]
        self.assertEqual(estimate["status"], "PREDICTED_ONLY")
        self.assertEqual(estimate["logical_pages"], 27080192)
        self.assertEqual(estimate["logical_mapper_bytes"], 110920466432)
        self.assertEqual(estimate["physical_blocks"], 30465536)
        self.assertEqual(estimate["segment_count"], 119006)
        self.assertEqual(estimate["array_count"], 17)
        self.assertEqual(estimate["payload_bytes"], 128804134)
        self.assertEqual(estimate["page_rounded_bytes"], 128851968)
        self.assertEqual(
            result["ALLOCATION_FAILURE_COVERAGE"],
            "SEPARATE_NOT_CONSTRUCTION_EVIDENCE")
        self.assertEqual(result["FULL_CAPACITY_LOADED_CONSTRUCTION"],
                         "SAMPLED_LOADED_HOST")

    def test_missing_host_campaign_does_not_inherit_allocation_test_success(self):
        report = owner_report()
        policy = acceptance_policy()
        report_raw = encoded(report)
        policy_raw = encoded(policy)
        physical = real_swap_evidence(report_raw, policy_raw)
        physical_raw = encoded(physical)
        evidence = current_evidence(report_raw, policy_raw, physical_raw)
        result = EVALUATOR.evaluate_release(
            SOURCE, report, report_raw, evidence, policy, policy_raw,
            physical, physical_raw)
        self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertEqual(result["METADATA_RAM_MEASUREMENT"]["status"],
                         "NOT_MEASURED")
        self.assertIsNone(
            result["METADATA_RAM_MEASUREMENT"]["observed_peak_ram_bytes"])
        self.assertEqual(result["FULL_CAPACITY_LOADED_CONSTRUCTION"],
                         "NOT_MEASURED")
        estimate = result["CAPACITY_INDEX_ESTIMATE"]
        self.assertEqual(estimate["status"], "PREDICTED_ONLY")
        self.assertEqual(estimate["logical_pages"], 27080192)
        self.assertEqual(estimate["logical_mapper_bytes"], 110920466432)
        self.assertEqual(estimate["page_rounded_bytes"], 128851968)
        self.assertEqual(result["ALLOCATION_FAILURE_COVERAGE"],
                         "SEPARATE_NOT_CONSTRUCTION_EVIDENCE")

    def test_capacity_index_estimate_uses_checked_exact_arithmetic(self):
        validator = EVALUATOR.RAM_TRACE_VALIDATOR
        estimate = validator["capacity_index_estimate"](
            27080192, 30465536, size_t_max=validator["MAX_UINT64"])
        self.assertEqual(estimate, {
            "array_count": 17,
            "payload_bytes": 128804134,
            "page_rounded_bytes": 128851968,
        })
        self.assertIsNone(validator["capacity_index_estimate"](
            3817748224, 0xffffff00, size_t_max=(1 << 32) - 1))
        self.assertIsNone(validator["capacity_index_estimate"](
            27080192, 30465535, size_t_max=validator["MAX_UINT64"]))

    def test_mutable_campaign_object_cannot_substitute_sealed_bytes(self):
        report = owner_report()
        policy = acceptance_policy()
        report_raw = encoded(report)
        policy_raw = encoded(policy)
        physical = real_swap_evidence(report_raw, policy_raw)
        physical_raw = encoded(physical)
        campaign = physical_campaign_evidence(policy_raw)
        campaign_raw = encoded(campaign)
        evidence = current_evidence(
            report_raw, policy_raw, physical_raw, campaign_raw)
        campaign["sealed_at_utc"] = "2026-11-04T00:00:00+00:00"
        result = EVALUATOR.evaluate_release(
            SOURCE, report, report_raw, evidence, policy, policy_raw,
            physical, physical_raw, campaign, campaign_raw)
        self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertEqual(result["METADATA_RAM_MEASUREMENT"]["status"],
                         "NOT_MEASURED")
        self.assertTrue(any(
            "sealed campaign object differs from artifact bytes" in blocker
            for blocker in result["code_blockers"]))
        self.assertFalse(any(
            "observation predates sealed campaign" in blocker
            for blocker in result["code_blockers"]))

    def test_serialized_owner_report_is_authoritative(self):
        policy = acceptance_policy()
        policy_raw = encoded(policy)
        serialized_report = owner_report()
        serialized_report["overall"] = "FAIL"
        report_raw = encoded(serialized_report)
        report = owner_report()
        physical = real_swap_evidence(report_raw, policy_raw)
        physical_raw = encoded(physical)
        campaign = physical_campaign_evidence(policy_raw)
        campaign_raw = encoded(campaign)
        evidence = current_evidence(
            report_raw, policy_raw, physical_raw, campaign_raw)

        result = EVALUATOR.evaluate_release(
            SOURCE, report, report_raw, evidence, policy, policy_raw,
            physical, physical_raw, campaign, campaign_raw)
        self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertTrue(any(
            "owner qualification report: parsed object differs from "
            "serialized bytes" in blocker
            for blocker in result["code_blockers"]))

    def test_serialized_policy_cannot_be_paired_with_larger_ram_limit(self):
        report = owner_report()
        report_raw = encoded(report)
        frozen_policy = acceptance_policy()
        policy_raw = encoded(frozen_policy)
        policy = copy.deepcopy(frozen_policy)
        policy["physical_qualification"]["acceptance"]["sustained"][
            "metadata_and_target_peak_ram_bytes_max"] *= 2
        physical = real_swap_evidence(report_raw, policy_raw)
        physical_raw = encoded(physical)
        campaign = physical_campaign_evidence(policy_raw)
        campaign_raw = encoded(campaign)
        evidence = current_evidence(
            report_raw, policy_raw, physical_raw, campaign_raw)

        result = EVALUATOR.evaluate_release(
            SOURCE, report, report_raw, evidence, policy, policy_raw,
            physical, physical_raw, campaign, campaign_raw)
        self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertEqual(result["METADATA_RAM_MEASUREMENT"]["status"],
                         "NOT_MEASURED")
        self.assertEqual(
            result["METADATA_RAM_MEASUREMENT"]["limit_bytes"],
            frozen_policy["physical_qualification"]["acceptance"][
                "sustained"]["metadata_and_target_peak_ram_bytes_max"])
        self.assertTrue(any(
            "production acceptance policy: parsed object differs from "
            "serialized bytes" in blocker
            for blocker in result["code_blockers"]))

    def test_serialized_real_swap_evidence_is_authoritative(self):
        report = owner_report()
        policy = acceptance_policy()
        report_raw = encoded(report)
        policy_raw = encoded(policy)
        physical = real_swap_evidence(report_raw, policy_raw)
        serialized_physical = copy.deepcopy(physical)
        serialized_physical["status"] = "FAIL"
        physical_raw = encoded(serialized_physical)
        campaign = physical_campaign_evidence(policy_raw)
        campaign_raw = encoded(campaign)
        evidence = current_evidence(
            report_raw, policy_raw, physical_raw, campaign_raw)

        result = EVALUATOR.evaluate_release(
            SOURCE, report, report_raw, evidence, policy, policy_raw,
            physical, physical_raw, campaign, campaign_raw)
        self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertTrue(any(
            "persistent real-swap evidence: parsed object differs from "
            "serialized bytes" in blocker
            for blocker in result["code_blockers"]))

    def test_serialized_cold_boot_arm_evidence_is_authoritative(self):
        report = owner_report()
        policy = acceptance_policy()
        report_raw = encoded(report)
        policy_raw = encoded(policy)
        physical = real_swap_evidence(report_raw, policy_raw)
        physical_raw = encoded(physical)
        campaign = physical_campaign_evidence(policy_raw)
        campaign_raw = encoded(campaign)
        arm_raw = cold_boot_arm_evidence_raw(
            expected_module_source_sha="b" * 40)
        evidence = current_evidence(
            report_raw, policy_raw, physical_raw, campaign_raw, arm_raw)
        valid_arm = EVALUATOR.parse_env_strict(cold_boot_arm_evidence_raw())

        result = EVALUATOR.evaluate_release(
            SOURCE, report, report_raw, evidence, policy, policy_raw,
            physical, physical_raw, campaign, campaign_raw,
            None, None, valid_arm, arm_raw)
        self.assertEqual(result["DEPLOYMENT_PRODUCTION_READY"], "BLOCKED")
        self.assertTrue(any(
            "cold-boot arm evidence: parsed object differs from serialized "
            "bytes" in blocker
            for blocker in result["deployment_blockers"]))

    def test_malformed_campaign_top_level_blocks_without_exception(self):
        report = owner_report()
        policy = acceptance_policy()
        report_raw = encoded(report)
        policy_raw = encoded(policy)
        physical = real_swap_evidence(report_raw, policy_raw)
        physical_raw = encoded(physical)
        campaign = physical_campaign_evidence(policy_raw)
        campaign_raw = b"[]\n"
        evidence = current_evidence(
            report_raw, policy_raw, physical_raw, campaign_raw)

        result = EVALUATOR.evaluate_release(
            SOURCE, report, report_raw, evidence, policy, policy_raw,
            physical, physical_raw, campaign, campaign_raw)
        self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertEqual(result["METADATA_RAM_MEASUREMENT"]["status"],
                         "NOT_MEASURED")
        self.assertTrue(any(
            "sealed campaign evidence bytes have invalid top level" in blocker
            for blocker in result["code_blockers"]))

        nested_raw = (
            b'{"nested":' + b"[" * 10000 + b"0" +
            b"]" * 10000 + b"}\n")
        evidence = current_evidence(
            report_raw, policy_raw, physical_raw, nested_raw)
        result = EVALUATOR.evaluate_release(
            SOURCE, report, report_raw, evidence, policy, policy_raw,
            physical, physical_raw, campaign, nested_raw)
        self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertEqual(result["METADATA_RAM_MEASUREMENT"]["status"],
                         "NOT_MEASURED")
        self.assertTrue(any(
            "sealed campaign evidence bytes are malformed" in blocker
            for blocker in result["code_blockers"]))

    def test_oversized_decimal_cold_boot_fields_block_without_exception(self):
        report = owner_report()
        policy = acceptance_policy()
        report_raw = encoded(report)
        policy_raw = encoded(policy)
        physical = real_swap_evidence(report_raw, policy_raw)
        physical_raw = encoded(physical)
        campaign = physical_campaign_evidence(policy_raw)
        campaign_raw = encoded(campaign)
        huge_decimal = "9" * 5000
        arm_raw = cold_boot_arm_evidence_raw(
            expected_target_size_bytes=huge_decimal)
        arm = EVALUATOR.parse_env_strict(arm_raw)
        evidence = current_evidence(
            report_raw, policy_raw, physical_raw, campaign_raw, arm_raw)

        result = EVALUATOR.evaluate_release(
            SOURCE, report, report_raw, evidence, policy, policy_raw,
            physical, physical_raw, campaign, campaign_raw,
            None, None, arm, arm_raw)
        self.assertEqual(result["DEPLOYMENT_PRODUCTION_READY"], "BLOCKED")
        self.assertTrue(any(
            "cold-boot arm authorized target identity mismatch" in blocker
            for blocker in result["deployment_blockers"]))

        cold_raw = cold_boot_evidence_raw(dm_logical_bytes=huge_decimal)
        cold = EVALUATOR.parse_env_strict(cold_raw)
        arm_raw = cold_boot_arm_evidence_raw()
        arm = EVALUATOR.parse_env_strict(arm_raw)
        evidence = current_evidence(
            report_raw, policy_raw, physical_raw, campaign_raw, arm_raw)
        reboot = evidence["release_evidence"]["owner_observed_reboot"]
        reboot.update(
            status="PASS", observed=True, overall="PASS",
            evidence_sha256=hashlib.sha256(cold_raw).hexdigest())
        result = EVALUATOR.evaluate_release(
            SOURCE, report, report_raw, evidence, policy, policy_raw,
            physical, physical_raw, campaign, campaign_raw,
            cold, cold_raw, arm, arm_raw)
        self.assertEqual(result["COLD_BOOT_OBSERVED"], "NO")
        self.assertTrue(any(
            "mapper capacity differs from authorized target" in blocker
            for blocker in result["cold_boot_blockers"]))

    def test_direct_evidence_inputs_are_bounded_and_nonthrowing(self):
        with self.assertRaises(EVALUATOR.EvidenceError):
            EVALUATOR.parse_env_strict(
                b"schema=" +
                b"x" * EVALUATOR.MAX_ENV_EVIDENCE_INPUT_BYTES + b"\n")

        long_key = b"a" * 4096
        duplicate_key_evidence = (
            long_key + b"=first\n" + long_key + b"=second\n")
        with self.assertRaises(EVALUATOR.EvidenceError) as failure:
            EVALUATOR.parse_env_strict(duplicate_key_evidence)
        self.assertLess(len(str(failure.exception)), 400)
        self.assertIn("(truncated)", str(failure.exception))

        with mock.patch.object(
                EVALUATOR, "_same_json_value",
                side_effect=RecursionError("synthetic nesting")):
            with self.assertRaisesRegex(
                    EVALUATOR.EvidenceError, "nesting exceeds"):
                EVALUATOR._bound_json_object(
                    {}, b"{}\n", "synthetic nested evidence")

        report = owner_report()
        policy = acceptance_policy()
        report_raw = encoded(report)
        policy_raw = encoded(policy)
        physical = real_swap_evidence(report_raw, policy_raw)
        physical_raw = encoded(physical)
        campaign = physical_campaign_evidence(policy_raw)
        campaign_raw = encoded(campaign)
        evidence = current_evidence(
            report_raw, policy_raw, physical_raw, campaign_raw)

        result = EVALUATOR.evaluate_release(
            SOURCE, report, report_raw, evidence, policy, policy_raw,
            physical, physical_raw, campaign, "not-bytes")
        self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertEqual(result["METADATA_RAM_MEASUREMENT"]["status"],
                         "NOT_MEASURED")
        self.assertTrue(any(
            "sealed campaign evidence bytes are invalid" in blocker
            for blocker in result["code_blockers"]))

    def test_nested_campaign_numeric_types_must_remain_exact(self):
        report = owner_report()
        policy = acceptance_policy()
        report_raw = encoded(report)
        policy_raw = encoded(policy)
        physical = real_swap_evidence(report_raw, policy_raw)
        physical_raw = encoded(physical)

        target_binding_refusal = (
            "phase=qualification_target_binding "
            "failed_evidence_field=qualification_target_binding "
            "expected_schema_class=current_physical_target_parent_exact "
            "observed_schema_class=invalid_incomplete_or_mismatched")
        changes = {
            "ram_summary": (
                lambda campaign: campaign["capacity_and_ram"][
                    "metadata_ram_summary"].update(
                        gc_peak_ram_bytes=float(900 * 1024 * 1024)),
                "sealed campaign RAM trace summary does not match raw samples"),
            "target_observation": (
                lambda campaign: campaign["qualification_target_binding"][
                    "observed"].update(
                        physical_device_bytes=float(TARGET["size_bytes"])),
                target_binding_refusal),
            "target_observation_boolean": (
                lambda campaign: campaign["qualification_target_binding"][
                    "observed"].update(physical_device_bytes=True),
                target_binding_refusal),
            "target_observation_missing": (
                lambda campaign: campaign["qualification_target_binding"][
                    "observed"].pop("physical_device_bytes"),
                target_binding_refusal),
            "target_parent_missing": (
                lambda campaign: campaign["qualification_target_binding"][
                    "observed"].pop("parent_transport"),
                target_binding_refusal),
        }
        for name, (damage, expected) in changes.items():
            with self.subTest(case=name):
                campaign = physical_campaign_evidence(policy_raw)
                damage(campaign)
                campaign_raw = encoded(campaign)
                evidence = current_evidence(
                    report_raw, policy_raw, physical_raw, campaign_raw)
                result = EVALUATOR.evaluate_release(
                    SOURCE, report, report_raw, evidence, policy, policy_raw,
                    physical, physical_raw, campaign, campaign_raw)
                self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
                self.assertEqual(result["release_verdict"], "BLOCKED")
                self.assertEqual(
                    result["METADATA_RAM_MEASUREMENT"]["status"],
                    "NOT_MEASURED")
                self.assertTrue(any(
                    expected in blocker for blocker in result["code_blockers"]),
                    (name, result["code_blockers"]))

    def test_real_swap_numeric_fields_require_exact_integer_types(self):
        report = owner_report()
        policy = acceptance_policy()
        report_raw = encoded(report)
        policy_raw = encoded(policy)
        physical = real_swap_evidence(report_raw, policy_raw)
        numeric_value = physical["cycles_requested"]
        physical["cycles_requested"] = float(numeric_value)
        physical["result"]["cycles_requested"] = float(numeric_value)
        physical_raw = encoded(physical)
        campaign = physical_campaign_evidence(policy_raw)
        campaign_raw = encoded(campaign)
        evidence = current_evidence(
            report_raw, policy_raw, physical_raw, campaign_raw)

        result = EVALUATOR.evaluate_release(
            SOURCE, report, report_raw, evidence, policy, policy_raw,
            physical, physical_raw, campaign, campaign_raw)
        self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertTrue(any(
            "nested result cycles_requested is not an exact integer" in blocker
            for blocker in result["code_blockers"]))

    def test_campaign_raw_numeric_type_mismatch_is_not_authenticated(self):
        report = owner_report()
        policy = acceptance_policy()
        report_raw = encoded(report)
        policy_raw = encoded(policy)
        physical = real_swap_evidence(report_raw, policy_raw)
        physical_raw = encoded(physical)
        campaign = physical_campaign_evidence(policy_raw)
        campaign_raw = encoded(campaign)
        count_bytes = f'"record_count":{campaign["record_count"]}'.encode()
        typed_raw = campaign_raw.replace(
            count_bytes, count_bytes + b".0", 1)
        self.assertNotEqual(typed_raw, campaign_raw)
        evidence = current_evidence(
            report_raw, policy_raw, physical_raw, typed_raw)
        result = EVALUATOR.evaluate_release(
            SOURCE, report, report_raw, evidence, policy, policy_raw,
            physical, physical_raw, campaign, typed_raw)
        self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertEqual(result["METADATA_RAM_MEASUREMENT"]["status"],
                         "NOT_MEASURED")
        self.assertTrue(any(
            "sealed campaign object differs from artifact bytes" in blocker
            for blocker in result["code_blockers"]))

    def test_strict_json_rejects_nonfinite_and_overflow_exponents(self):
        with TemporaryDirectory(prefix="swapz-ram-json-") as directory:
            path = Path(directory) / "evidence.json"
            for number in (
                    "NaN", "Infinity", "-Infinity", "1e999",
                    str((1 << 64)), str(-(1 << 64)), "9" * 5000):
                with self.subTest(number=number):
                    path.write_text('{"value":' + number + '}')
                    with self.assertRaises(EVALUATOR.EvidenceError):
                        EVALUATOR.load_json_strict(path)

            path.write_bytes(
                b'{"value":' + b"[" * 10000 + b"0" +
                b"]" * 10000 + b"}\n")
            with self.assertRaisesRegex(
                    EVALUATOR.EvidenceError, "nesting exceeds validation depth"):
                EVALUATOR.load_json_strict(path)

            # The top-level object contributes one container level.
            bounded = EVALUATOR.MAX_JSON_NESTING_DEPTH - 1
            path.write_bytes(
                b'{"value":' + b"[" * bounded + b"0" +
                b"]" * bounded + b"}\n")
            parsed, _raw = EVALUATOR.load_json_strict(path)
            self.assertIn("value", parsed)

            # Bracket characters inside JSON strings do not count as
            # container nesting.
            path.write_text('{"value":"' + "[" * 10000 + "}" * 10000 + '"}')
            parsed, _raw = EVALUATOR.load_json_strict(path)
            self.assertEqual(len(parsed["value"]), 20000)

    def test_unresolved_critical_issue_blocks_code_readiness(self):
        report = owner_report()
        policy = acceptance_policy()
        for bad_count in (1, -1, False, "0", None):
            with self.subTest(count=bad_count):
                evidence = current_evidence(encoded(report), encoded(policy))
                evidence["release_evidence"]["unresolved_critical_issues"][
                    "count"] = bad_count
                result = evaluate(report, evidence, policy)
                self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
                self.assertTrue(any(
                    "unresolved critical correctness issue count/list is inconsistent"
                    in blocker for blocker in result["code_blockers"]))

    def test_owner_report_stage_set_order_status_and_exit_are_exact(self):
        policy = acceptance_policy()

        report = owner_report()
        report["stages"][-1]["name"] = report["stages"][0]["name"]
        result = evaluate(report, policy=policy)
        self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertTrue(any(
            "stage set/order is not exactly canonical" in blocker
            for blocker in result["code_blockers"]))

        report = owner_report()
        report["stages"][2]["exit_code"] = 1
        result = evaluate(report, policy=policy)
        self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertTrue(any(
            "PASS with exit code 0" in blocker
            for blocker in result["code_blockers"]))

        report = owner_report()
        report["stages"].append(
            {"name": "Unexpected stage", "status": "PASS", "exit_code": 0})
        result = evaluate(report, policy=policy)
        self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertTrue(any(
            "stage set/order is not exactly canonical" in blocker
            for blocker in result["code_blockers"]))

    def test_owner_artifact_hash_record_rejects_unknown_fields(self):
        report = owner_report()
        report["qualified_artifacts"]["unexpected"] = "field"
        result = evaluate(report)
        self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertTrue(any(
            "artifact hash record is non-canonical" in blocker
            for blocker in result["code_blockers"]))

    def test_deployment_evidence_does_not_backfill_code_readiness(self):
        report = owner_report()
        policy = acceptance_policy()
        evidence = current_evidence(encoded(report), encoded(policy))
        evidence["release_evidence"]["owned_nullblk_qualification"]["status"] = "IN_PROGRESS"
        result = evaluate(report, evidence, policy)
        self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertEqual(result["DEPLOYMENT_PRODUCTION_READY"], "BLOCKED")
        self.assertTrue(any(
            "code production-readiness" in blocker
            for blocker in result["deployment_blockers"]))

    def test_installed_bytes_and_armed_harness_are_deployment_gates(self):
        report = owner_report()
        policy = acceptance_policy()
        evidence = current_evidence(encoded(report), encoded(policy))
        evidence["release_evidence"]["installed_artifact_identity"]["installed"] = False
        evidence["release_evidence"]["cold_boot_harness"]["armed"] = False
        result = evaluate(report, evidence, policy)
        self.assertEqual(result["CODE_PRODUCTION_READY"], "PASS")
        self.assertEqual(result["DEPLOYMENT_PRODUCTION_READY"], "BLOCKED")
        self.assertEqual(result["PRODUCTION_READY_FOR_OWNER_REBOOT"], "NO")
        self.assertTrue(any(
            "installed bytes" in blocker for blocker in result["deployment_blockers"]))
        self.assertTrue(any(
            "not armed" in blocker for blocker in result["deployment_blockers"]))

    def test_real_swap_requires_persistent_evidence_and_exact_digest_binding(self):
        report = owner_report()
        policy = acceptance_policy()
        report_raw = encoded(report)
        policy_raw = encoded(policy)
        physical = real_swap_evidence(report_raw, policy_raw)
        raw = encoded(physical)
        evidence = current_evidence(report_raw, policy_raw, raw)

        missing = EVALUATOR.evaluate_release(
            SOURCE, report, report_raw, evidence, policy, policy_raw)
        self.assertEqual(missing["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertTrue(any(
            "persistent physical evidence is missing" in blocker
            for blocker in missing["code_blockers"]))

        evidence["release_evidence"]["real_linux_swap"]["evidence_sha256"] = (
            "9" * 64)
        mismatched = EVALUATOR.evaluate_release(
            SOURCE, report, report_raw, evidence, policy, policy_raw,
            physical, raw)
        self.assertEqual(mismatched["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertTrue(any(
            "persistent evidence digest binding mismatch" in blocker
            for blocker in mismatched["code_blockers"]))

    def test_real_swap_persistent_evidence_binds_nested_result_and_helpers(self):
        report = owner_report()
        policy = acceptance_policy()
        report_raw = encoded(report)
        policy_raw = encoded(policy)
        for name, key, value in (
                ("execution-control", "physical_execution_control_sha256", "bad"),
                ("helper", "helper_sha256", "5" * 64),
                ("oracle", "oracle_sha256", "6" * 64),
                ("cycles", "cycles_passed", 1),
                ("owner-report", "qualification_report_sha256", "7" * 64)):
            with self.subTest(name=name):
                physical = real_swap_evidence(report_raw, policy_raw)
                physical["result"][key] = value
                raw = encoded(physical)
                evidence = current_evidence(report_raw, policy_raw, raw)
                result = EVALUATOR.evaluate_release(
                    SOURCE, report, report_raw, evidence, policy, policy_raw,
                    physical, raw)
                self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")

    def test_real_swap_private_executor_must_be_distinct_and_installed_locked(self):
        report = owner_report()
        policy = acceptance_policy()
        report_raw = encoded(report)
        policy_raw = encoded(policy)

        aliased = real_swap_evidence(report_raw, policy_raw)
        aliased["physical_execution_control_sha256"] = ARTIFACTS[
            "formatter_sha256"]
        aliased["result"]["physical_execution_control_sha256"] = ARTIFACTS[
            "formatter_sha256"]
        raw = encoded(aliased)
        evidence = current_evidence(report_raw, policy_raw, raw)
        result = EVALUATOR.evaluate_release(
            SOURCE, report, report_raw, evidence, policy, policy_raw,
            aliased, raw)
        self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertTrue(any(
            "private execution control aliases installed formatter" in blocker
            for blocker in result["code_blockers"]))

        unlocked = real_swap_evidence(report_raw, policy_raw)
        unlocked["installed_control_privileged_execution_enabled"] = True
        unlocked["result"][
            "installed_control_privileged_execution_enabled"] = True
        raw = encoded(unlocked)
        evidence = current_evidence(report_raw, policy_raw, raw)
        result = EVALUATOR.evaluate_release(
            SOURCE, report, report_raw, evidence, policy, policy_raw,
            unlocked, raw)
        self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertTrue(any(
            "installed production control was not runtime-locked" in blocker
            for blocker in result["code_blockers"]))

    def test_real_swap_persistent_evidence_requires_fresh_ids_and_matching_envelope(self):
        report = owner_report()
        policy = acceptance_policy()
        report_raw = encoded(report)
        policy_raw = encoded(policy)
        physical = real_swap_evidence(report_raw, policy_raw)
        nested = physical["result"]
        nested["cycles"][1]["run_id"] = nested["cycles"][0]["run_id"]
        nested["cycles"][1]["linux_swap_uuid"] = nested["cycles"][0][
            "linux_swap_uuid"]
        physical["cycles"] = copy.deepcopy(nested["cycles"])
        raw = encoded(physical)
        evidence = current_evidence(report_raw, policy_raw, raw)
        result = EVALUATOR.evaluate_release(
            SOURCE, report, report_raw, evidence, policy, policy_raw,
            physical, raw)
        self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertTrue(any(
            "reused a transaction run_id" in blocker
            for blocker in result["code_blockers"]))
        self.assertTrue(any(
            "reused a Linux swap UUID" in blocker
            for blocker in result["code_blockers"]))

        physical = real_swap_evidence(report_raw, policy_raw)
        physical["workload_mib"] += 1
        raw = encoded(physical)
        evidence = current_evidence(report_raw, policy_raw, raw)
        result = EVALUATOR.evaluate_release(
            SOURCE, report, report_raw, evidence, policy, policy_raw,
            physical, raw)
        self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertTrue(any(
            "persistent evidence/result mismatch for workload_mib" in blocker
            for blocker in result["code_blockers"]))

        physical = real_swap_evidence(report_raw, policy_raw)
        physical["result"]["target_device"] = "invalid-device"
        raw = encoded(physical)
        evidence = current_evidence(report_raw, policy_raw, raw)
        result = EVALUATOR.evaluate_release(
            SOURCE, report, report_raw, evidence, policy, policy_raw,
            physical, raw)
        self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertTrue(any(
            "target device identity is invalid" in blocker
            for blocker in result["code_blockers"]))

        physical = real_swap_evidence(report_raw, policy_raw)
        physical["target_device"] = "8:2"
        raw = encoded(physical)
        evidence = current_evidence(report_raw, policy_raw, raw)
        result = EVALUATOR.evaluate_release(
            SOURCE, report, report_raw, evidence, policy, policy_raw,
            physical, raw)
        self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertTrue(any(
            "persistent evidence/result mismatch for target_device" in blocker
            for blocker in result["code_blockers"]))

    def test_real_swap_persistent_evidence_binds_exact_target_byte_size(self):
        report = owner_report()
        policy = acceptance_policy()
        report_raw = encoded(report)
        policy_raw = encoded(policy)
        physical = real_swap_evidence(report_raw, policy_raw)
        wrong_size = TARGET["size_bytes"] + 4096
        physical["target_size_bytes"] = wrong_size
        physical["result"]["target_size_bytes"] = wrong_size
        raw = encoded(physical)
        evidence = current_evidence(report_raw, policy_raw, raw)
        result = EVALUATOR.evaluate_release(
            SOURCE, report, report_raw, evidence, policy, policy_raw,
            physical, raw)
        self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertTrue(any(
            "authorized target identity mismatch" in blocker
            for blocker in result["code_blockers"]))

    def test_sustained_physical_requires_sealed_campaign_evidence(self):
        report = owner_report()
        policy = acceptance_policy()
        report_raw = encoded(report)
        policy_raw = encoded(policy)
        physical = real_swap_evidence(report_raw, policy_raw)
        physical_raw = encoded(physical)
        campaign = physical_campaign_evidence(policy_raw)
        campaign_raw = encoded(campaign)
        evidence = current_evidence(
            report_raw, policy_raw, physical_raw, campaign_raw)

        missing = EVALUATOR.evaluate_release(
            SOURCE, report, report_raw, evidence, policy, policy_raw,
            physical, physical_raw)
        self.assertEqual(missing["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertTrue(any(
            "persistent campaign evidence is missing" in blocker
            for blocker in missing["code_blockers"]))

        evidence["release_evidence"]["sustained_physical_performance"][
            "evidence_sha256"] = "8" * 64
        mismatched = EVALUATOR.evaluate_release(
            SOURCE, report, report_raw, evidence, policy, policy_raw,
            physical, physical_raw, campaign, campaign_raw)
        self.assertEqual(mismatched["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertTrue(any(
            "campaign evidence digest binding mismatch" in blocker
            for blocker in mismatched["code_blockers"]))

    def test_sealed_campaign_binds_source_target_policy_and_tooling(self):
        report = owner_report()
        policy = acceptance_policy()
        policy_raw = encoded(policy)

        mutations = (
            ("source",
             lambda value: value.__setitem__("source_sha", "b" * 40),
             "metric=source_sha "
             "expected_source_identity_class=release_source "
             "observed_source_identity_class=mismatch"),
            ("target",
             lambda value: value["target"].__setitem__(
                 "device_bytes", TARGET["size_bytes"] + 4096),
             "authorized target binding mismatch"),
            ("policy",
             lambda value: value["policy"]["acceptance_manifest"].__setitem__(
                 "sha256", "8" * 64),
             "production policy binding mismatch"),
            ("stability",
             lambda value: value["host_stability"].__setitem__(
                 "status", "CHANGED"),
             "host stability is not STABLE"),
            ("sealer",
             lambda value: value["policy"]["evidence_sealer"].__setitem__(
                 "sha256", "9" * 64),
             "evidence_sealer digest differs from current source"),
            ("pair-target-binding",
             lambda value: value["qualification_target_binding"].__setitem__(
                 "consistent", False),
             ("phase=qualification_target_binding "
              "failed_evidence_field=qualification_target_binding "
              "expected_schema_class=current_physical_target_parent_exact "
              "observed_schema_class=invalid_incomplete_or_mismatched")),
        )
        for name, mutate, expected in mutations:
            with self.subTest(name=name):
                campaign = physical_campaign_evidence(policy_raw)
                mutate(campaign)
                result = evaluate(
                    report=report, policy=policy, campaign=campaign)
                self.assertEqual(
                    result["CODE_PRODUCTION_READY"], "BLOCKED")
                self.assertTrue(any(
                    expected in blocker
                    for blocker in result["code_blockers"]))

    def test_nested_duplicate_campaign_keys_block_without_disclosure(self):
        private_key = "/private/campaign/serial-WWN-never-publish"
        report = owner_report()
        policy = acceptance_policy()
        report_raw = encoded(report)
        policy_raw = encoded(policy)
        physical = real_swap_evidence(report_raw, policy_raw)
        physical_raw = encoded(physical)
        campaign = physical_campaign_evidence(policy_raw)
        campaign_raw = encoded(campaign)
        nested_anchor = b'"host_stability":{"checks":{'
        self.assertIn(nested_anchor, campaign_raw)
        forged_campaign_raw = campaign_raw.replace(
            nested_anchor,
            nested_anchor + (
                f'"{private_key}":1,"{private_key}":2,').encode(),
            1)
        evidence = current_evidence(
            report_raw, policy_raw, physical_raw, forged_campaign_raw)
        result = EVALUATOR.evaluate_release(
            SOURCE, report, report_raw, evidence, policy, policy_raw,
            physical, physical_raw, campaign, forged_campaign_raw)
        self.assertEqual(result["release_verdict"], "BLOCKED")
        diagnostics = "\n".join(result["code_blockers"])
        self.assertIn("observed_schema_class=duplicate_object_key", diagnostics)
        self.assertNotIn(private_key, diagnostics)

    def test_campaign_source_forgery_reports_identity_class_not_raw_sha(self):
        campaign = physical_campaign_evidence(encoded(acceptance_policy()))
        forged_source_sha = "b" * 40
        campaign["source_sha"] = forged_source_sha
        result = evaluate(campaign=campaign)
        self.assertEqual(result["release_verdict"], "BLOCKED")
        diagnostics = "\n".join(result["code_blockers"])
        self.assertIn(
            "metric=source_sha "
            "expected_source_identity_class=release_source "
            "observed_source_identity_class=mismatch", diagnostics)
        self.assertNotIn(forged_source_sha, diagnostics)
        self.assertNotIn(f"expected={SOURCE}", diagnostics)

    def test_strict_json_rejects_duplicate_policy_keys(self):
        with TemporaryDirectory(prefix="swapz-release-json-") as directory:
            path = Path(directory) / "acceptance.json"
            path.write_text(
                '{"schema":"swapz-production-acceptance-v1",'
                '"status":"FROZEN","status":"FROZEN",'
                '"primary_real_swap":{},'
                '"physical_qualification":{}}\n')
            with self.assertRaises(EVALUATOR.EvidenceError):
                EVALUATOR.load_json_strict(path)

    def test_reformatted_frozen_policy_is_not_canonical_evidence(self):
        policy = acceptance_policy()
        serialized_copy = (
            json.dumps(policy, sort_keys=True, separators=(",", ":")) +
            "\n").encode()
        self.assertNotEqual(
            serialized_copy,
            (ROOT / "docs/production-acceptance.json").read_bytes())
        with self.assertRaisesRegex(
                EVALUATOR.EvidenceError, "exact_typed_frozen_bytes"):
            EVALUATOR.validate_acceptance_policy(policy, serialized_copy)

    def test_self_declared_frozen_policy_cannot_raise_host_ram_limit(self):
        policy = acceptance_policy()
        policy["physical_qualification"]["acceptance"]["sustained"][
            "metadata_and_target_peak_ram_bytes_max"] *= 2
        result = evaluate(policy=policy)
        self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertEqual(result["METADATA_RAM_MEASUREMENT"]["status"],
                         "NOT_MEASURED")
        self.assertEqual(
            result["METADATA_RAM_MEASUREMENT"]["limit_bytes"], 1342177280)
        self.assertTrue(any(
            "differs from tracked frozen manifest" in blocker
            for blocker in result["code_blockers"]))
        self.assertTrue(any(
            "metric=metadata_and_target_peak_ram_bytes observed=unavailable "
            "limit=1342177280" in blocker
            for blocker in result["code_blockers"]))

    def test_seal_must_follow_host_after_capture(self):
        policy = acceptance_policy()
        campaign = physical_campaign_evidence(encoded(policy))
        campaign["sealed_at_utc"] = "2026-11-03T00:00:00+00:00"
        result = evaluate(policy=policy, campaign=campaign)
        self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertEqual(result["METADATA_RAM_MEASUREMENT"]["status"],
                         "NOT_MEASURED")
        self.assertTrue(any(
            "metric=sealed_at_utc" in blocker
            for blocker in result["code_blockers"]))

    def test_campaign_and_host_times_require_canonical_utc(self):
        policy = acceptance_policy()
        policy_raw = encoded(policy)
        campaign = physical_campaign_evidence(policy_raw)
        trace = campaign["capacity_and_ram"]["metadata_ram_trace"]
        binding = copy.deepcopy(
            campaign["capacity_and_ram"]["metadata_ram_host_binding"])
        binding["host_after_captured_at_utc"] = (
            "2026-11-03 00:00:10+00:00")
        with self.assertRaisesRegex(ValueError, "canonical UTC"):
            EVALUATOR.RAM_TRACE_VALIDATOR[
                "validate_metadata_ram_host_binding"](trace, binding)

        nanosecond_trace = sampled_metadata_ram_trace()
        nanosecond_trace["samples"][-1]["timestamp_utc"] = (
            "2026-11-03T00:00:03.900000001Z")
        EVALUATOR.RAM_TRACE_VALIDATOR["validate_metadata_ram_trace"](
            nanosecond_trace, source_sha=SOURCE,
            mapper_uuid=nanosecond_trace["mapper_uuid"],
            expected_peak_ram_bytes=900 * 1024 * 1024)
        nanosecond_binding = copy.deepcopy(
            campaign["capacity_and_ram"]["metadata_ram_host_binding"])
        nanosecond_binding["host_after_captured_at_utc"] = (
            "2026-11-03T00:00:03.900000000+00:00")
        with self.assertRaisesRegex(ValueError, "outside host snapshot window"):
            EVALUATOR.RAM_TRACE_VALIDATOR[
                "validate_metadata_ram_host_binding"](
                    nanosecond_trace, nanosecond_binding)

        for sealed_at in (
                "2026-11-03 00:00:11+00:00",
                "2026-11-03T00:00:11." + "1" * 10000 + "+00:00"):
            with self.subTest(sealed_at=sealed_at[:32]):
                malformed = physical_campaign_evidence(policy_raw)
                malformed["sealed_at_utc"] = sealed_at
                result = evaluate(policy=policy, campaign=malformed)
                self.assertEqual(
                    result["CODE_PRODUCTION_READY"], "BLOCKED")
                self.assertEqual(
                    result["METADATA_RAM_MEASUREMENT"]["status"],
                    "NOT_MEASURED")
                ram_blockers = [
                    blocker for blocker in result["code_blockers"]
                    if "sealed campaign RAM trace is invalid" in blocker]
                self.assertTrue(ram_blockers, result["code_blockers"])
                self.assertLess(max(map(len, ram_blockers)), 500)

    def test_campaign_report_cannot_predate_sealed_host_evidence(self):
        report = owner_report()
        policy = acceptance_policy()
        report_raw, policy_raw = encoded(report), encoded(policy)
        physical_raw = encoded(real_swap_evidence(report_raw, policy_raw))
        campaign = physical_campaign_evidence(policy_raw)
        campaign_raw = encoded(campaign)
        for record_name in (
                "maximum_capacity_and_ram",
                "sustained_physical_performance"):
            with self.subTest(record=record_name):
                evidence = current_evidence(
                    report_raw, policy_raw, physical_raw, campaign_raw)
                evidence["release_evidence"][record_name][
                    "observed_at_utc"] = "2026-11-03T00:00:10Z"
                result = evaluate(
                    report=report, evidence=evidence, policy=policy,
                    physical=json.loads(physical_raw), campaign=campaign)
                self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
                self.assertTrue(any(
                    f"{record_name}: observation predates sealed campaign"
                    in blocker for blocker in result["code_blockers"]))
                if record_name == "maximum_capacity_and_ram":
                    self.assertEqual(
                        result["METADATA_RAM_MEASUREMENT"]["status"],
                        "NOT_MEASURED")
                    self.assertEqual(
                        result["FULL_CAPACITY_LOADED_CONSTRUCTION"],
                        "NOT_MEASURED")

        nanosecond_campaign = physical_campaign_evidence(policy_raw)
        nanosecond_campaign["sealed_at_utc"] = (
            "2026-11-03T00:00:11.123456789+00:00")
        nanosecond_raw = encoded(nanosecond_campaign)
        evidence = current_evidence(
            report_raw, policy_raw, physical_raw, nanosecond_raw)
        evidence["release_evidence"]["maximum_capacity_and_ram"][
            "observed_at_utc"] = "2026-11-03T00:00:11.123456788Z"
        result = evaluate(
            report=report, evidence=evidence, policy=policy,
            physical=json.loads(physical_raw), campaign=nanosecond_campaign)
        self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertEqual(
            result["METADATA_RAM_MEASUREMENT"]["status"], "NOT_MEASURED")
        self.assertTrue(any(
            "observation predates sealed campaign" in blocker
            for blocker in result["code_blockers"]))

    def test_gc_binding_handles_many_ordered_activity_windows(self):
        # Rootless stress of the declared evidence bounds, with no loaded
        # target and no quadratic per-sample rescan of GC telemetry.
        windows = [{
            "start_monotonic_ns": 100 + index * 4,
            "end_monotonic_ns": 103 + index * 4,
            "gc_wall_ns": 1,
            "gc_victims": 1,
            "gc_pages": 1,
        } for index in range(2000)]
        trace = {"samples": [
            {"phase": "baseline", "monotonic_ns": 1},
            {"phase": "initialization", "monotonic_ns": 50},
            {"phase": "steady", "monotonic_ns": 90},
            *({"phase": "gc",
               "monotonic_ns": window["start_monotonic_ns"] + 1}
              for window in windows),
            {"phase": "teardown", "monotonic_ns": 9000},
        ]}
        binding = {
            "arm_started_monotonic_ns": 80,
            "arm_finished_monotonic_ns": 8500,
            "gc_activity_intervals": windows,
        }
        verify = EVALUATOR.RAM_TRACE_VALIDATOR[
            "validate_metadata_ram_arm_binding"]
        verify(trace, binding)
        trace["samples"][-2]["monotonic_ns"] = 100
        with self.assertRaisesRegex(
                ValueError, "GC sample chronology is invalid"):
            verify(trace, binding)

    def test_adversarial_ram_diagnostics_are_bounded(self):
        validator = EVALUATOR.RAM_TRACE_VALIDATOR[
            "validate_metadata_ram_trace"]
        for metric, invalid in (
                ("timestamp_utc", "private-data" * 10000),
                ("monotonic_ns", 1 << 100000),
                ("mem_available_kib", float("inf")),
                ("mapper_present", "private-data" * 10000)):
            with self.subTest(metric=metric):
                trace = sampled_metadata_ram_trace()
                trace["samples"][15][metric] = invalid
                with self.assertRaises(ValueError) as failure:
                    validator(
                        trace, source_sha=SOURCE,
                        mapper_uuid=trace["mapper_uuid"])
                self.assertLess(len(str(failure.exception)), 400)
                self.assertIn(
                    ("MemAvailable_kib" if metric == "mem_available_kib"
                     else metric), str(failure.exception))

        trace = sampled_metadata_ram_trace()
        with self.assertRaises(ValueError) as failure:
            validator(
                trace, source_sha=SOURCE, mapper_uuid=trace["mapper_uuid"],
                expected_peak_ram_bytes=1 << 100000)
        self.assertLess(len(str(failure.exception)), 400)
        self.assertIn("<integer_over_64_bits>", str(failure.exception))
        self.assertIn(
            f"maximum={EVALUATOR.RAM_TRACE_VALIDATOR['MAX_UINT64']}",
            str(failure.exception))

    def test_missing_host_peak_names_frozen_limit_and_required_samples(self):
        report = owner_report()
        policy = acceptance_policy()
        report_raw, policy_raw = encoded(report), encoded(policy)
        physical = real_swap_evidence(report_raw, policy_raw)
        physical_raw = encoded(physical)
        evidence = current_evidence(report_raw, policy_raw, physical_raw)
        verdict = EVALUATOR.evaluate_release(
            SOURCE, report, report_raw, evidence, policy, policy_raw,
            physical, physical_raw)
        self.assertEqual(verdict["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertTrue(any(
            "metric=metadata_and_target_peak_ram_bytes observed=unavailable "
            "limit=1342177280" in blocker and "verified teardown" in blocker
            for blocker in verdict["code_blockers"]))

    def test_policy_rejects_extra_top_level_fields(self):
        policy = acceptance_policy()
        policy["unreviewed"] = True
        with self.assertRaises(EVALUATOR.EvidenceError):
            EVALUATOR.validate_acceptance_policy(policy, encoded(policy))


    def test_cli_exit_code_tracks_full_release_verdict(self):
        with mock.patch.object(
                EVALUATOR, "evaluate_release",
                return_value={
                    "schema": "swapz-production-readiness-evaluation-v1",
                    "source_sha": SOURCE,
                    "release_verdict": "PASS",
                    "CODE_PRODUCTION_READY": "PASS",
                    "DEPLOYMENT_PRODUCTION_READY": "PASS",
                    "PRODUCTION_READY_FOR_OWNER_REBOOT": "PASS",
                    "COLD_BOOT_HARNESS": "ARMED",
                    "COLD_BOOT_OBSERVED": "PASS",
                    "code_blockers": [],
                    "deployment_blockers": [],
                }), \
                mock.patch.object(EVALUATOR, "load_json_strict",
                                  return_value=({}, b"{}")), \
                mock.patch.object(sys, "argv", [
                    str(EVALUATOR_PATH), "--source-sha", SOURCE,
                    "--test-results", "/tmp/test-results.json",
                    "--evidence", "/tmp/evidence.json",
                    "--acceptance", "/tmp/acceptance.json",
                ]):
            with mock.patch("builtins.print"):
                self.assertEqual(EVALUATOR.main(), 0)

        for verdict, expected in (("BLOCKED", 2), ("FAIL", 1)):
            with self.subTest(verdict=verdict), \
                    mock.patch.object(
                        EVALUATOR, "evaluate_release",
                        return_value={
                            "schema": "swapz-production-readiness-evaluation-v1",
                            "source_sha": SOURCE,
                            "release_verdict": verdict,
                            "CODE_PRODUCTION_READY": "PASS",
                            "DEPLOYMENT_PRODUCTION_READY": "PASS",
                            "PRODUCTION_READY_FOR_OWNER_REBOOT": "PASS",
                            "COLD_BOOT_HARNESS": "ARMED",
                            "COLD_BOOT_OBSERVED": (
                                "FAIL" if verdict == "FAIL" else "NO"),
                            "code_blockers": [],
                            "deployment_blockers": [],
                        }), \
                    mock.patch.object(EVALUATOR, "load_json_strict",
                                      return_value=({}, b"{}")), \
                    mock.patch.object(sys, "argv", [
                        str(EVALUATOR_PATH), "--source-sha", SOURCE,
                        "--test-results", "/tmp/test-results.json",
                        "--evidence", "/tmp/evidence.json",
                        "--acceptance", "/tmp/acceptance.json",
                    ]):
                with mock.patch("builtins.print"):
                    self.assertEqual(EVALUATOR.main(), expected)

    def test_cli_returns_blocked_for_historical_snapshot(self):
        report = owner_report()
        policy = acceptance_policy()
        evidence = current_evidence(encoded(report), encoded(policy))
        evidence["snapshot_kind"] = "HISTORICAL"
        with TemporaryDirectory(prefix="swapz-release-cli-") as directory:
            directory = Path(directory)
            report_path = directory / "test_results.json"
            evidence_path = directory / "readiness.json"
            acceptance_path = directory / "acceptance.json"
            report_path.write_bytes(encoded(report))
            evidence_path.write_bytes(encoded(evidence))
            acceptance_path.write_bytes(encoded(policy))
            command = [
                sys.executable,
                str(EVALUATOR_PATH),
                "--source-sha",
                SOURCE,
                "--test-results",
                str(report_path),
                "--evidence",
                str(evidence_path),
                "--acceptance",
                str(acceptance_path),
            ]
            result = subprocess.run(
                command, cwd=ROOT, capture_output=True, text=True, timeout=HANG_GUARD_SECONDS)
        self.assertEqual(result.returncode, 2, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertEqual(payload["DEPLOYMENT_PRODUCTION_READY"], "BLOCKED")
        self.assertEqual(payload["release_verdict"], "BLOCKED")

    def test_development_only_restoration_and_fast_test_do_not_replace_make_test(
            self):
        # Cleanup success and a development fast-test PASS cannot replace the
        # incomplete five-stage owner qualification.
        report = owner_report()
        report["overall"] = "BLOCKED"
        report["stages"] = report["stages"][:2]
        private_marker = "secret-private-path-and-token"
        development = {
            "schema": "swapz-physical-development-results-v1",
            "evidence_class": "DEVELOPMENT_ONLY_NOT_PHYSICAL_QUALIFICATION",
            "development_only": True,
            "current_git_head": SOURCE,
            "source_commit_sha": SOURCE,
            "linux_swap_activation_tested": False,
            "physical_media_acceptance": False,
            "production_qualification": False,
            "target_remains_inactive": True,
            "original_header_matches_final": True,
            "final_recovery_state": "COMPLETE",
            "development_test_evidence": {
                "outcome": "FAST_TEST_PASS",
                "preflight": {"status": "PASS", "check": "complete"},
                "native_status": "PASS",
                "fast_test_status": "PASS",
            },
            "device_uuid_path": private_marker,
        }
        result = evaluate(report=report, physical=development)
        self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertEqual(result["release_verdict"], "BLOCKED")
        self.assertTrue(any(
            "exact-source owner make test is not PASS" in item
            for item in result["code_blockers"]))
        self.assertTrue(any(
            "owner qualification stage set/order is not exactly canonical"
            in item for item in result["code_blockers"]))
        self.assertTrue(any(
            "real_linux_swap: persistent evidence schema is invalid" in item
            for item in result["code_blockers"]))
        self.assertNotIn(private_marker, json.dumps(result))

    def test_blocked_real_swap_preflight_cannot_be_overridden_by_nested_pass(
            self):
        report = owner_report()
        policy = acceptance_policy()
        physical = real_swap_evidence(encoded(report), encoded(policy))
        physical.update(
            status="BLOCKED", phase="PREFLIGHT",
            reason="active unrelated swap")
        result = evaluate(report=report, policy=policy, physical=physical)
        self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertEqual(result["release_verdict"], "BLOCKED")
        self.assertTrue(any(
            "real_linux_swap: persistent evidence disposition is not PASS"
            in item for item in result["code_blockers"]))
        self.assertTrue(any(
            "real_linux_swap: persistent evidence is not COMPLETE" in item
            for item in result["code_blockers"]))

    def test_known_failed_stage_and_unavailable_stages_are_distinct(self):
        failed = owner_report()
        failed["overall"] = "FAIL"
        failed["stages"][1].update(
            status="FAIL", exit_code=1, failed_phase="native-contract",
            diagnostic="synthetic failure")
        failed_result = evaluate(report=failed)
        self.assertEqual(failed_result["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertTrue(any(
            "exact-source owner make test is not PASS" in item
            for item in failed_result["code_blockers"]))
        self.assertTrue(any(
            "mandatory owner qualification stages are not PASS" in item
            for item in failed_result["code_blockers"]))

        incomplete = owner_report()
        incomplete["overall"] = "BLOCKED"
        incomplete["stages"] = incomplete["stages"][:1]
        incomplete_result = evaluate(report=incomplete)
        self.assertEqual(incomplete_result["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertTrue(any(
            "stage set/order is not exactly canonical" in item
            for item in incomplete_result["code_blockers"]))
        self.assertFalse(any(
            "mandatory owner qualification stages are not PASS" in item
            for item in incomplete_result["code_blockers"]))

    def test_previous_source_and_artifact_cannot_qualify_new_source(self):
        report = owner_report()
        policy = acceptance_policy()
        report_raw = encoded(report)
        policy_raw = encoded(policy)
        evidence = current_evidence(report_raw, policy_raw)
        newer_source_sha = "b" * 40
        stale = EVALUATOR.evaluate_release(
            newer_source_sha, report, report_raw, evidence, policy,
            policy_raw)
        self.assertEqual(stale["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertTrue(any(
            "owner make test is not bound to the release source" in item
            for item in stale["code_blockers"]))
        self.assertTrue(any(
            "release candidate is not frozen on synchronized main" in item
            for item in stale["code_blockers"]))

        changed_artifacts = owner_report()
        changed_artifacts["qualified_artifacts"]["module_sha256"] = "7" * 64
        stale_artifacts = evaluate(report=changed_artifacts)
        self.assertEqual(stale_artifacts["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertTrue(any(
            "qualified_artifact_hashes: owner artifact binding mismatch"
            in item for item in stale_artifacts["code_blockers"]))

    def test_contradictory_pass_and_blocked_reboot_is_not_observed_pass(self):
        report = owner_report()
        policy = acceptance_policy()
        evidence = current_evidence(encoded(report), encoded(policy))
        evidence["release_evidence"]["owner_observed_reboot"].update(
            status="PASS", observed=True, overall="BLOCKED")
        result = evaluate(report=report, policy=policy, evidence=evidence)
        self.assertEqual(result["COLD_BOOT_OBSERVED"], "NO")
        self.assertEqual(result["release_verdict"], "BLOCKED")

    def test_missing_frozen_physical_arms_cannot_qualify_campaign(self):
        # Historical pre-fix observation, now guarded by this regression:
        # Known evaluator gap: one internally consistent pair currently passes.
        # A self-consistent pair must not replace the frozen cohort.
        policy = acceptance_policy()
        required_pair_count = sum(
            workload["pairs"] for workload in
            policy["physical_qualification"]["workloads"].values())
        campaign = physical_campaign_evidence(encoded(policy))
        producer_pair_count = sum(
            workload["pairs"] for workload in
            physical_workload_specs(encoded(policy)).values())
        self.assertGreater(producer_pair_count, required_pair_count)
        self.assertEqual(
            len(campaign["artifacts"]["pairs"]), producer_pair_count)
        campaign["artifacts"]["pairs"] = campaign["artifacts"]["pairs"][:1]
        campaign["record_count"] = 1
        result = evaluate(policy=policy, campaign=campaign)
        self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertEqual(
            result["METADATA_RAM_MEASUREMENT"]["status"],
            "MEASURED_WITHIN_LIMIT")
        self.assertTrue(any(
            f"required={required_pair_count} observed=1" in blocker
            for blocker in result["code_blockers"]))

    def test_zero_real_swap_traffic_cannot_qualify_real_swap(self):
        # Model the producer's workload fields; zero traffic with zero byte
        # mismatches is unavailable proof, not a real-swap PASS.
        report = owner_report()
        policy = acceptance_policy()
        physical = real_swap_evidence(encoded(report), encoded(policy))
        zero_traffic_workload = {
            "concurrent_workers": 2,
            "reuse_rounds": 2,
            "slot_reuse_proven": True,
            "rounds": [
                {"aggregate_verified": {"mismatches": 0}},
                {"aggregate_verified": {"mismatches": 0}},
            ],
            "cgroup_swap_peak_bytes": 0,
            "cgroup_memory_pressure_some_usec": 0,
            "mapper_used_delta_kib": 0,
            "swapz_logical_write_delta": 0,
            "swapz_physical_write_delta": 0,
            "swapz_logical_read_delta": 0,
            "swapz_physical_read_delta": 0,
            "lower_write_sector_delta": 0,
            "lower_write_bytes_delta": 0,
            "lower_read_sector_delta": 0,
            "lower_read_bytes_delta": 0,
            "pswpout_delta": 0,
            "pswpin_delta": 0,
            "oom_delta": 0,
            "oom_kill_delta": 0,
        }
        for cycle in physical["result"]["cycles"]:
            cycle["workload"] = copy.deepcopy(zero_traffic_workload)
        physical["cycles"] = copy.deepcopy(physical["result"]["cycles"])
        result = evaluate(report=report, policy=policy, physical=physical)
        self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertTrue(any(
            "cycle=1 workload." in blocker and "required=" in blocker
            for blocker in result["code_blockers"]))


    def test_complete_frozen_campaign_and_producer_swap_traffic_pass(self):
        # Complete producer-shaped synthetic qualification is still admissible
        # before the independent owner-reboot gate, not physical qualification.
        policy = acceptance_policy()
        policy_raw = encoded(policy)
        campaign = physical_campaign_evidence(policy_raw)
        pairs = campaign["artifacts"]["pairs"]
        frozen = policy["physical_qualification"]["workloads"]
        producer = physical_workload_specs(policy_raw)
        frozen_pair_count = sum(row["pairs"] for row in frozen.values())
        producer_pair_count = sum(row["pairs"] for row in producer.values())
        self.assertEqual(frozen_pair_count, 14)
        self.assertGreater(producer_pair_count, frozen_pair_count)
        self.assertEqual(len(pairs), producer_pair_count)
        for workload, specification in producer.items():
            rows = [row for row in pairs if row["workload"] == workload]
            self.assertEqual(
                [row["pair_index"] for row in rows],
                list(range(1, specification["pairs"] + 1)))
            self.assertEqual(
                [row["order"] for row in rows],
                specification["counterbalanced_order"])
        physical = real_swap_evidence(
            encoded(owner_report()), policy_raw)
        for cycle in physical["cycles"]:
            self.assertEqual(len(cycle["workload"]["rounds"]), 2)
            self.assertEqual(
                cycle["loaded_module"]["build_source_sha"], SOURCE)
            self.assertGreaterEqual(
                cycle["workload"]["rounds"][0]["swapz_logical_read_delta"],
                policy["primary_real_swap"]["minimum_swap_traffic_mib"] *
                1048576)
        result = evaluate(policy=policy, physical=physical, campaign=campaign)
        self.assertEqual(
            result["CODE_PRODUCTION_READY"], "PASS",
            result["code_blockers"])
        self.assertEqual(result["DEPLOYMENT_PRODUCTION_READY"], "PASS")

    def test_frozen_four_workloads_do_not_substitute_for_complete_v2_campaign(self):
        policy = acceptance_policy()
        policy_raw = encoded(policy)
        campaign = physical_campaign_evidence(policy_raw)
        frozen_names = set(policy["physical_qualification"]["workloads"])
        campaign["artifacts"]["pairs"] = [
            pair for pair in campaign["artifacts"]["pairs"]
            if pair["workload"] in frozen_names
        ]
        campaign["record_count"] = len(campaign["artifacts"]["pairs"])
        frozen_pair_count = sum(
            specification["pairs"] for specification in
            policy["physical_qualification"]["workloads"].values())
        producer_pair_count = sum(
            specification["pairs"] for specification in
            physical_workload_specs(policy_raw).values())
        self.assertEqual(campaign["record_count"], frozen_pair_count)
        result = evaluate(policy=policy, campaign=campaign)
        self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertFalse(any(
            "frozen pair completeness mismatch" in blocker
            for blocker in result["code_blockers"]))
        self.assertTrue(any(
            f"metric=total_v2_pairs required={producer_pair_count} "
            f"observed={frozen_pair_count}" in blocker
            for blocker in result["code_blockers"]))

    def test_frozen_pairs_cannot_be_replaced_by_v2_amendment_pairs(self):
        policy = acceptance_policy()
        policy_raw = encoded(policy)
        campaign = physical_campaign_evidence(policy_raw)
        frozen_names = set(policy["physical_qualification"]["workloads"])
        pairs = campaign["artifacts"]["pairs"]
        frozen_index = next(
            index for index, pair in enumerate(pairs)
            if pair["workload"] in frozen_names)
        amendment_pair = next(
            copy.deepcopy(pair) for pair in pairs
            if pair["workload"] not in frozen_names)
        amendment_pair["name"] = "replacement-amendment.json"
        amendment_pair["sha256"] = "e" * 64
        pairs[frozen_index] = amendment_pair
        result = evaluate(policy=policy, campaign=campaign)
        self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertTrue(any(
            "metric=frozen_pairs required=14 observed=13" in blocker
            for blocker in result["code_blockers"]))

    def test_direct_campaign_validator_remains_structural_only(self):
        # Existing five-argument callers validate campaign structure/measurement
        # but do not make a release decision. evaluate_release supplies the
        # policy argument and independently enforces the complete v2 cohort.
        policy = acceptance_policy()
        policy_raw = encoded(policy)
        campaign = physical_campaign_evidence(policy_raw)
        digest = hashlib.sha256(policy_raw).hexdigest()
        validate = EVALUATOR.validate_physical_campaign_evidence
        self.assertEqual(validate(
            campaign, encoded(campaign), SOURCE, digest,
            (TARGET["partuuid"], TARGET["size_bytes"])), [])
        campaign["artifacts"]["pairs"] = campaign["artifacts"]["pairs"][:1]
        campaign["record_count"] = 1
        self.assertEqual(validate(
            campaign, encoded(campaign), SOURCE, digest,
            (TARGET["partuuid"], TARGET["size_bytes"])), [])
        result = evaluate(policy=policy, campaign=campaign)
        self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertTrue(any(
            "metric=frozen_pairs required=14 observed=1" in blocker
            for blocker in result["code_blockers"]))

    def test_claimed_pass_cannot_override_failing_physical_audit(self):
        policy = acceptance_policy()
        for mutation in ("missing", "failed", "diagnostics", "omitted"):
            with self.subTest(mutation=mutation):
                campaign = physical_campaign_evidence(encoded(policy))
                audit = campaign["physical_evidence_audit"]
                if mutation == "missing":
                    campaign.pop("physical_evidence_audit")
                elif mutation == "failed":
                    audit["status"] = "FAIL"
                elif mutation == "diagnostics":
                    audit["diagnostics"] = [{
                        "status": "FAIL", "metric": "pair.status"}]
                else:
                    audit["omitted_diagnostic_count"] = 1
                result = evaluate(policy=policy, campaign=campaign)
                self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
                self.assertTrue(any(
                    "physical evidence audit is not a complete PASS" in blocker
                    for blocker in result["code_blockers"]))

    def test_frozen_campaign_pair_identity_and_disposition_are_required(self):
        policy = acceptance_policy()
        mutations = (
            ("duplicate-index", lambda rows: rows[1].__setitem__(
                "pair_index", rows[0]["pair_index"])),
            ("missing-workload", lambda rows: rows[0].__setitem__(
                "workload", "not-a-frozen-workload")),
            ("wrong-order", lambda rows: rows[0].__setitem__(
                "order", "swapz-first")),
            ("duplicate-name", lambda rows: rows[1].__setitem__(
                "name", rows[0]["name"])),
            ("duplicate-digest", lambda rows: rows[1].__setitem__(
                "sha256", rows[0]["sha256"])),
            ("excluded-pair", lambda rows: rows[0].update(
                status="EXCLUDED", excluded=True)),
        )
        for name, mutate in mutations:
            with self.subTest(name=name):
                campaign = physical_campaign_evidence(encoded(policy))
                mutate(campaign["artifacts"]["pairs"])
                result = evaluate(policy=policy, campaign=campaign)
                self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
                self.assertTrue(any(
                    "sealed campaign" in blocker
                    for blocker in result["code_blockers"]))

    def test_real_swap_round_traffic_thresholds_and_aggregate_binding(self):
        policy = acceptance_policy()
        report = owner_report()
        mutations = (
            ("cgroup-swap", "cgroup_swap_current_bytes_after_fill", 0),
            ("mapper-usage", "mapper_used_delta_kib", 0),
            ("logical-write", "swapz_logical_write_delta", 0),
            ("physical-write", "swapz_physical_write_delta", 0),
            ("logical-read", "swapz_logical_read_delta", 0),
            ("physical-read", "swapz_physical_read_delta", 0),
            ("lower-write", "lower_write_sector_delta", 0),
            ("lower-read", "lower_read_sector_delta", 0),
            ("swapout", "pswpout_delta", 0),
            ("swapin", "pswpin_delta", 0),
            ("byte-mismatch", "aggregate_verified.mismatches", 1),
            ("under-floor", "cgroup_swap_peak_bytes",
             policy["primary_real_swap"]["minimum_swap_traffic_mib"] * 1048576 - 1),
        )
        for name, metric, value in mutations:
            with self.subTest(name=name):
                physical = real_swap_evidence(
                    encoded(report), encoded(policy))
                round_evidence = physical["result"]["cycles"][0]["workload"]["rounds"][0]
                if metric.startswith("aggregate_verified."):
                    round_evidence["aggregate_verified"][metric.split(".")[1]] = value
                else:
                    round_evidence[metric] = value
                physical["cycles"] = copy.deepcopy(physical["result"]["cycles"])
                result = evaluate(report=report, policy=policy, physical=physical)
                self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
                self.assertTrue(any(
                    "cycle=1 workload." in blocker for blocker in result["code_blockers"]),
                    result["code_blockers"])


    def test_real_swap_producer_provenance_is_required(self):
        policy = acceptance_policy()
        report = owner_report()
        cases = (
            ("control-input",
             lambda nested: nested["physical_control_inputs_sha256"].__setitem__(
                 "src/userspace/swapz-primary.c", "0" * 64),
             "physical control-input digest differs from current source"),
            ("authorization-binding",
             lambda nested: nested.__setitem__(
                 "authorization_snapshot_sha256", "b" * 64),
             "authorization snapshot/control-input digest binding mismatch"),
            ("loaded-module",
             lambda nested: nested["cycles"][0]["loaded_module"].__setitem__(
                 "build_source_sha", "b" * 40),
             "loaded module provenance is not exact"),
            ("cycle-telemetry",
             lambda nested: nested["cycles"][0]["cycle_telemetry"].__setitem__(
                 "minimum_mem_available_mib",
                 policy["primary_real_swap"]["minimum_mem_available_mib"] - 1),
             "cycle telemetry is incomplete or below the frozen safety floor"),
        )
        for name, mutate, expected in cases:
            with self.subTest(name=name):
                physical = real_swap_evidence(
                    encoded(report), encoded(policy))
                nested = physical["result"]
                mutate(nested)
                for key in (
                        "authorization_snapshot_sha256",
                        "physical_control_inputs_sha256", "cycles"):
                    physical[key] = copy.deepcopy(nested[key])
                result = evaluate(
                    report=report, policy=policy, physical=physical)
                self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
                self.assertTrue(any(
                    expected in blocker
                    for blocker in result["code_blockers"]),
                    result["code_blockers"])

    def test_terminal_real_swap_fail_is_fail_but_blocked_is_not(self):
        report = owner_report()
        policy = acceptance_policy()
        for status, expected in (("FAIL", "FAIL"), ("BLOCKED", "BLOCKED")):
            with self.subTest(status=status):
                physical = real_swap_evidence(
                    encoded(report), encoded(policy))
                physical.update(
                    status=status, phase="COMPLETE",
                    reason="synthetic terminal disposition")
                physical.pop("result")
                result = evaluate(
                    report=report, policy=policy, physical=physical)
                self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
                self.assertEqual(result["release_verdict"], expected)

        interrupted = real_swap_evidence(
            encoded(report), encoded(policy))
        interrupted.update(
            status="FAIL", phase="CYCLE_1_STARTING",
            reason="qualification_interrupted_or_incomplete")
        interrupted.pop("result")
        result = evaluate(
            report=report, policy=policy, physical=interrupted)
        self.assertEqual(result["release_verdict"], "BLOCKED")

        stale = real_swap_evidence(encoded(report), encoded(policy))
        stale.update(
            status="FAIL", phase="COMPLETE",
            reason="synthetic stale failure", source_sha="b" * 40)
        stale.pop("result")
        result = evaluate(report=report, policy=policy, physical=stale)
        self.assertEqual(result["release_verdict"], "BLOCKED")

    def test_producer_proven_physical_fail_is_not_incomplete(self):
        policy = acceptance_policy()
        for campaign in (
                physical_campaign_failure_evidence(encoded(policy)),
                physical_campaign_decision_failure_evidence(encoded(policy))):
            result = evaluate(policy=policy, campaign=campaign)
            self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
            self.assertEqual(result["release_verdict"], "FAIL")
            # A performance FAIL does not erase an independently valid sealed
            # full-capacity/RAM measurement from the same campaign.
            self.assertEqual(
                result["METADATA_RAM_MEASUREMENT"]["status"],
                "MEASURED_WITHIN_LIMIT")

        for mutation in (
                "missing-failure-phase", "wrong-failure-phase",
                "wrong-diagnostic-expected", "wrong-diagnostic-reason",
                "wrong-diagnostics-type"):
            with self.subTest(producer_diagnostic=mutation):
                unauthenticated = physical_campaign_failure_evidence(
                    encoded(policy))
                diagnostic = unauthenticated[
                    "physical_evidence_audit"]["diagnostics"][0]
                if mutation == "missing-failure-phase":
                    diagnostic.pop("failure_phase")
                elif mutation == "wrong-failure-phase":
                    diagnostic["failure_phase"] = "teardown"
                elif mutation == "wrong-diagnostic-expected":
                    diagnostic["expected"] = "EXCLUDED"
                elif mutation == "wrong-diagnostic-reason":
                    diagnostic["reason"] = "synthetic detached failure"
                else:
                    unauthenticated["physical_evidence_audit"][
                        "diagnostics"] = None
                unauthenticated_result = evaluate(
                    policy=policy, campaign=unauthenticated)
                self.assertEqual(
                    unauthenticated_result["CODE_PRODUCTION_READY"], "BLOCKED")
                self.assertEqual(
                    unauthenticated_result["release_verdict"], "BLOCKED")
                diagnostics = "\n".join(
                    unauthenticated_result["code_blockers"])
                for expected in (
                        "phase=physical_evidence_audit",
                        "failed_evidence_field=physical_evidence_audit."
                        "diagnostics[].producer_failure_binding",
                        "expected_schema_class=current_authenticated_"
                        "terminal_measurement_FAIL",
                        "observed_schema_class=missing_or_contradictory",
                        "reason=producer_diagnostic_cannot_authenticate_"
                        "measurement_failure",
                        "safe_action=recapture_and_reseal_campaign"):
                    self.assertIn(expected, diagnostics)

        blocked = physical_campaign_failure_evidence(encoded(policy))
        blocked_audit = blocked["physical_evidence_audit"]
        blocked_audit["status"] = "BLOCKED"
        blocked_audit["diagnostics"][0].pop("producer_status")
        blocked_audit["diagnostics"][0]["status"] = "BLOCKED"
        blocked_audit["first_failed_phase"] = None
        blocked_audit["first_failed_evidence"] = None
        blocked_result = evaluate(policy=policy, campaign=blocked)
        self.assertEqual(blocked_result["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertEqual(blocked_result["release_verdict"], "BLOCKED")
        self.assertEqual(
            blocked_result["METADATA_RAM_MEASUREMENT"]["status"],
            "MEASURED_WITHIN_LIMIT")

        missing_capacity = physical_campaign_failure_evidence(encoded(policy))
        missing_capacity["capacity_and_ram"] = None
        missing_capacity_result = evaluate(
            policy=policy, campaign=missing_capacity)
        self.assertEqual(missing_capacity_result["release_verdict"], "FAIL")
        self.assertEqual(
            missing_capacity_result["METADATA_RAM_MEASUREMENT"]["status"],
            "NOT_MEASURED")

    def test_measured_decision_fail_requires_coherent_producer_diagnostic(self):
        policy = acceptance_policy()
        policy_raw = encoded(policy)
        coherent_campaign = physical_campaign_decision_failure_evidence(
            policy_raw)
        self.assertEqual(
            evaluate(policy=policy, campaign=coherent_campaign)[
                "release_verdict"], "FAIL")

        # Fail-first: the original evaluator accepted these contradictions as
        # terminal measurement FAIL without a coherent decision diagnostic.
        mutations = (
            ("expected", "FAIL"),
            ("observed", 0),
            ("reason", "failure on protected target " + TARGET["partuuid"]),
            ("producer_status", "FAIL"),
        )
        for field, contradictory_value in mutations:
            with self.subTest(field=field):
                campaign = physical_campaign_decision_failure_evidence(
                    policy_raw)
                campaign["physical_evidence_audit"]["diagnostics"][0][
                    field] = contradictory_value
                result = evaluate(policy=policy, campaign=campaign)
                self.assertEqual(result["release_verdict"], "BLOCKED")
                diagnostics = "\n".join(result["code_blockers"])
                for expected in (
                        "phase=physical_evidence_audit",
                        "producer_phase=qualification",
                        "failed_evidence_field=physical_evidence_audit."
                        "diagnostics[].decision_failure_binding",
                        "expected_schema_class=current_verified_"
                        "measured_decision_FAIL",
                        "observed_schema_class=missing_or_contradictory",
                        "original_error=unavailable",
                        "verdict=BLOCKED",
                        "safe_action=recapture_and_reseal_campaign"):
                    self.assertIn(expected, diagnostics)
                self.assertNotIn(TARGET["partuuid"], diagnostics)
                self.assertNotIn(SOURCE, diagnostics)

    def test_first_failure_diagnostic_identity_must_be_unique(self):
        policy = acceptance_policy()
        policy_raw = encoded(policy)
        cases = (
            (
                "arm",
                physical_campaign_failure_evidence,
                "failure_phase",
                "gc",
                "producer_failure_binding",
            ),
            (
                "decision",
                physical_campaign_decision_failure_evidence,
                "expected",
                "FAIL",
                "decision_failure_binding",
            ),
        )
        for (
                name, campaign_factory, conflicting_field, conflicting_value,
                binding_field) in cases:
            with self.subTest(name=name):
                campaign = campaign_factory(policy_raw)
                audit = campaign["physical_evidence_audit"]
                conflicting = dict(audit["diagnostics"][0])
                conflicting[conflicting_field] = conflicting_value
                audit["diagnostics"].append(conflicting)

                # Fail-first: the prior evaluator authenticated whichever
                # favorable duplicate it found and ignored the contradiction.
                result = evaluate(policy=policy, campaign=campaign)
                self.assertEqual(result["release_verdict"], "BLOCKED")
                diagnostics = "\n".join(result["code_blockers"])
                self.assertIn(
                    "failed_evidence_field=physical_evidence_audit."
                    f"diagnostics[].{binding_field}",
                    diagnostics)
                self.assertIn(
                    "observed_schema_class=missing_or_contradictory",
                    diagnostics)
                self.assertNotIn(TARGET["partuuid"], diagnostics)
                self.assertNotIn(SOURCE, diagnostics)

    def test_physical_fail_requires_sealed_exact_qualification_target(self):
        # A retained FAIL is authoritative only for the sealed admitted target,
        # not for a stale host capture or a contradictory nested pair binding.
        policy = acceptance_policy()
        policy_raw = encoded(policy)

        def failed_campaign():
            return physical_campaign_failure_evidence(policy_raw)

        # Positive rootless control for a complete, coherent FAIL audit.
        self.assertEqual(
            evaluate(policy=policy, campaign=failed_campaign())[
                "release_verdict"], "FAIL")

        for mutation, expected_phase in (
                ("missing-seal", "sealed_at_utc"),
                ("seal-before-host-capture", "sealed_at_utc"),
                ("wrong-observed-target", "qualification_target_binding"),
                ("wrong-lower-device", "qualification_target_binding"),
                ("missing-expected-target", "qualification_target_binding"),
                ("missing-parent-major", "qualification_target_binding"),
                ("malformed-parent-major", "qualification_target_binding"),
                ("empty-parent-model", "qualification_target_binding"),
                ("empty-parent-transport", "qualification_target_binding"),
                ("changed-host", "host_stability"),
                ("missing-host-check", "host_stability"),
                ("nonquiescent-boundary", "admitted_device_boundary"),
                ("missing-boundary-field", "admitted_device_boundary")):
            with self.subTest(mutation=mutation):
                campaign = failed_campaign()
                binding = campaign["qualification_target_binding"]
                if mutation == "missing-seal":
                    campaign.pop("sealed_at_utc")
                elif mutation == "seal-before-host-capture":
                    campaign["sealed_at_utc"] = "2026-11-03T00:00:09Z"
                elif mutation == "wrong-observed-target":
                    binding["observed"]["physical_partuuid"] = "ffffffff-01"
                elif mutation == "wrong-lower-device":
                    binding["observed"]["lower_major_minor"] = "8:2"
                elif mutation == "missing-expected-target":
                    binding.pop("expected")
                elif mutation == "missing-parent-major":
                    binding["expected"].pop("parent_major_minor")
                    binding["observed"].pop("parent_major_minor")
                elif mutation == "malformed-parent-major":
                    binding["expected"]["parent_major_minor"] = "invalid"
                    binding["observed"]["parent_major_minor"] = "invalid"
                elif mutation == "empty-parent-model":
                    binding["expected"]["parent_model"] = ""
                    binding["observed"]["parent_model"] = ""
                elif mutation == "empty-parent-transport":
                    binding["expected"]["parent_transport"] = ""
                    binding["observed"]["parent_transport"] = ""
                elif mutation == "changed-host":
                    campaign["host_stability"].update(
                        status="CHANGED", failed_checks=["source_sha"])
                    campaign["host_stability"]["checks"]["source_sha"] = False
                elif mutation == "missing-host-check":
                    campaign["host_stability"]["checks"].pop("module_state")
                elif mutation == "nonquiescent-boundary":
                    campaign["admitted_device_boundary"]["before"][
                        "quiescent"] = False
                else:
                    campaign["admitted_device_boundary"]["before"].pop(
                        "swap_rows")
                result = evaluate(policy=policy, campaign=campaign)
                self.assertEqual(result["release_verdict"], "BLOCKED")
                self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
                self.assertTrue(any(
                    f"first_failed_phase={expected_phase}" in blocker and
                    "expected_source_identity_class=release_source" in blocker and
                    "expected_target_identity_class=authorized_target" in blocker and
                    "qualification_target_binding_class=" in blocker and
                    "artifact_binding_class=match" in blocker and
                    "verdict=BLOCKED" in blocker and
                    "reason=missing_or_contradictory_campaign_proof" in blocker and
                    "safe_action=recapture_and_reseal_campaign" in blocker
                    for blocker in result["code_blockers"]),
                    result["code_blockers"])

        # Performance failure authentication does not weaken complete PASS
        # controls or grant release PASS without the observed owner cold boot.
        complete = evaluate(policy=policy)
        self.assertEqual(complete["CODE_PRODUCTION_READY"], "PASS")
        self.assertEqual(complete["DEPLOYMENT_PRODUCTION_READY"], "PASS")
        self.assertEqual(complete["release_verdict"], "BLOCKED")

    def test_physical_target_parent_must_be_distinct_from_partition(self):
        # The sealed summary must not authenticate a partition as its own
        # physical whole-device parent, even when both copies agree.
        policy = acceptance_policy()
        policy_raw = encoded(policy)
        for campaign_factory, baseline in (
                (physical_campaign_evidence, "PASS"),
                (physical_campaign_failure_evidence, "FAIL")):
            with self.subTest(campaign=campaign_factory.__name__):
                campaign = campaign_factory(policy_raw)
                original = evaluate(policy=policy, campaign=campaign)
                self.assertEqual(
                    original["CODE_PRODUCTION_READY"],
                    "PASS" if baseline == "PASS" else "BLOCKED")
                self.assertEqual(
                    original["release_verdict"],
                    "BLOCKED" if baseline == "PASS" else "FAIL")

                binding = campaign["qualification_target_binding"]
                partition_major_minor = binding["expected"]["lower_major_minor"]
                for identity in ("expected", "observed"):
                    binding[identity]["parent_major_minor"] = (
                        partition_major_minor)
                result = evaluate(policy=policy, campaign=campaign)
                self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
                self.assertEqual(result["release_verdict"], "BLOCKED")
                diagnostic = "\n".join(result["code_blockers"])
                self.assertIn(
                    "first_failed_phase=qualification_target_binding",
                    diagnostic)
                self.assertNotIn(TARGET["partuuid"], diagnostic)
                self.assertNotIn(SOURCE, diagnostic)

    def test_physical_host_and_boundary_witnesses_are_complete(self):
        policy = acceptance_policy()
        policy_raw = encoded(policy)
        mutations = (
            ("missing-host-check", lambda campaign:
             campaign["host_stability"]["checks"].pop("module_state")),
            ("missing-boundary-field", lambda campaign:
             campaign["admitted_device_boundary"]["before"].pop("holders")),
            ("wrong-boundary-device", lambda campaign:
             campaign["admitted_device_boundary"]["after"].__setitem__(
                 "major_minor", "8:2")),
        )
        for name, mutate in mutations:
            with self.subTest(name=name):
                campaign = physical_campaign_evidence(policy_raw)
                mutate(campaign)
                result = evaluate(policy=policy, campaign=campaign)
                self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
                self.assertEqual(result["release_verdict"], "BLOCKED")
                self.assertEqual(
                    result["METADATA_RAM_MEASUREMENT"]["status"],
                    "NOT_MEASURED")

    def test_physical_fail_receipt_must_bind_and_follow_seal(self):
        policy = acceptance_policy()
        policy_raw = encoded(policy)

        def evidence_for(campaign):
            return current_evidence(
                encoded(owner_report()), policy_raw,
                campaign_raw=encoded(campaign))

        stale_campaign = physical_campaign_failure_evidence(policy_raw)
        stale_evidence = evidence_for(stale_campaign)
        stale_receipt = stale_evidence["release_evidence"][
            "sustained_physical_performance"]
        stale_receipt["observed_at_utc"] = "2026-11-03T00:00:10Z"
        stale_result = evaluate(
            policy=policy, campaign=stale_campaign, evidence=stale_evidence)
        self.assertEqual(stale_result["release_verdict"], "BLOCKED")
        self.assertTrue(any(
            "first_failed_phase=campaign_receipt_chronology" in blocker and
            "observed_receipt_source_identity_class=match" in blocker and
            "observed_receipt_target_identity_class=match" in blocker and
            "artifact_binding_class=match" in blocker and
            "verdict=BLOCKED" in blocker and
            "safe_action=recapture_and_reseal_campaign" in blocker
            for blocker in stale_result["code_blockers"]),
            stale_result["code_blockers"])

        mismatched_campaign = physical_campaign_failure_evidence(policy_raw)
        mismatched_evidence = evidence_for(mismatched_campaign)
        mismatched_evidence["release_evidence"][
            "sustained_physical_performance"]["source_sha"] = "b" * 40
        mismatched_result = evaluate(
            policy=policy, campaign=mismatched_campaign,
            evidence=mismatched_evidence)
        self.assertEqual(mismatched_result["release_verdict"], "BLOCKED")
        self.assertTrue(any(
            "first_failed_phase=campaign_receipt_binding" in blocker and
            "observed_receipt_source_identity_class=mismatch" in blocker and
            "observed_receipt_target_identity_class=match" in blocker and
            "artifact_binding_class=match" in blocker and
            "verdict=BLOCKED" in blocker and
            "safe_action=recapture_and_reseal_campaign" in blocker
            for blocker in mismatched_result["code_blockers"]),
            mismatched_result["code_blockers"])

    def test_synthetic_physical_audit_fail_without_pair_witness_is_blocked(self):
        policy = acceptance_policy()
        campaign = physical_campaign_failure_evidence(encoded(policy))
        witness = next(
            row for row in campaign["artifacts"]["pairs"]
            if row["workload"] == "sd-service-balanced" and
            row["pair_index"] == 1)
        # Smallest counterexample to the previous implementation: the audit
        # says producer FAIL, but the retained pair manifest still says PASS.
        witness.update(status="PASS", excluded=False)
        result = evaluate(policy=policy, campaign=campaign)
        self.assertEqual(result["release_verdict"], "BLOCKED")
        self.assertTrue(any(
            "first_failed_phase=physical_evidence_audit" in blocker and
            "verdict=BLOCKED" in blocker and
            "reason=missing_or_contradictory_campaign_proof" in blocker
            for blocker in result["code_blockers"]),
            result["code_blockers"])

    def test_physical_fail_accepted_count_must_match_retained_pairs(self):
        policy = acceptance_policy()
        campaign = physical_campaign_failure_evidence(encoded(policy))
        audit = campaign["physical_evidence_audit"]
        count = audit["cohort_pair_counts"]["sd-service-balanced"]
        witness = next(
            row for row in campaign["artifacts"]["pairs"]
            if row["workload"] == "sd-service-balanced" and
            row["pair_index"] == 1)
        self.assertEqual(count["accepted_pairs"], 4)
        self.assertEqual(
            (witness["status"], witness["excluded"]), ("EXCLUDED", True))

        # An audit scalar cannot count the retained EXCLUDED failure witness as
        # accepted and still authenticate a release FAIL.
        count["accepted_pairs"] = count["attempted_pairs"]
        artifact_digest = hashlib.sha256(encoded(campaign)).hexdigest()
        result = evaluate(policy=policy, campaign=campaign)
        self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertEqual(result["release_verdict"], "BLOCKED")
        self.assertTrue(any(
            "failed_evidence_field=physical_evidence_audit."
            "cohort_pair_counts[].accepted_pairs" in blocker and
            "expected_count_class=analysis_usable_within_"
            "retained_PASS_nonexcluded" in blocker and
            "expected_range=0..4" in blocker and
            "observed_count=5" in blocker and
            "reason=count_cannot_authenticate_retained_pairs" in blocker and
            "safe_action=recapture_and_reseal_campaign" in blocker
            for blocker in result["code_blockers"]),
            result["code_blockers"])
        self.assertTrue(any(
            "first_failed_phase=physical_evidence_audit" in blocker and
            "expected_source_identity_class=release_source" in blocker and
            "observed_source_identity_class=match" in blocker and
            "artifact_binding_class=match" in blocker and
            "expected_target_identity_class=authorized_target" in blocker and
            "qualification_target_binding_class=match" in blocker and
            "observed_qualification_target_identity_class=match" in blocker and
            "verdict=BLOCKED" in blocker and
            "reason=missing_or_contradictory_campaign_proof" in blocker and
            "safe_action=recapture_and_reseal_campaign" in blocker
            for blocker in result["code_blockers"]),
            result["code_blockers"])
        diagnostics = "\n".join(result["code_blockers"])
        self.assertNotIn(artifact_digest, diagnostics)
        self.assertNotIn(TARGET["partuuid"], diagnostics)

    def test_physical_fail_survives_unrelated_analyzer_exclusion(self):
        policy = acceptance_policy()
        campaign = physical_campaign_failure_evidence(encoded(policy))
        audit = campaign["physical_evidence_audit"]
        unrelated_workload = "sd-service-representative"
        count = audit["cohort_pair_counts"][unrelated_workload]
        self.assertEqual(count["accepted_pairs"], count["required_pairs"])

        # The producer counts analysis-usable rows, which may be fewer than the
        # immutable PASS pair artifacts when an unrelated cohort is screened.
        count["accepted_pairs"] -= 1
        audit["diagnostics"].append({
            "status": "BLOCKED",
            "metric": "pair.analysis_usable",
            "expected": True,
            "observed": None,
            "workload": unrelated_workload,
            "pair_index": 1,
            "arm": None,
            "reason": "unrelated synthetic analyzer exclusion",
        })
        result = evaluate(policy=policy, campaign=campaign)
        self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertEqual(result["release_verdict"], "FAIL")
        self.assertEqual(
            result["METADATA_RAM_MEASUREMENT"]["status"],
            "MEASURED_WITHIN_LIMIT")

    def test_physical_audit_pass_requires_current_identity_and_pair_counts(self):
        policy = acceptance_policy()
        policy_raw = encoded(policy)
        mutations = (
            ("wrong-source", lambda audit: audit.__setitem__(
                "admitted_source_sha", "b" * 40)),
            ("wrong-target", lambda audit: audit.__setitem__(
                "admitted_target_partuuid", "ffffffff-01")),
            ("wrong-count", lambda audit: audit["cohort_pair_counts"][
                "sd-service-balanced"].__setitem__("attempted_pairs", 4)),
            ("extra-field", lambda audit: audit.__setitem__(
                "synthetic", True)),
        )
        for name, mutate in mutations:
            with self.subTest(name=name):
                campaign = physical_campaign_evidence(policy_raw)
                mutate(campaign["physical_evidence_audit"])
                result = evaluate(policy=policy, campaign=campaign)
                self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
                self.assertEqual(result["release_verdict"], "BLOCKED")
                self.assertTrue(any(
                    "physical evidence audit is not a complete PASS"
                    in blocker and
                    "expected_schema_class=current_complete_PASS_audit"
                    in blocker and
                    "expected_source_identity_class=release_source"
                    in blocker and
                    "expected_target_identity_class=authorized_target"
                    in blocker and
                    "expected_pair_count=" in blocker and
                    "observed_pair_count=" in blocker and
                    "safe_action=recapture_and_reseal_campaign" in blocker
                    for blocker in result["code_blockers"]),
                    result["code_blockers"])
                diagnostics = "\n".join(result["code_blockers"])
                self.assertNotIn(TARGET["partuuid"], diagnostics)
                self.assertTrue(any(
                    "first_failed_phase=physical_evidence_audit" in blocker
                    for blocker in result["code_blockers"]),
                    result["code_blockers"])

    def test_physical_audit_numeric_count_contradictions_are_diagnostic(self):
        policy = acceptance_policy()
        policy_raw = encoded(policy)
        workload = "sd-service-balanced"
        cases = (
            ("required_pairs", 4, "producer_policy_exact", "expected_count=5",
             "required_count_cannot_authenticate_policy"),
            ("attempted_pairs", 4, "retained_pair_manifest_exact",
             "expected_count=5", "attempted_count_cannot_authenticate_manifest"),
        )
        for field, observed, expected_class, expected_value, reason in cases:
            with self.subTest(field=field):
                campaign = physical_campaign_evidence(policy_raw)
                campaign["physical_evidence_audit"]["cohort_pair_counts"][
                    workload][field] = observed
                result = evaluate(policy=policy, campaign=campaign)
                self.assertEqual(result["release_verdict"], "BLOCKED")
                diagnostics = "\n".join(result["code_blockers"])
                for expected in (
                        "phase=physical_evidence_audit",
                        "failed_evidence_field=physical_evidence_audit."
                        f"cohort_pair_counts[].{field}",
                        f"expected_count_class={expected_class}",
                        expected_value,
                        f"observed_count={observed}",
                        f"reason={reason}",
                        "safe_action=recapture_and_reseal_campaign"):
                    self.assertIn(expected, diagnostics)
                self.assertNotIn(TARGET["partuuid"], diagnostics)

    def test_physical_fail_survives_unrelated_missing_pair_record(self):
        policy = acceptance_policy()
        campaign = physical_campaign_failure_evidence(encoded(policy))
        unrelated = "sd-service-representative"
        pairs = campaign["artifacts"]["pairs"]
        removed = next(
            pair for pair in pairs
            if pair["workload"] == unrelated and pair["pair_index"] == 5)
        pairs.remove(removed)
        campaign["record_count"] = len(pairs)

        # Missing unrelated evidence blocks completeness, but it cannot erase
        # the independent authenticated measurement failure witness.
        result = evaluate(policy=policy, campaign=campaign)
        self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertEqual(result["release_verdict"], "FAIL")
        diagnostics = "\n".join(result["code_blockers"])
        self.assertIn(
            "failed_evidence_field=physical_evidence_audit."
            "cohort_pair_counts[].attempted_pairs", diagnostics)
        self.assertIn("expected_count=4 observed_count=5", diagnostics)
        self.assertIn("safe_action=recapture_and_reseal_campaign", diagnostics)
        self.assertIn(
            "verdict=FAIL reason=authenticated_producer_failure", diagnostics)
        self.assertNotIn(TARGET["partuuid"], diagnostics)

    def test_physical_audit_malformed_nested_types_are_blocked_nonthrowing(self):
        policy = acceptance_policy()
        policy_raw = encoded(policy)
        private_marker = "/private/evidence/never-publish"

        def assert_malformed_diagnostic(
                result, phase, field, expected_type, observed):
            diagnostics = "\n".join(result["code_blockers"])
            for expected in (
                    f"phase={phase}",
                    f"failed_evidence_field={field}",
                    f"expected_type={expected_type}",
                    f"observed_type={type(observed).__name__}",
                    "original_error=unavailable",
                    "verdict=BLOCKED",
                    "safe_action=recapture_and_reseal_campaign"):
                self.assertIn(expected, diagnostics)
            self.assertNotIn(private_marker, diagnostics)

        # This exact JSON-compatible [] raised TypeError in the frozen
        # cohort membership test before a BLOCKED verdict could be returned.
        for malformed_workload in (
                [], {}, None, private_marker, False):
            with self.subTest(field="pair.workload",
                              observed_type=type(malformed_workload).__name__):
                campaign = physical_campaign_evidence(policy_raw)
                campaign["artifacts"]["pairs"][0][
                    "workload"] = malformed_workload
                result = evaluate(policy=policy, campaign=campaign)
                self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
                self.assertEqual(result["release_verdict"], "BLOCKED")
                self.assertTrue(any(
                    "first_failed_phase=physical_evidence_audit" in blocker
                    for blocker in result["code_blockers"]))
                assert_malformed_diagnostic(
                    result, "pair_manifest",
                    "artifacts.pairs[].workload", "str",
                    malformed_workload)

        for malformed_workload in (
                [], {}, None, private_marker, False):
            with self.subTest(field="audit.first_failed_evidence.workload",
                              observed_type=type(malformed_workload).__name__):
                campaign = physical_campaign_failure_evidence(policy_raw)
                campaign["physical_evidence_audit"][
                    "first_failed_evidence"]["workload"] = malformed_workload
                result = evaluate(policy=policy, campaign=campaign)
                self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
                self.assertEqual(result["release_verdict"], "BLOCKED")
                self.assertTrue(any(
                    "first_failed_phase=physical_evidence_audit" in blocker
                    for blocker in result["code_blockers"]))
                assert_malformed_diagnostic(
                    result, "physical_evidence_audit",
                    "physical_evidence_audit."
                    "first_failed_evidence.workload",
                    "str", malformed_workload)

        for malformed_identifier in ([], {}, None, ""):
            with self.subTest(field="decision.pair_id",
                              observed_type=type(malformed_identifier).__name__):
                campaign = physical_campaign_decision_failure_evidence(
                    policy_raw)
                campaign["artifacts"]["pairs"][0][
                    "pair_id"] = malformed_identifier
                result = evaluate(policy=policy, campaign=campaign)
                self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
                self.assertEqual(result["release_verdict"], "BLOCKED")
                assert_malformed_diagnostic(
                    result, "pair_manifest",
                    "artifacts.pairs[].pair_id", "str",
                    malformed_identifier)

        for malformed_counts in ([], {}, None, private_marker):
            with self.subTest(field="audit.cohort_pair_counts",
                              observed_type=type(malformed_counts).__name__):
                campaign = physical_campaign_evidence(policy_raw)
                campaign["physical_evidence_audit"][
                    "cohort_pair_counts"] = malformed_counts
                result = evaluate(policy=policy, campaign=campaign)
                self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
                self.assertEqual(result["release_verdict"], "BLOCKED")
                assert_malformed_diagnostic(
                    result, "physical_evidence_audit",
                    "physical_evidence_audit.cohort_pair_counts",
                    "dict", malformed_counts)

    def test_physical_audit_malformed_pair_preserves_prior_failed_phase(self):
        policy = acceptance_policy()
        campaign = physical_campaign_evidence(encoded(policy))
        campaign.pop("sealed_at_utc")
        campaign["artifacts"]["pairs"][0]["workload"] = []
        result = evaluate(policy=policy, campaign=campaign)
        self.assertEqual(result["release_verdict"], "BLOCKED")
        diagnostics = "\n".join(result["code_blockers"])
        # A missing earlier seal still wins the first-phase attribution.
        self.assertIn("first_failed_phase=sealed_at_utc", diagnostics)
        self.assertIn("failed_evidence_field=artifacts.pairs[].workload",
                      diagnostics)

    def test_physical_fail_keeps_independent_witness_with_screened_pairs(self):
        policy = acceptance_policy()
        policy_raw = encoded(policy)
        for campaign_factory in (
                physical_campaign_failure_evidence,
                physical_campaign_decision_failure_evidence):
            campaign = campaign_factory(policy_raw)
            unrelated = "sd-service-representative"
            counts = campaign["physical_evidence_audit"][
                "cohort_pair_counts"][unrelated]
            retained_pass_pairs = sum(
                1 for pair in campaign["artifacts"]["pairs"]
                if pair["workload"] == unrelated and
                pair["status"] == "PASS" and pair["excluded"] is False)
            self.assertEqual(counts["attempted_pairs"], retained_pass_pairs)
            # Issue #100: accepted is analysis-usable, not necessarily every
            # immutable PASS/non-excluded pair; zero remains a valid lower bound.
            counts["accepted_pairs"] = 0
            campaign["physical_evidence_audit"]["diagnostics"].append({
                "status": "BLOCKED",
                "metric": "pair.analysis_usable",
                "expected": True,
                "observed": None,
                "workload": unrelated,
                "pair_index": 1,
                "arm": None,
                "reason": "independent synthetic screening gap",
            })
            result = evaluate(policy=policy, campaign=campaign)
            self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
            self.assertEqual(result["release_verdict"], "FAIL")
            self.assertEqual(
                result["METADATA_RAM_MEASUREMENT"]["status"],
                "MEASURED_WITHIN_LIMIT")

    def test_physical_fail_survives_unrelated_malformed_audit_records(self):
        policy = acceptance_policy()
        policy_raw = encoded(policy)
        for campaign_factory in (
                physical_campaign_failure_evidence,
                physical_campaign_decision_failure_evidence):
            campaign = campaign_factory(policy_raw)
            audit = campaign["physical_evidence_audit"]
            unrelated = "sd-service-representative"
            self.assertNotEqual(
                audit["first_failed_evidence"]["workload"], unrelated)

            # These records are malformed and must block audit completeness,
            # but neither participates in the already authenticated FAIL.
            audit["cohort_pair_counts"][unrelated] = []
            audit["diagnostics"].append([])
            result = evaluate(policy=policy, campaign=campaign)
            self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
            self.assertEqual(result["release_verdict"], "FAIL")
            diagnostics = "\n".join(result["code_blockers"])
            for expected in (
                    "failed_evidence_field=physical_evidence_audit."
                    "cohort_pair_counts[].count",
                    "failed_evidence_field=physical_evidence_audit."
                    "diagnostics[]",
                    "expected_type=dict",
                    "observed_type=list",
                    "original_error=unavailable",
                    "safe_action=recapture_and_reseal_campaign"):
                self.assertIn(expected, diagnostics)
            self.assertTrue(any(
                "verdict=FAIL" in blocker and
                "reason=authenticated_producer_failure" in blocker
                for blocker in result["code_blockers"]),
                result["code_blockers"])

    def test_physical_audit_truncation_preserves_only_retained_failure(self):
        policy = acceptance_policy()
        policy_raw = encoded(policy)
        private_marker = "/private/physical-campaign/never-publish"
        for campaign_factory in (
                physical_campaign_failure_evidence,
                physical_campaign_decision_failure_evidence):
            with self.subTest(campaign_factory=campaign_factory.__name__):
                campaign = campaign_factory(policy_raw)
                audit = campaign["physical_evidence_audit"]
                # Producer truncation does not invalidate the first FAIL if its
                # matching diagnostic and sealed pair/count proof are retained.
                audit["omitted_diagnostic_count"] = 96
                audit["diagnostics"].append({
                    "status": "BLOCKED",
                    "metric": "unrelated.screen",
                    "reason": private_marker,
                })
                authenticated = evaluate(policy=policy, campaign=campaign)
                self.assertEqual(authenticated["CODE_PRODUCTION_READY"], "BLOCKED")
                self.assertEqual(authenticated["release_verdict"], "FAIL")
                diagnostics = "\n".join(authenticated["code_blockers"])
                self.assertIn("verdict=FAIL reason=authenticated_producer_failure",
                              diagnostics)
                for expected in (
                        "expected_source_identity_class=release_source",
                        "observed_source_identity_class=match",
                        "artifact_binding_class=match",
                        "qualification_target_binding_class=match"):
                    self.assertIn(expected, diagnostics)
                self.assertNotIn(
                    f"required_source_sha={SOURCE}", diagnostics)
                self.assertNotIn(
                    f"observed_source_sha={SOURCE}", diagnostics)
                self.assertNotIn(private_marker, diagnostics)
                self.assertNotIn(
                    private_marker, json.dumps(authenticated, sort_keys=True))

                # A first-failure claim without its retained matching diagnostic
                # is not authenticated, even if omitted diagnostics might have
                # contained that missing witness. Match the witness explicitly:
                # diagnostic ordering is not part of the producer contract.
                first_failure = audit["first_failed_evidence"]
                matching_diagnostics = [
                    diagnostic for diagnostic in audit["diagnostics"]
                    if isinstance(diagnostic, dict) and
                    diagnostic.get("status") == "FAIL" and
                    all(
                        diagnostic.get(field) == first_failure.get(field)
                        for field in ("metric", "workload", "pair_index", "arm"))
                ]
                self.assertEqual(len(matching_diagnostics), 1)
                audit["diagnostics"].remove(matching_diagnostics[0])
                unverifiable = evaluate(policy=policy, campaign=campaign)
                self.assertEqual(unverifiable["CODE_PRODUCTION_READY"], "BLOCKED")
                self.assertEqual(unverifiable["release_verdict"], "BLOCKED")
                self.assertTrue(any(
                    "first_failed_phase=physical_evidence_audit" in blocker and
                    "verdict=BLOCKED" in blocker and
                    "reason=missing_or_contradictory_campaign_proof" in blocker
                    for blocker in unverifiable["code_blockers"]),
                    unverifiable["code_blockers"])

    def test_physical_audit_failure_rejects_count_and_digest_substitution(self):
        policy = acceptance_policy()
        policy_raw = encoded(policy)
        malformed_count_faults = {
            "boolean_required_count": ("required_pairs", False),
            "list_attempted_count": ("attempted_pairs", []),
            "boolean_accepted_count": ("accepted_pairs", True),
        }
        for campaign_factory in (
                physical_campaign_failure_evidence,
                physical_campaign_decision_failure_evidence):
            for fault in (
                    *malformed_count_faults, "inflated_accepted_count",
                    "missing_evaluator_digest", "missing_sealer_digest",
                    "stale_audit_source", "wrong_audit_target"):
                with self.subTest(campaign_factory=campaign_factory.__name__,
                                  fault=fault):
                    campaign = campaign_factory(policy_raw)
                    audit = campaign["physical_evidence_audit"]
                    counts = audit["cohort_pair_counts"]["sd-service-balanced"]
                    if fault in malformed_count_faults:
                        field, observed = malformed_count_faults[fault]
                        counts[field] = copy.deepcopy(observed)
                    elif fault == "inflated_accepted_count":
                        counts["accepted_pairs"] = counts["attempted_pairs"] + 1
                    elif fault == "missing_evaluator_digest":
                        campaign["policy"]["evaluator"].pop("sha256")
                    elif fault == "missing_sealer_digest":
                        campaign["policy"]["evidence_sealer"].pop("sha256")
                    elif fault == "stale_audit_source":
                        audit["admitted_source_sha"] = "b" * 40
                    else:
                        audit["admitted_target_partuuid"] = "ffffffff-01"
                    result = evaluate(policy=policy, campaign=campaign)
                    self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
                    self.assertEqual(result["release_verdict"], "BLOCKED")
                    self.assertTrue(any(
                        "expected_source_identity_class=release_source"
                        in blocker and
                        "observed_source_identity_class=match" in blocker and
                        "verdict=BLOCKED" in blocker and
                        "reason=missing_or_contradictory_campaign_proof"
                        in blocker for blocker in result["code_blockers"]),
                        result["code_blockers"])
                    diagnostics = "\n".join(result["code_blockers"])
                    self.assertNotIn(
                        f"required_source_sha={SOURCE}", diagnostics)
                    self.assertNotIn(
                        f"observed_source_sha={SOURCE}", diagnostics)
                    if fault in malformed_count_faults:
                        field, observed = malformed_count_faults[fault]
                        self.assertTrue(any(
                            "failed_evidence_field=physical_evidence_audit."
                            f"cohort_pair_counts[].{field}" in blocker and
                            "expected_type=int" in blocker and
                            f"observed_type={type(observed).__name__}" in blocker and
                            "verdict=BLOCKED" in blocker and
                            "safe_action=recapture_and_reseal_campaign" in blocker
                            for blocker in result["code_blockers"]),
                            result["code_blockers"])

        # A PASS audit cannot be complete if it silently drops diagnostics.
        campaign = physical_campaign_evidence(policy_raw)
        campaign["physical_evidence_audit"]["omitted_diagnostic_count"] = 1
        incomplete = evaluate(policy=policy, campaign=campaign)
        self.assertEqual(incomplete["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertEqual(incomplete["release_verdict"], "BLOCKED")


    def test_exact_release_binding_diagnostics_redact_forged_identifiers(self):
        policy = acceptance_policy()
        report = owner_report()
        forged_source = "b" * 40
        forged_module = "7" * 64
        report["source_sha"] = forged_source
        report["tested_commit_sha"] = forged_source
        report["qualified_artifacts"]["module_sha256"] = forged_module
        owner_result = evaluate(report=report, policy=policy)
        self.assertEqual(owner_result["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertEqual(owner_result["release_verdict"], "BLOCKED")
        owner_diagnostics = "\n".join(owner_result["code_blockers"])
        self.assertIn("observed_report_source_identity_class=mismatch",
                      owner_diagnostics)
        self.assertIn("observed_tested_commit_identity_class=mismatch",
                      owner_diagnostics)
        self.assertIn("observed_artifact_binding_class=mismatch",
                      owner_diagnostics)

        physical = real_swap_evidence(
            encoded(owner_report()), encoded(policy))
        physical["source_sha"] = forged_source
        real_swap_result = evaluate(physical=physical)
        self.assertEqual(real_swap_result["CODE_PRODUCTION_READY"], "BLOCKED")
        real_swap_diagnostics = "\n".join(real_swap_result["code_blockers"])
        self.assertIn("evidence_class=persistent_real_swap",
                      real_swap_diagnostics)
        self.assertIn("observed_source_identity_class=mismatch",
                      real_swap_diagnostics)
        self.assertIn("observed_artifact_binding_class=match",
                      real_swap_diagnostics)

        for diagnostics in (owner_diagnostics, real_swap_diagnostics):
            for protected_value in (
                    SOURCE, forged_source, ARTIFACTS["module_sha256"],
                    forged_module, HOST_ID, TARGET["partuuid"]):
                self.assertNotIn(protected_value, diagnostics)


    def test_cold_boot_failure_target_diagnostics_separate_target_and_parent(self):
        report = owner_report()
        policy = acceptance_policy()
        report_raw, policy_raw = encoded(report), encoded(policy)
        cases = (
            ("forged-target",
             {"selected_partuuid": "ffffffff-01"},
             "mismatch", "match", "ffffffff-01"),
            ("malformed-target",
             {"selected_partuuid": "private-target-identity"},
             "invalid", "match", "private-target-identity"),
            ("invalid-parent",
             {"selected_target_parent": "/private/parent-never-publish"},
             "match", "invalid", "/private/parent-never-publish"),
        )
        for label, overrides, target_class, parent_class, protected_value in cases:
            with self.subTest(case=label):
                raw = cold_boot_evidence_raw(
                    status="FAIL", failure_reasons="swapz_target_error",
                    **overrides)
                evidence = current_evidence(report_raw, policy_raw)
                evidence["release_evidence"]["owner_observed_reboot"].update(
                    status="FAIL", observed=True, overall="FAIL",
                    evidence_sha256=hashlib.sha256(raw).hexdigest())
                result = evaluate(
                    report, evidence, policy, cold_boot_raw=raw)
                self.assertEqual(result["release_verdict"], "BLOCKED")
                self.assertEqual(result["COLD_BOOT_OBSERVED"], "NO")
                diagnostics = "\n".join(result["cold_boot_blockers"])
                self.assertIn(
                    "expected_target_identity_class=authorized_target",
                    diagnostics)
                self.assertIn(
                    f"observed_target_identity_class={target_class}",
                    diagnostics)
                self.assertIn(
                    "expected_parent_identity_class="
                    "current_valid_removable_parent",
                    diagnostics)
                self.assertIn(
                    f"observed_parent_identity_class={parent_class}",
                    diagnostics)
                for value in (
                        protected_value, TARGET["partuuid"], SOURCE,
                        ARTIFACTS["module_sha256"], HOST_ID):
                    self.assertNotIn(value, diagnostics)

    def test_cold_boot_refusals_classify_target_and_module_without_raw_values(self):
        report = owner_report()
        policy = acceptance_policy()
        report_raw, policy_raw = encoded(report), encoded(policy)
        forged_source = "b" * 40
        forged_module = "7" * 64
        forged_target = "ffffffff-01"
        private_mapper = "private_mapper_identity"
        for cold_boot_status in ("PASS", "FAIL"):
            with self.subTest(status=cold_boot_status):
                raw = cold_boot_evidence_raw(
                    status=cold_boot_status,
                    failure_reasons=(
                        "swapz_target_error"
                        if cold_boot_status == "FAIL" else ""),
                    loaded_module_build_source_sha=forged_source,
                    module_artifact_sha256=forged_module,
                    selected_partuuid=forged_target,
                    mapper_sysfs_dm_name=private_mapper)
                evidence = current_evidence(report_raw, policy_raw)
                evidence["release_evidence"]["owner_observed_reboot"].update(
                    status=cold_boot_status, observed=True,
                    overall=cold_boot_status,
                    evidence_sha256=hashlib.sha256(raw).hexdigest())
                result = evaluate(
                    report, evidence, policy, cold_boot_raw=raw)
                self.assertEqual(result["release_verdict"], "BLOCKED")
                self.assertEqual(result["COLD_BOOT_OBSERVED"], "NO")
                diagnostics = "\n".join(result["cold_boot_blockers"])
                self.assertIn(
                    "expected_target_identity_class=authorized_target"
                    if cold_boot_status == "FAIL" else
                    "authorized target identity", diagnostics)
                if cold_boot_status == "FAIL":
                    self.assertIn("observed_module_digest_binding_class=mismatch",
                                  diagnostics)
                else:
                    self.assertIn("observed_mapper_sysfs_identity_class=mismatch",
                                  diagnostics)
                for protected_value in (
                        SOURCE, forged_source, ARTIFACTS["module_sha256"],
                        forged_module, TARGET["partuuid"], forged_target,
                        private_mapper, HOST_ID):
                    self.assertNotIn(protected_value, diagnostics)

    def test_physical_audit_negative_overflow_and_bool_counts_are_blocked(self):
        policy = acceptance_policy()
        policy_raw = encoded(policy)
        for campaign_factory in (
                physical_campaign_evidence,
                physical_campaign_failure_evidence,
                physical_campaign_decision_failure_evidence):
            for field, invalid_count in (
                    ("required_pairs", True),
                    ("attempted_pairs", False),
                    ("accepted_pairs", True),
                    ("required_pairs", -1),
                    ("attempted_pairs", -1),
                    ("accepted_pairs", -1),
                    ("required_pairs", 2 ** 64),
                    ("attempted_pairs", -(2 ** 64)),
                    ("accepted_pairs", 2 ** 64)):
                with self.subTest(campaign=campaign_factory.__name__,
                                  field=field, count=invalid_count):
                    campaign = campaign_factory(policy_raw)
                    campaign["physical_evidence_audit"]["cohort_pair_counts"][
                        "sd-service-balanced"][field] = invalid_count
                    result = evaluate(policy=policy, campaign=campaign)
                    self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
                    self.assertEqual(result["release_verdict"], "BLOCKED")
                    diagnostics = "\n".join(result["code_blockers"])
                    self.assertNotIn(TARGET["partuuid"], diagnostics)
                    self.assertNotIn(SOURCE, diagnostics)
                    if (
                            type(invalid_count) is int and
                            abs(invalid_count) >
                            EVALUATOR.RAM_TRACE_VALIDATOR["MAX_UINT64"]):
                        self.assertIn("JSON integer exceeds evidence bound",
                                      diagnostics)
                    else:
                        self.assertIn("physical_evidence_audit", diagnostics)
                    if type(invalid_count) is bool:
                        self.assertIn(
                            "failed_evidence_field=physical_evidence_audit."
                            f"cohort_pair_counts[].{field}", diagnostics)
                        self.assertIn("expected_type=int", diagnostics)

    def _failed_owner_diagnostics(self, private_marker):
        report = owner_report()
        policy = acceptance_policy()
        observed_source_sha = "b" * 40
        observed_module_sha256 = "7" * 64
        report["overall"] = "FAIL"
        report["source_sha"] = observed_source_sha
        report["tested_commit_sha"] = observed_source_sha
        report["qualified_artifacts"][
            "module_sha256"] = observed_module_sha256
        report["stages"][1].update(
            status="FAIL", exit_code=1, failed_phase="native-contract",
            diagnostic=private_marker)
        result = evaluate(report=report, policy=policy)
        return (
            "\n".join(result["code_blockers"]),
            observed_source_sha,
            observed_module_sha256,
        )

    def test_proven_current_source_owner_failure_is_not_missing_evidence(self):
        report = owner_report()
        report["overall"] = "FAIL"
        report["stages"][1].update(
            status="FAIL", exit_code=1, failed_phase="native-contract")
        # The real runner is fail-fast: a proven current-source failure may
        # legitimately retain only the canonical prefix through the failed stage.
        report["stages"] = report["stages"][:2]
        result = evaluate(report=report)
        self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertEqual(result["release_verdict"], "FAIL")
        report["source_sha"] = "b" * 40
        report["tested_commit_sha"] = "b" * 40
        stale = evaluate(report=report)
        self.assertEqual(stale["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertEqual(stale["release_verdict"], "BLOCKED")

    def test_invalid_source_cannot_promote_failure_classification(self):
        invalid_source = "not-a-git-sha"
        report = owner_report()
        report["overall"] = "FAIL"
        report["source_sha"] = invalid_source
        report["tested_commit_sha"] = invalid_source
        report["stages"][1].update(
            status="FAIL", exit_code=1, failed_phase="native-contract")
        report["stages"] = report["stages"][:2]
        policy = acceptance_policy()
        result = EVALUATOR.evaluate_release(
            invalid_source, report, encoded(report), {}, policy,
            encoded(policy))
        self.assertEqual(result["CODE_PRODUCTION_READY"], "BLOCKED")
        self.assertEqual(result["release_verdict"], "BLOCKED")

    def test_failure_diagnostics_do_not_disclose_private_input(self):
        private_marker = "/private/workspace token=do-not-echo"
        diagnostics, _, _ = self._failed_owner_diagnostics(private_marker)
        self.assertNotIn(private_marker, diagnostics)

    def test_failure_diagnostics_preserve_phase_and_source_artifact_identity(self):
        # Historical pre-fix observation, now guarded by this regression:
        # Known diagnostic gap: the first authoritative failed phase and the
        # required/observed source and artifact identities are currently lost.
        # Retain their exact bindings without exposing raw evidence.
        # Identity classes now replace exposed protected SHA/digest values.
        diagnostics, observed_source_sha, observed_module_sha256 = (
            self._failed_owner_diagnostics("synthetic-private-marker"))
        required_markers = (
            "native-contract",
            "FAIL",
            "owner qualification",
            "mandatory owner qualification stages",
            "expected_source_identity_class=release_source",
            "observed_report_source_identity_class=mismatch",
            "observed_tested_commit_identity_class=mismatch",
            "metric=module_sha256",
            "expected_artifact_digest_class=qualified_release_artifact",
            "observed_artifact_binding_class=mismatch",
        )
        missing = [
            marker for marker in required_markers
            if marker not in diagnostics
        ]
        self.assertEqual(missing, [], diagnostics)
        for protected_value in (
                SOURCE, observed_source_sha, ARTIFACTS["module_sha256"],
                observed_module_sha256, TARGET["partuuid"], HOST_ID):
            self.assertNotIn(protected_value, diagnostics)

if __name__ == "__main__":
    unittest.main()
