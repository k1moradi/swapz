#!/usr/bin/env python3
"""Private make test runner: one bounded, replace-in-place, sanitized report."""
import argparse
import ast
import fcntl
import hashlib
import json
import math
import os
import re
import secrets
import signal
from pathlib import Path
import stat
import statistics
import subprocess
import sys
import tempfile
import textwrap
import time

# The per-device-class goal module is shared with the private history plotter.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import product_goals  # noqa: E402
import ram_qualification_identity  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
GIT_RESULT = "test_results.json"
REPORT = ROOT / GIT_RESULT
OFFICIAL_STAGE_NAMES = (
    "Build module and helpers",
    "Native and rootless contracts",
    "Kernel warnings W=1",
    "Kernel warnings W=2",
    "Owned RAM smoke + mixed/QD pilot",
)
HOST_CPU_INT_FIELDS = ("wall_ns", "online_cpus", "affinity_cpus", "tick_hz")
HOST_CPU_FLOAT_FIELDS = ("busy_fraction", "steal_fraction", "pressure_some_fraction")
HOST_CPU_FIELDS = HOST_CPU_INT_FIELDS + HOST_CPU_FLOAT_FIELDS
REPO = "k1moradi/swapz"
QUALIFIED_ARTIFACTS = (
    ("formatter_sha256", "build/userspace/swapzctl", True),
    ("module_sha256", "build/kernel/experimental/dm-swapz.ko", False),
    ("oracle_sha256", "build/tests/device-roundtrip", True),
)
PRODUCTION_READINESS_SCHEMA = "swapz-production-readiness-v2"
PRODUCTION_READINESS_REQUIRED_EVIDENCE = (
    "production_source",
    "clean_build_state",
    "qualified_artifact_hashes",
    "required_ci",
    "exact_source_owner_make_test",
    "owned_nullblk_qualification",
    "unresolved_critical_issues",
    "authorized_target_identity",
    "real_linux_swap",
    "maximum_capacity_and_ram",
    "sustained_physical_performance",
    "lifecycle_deployment_state",
    "installed_artifact_identity",
    "cold_boot_harness",
    "owner_observed_reboot",
)
PRODUCTION_READINESS_CODE_EVIDENCE = (
    "production_source", "clean_build_state", "qualified_artifact_hashes",
    "required_ci", "exact_source_owner_make_test",
    "owned_nullblk_qualification", "unresolved_critical_issues",
    "authorized_target_identity", "real_linux_swap",
    "maximum_capacity_and_ram", "sustained_physical_performance",
)
PRODUCTION_READINESS_DEPLOYMENT_EVIDENCE = (
    "production_source", "clean_build_state", "qualified_artifact_hashes",
    "required_ci", "exact_source_owner_make_test",
    "authorized_target_identity", "lifecycle_deployment_state",
    "installed_artifact_identity",
    "cold_boot_harness",
)
PRODUCTION_READINESS_REQUIRED_CI = (
    "Native kernel-C project-goal regressions",
    "Experimental swapz production C qualification",
    "Systemd and package production-readiness",
)
PRODUCTION_READINESS_PERSISTENT_EVIDENCE = (
    "real_linux_swap",
    "maximum_capacity_and_ram",
    "sustained_physical_performance",
)
COLUMNS = ("off", "sync", "async")
# Cap values are kernel null_blk MiB/s units; request delay is nanoseconds.
# Labels describe SYNTHETIC profiles, never a real SD/SSD device.
MODEL_SPECS = {
    "sd_emulated": {"cap_mib_s": 10, "completion_nsec": 1000000, "irqmode": 2,
                    "queue_mode": 2, "submit_queues": 1, "hw_queue_depth": 1,
                    "purpose": "SYNTHETIC_LOW_BANDWIDTH_HIGH_DELAY_SERIAL_DEPTH1"},
    "ssd_emulated": {"cap_mib_s": 80, "completion_nsec": 150000, "irqmode": 2,
                     "queue_mode": 2, "submit_queues": 1, "hw_queue_depth": 64,
                     "purpose": "SYNTHETIC_HIGHER_BANDWIDTH_LOWER_DELAY_QUEUED_DEPTH64"},
}
MODEL_ORDER = tuple(MODEL_SPECS)
# Directional service envelopes answer a different question from the retained
# slow/fast qualification pair: where does saved lower I/O stop translating
# into useful service as storage latency falls and queue capability rises?
# They remain null_blk models, never physical-device claims.
STORAGE_ENVELOPE_SPECS = {
    "sd_card": {"cap_mib_s": 100, "completion_nsec": 500000, "irqmode": 2,
                "queue_mode": 2, "submit_queues": 1, "hw_queue_depth": 4,
                "purpose": "SYNTHETIC_MODERN_SD_SERVICE_ENVELOPE"},
    "sata_ssd": {"cap_mib_s": 500, "completion_nsec": 100000, "irqmode": 2,
                 "queue_mode": 2, "submit_queues": 1, "hw_queue_depth": 32,
                 "purpose": "SYNTHETIC_MODERN_SATA_SERVICE_ENVELOPE"},
    "nvme_gen4": {"cap_mib_s": 6500, "completion_nsec": 25000, "irqmode": 2,
                  "queue_mode": 2, "submit_queues": 4, "hw_queue_depth": 64,
                  "purpose": "SYNTHETIC_GEN4_NVME_SERVICE_ENVELOPE"},
    "nvme_gen5": {"cap_mib_s": 12000, "completion_nsec": 14000, "irqmode": 2,
                  "queue_mode": 2, "submit_queues": 4, "hw_queue_depth": 64,
                  "purpose": "SYNTHETIC_GEN5_NVME_SERVICE_ENVELOPE"},
}
STORAGE_ENVELOPE_ORDER = tuple(STORAGE_ENVELOPE_SPECS)
# Five adjacent matched rounds with mode order alternated between rounds.
CONFIRMATION_SEQUENCE = (0, 1, 1, 0, 0, 1, 1, 0, 0, 1)
PAIRED_CI95_T_N5 = 2.7764451051977987
LOGICAL_BLOCK_BYTES = 4096


def device_model_limits(spec, offered_qd=None):
    """Analytical null_blk cap and unmerged 4KiB latency ceiling.

    A workload cannot consume hardware depth that it does not offer. Historical
    qualification calls omit offered_qd to preserve the existing model record;
    modern storage-envelope diagnostics pass QD32 explicitly.
    """
    cap_mbps = spec["cap_mib_s"] * (1 << 20) / 1_000_000.0
    available_depth = spec["submit_queues"] * spec["hw_queue_depth"]
    effective_depth = available_depth
    if offered_qd is not None:
        effective_depth = min(effective_depth, offered_qd)
    latency_mbps = (LOGICAL_BLOCK_BYTES * effective_depth *
                    1_000_000_000.0 / spec["completion_nsec"] / 1_000_000.0)
    return {
        "cap_decimal_mbps": cap_mbps,
        "effective_queue_depth": effective_depth,
        "unmerged_4k_latency_ceiling_mbps": latency_mbps,
        "effective_4k_model_ceiling_mbps": min(cap_mbps, latency_mbps),
    }


def _valid_sha256(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def _readiness_artifact_hashes_valid(hashes):
    return (isinstance(hashes, dict) and
            set(hashes) == {"formatter_sha256", "module_sha256", "oracle_sha256"} and
            all(_valid_sha256(hashes.get(name))
                for name in ("formatter_sha256", "module_sha256", "oracle_sha256")))


def _readiness_run_id_valid(value):
    """Accept only canonical positive signed-64-bit GitHub Actions run IDs."""
    if type(value) is int:
        return 0 < value <= (1 << 63) - 1
    if not isinstance(value, str) or not 1 <= len(value) <= 19:
        return False
    return (re.fullmatch(r"[1-9][0-9]*", value) is not None and
            int(value) <= (1 << 63) - 1)


def owner_qualification_artifacts_available(artifacts):
    """An owner PASS requires all three final artifact digests."""
    if (not isinstance(artifacts, dict) or
            set(artifacts) != {"status", "formatter_sha256",
                               "module_sha256", "oracle_sha256"} or
            artifacts["status"] != "AVAILABLE"):
        return False
    hashes = {name: artifacts[name] for name in (
        "formatter_sha256", "module_sha256", "oracle_sha256")}
    return _readiness_artifact_hashes_valid(hashes)


def _readiness_target_key(target):
    """Return stable target identity fields, excluding ephemeral device numbers."""
    if not isinstance(target, dict):
        return None
    partuuid = target.get("partuuid")
    device_bytes = target.get("device_bytes")
    if (not isinstance(partuuid, str) or partuuid != partuuid.lower() or
            not re.fullmatch(
                r"[0-9a-f](?:[0-9a-f]|-(?=[0-9a-f])){6,62}[0-9a-f]",
                partuuid) or
            "--" in partuuid or
            len(partuuid.replace("-", "")) < 8 or
            type(device_bytes) is not int or
            device_bytes // LOGICAL_BLOCK_BYTES < 2):
        return None
    return partuuid, device_bytes


def production_acceptance_manifest_sha256():
    """Return the exact canonical frozen-policy digest, or None if unusable."""
    path = ROOT / "docs/production-acceptance.json"

    def unique_object(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"duplicate production-acceptance key {key}")
            result[key] = value
        return result

    try:
        payload = path.read_bytes()
        manifest = json.loads(payload, object_pairs_hook=unique_object)
    except (OSError, UnicodeError, ValueError, TypeError):
        return None
    required = {
        "schema", "status", "primary_real_swap", "physical_qualification"}
    physical = manifest.get("physical_qualification") if isinstance(
        manifest, dict) else None
    if (not isinstance(manifest, dict) or set(manifest) != required or
            manifest.get("schema") != "swapz-production-acceptance-v1" or
            manifest.get("status") != "FROZEN" or
            not isinstance(manifest.get("primary_real_swap"), dict) or
            not isinstance(physical, dict) or
            physical.get("schema") != "swapz-performance-qualification-v1" or
            physical.get("prospective") is not True):
        return None
    return hashlib.sha256(payload).hexdigest()


def _readiness_pass_payload_valid(
        name, entry, current_source_sha, acceptance_manifest_sha256):
    observed = entry.get("observed_at_utc")
    if not isinstance(observed, str) or not observed.strip():
        return False
    if name == "production_source":
        return True
    if name == "clean_build_state":
        return entry.get("clean") is True
    if name == "qualified_artifact_hashes":
        return (entry.get("qualified") is True and
                _readiness_artifact_hashes_valid(entry.get("hashes")))
    if name == "required_ci":
        runs = entry.get("runs")
        if (not isinstance(runs, list) or
                len(runs) != len(PRODUCTION_READINESS_REQUIRED_CI)):
            return False
        for workflow in PRODUCTION_READINESS_REQUIRED_CI:
            matching = [run for run in runs if isinstance(run, dict) and
                        run.get("workflow") == workflow]
            if len(matching) != 1:
                return False
            run = matching[0]
            if (run.get("head_sha") != current_source_sha or
                    run.get("result") != "PASS" or
                    run.get("status") != "completed" or
                    run.get("conclusion") != "success" or
                    not _readiness_run_id_valid(run.get("run_id"))):
                return False
        # A GitHub run belongs to one workflow: aliases cannot supply three.
        run_ids = [int(run["run_id"]) for run in runs]
        return len(run_ids) == len(set(run_ids))
    if name == "exact_source_owner_make_test":
        return (entry.get("overall") == "PASS" and
                entry.get("tested_source_sha") == current_source_sha and
                _valid_sha256(entry.get("report_sha256")) and
                _readiness_artifact_hashes_valid(
                    entry.get("hashes")))
    if name == "owned_nullblk_qualification":
        return (entry.get("overall") == "PASS" and
                _valid_sha256(entry.get("evidence_sha256")) and
                _readiness_artifact_hashes_valid(entry.get("hashes")))
    if name == "unresolved_critical_issues":
        return (
            type(entry.get("count")) is int and entry["count"] == 0 and
            entry.get("issues") == [])
    if name == "authorized_target_identity":
        return (entry.get("authorized") is True and
                _readiness_target_key(entry.get("target")) is not None)
    if name == "real_linux_swap":
        installed_artifacts = entry.get("qualified_installed_artifacts")
        execution_control_sha256 = entry.get(
            "physical_execution_control_sha256")
        return (entry.get("overall") == "PASS" and
                entry.get("swap_out_in") == "PASS" and
                entry.get("acceptance_manifest_sha256") ==
                acceptance_manifest_sha256 and
                _readiness_artifact_hashes_valid(installed_artifacts) and
                _valid_sha256(execution_control_sha256) and
                execution_control_sha256 !=
                installed_artifacts.get("formatter_sha256") and
                entry.get("installed_control_privileged_execution_enabled")
                is False and
                _valid_sha256(entry.get("evidence_sha256")))
    if name == "maximum_capacity_and_ram":
        return (entry.get("overall") == "PASS" and
                entry.get("incompressible") == "PASS" and
                entry.get("acceptance_manifest_sha256") ==
                acceptance_manifest_sha256 and
                type(entry.get("logical_capacity_bytes")) is int and
                entry["logical_capacity_bytes"] > 0 and
                type(entry.get("peak_ram_bytes")) is int and
                entry["peak_ram_bytes"] > 0 and
                _valid_sha256(entry.get("evidence_sha256")))
    if name == "sustained_physical_performance":
        return (entry.get("overall") == "PASS" and
                entry.get("sustained") == "PASS" and
                entry.get("acceptance_manifest_sha256") ==
                acceptance_manifest_sha256 and
                _valid_sha256(entry.get("evidence_sha256")))
    if name == "lifecycle_deployment_state":
        return (entry.get("overall") == "PASS" and
                entry.get("lifecycle") == "PASS" and
                entry.get("deployment") == "PASS" and
                _valid_sha256(entry.get("evidence_sha256")))
    if name == "installed_artifact_identity":
        return (entry.get("installed") is True and
                _readiness_artifact_hashes_valid(entry.get("hashes")))
    if name == "cold_boot_harness":
        return (entry.get("armed") is True and
                _valid_sha256(entry.get("evidence_sha256")))
    if name == "owner_observed_reboot":
        return (entry.get("observed") is True and
                entry.get("overall") == "PASS" and
                _valid_sha256(entry.get("evidence_sha256")))
    return False


def _readiness_combine(statuses):
    statuses = tuple(statuses)
    if "FAIL" in statuses:
        return "FAIL"
    if "BLOCKED" in statuses:
        return "BLOCKED"
    if "IN_PROGRESS" in statuses:
        return "IN_PROGRESS"
    return ("PASS" if statuses and
            all(status == "PASS" for status in statuses) else "BLOCKED")


def evaluate_production_readiness(snapshot, current_source_sha):
    """Evaluate release evidence without upgrading stale or missing observations."""
    blocked = {
        "release_verdict": "BLOCKED",
        "CODE_PRODUCTION_READY": "BLOCKED",
        "DEPLOYMENT_PRODUCTION_READY": "BLOCKED",
        "PRODUCTION_READY_FOR_OWNER_REBOOT": "BLOCKED",
        "COLD_BOOT_HARNESS": "BLOCKED",
        "COLD_BOOT_OBSERVED": "BLOCKED",
        "evidence_statuses": {},
        "reasons": {},
    }
    if not isinstance(current_source_sha, str) or not re.fullmatch(
            r"[0-9a-f]{40}", current_source_sha):
        blocked["reasons"]["report"] = "current production source SHA unavailable"
        return blocked
    if (not isinstance(snapshot, dict) or
            snapshot.get("schema") != PRODUCTION_READINESS_SCHEMA):
        blocked["reasons"]["report"] = "unsupported readiness schema"
        return blocked
    if snapshot.get("snapshot_kind") != "CURRENT":
        blocked["reasons"]["report"] = "historical readiness snapshot"
        return blocked
    evidence = snapshot.get("release_evidence")
    if not isinstance(evidence, dict):
        blocked["reasons"]["report"] = "release_evidence missing"
        return blocked
    acceptance_manifest_sha256 = production_acceptance_manifest_sha256()
    if acceptance_manifest_sha256 is None:
        blocked["reasons"]["report"] = (
            "frozen production acceptance manifest unavailable")
        return blocked

    statuses = {}
    reasons = {}
    for name in PRODUCTION_READINESS_REQUIRED_EVIDENCE:
        entry = evidence.get(name)
        if not isinstance(entry, dict):
            statuses[name] = "BLOCKED"
            reasons[name] = "required evidence missing"
            continue
        if (entry.get("current") is not True or
                entry.get("source_sha") != current_source_sha):
            statuses[name] = "BLOCKED"
            reasons[name] = "evidence is historical or source-unbound"
            continue
        status = entry.get("status")
        if status not in ("PASS", "FAIL", "BLOCKED", "IN_PROGRESS"):
            statuses[name] = "BLOCKED"
            reasons[name] = "unrecognized or historical evidence status"
            continue
        if (status == "PASS" and
                not _readiness_pass_payload_valid(
                    name, entry, current_source_sha,
                    acceptance_manifest_sha256)):
            statuses[name] = "BLOCKED"
            reasons[name] = "PASS payload is incomplete or unqualified"
            continue
        if (status == "PASS" and
                name in PRODUCTION_READINESS_PERSISTENT_EVIDENCE):
            statuses[name] = "BLOCKED"
            reasons[name] = (
                "summary-only PASS requires canonical persistent-evidence "
                "evaluation")
            continue
        statuses[name] = status
        reasons[name] = entry.get("reason", "")

    if statuses.get("authorized_target_identity") == "PASS":
        authorized_target = _readiness_target_key(
            evidence["authorized_target_identity"].get("target"))
        for name in (
                "real_linux_swap", "maximum_capacity_and_ram",
                "sustained_physical_performance",
                "lifecycle_deployment_state", "cold_boot_harness",
                "owner_observed_reboot"):
            entry = evidence.get(name, {})
            if (statuses.get(name) == "PASS" and
                    _readiness_target_key(entry.get("target")) !=
                    authorized_target):
                statuses[name] = "BLOCKED"
                reasons[name] = (
                    "release evidence targets a different authorized device")

    if statuses.get("qualified_artifact_hashes") == "PASS":
        qualified_hashes = evidence["qualified_artifact_hashes"]["hashes"]
        owner_test = evidence.get("exact_source_owner_make_test", {})
        if (statuses.get("exact_source_owner_make_test") == "PASS" and
                owner_test.get("hashes") != qualified_hashes):
            statuses["exact_source_owner_make_test"] = "BLOCKED"
            reasons["exact_source_owner_make_test"] = (
                "owner qualification artifact hashes differ from release hashes")
        owned_nullblk = evidence.get("owned_nullblk_qualification", {})
        if statuses.get("owned_nullblk_qualification") == "PASS":
            lifecycle_hashes = owned_nullblk.get("hashes", {})
            if any(
                    lifecycle_hashes.get(key) != qualified_hashes.get(key)
                    for key in ("module_sha256", "oracle_sha256")):
                statuses["owned_nullblk_qualification"] = "BLOCKED"
                reasons["owned_nullblk_qualification"] = (
                    "lifecycle module/oracle hashes differ from release hashes")
        real_swap = evidence.get("real_linux_swap", {})
        if (statuses.get("real_linux_swap") == "PASS" and
                real_swap.get("qualified_installed_artifacts") !=
                qualified_hashes):
            statuses["real_linux_swap"] = "BLOCKED"
            reasons["real_linux_swap"] = (
                "real-swap artifact hashes differ from qualified release hashes")
        installed = evidence.get("installed_artifact_identity", {})
        if (statuses.get("installed_artifact_identity") == "PASS" and
                installed.get("hashes") != qualified_hashes):
            statuses["installed_artifact_identity"] = "BLOCKED"
            reasons["installed_artifact_identity"] = (
                "installed artifact hashes differ from qualified release hashes")

    code = _readiness_combine(
        statuses[name] for name in PRODUCTION_READINESS_CODE_EVIDENCE)
    deployment = _readiness_combine(
        statuses[name] for name in PRODUCTION_READINESS_DEPLOYMENT_EVIDENCE)
    ready_for_reboot = _readiness_combine((code, deployment))
    release = _readiness_combine(
        statuses[name] for name in PRODUCTION_READINESS_REQUIRED_EVIDENCE)
    return {
        "release_verdict": release,
        "CODE_PRODUCTION_READY": code,
        "DEPLOYMENT_PRODUCTION_READY": deployment,
        "PRODUCTION_READY_FOR_OWNER_REBOOT": ready_for_reboot,
        "COLD_BOOT_HARNESS": statuses["cold_boot_harness"],
        "COLD_BOOT_OBSERVED": statuses["owner_observed_reboot"],
        "evidence_statuses": statuses,
        "reasons": reasons,
    }


def paired_ci95(values):
    if len(values) != 5 or any(not isinstance(value, (int, float))
                               for value in values):
        raise ValueError("five numeric matched deltas required")
    center = statistics.mean(values)
    half_width = PAIRED_CI95_T_N5 * statistics.stdev(values) / math.sqrt(5)
    return {
        "n": 5,
        "mean": center,
        "low": center - half_width,
        "high": center + half_width,
    }


def matched_binary_pairs(rows, field):
    if len(rows) != len(CONFIRMATION_SEQUENCE) or \
            [row.get(field) for row in rows] != list(CONFIRMATION_SEQUENCE):
        raise ValueError("five counterbalanced matched rounds required")
    pairs = []
    for index in range(0, len(rows), 2):
        first, second = rows[index:index + 2]
        pairs.append({
            first[field]: first,
            second[field]: second,
        })
    return pairs


CLOSE_REASON_LABELS = (
    ("close_full", "full"),
    ("close_duplicate", "duplicate"), ("close_zero", "zero"),
    ("close_fua", "fua"),
    ("close_read_conflict", "read-conflict"),
    ("close_read_unrelated", "read-unrelated"),
    ("close_discard", "discard"), ("close_preflush", "preflush"),
    ("close_quantum", "quantum"), ("close_idle", "idle"),
    ("close_shutdown", "shutdown"), ("close_other", "other"),
)
CLOSE_REASON_FIELDS = tuple(field for field, _ in CLOSE_REASON_LABELS)
ONE_PAGE_CLOSE_LABELS = (
    ("win1_full", "full"),
    ("win1_duplicate", "duplicate"), ("win1_zero", "zero"),
    ("win1_fua", "fua"),
    ("win1_read_conflict", "read-conflict"),
    ("win1_read_unrelated", "read-unrelated"),
    ("win1_discard", "discard"), ("win1_preflush", "preflush"),
    ("win1_quantum", "quantum"), ("win1_idle", "idle"),
    ("win1_shutdown", "shutdown"), ("win1_other", "other"),
)
ONE_PAGE_CLOSE_FIELDS = tuple(field for field, _ in ONE_PAGE_CLOSE_LABELS)
K1_READY_WAIT_FIELDS = (
    "k1_ready_wait_windows", "k1_ready_wait_records",
    "k1_ready_wait_wall_ns", "k1_ready_wait_max_records",
    "k1_ready_wait_full", "k1_ready_wait_fence", "k1_ready_wait_other")
KERNEL_READ_FIELDS = ("read_meta_reqs", "read_payload_reqs",
                      "read_payload_blocks", "lower_read_wall_ns",
                      "decode_wall_ns", "read_copy_wall_ns",
                      "read_copy_bytes", "read_engine_nonio_wall_ns",
                      "read_meta_cache_hits", "read_meta_lru_hits",
                      "read_meta_set_lookups", "read_meta_set_hits",
                      "read_meta_set_probes", "read_meta_set_replacements",
                      "read_meta_primary_hits", "read_meta_secondary_hits",
                      "read_meta_copy_bytes",
                      "read_full_extent_reqs", "read_full_cache_hits",
                      "read_two_block_skips", "parallel_read_pairs",
                      "parallel_read_same_extent_pairs",
                      "parallel_read_async_batches",
                      "parallel_read_async_slots",
                      "parallel_read_distinct_extent_pairs",
                      "parallel_read_adjacent_extent_pairs",
                      "parallel_read_adjacent_extent_blocks",
                      "parallel_read_adjacent_chain_3plus",
                      "parallel_read_adjacent_chain_extent_max",
                      "parallel_read_adjacent_chain_blocks_max",
                      "parallel_read_coalesced_pairs",
                      "parallel_read_coalesced_reqs_saved",
                      "parallel_read_coalesced_blocks",
                      "parallel_read_coalesce_extra_blocks",
                      "parallel_read_coalesce_skip_cached",
                      "parallel_read_coalesce_skip_noncontig_slot",
                      "parallel_read_coalesce_skip_gap",
                      "parallel_read_coalesce_skip_other",
                      "read_coalesce_max_blocks")


def read_metadata_counters_consistent(record):
    fields = ("read_meta_set_lookups", "read_meta_set_hits", "read_meta_set_probes",
              "read_meta_primary_hits", "read_meta_secondary_hits")
    if not isinstance(record, dict) or any(
            type(record.get(field)) is not int or record[field] < 0 for field in fields):
        return False
    lookups, hits, probes, primary, secondary = (record[field] for field in fields)
    if hits > lookups or primary + secondary != hits:
        return False
    misses = lookups - hits
    return (primary + 5 * secondary + 8 * misses <= probes <=
            4 * primary + 8 * secondary + 8 * misses)


WRITE_WAIT_BINS = ("write_wait_le1ms", "write_wait_1to4ms",
                   "write_wait_gt4ms")
PREPARATION_FIELDS = (
    "prep_lower_write_overlap_starts", "prep_wave_kicks",
    "prep_producer_head_claims", "prep_producer_tail_claims",
    "prep_ordered_inline", "prep_ordered_handoffs", "prep_ordered_waits",
    "prep_ordered_raw")
WINDOW_SIZE_FIELDS = (
    "windows", "one_page_windows", "win1", "win2", "win3_4", "win5_8",
    "win9_16", "win17_64")
# Interval deltas; keep them in kernel_counter_delta so that mixed-regime means
# cannot silently drop new telemetry.
TIMED_WINDOW_COUNTER_FIELDS = (
    WINDOW_SIZE_FIELDS + CLOSE_REASON_FIELDS + ONE_PAGE_CLOSE_FIELDS +
    K1_READY_WAIT_FIELDS + ("gc_victims",))
SATURATION_WINDOW_FIELDS = WINDOW_SIZE_FIELDS + ("close_idle",)
# Product requirement: every emulated-device performance session runs with
# delta64 rescue + DELTA64_SHUF8 + LZ4 fixed on.
PRODUCTION_DELTA64_RESCUE = 1
DELTA64_FIELDS = (
    "delta64_eligible", "delta64_classifier_pass", "delta64_attempts",
    "delta64_adopted", "delta64_direct_adopted",
    "delta64_first_lz4_skipped", "delta64_raw_rescues",
    "delta64_lz4_rescues",
    "delta64_pack_eligible", "delta64_pack_attempts",
    "delta64_pack_cliff_crossings", "delta64_pack_adopted",
    "delta64_score_0_7", "delta64_score_8_15",
    "delta64_score_16_23", "delta64_score_ge24",
    "delta64_payload_bytes_saved", "delta64_raw_payload_bytes_saved",
    "delta64_lz4_payload_bytes_saved", "delta64_transform_calls",
    "delta64_transform_wall_ns", "delta64_wall_ns",
)

# The ID178 field schema matches the actual dmsetup status token names.
LANE_GAP_PARTS = (
    "lane_gap_completion_wake_ns", "lane_gap_publication_ns",
    "lane_gap_no_work_ns", "lane_gap_admitted_unowned_ns",
    "lane_gap_staged_held_ns", "lane_gap_seal_ns",
)
LANE_SUCCESSOR_BINS = ("0", "1", "2_3", "4_7", "8_15", "16_plus")
LANE_DWELL_BINS = (
    "le_1us", "le_4us", "le_16us", "le_64us",
    "le_256us", "le_1ms", "gt_1ms",
)
LANE_GAP_FIELDS = (
    "lane_runs_submitted", "lane_gap_runs", "lane_gap_wall_ns",
    *LANE_GAP_PARTS, "lane_gap_foreign_runs", "lane_gap_foreign_ns",
    "lane_gap_unpaired_runs", "lane_gap_invalid",
    "lane_gap_owner_read_ns", "lane_gap_owner_reads",
    *(f"lane_successor_{kind}_by_completion_{suffix}"
      for kind in ("admitted", "owned") for suffix in LANE_SUCCESSOR_BINS),
    *(f"ack_dwell_{kind}_{field}"
      for kind in ("deferred", "immediate")
      for field in ("count", "ns", *LANE_DWELL_BINS)),
    "upper_write_completed_ok",
)


def lane_gap_record(kernel):
    """Return a descriptive timed snapshot, or None when unavailable.

    io-replay already fails a session closed on missing or inconsistent ID178
    tokens, and the timed-telemetry gates require every KERNEL_WRITE_FIELDS
    entry. A descriptive copy must never abort report generation itself.
    """
    if not isinstance(kernel, dict) or any(
            type(kernel.get(key)) is not int for key in LANE_GAP_FIELDS):
        return None
    return {key: kernel[key] for key in LANE_GAP_FIELDS}


def lane_gap_dwell_p99_bound(kernel):
    if not kernel:
        return "n/a"
    total = kernel["ack_dwell_deferred_count"]
    if not total:
        return "n/a"
    rank = (total * 99 + 99) // 100
    running = 0
    for suffix, bound in zip(
            LANE_DWELL_BINS,
            ("<=1us", "<=4us", "<=16us", "<=64us",
             "<=256us", "<=1ms", ">1ms")):
        running += kernel[f"ack_dwell_deferred_{suffix}"]
        if running >= rank:
            return bound
    return "INVALID"


def lane_gap_attribution_rows(benchmarks):
    """One descriptive row per requested storage/fast-mixed swapz arm."""
    selected = []
    envelope_sessions = benchmarks.get("storage_envelope_sessions", [])
    for name, key in (("SATA", "sata_ssd"), ("NVMe4", "nvme_gen4"),
                      ("NVMe5", "nvme_gen5")):
        session = next((row for row in envelope_sessions
                        if row.get("envelope") == key and
                        row.get("status") == "PASS"), None)
        arm = (session or {}).get("arms", {}).get("swapz", {})
        selected.append((name, arm))
    fast = next((row for row in benchmarks.get("sessions", [])
                 if row.get("regime") == "ssd_emulated" and
                 row.get("async_prepare") == 1 and
                 row.get("status") == "PASS"), None)
    selected.append(("fast mixed", (fast or {}).get("arms", {}).get("swapz", {})))
    rows = []
    for name, arm in selected:
        counters = arm.get("lane_gap")
        if not counters:
            continue
        runs = counters["lane_gap_runs"]
        total_gap = counters["lane_gap_wall_ns"]
        host = (arm.get("host_cpu") or {}).get("busy_fraction")
        rows.append({
            "envelope": name,
            "runs": runs,
            "foreign_runs": counters["lane_gap_foreign_runs"],
            "foreign_gap_ms": counters["lane_gap_foreign_ns"] / 1e6,
            "unpaired_runs": counters["lane_gap_unpaired_runs"],
            "gap_per_run_us": total_gap / runs / 1000 if runs else None,
            "part_shares": {
                key: counters[key] / total_gap * 100 if total_gap else None
                for key in LANE_GAP_PARTS
            },
            "successor_admitted_distribution": [
                counters[f"lane_successor_admitted_by_completion_{suffix}"]
                for suffix in LANE_SUCCESSOR_BINS
            ],
            "successor_owned_distribution": [
                counters[f"lane_successor_owned_by_completion_{suffix}"]
                for suffix in LANE_SUCCESSOR_BINS
            ],
            "owner_read_ms": counters["lane_gap_owner_read_ns"] / 1e6,
            "owner_reads": counters["lane_gap_owner_reads"],
            "deferred_ack_p99_bin_bound": lane_gap_dwell_p99_bound(counters),
            "host_busy_pct": host * 100 if type(host) in (float, int) else None,
        })
    return rows


def print_lane_gap_attribution(rows):
    """Descriptive only: no goal, policy or qualification verdict."""
    if not rows:
        return

    def number(value, suffix=""):
        return "n/a" if value is None else f"{value:.1f}{suffix}"

    def distribution(values):
        return "/".join(str(value) for value in values)

    table_rows = []
    for row in rows:
        shares = row["part_shares"]
        table_rows.append((
            row["envelope"], row["runs"], row["foreign_runs"],
            row["unpaired_runs"], number(row["gap_per_run_us"]),
            number(row["foreign_gap_ms"]),
            *[number(shares[key], "%") for key in LANE_GAP_PARTS],
            distribution(row["successor_admitted_distribution"]),
            distribution(row["successor_owned_distribution"]),
            f"{row['owner_read_ms']:.3f}/{row['owner_reads']}",
            row["deferred_ack_p99_bin_bound"],
            number(row["host_busy_pct"], "%"),
        ))
    print_table(
        "SSD lower-lane gap attribution",
        ("envelope", "paired", "foreign", "unpaired", "gap/run us",
         "foreign ms", "wake", "publish", "no work", "unowned", "staged",
         "seal", "succ admit", "succ owned", "READ ms/#", "ACK p99 bin",
         "host busy"),
        table_rows)
    print("  Six phases are % of paired gaps. Successor bins are "
          "0/1/2-3/4-7/8-15/16+ at prior t0; foreign gaps are whole-gap "
          "exclusions. READ ms/# overlaps the gap partition. ACK p99 is an "
          "inclusive bin upper bound (>1ms is open-ended). Descriptive only.")


KERNEL_WRITE_FIELDS = (
    "physical_write_reqs", "lz4_wall_ns",
    "ordered_lz4_wall_ns", "prep_lz4_wall_ns",
    "write_copy_wall_ns", "write_copy_bytes",
    "ordered_write_copy_wall_ns", "prep_write_copy_wall_ns",
    "direct_lz4_input_pages", "mapped_snapshot_input_pages",
    "window_sort_wall_ns",
    "window_commit_wall_ns", "window_commit_nonio_wall_ns",
    "engine_plan_wall_ns", "engine_pack_wall_ns",
    "engine_publish_wall_ns", "engine_publish_crc_wall_ns",
    "engine_publish_auth_wall_ns", "engine_prehashed_records",
    "batch_snapshot_crc_wall_ns", "batch_pause_crc_wall_ns",
    "batch_resume_crc_wall_ns", "prep_crc_wall_ns",
    "ordered_crc_wall_ns", "lower_write_wall_ns",
    "ordered_worker_wall_ns", "prep_worker_wall_ns",
    "ordered_worker_cpu_ns", "prep_worker_cpu_ns",
    "prep_wait_wall_ns", "prep_lower_write_overlap_ns",
    "prep_lower_write_samples", "prep_lower_write_start_queued",
    "prep_lower_write_start_nonempty", "prep_lower_write_end_queued",
    "prep_lower_write_end_nonempty", "pipeline_async_runs",
    "pipeline_active_wall_ns", "pipeline_finalize_wait_wall_ns",
    "pipeline_post_lower_wall_ns",
    "write_admit_worker_samples", "write_admit_worker_wall_ns",
    "sync4_windows", "sync4_wall_ns", "sync4_lower_write_ns",
    "sync4_nonio_ns", "sync4_reissue_samples", "sync4_reissue_gap_ns",
    "write_wait_le1ms", "write_wait_1to4ms",
    "write_wait_gt4ms", "delta64_prepare_pages",
    "delta64_rescue", "delta64_prepare_workers",
    "delta64_prepare_active_max", "read_coalesce_max_blocks",
    "prep_ready_current", "prep_ready_max",
    "prep_slots_in_use", "prep_slots_in_use_max",
    "submitter_prepare", "submitter_prepare_lanes",
    "submitter_prepare_claims", "submitter_prepare_lane_misses",
    "submitter_prepare_page_misses", "submitter_prepare_active",
    "submitter_prepare_active_max", "submitter_owner_deferrals",
    "submitter_prepare_pages", "submitter_prepare_wall_ns",
    "submitter_prepare_cpu_ns", "submitter_lz4_wall_ns",
    "submitter_copy_wall_ns", "submitter_copy_bytes",
    "submitter_crc_wall_ns"
) + TIMED_WINDOW_COUNTER_FIELDS + PREPARATION_FIELDS + DELTA64_FIELDS + LANE_GAP_FIELDS + (
    "work_conserving_hand_closes",
    "work_conserving_raw_not_ready", "work_conserving_compressed_ready",
    "work_conserving_raw_ready", "prep_late_results_discarded")
BENCHMARK_PROVENANCE_FIELDS = ("source_sha", "fixture_sha256", "trace_sha256")
LOWER_INFLIGHT_INT_FIELDS = (
    "target_interval_ns", "samples", "read_start", "write_start",
    "read_end", "write_end", "read_peak", "write_peak", "total_peak")
LOWER_INFLIGHT_FLOAT_FIELDS = (
    "read_time_weighted", "write_time_weighted", "total_time_weighted")
LOWER_INFLIGHT_FIELDS = LOWER_INFLIGHT_INT_FIELDS + LOWER_INFLIGHT_FLOAT_FIELDS
WORKLOAD_OPPORTUNITY_FIELDS = (
    "measured_write_ops", "measured_unique_write_payloads",
    "nonzero_same_filled_write_ops", "same_page_rewrite_ops",
    "resident_duplicate_write_ops", "final_live_unique_payloads",
    "final_live_duplicate_pages", "final_live_nonzero_same_filled_pages")


PREDICTOR_TRANSFORM_NAMES = ("delta64",)
PREDICTOR_BACKENDS = ("scalar", "sse2", "avx2", "avx512", "neon")
PREDICTOR_THRESHOLDS = (4, 8, 16, 24, 32)
LZ4_ACCELERATIONS = (1, 2, 3, 4)
PREDICTOR_NEGATIVE_PROFILES = ("zero", "repeat", "entropy", "mixed", "medium")
PREDICTOR_SAMPLING_CONTROL_NAMES = (
    "repeated_512b_headers", "lane1_only_signal")
PREDICTOR_TRANSFORM_FIELDS = (
    "adopted", "raw_rescued", "cliff_2024", "saved_payload_bytes",
    "baseline_blocks", "candidate_blocks", "planner_blocks_saved",
    "baseline_extents", "candidate_extents", "planner_extents_saved",
    "transform_ns_per_page", "inverse_ns_per_page",
    "scalar_transform_ns_per_page", "scalar_inverse_ns_per_page",
    "second_lz4_ns_per_page")
PREDICTOR_BACKEND_TIMING_FIELDS = ("transform_ns_per_page", "inverse_ns_per_page")
PREDICTOR_ROUTE_CPU_FIELDS = (
    "routed_cpu_ns_total", "routed_cpu_ns_per_page", "ns_per_saved_block")


def parse_predictor_evidence(output):
    """Sanitize ID67a native/offline evidence emitted by the C evaluator."""
    prefix = "SWAPZ_PREDICTOR_EVIDENCE="
    record = None
    for line in output.splitlines():
        if not line.startswith(prefix):
            continue
        try:
            candidate = json.loads(line[len(prefix):])
        except (TypeError, ValueError):
            return None
        if record is not None:
            return None
        record = candidate
    if not isinstance(record, dict) or record.get("scope") != (
            "OFFLINE_NATIVE_ONLY_NOT_KERNEL_POLICY"):
        return None
    if type(record.get("negative_pages")) is not int or \
            record["negative_pages"] <= 0 or \
            type(record.get("structured_pages")) is not int or \
            record["structured_pages"] <= 0:
        return None
    classifier = record.get("classifier")
    if not isinstance(classifier, dict) or \
            classifier.get("candidate") != "delta64" or \
            classifier.get("backend") != "scalar" or \
            classifier.get("sample_pairs") != 32 or \
            classifier.get("stage1_pairs") != 8 or \
            classifier.get("stage1_min_score") != 2 or \
            classifier.get("benchmark_repeats") != 256 or \
            type(classifier.get("eligible_pages")) is not int or \
            classifier["eligible_pages"] <= 0 or \
            type(classifier.get("early_abort_pages")) is not int or \
            not 0 <= classifier["early_abort_pages"] <= classifier["eligible_pages"] or \
            type(classifier.get("benchmark_calls")) is not int or \
            classifier["benchmark_calls"] != \
            classifier["eligible_pages"] * classifier["benchmark_repeats"] or \
            type(classifier.get("ns_per_page")) is not int or \
            classifier["ns_per_page"] < 0 or \
            type(classifier.get("scalar_ns_per_page")) is not int or \
            classifier["scalar_ns_per_page"] < 0:
        return None

    lz4_acceleration_sweep = record.get("lz4_acceleration_sweep")
    if not isinstance(lz4_acceleration_sweep, list) or \
            len(lz4_acceleration_sweep) != len(LZ4_ACCELERATIONS) or \
            [row.get("acceleration") if isinstance(row, dict) else None
             for row in lz4_acceleration_sweep] != list(LZ4_ACCELERATIONS):
        return None
    for row in lz4_acceleration_sweep:
        if any(type(row.get(field)) is not int or row[field] < 0
               for field in ("wall_ns_per_page", "accepted_payload_bytes",
                             "raw_pages", "planner_blocks",
                             "planner_extents")) or \
                row["planner_blocks"] <= 0 or row["planner_extents"] <= 0:
            return None

    sampling_controls = record.get("sampling_controls")
    if not isinstance(sampling_controls, list) or \
            len(sampling_controls) != len(PREDICTOR_SAMPLING_CONTROL_NAMES):
        return None
    for item, expected_name, expected_minimum in zip(
            sampling_controls, PREDICTOR_SAMPLING_CONTROL_NAMES, (24, 16)):
        if not isinstance(item, dict) or \
                item.get("name") != expected_name or \
                type(item.get("score")) is not int or \
                type(item.get("minimum_score")) is not int or \
                item["minimum_score"] != expected_minimum or \
                not expected_minimum <= item["score"] <= 64:
            return None

    backend_rows = record.get("backend_benchmarks")
    if not isinstance(backend_rows, list) or not backend_rows or \
            backend_rows[0].get("name") != "scalar" or \
            any(not isinstance(row, dict) or
                row.get("name") not in PREDICTOR_BACKENDS or
                any(type(row.get(field)) is not int or row[field] < 0
                    for field in PREDICTOR_BACKEND_TIMING_FIELDS)
                for row in backend_rows) or \
            len({row["name"] for row in backend_rows}) != len(backend_rows):
        return None
    # SSE2 native A/B retains the pre-promotion 1x loop as a regression baseline.
    sse2_ab = record.get("sse2_forward_ab")
    has_sse2 = any(row["name"] == "sse2" for row in backend_rows)
    if has_sse2:
        if not isinstance(sse2_ab, dict) or \
                sse2_ab.get("scope") != (
                    "SAME_HOST_NATIVE_BASELINE_VS_PROMOTED_PRODUCTION") or \
                sse2_ab.get("repeats_per_arm") != 64 or \
                sse2_ab.get("pages") != (
                    record["negative_pages"] + record["structured_pages"]):
            return None
        pairs = sse2_ab.get("pairs")
        if not isinstance(pairs, list) or len(pairs) != 5:
            return None
        for index, pair in enumerate(pairs):
            if not isinstance(pair, dict) or pair.get("order") != (
                    "unrolled_first" if index % 2 else "baseline_first"):
                return None
            if any(type(pair.get(name)) is not int or pair[name] <= 0
                   for name in ("baseline_ns_per_page",
                                "unrolled_ns_per_page")):
                return None
    elif sse2_ab is not None:
        return None
    io_model_block_ns = record.get("io_model_block_ns")
    if not isinstance(io_model_block_ns, dict) or \
            io_model_block_ns.get("sd_emulated") != 390625 or \
            io_model_block_ns.get("ssd_emulated") != 48828:
        return None

    threshold_rows = record.get("thresholds")
    if not isinstance(threshold_rows, list) or \
            [row.get("threshold") if isinstance(row, dict) else None
             for row in threshold_rows] != list(PREDICTOR_THRESHOLDS):
        return None
    threshold_fields = (
        "negative_eligible", "negative_calls", "negative_useful",
        "structured_eligible", "structured_calls", "structured_useful",
        "routed_baseline_blocks", "routed_candidate_blocks",
        "routed_baseline_extents", "routed_candidate_extents")
    for row in threshold_rows:
        if any(type(row.get(field)) is not int or row[field] < 0
               for field in threshold_fields) or \
                any(type(row.get(field)) is not int or row[field] < 0
                    for field in PREDICTOR_ROUTE_CPU_FIELDS):
            return None
        if row["negative_calls"] > row["negative_eligible"] or \
                row["negative_useful"] > row["negative_calls"] or \
                row["structured_calls"] > row["structured_eligible"] or \
                row["structured_useful"] > row["structured_calls"] or \
                type(row.get("routed_blocks_saved")) is not int or \
                type(row.get("routed_extents_saved")) is not int or \
                row["routed_baseline_blocks"] <= 0 or \
                row["routed_candidate_blocks"] <= 0 or \
                row["routed_baseline_extents"] <= 0 or \
                row["routed_candidate_extents"] <= 0 or \
                row["routed_blocks_saved"] != (
                    row["routed_baseline_blocks"] -
                    row["routed_candidate_blocks"]) or \
                row["routed_extents_saved"] != (
                    row["routed_baseline_extents"] -
                    row["routed_candidate_extents"]):
            return None
        profiles = row.get("negative_profiles")
        if not isinstance(profiles, list) or \
                [item.get("name") if isinstance(item, dict) else None
                 for item in profiles] != list(PREDICTOR_NEGATIVE_PROFILES):
            return None
        for item in profiles:
            for field in ("pages", "eligible", "calls", "useful"):
                if type(item.get(field)) is not int or item[field] < 0:
                    return None
            if item["eligible"] > item["pages"] or \
                    item["calls"] > item["eligible"] or \
                    item["useful"] > item["calls"]:
                return None
        if sum(item["eligible"] for item in profiles) != \
                row["negative_eligible"] or \
                sum(item["calls"] for item in profiles) != \
                row["negative_calls"] or \
                sum(item["useful"] for item in profiles) != \
                row["negative_useful"]:
            return None

    transform_rows = record.get("transforms")
    if not isinstance(transform_rows, list) or \
            [row.get("name") if isinstance(row, dict) else None
             for row in transform_rows] != list(PREDICTOR_TRANSFORM_NAMES):
        return None
    for row in transform_rows:
        for field in PREDICTOR_TRANSFORM_FIELDS:
            value = row.get(field)
            if type(value) is not int:
                return None
            if field not in ("planner_blocks_saved", "planner_extents_saved") and \
                    value < 0:
                return None
        if row["baseline_blocks"] <= 0 or row["candidate_blocks"] <= 0 or \
                row["baseline_extents"] <= 0 or row["candidate_extents"] <= 0 or \
                row.get("transform_backend") not in PREDICTOR_BACKENDS or \
                row.get("inverse_backend") not in PREDICTOR_BACKENDS:
            return None
        if row["planner_blocks_saved"] != (
                row["baseline_blocks"] - row["candidate_blocks"]) or \
                row["planner_extents_saved"] != (
                row["baseline_extents"] - row["candidate_extents"]):
            return None
    production_route = record.get("production_route")
    if not isinstance(production_route, dict) or \
            production_route.get("scope") != (
                "OFFLINE_NATIVE_ONLY_NOT_KERNEL_POLICY") or \
            production_route.get("general_threshold") != 24 or \
            production_route.get("packing_threshold") != 16:
        return None
    route_count_fields = (
        "eligible_pages", "packing_eligible_pages", "classifier_passes",
        "candidate_attempts", "adopted_pages", "raw_rescues", "lz4_rescues",
        "packing_adoptions", "baseline_blocks", "candidate_blocks",
        "baseline_extents", "candidate_extents")
    route_timing_fields = (
        "payload_bytes_saved", "modeled_wall_ns_total",
        "modeled_wall_ns_per_page", "ns_per_saved_block")
    if any(type(production_route.get(field)) is not int or
           production_route[field] < 0 for field in route_count_fields +
           route_timing_fields):
        return None
    total_pages = record["negative_pages"] + record["structured_pages"]
    if production_route["eligible_pages"] <= 0 or \
            production_route["eligible_pages"] > total_pages or \
            production_route["packing_eligible_pages"] > \
            production_route["eligible_pages"] or \
            production_route["classifier_passes"] > \
            production_route["eligible_pages"] or \
            production_route["candidate_attempts"] != \
            production_route["classifier_passes"] or \
            production_route["adopted_pages"] > \
            production_route["candidate_attempts"] or \
            production_route["raw_rescues"] + \
            production_route["lz4_rescues"] != \
            production_route["adopted_pages"] or \
            production_route["packing_adoptions"] > \
            production_route["adopted_pages"] or \
            production_route["packing_adoptions"] > \
            production_route["packing_eligible_pages"] or \
            production_route["baseline_blocks"] <= 0 or \
            production_route["candidate_blocks"] <= 0 or \
            production_route["baseline_extents"] <= 0 or \
            production_route["candidate_extents"] <= 0:
        return None
    if type(production_route.get("blocks_saved")) is not int or \
            type(production_route.get("extents_saved")) is not int or \
            production_route["blocks_saved"] != (
                production_route["baseline_blocks"] -
                production_route["candidate_blocks"]) or \
            production_route["extents_saved"] != (
                production_route["baseline_extents"] -
                production_route["candidate_extents"]) or \
            production_route["modeled_wall_ns_per_page"] != (
                production_route["modeled_wall_ns_total"] // total_pages) or \
            production_route["ns_per_saved_block"] != (
                production_route["modeled_wall_ns_total"] //
                production_route["blocks_saved"]
                if production_route["blocks_saved"] > 0 else 0):
        return None
    if classifier["eligible_pages"] != production_route["eligible_pages"]:
        return None
    if any(row["negative_eligible"] + row["structured_eligible"] !=
           production_route["eligible_pages"] for row in threshold_rows):
        return None
    return {
        "scope": record["scope"],
        "negative_pages": record["negative_pages"],
        "structured_pages": record["structured_pages"],
        "classifier": classifier,
        "lz4_acceleration_sweep": lz4_acceleration_sweep,
        "sampling_controls": sampling_controls,
        "backend_benchmarks": backend_rows,
        "sse2_forward_ab": sse2_ab,
        "io_model_block_ns": io_model_block_ns,
        "thresholds": threshold_rows,
        "transforms": transform_rows,
        "production_route": production_route,
    }


def workload_opportunity_record(obj):
    record = obj.get("workload_opportunity")
    if not isinstance(record, dict) or record.get("scope") != (
            "TRACE_FIXTURE_OPPORTUNITY_ONLY_NOT_KERNEL_SAVINGS"):
        return None
    if any(type(record.get(field)) is not int or record[field] < 0
           for field in WORKLOAD_OPPORTUNITY_FIELDS):
        return None
    return {"scope": record["scope"],
            **{field: record[field] for field in WORKLOAD_OPPORTUNITY_FIELDS}}


def lower_inflight_record(obj):
    """Copy only non-identifying lower queue metrics into the report."""
    record = obj.get("lower_inflight")
    if not isinstance(record, dict):
        return None
    return {field: record.get(field) for field in LOWER_INFLIGHT_FIELDS}


def timed_window_error(record):
    if not isinstance(record, dict):
        return "missing timed swapz window telemetry"
    if record.get("delta64_rescue") != PRODUCTION_DELTA64_RESCUE:
        return "timed delta64 policy is not the required production default"
    if type(record.get("delta64_prepare_workers")) is not int or not (
            0 <= record["delta64_prepare_workers"] <= 4):
        return "missing or invalid timed delta64 preparation width"
    if type(record.get("delta64_prepare_active_max")) is not int or not (
            0 <= record["delta64_prepare_active_max"] <=
            record["delta64_prepare_workers"]):
        return "invalid timed delta64 preparation concurrency"
    if (type(record.get("delta64_prepare_pages")) is not int or
            record["delta64_prepare_pages"] < 0):
        return "invalid timed delta64 preparation page count"
    submitter_counters = (
        "submitter_prepare_claims", "submitter_prepare_lane_misses",
        "submitter_prepare_page_misses", "submitter_owner_deferrals",
        "submitter_prepare_pages", "submitter_prepare_wall_ns",
        "submitter_prepare_cpu_ns", "submitter_lz4_wall_ns",
        "submitter_copy_wall_ns", "submitter_copy_bytes",
        "submitter_crc_wall_ns",
    )
    if (type(record.get("submitter_prepare")) is not int or
            record["submitter_prepare"] not in (0, 1)):
        return "missing or invalid timed submitter preparation policy"
    if (type(record.get("submitter_prepare_lanes")) is not int or
            not 0 <= record["submitter_prepare_lanes"] <= 8 or
            bool(record["submitter_prepare_lanes"]) !=
            bool(record["submitter_prepare"])):
        return "invalid timed submitter preparation lanes"
    if (type(record.get("submitter_prepare_active")) is not int or
            record["submitter_prepare_active"] != 0):
        return "submitter preparation active at timed boundary"
    if type(record.get("submitter_prepare_active_max")) is not int or not (
            0 <= record["submitter_prepare_active_max"] <=
            record["submitter_prepare_lanes"]):
        return "invalid timed submitter preparation concurrency"
    if any(type(record.get(field)) is not int or record[field] < 0
           for field in submitter_counters):
        return "invalid timed submitter preparation telemetry"
    if not record["submitter_prepare"] and any(
            record[field] for field in submitter_counters):
        return "disabled submitter preparation recorded activity"
    if record["submitter_prepare_pages"] > record["submitter_prepare_claims"]:
        return "inconsistent timed submitter preparation claims"
    if (record["submitter_copy_bytes"] !=
            record["submitter_prepare_pages"] * 4096):
        return "inconsistent timed submitter preparation copy bytes"
    if record["submitter_copy_bytes"] > record["write_copy_bytes"]:
        return "inconsistent timed submitter/global copy bytes"
    if (record["submitter_lz4_wall_ns"] +
            record["submitter_copy_wall_ns"] +
            record["submitter_crc_wall_ns"] >
            record["submitter_prepare_wall_ns"]):
        return "inconsistent timed submitter preparation timing"
    if (record["ordered_lz4_wall_ns"] + record["prep_lz4_wall_ns"] +
            record["submitter_lz4_wall_ns"] != record["lz4_wall_ns"]):
        return "inconsistent timed LZ4 attribution"
    if (record["ordered_write_copy_wall_ns"] +
            record["prep_write_copy_wall_ns"] +
            record["submitter_copy_wall_ns"] !=
            record["write_copy_wall_ns"]):
        return "inconsistent timed WRITE-copy attribution"
    if any(type(record.get(field)) is not int or record[field] < 0
           for field in TIMED_WINDOW_COUNTER_FIELDS + PREPARATION_FIELDS + DELTA64_FIELDS):
        return "invalid timed swapz window telemetry"
    if not record["delta64_rescue"] and any(record[field] for field in DELTA64_FIELDS):
        return "disabled delta64 recorded rescue activity"
    if not (record["delta64_adopted"] <= record["delta64_attempts"] <=
            record["delta64_classifier_pass"] <= record["delta64_eligible"]):
        return "inconsistent timed delta64 attempt accounting"
    if (sum(record[field] for field in (
            "delta64_score_0_7", "delta64_score_8_15",
            "delta64_score_16_23", "delta64_score_ge24")) !=
            record["delta64_eligible"] or
            record["delta64_score_ge24"] > record["delta64_classifier_pass"] or
            record["delta64_classifier_pass"] >
            record["delta64_score_ge24"] + record["delta64_score_16_23"]):
        return "inconsistent timed delta64 score accounting"
    if not (record["delta64_pack_adopted"] <=
            record["delta64_pack_cliff_crossings"] <=
            record["delta64_attempts"] and
            record["delta64_pack_adopted"] <=
            record["delta64_pack_attempts"] <=
            record["delta64_pack_eligible"] <= record["delta64_eligible"] and
            record["delta64_pack_adopted"] <= record["delta64_lz4_rescues"]):
        return "inconsistent timed delta64 packing accounting"
    if (record["delta64_raw_rescues"] + record["delta64_lz4_rescues"] +
            record["delta64_direct_adopted"] != record["delta64_adopted"] or
            record["delta64_first_lz4_skipped"] <
            record["delta64_direct_adopted"] or
            record["delta64_raw_payload_bytes_saved"] +
            record["delta64_lz4_payload_bytes_saved"] !=
            record["delta64_payload_bytes_saved"]):
        return "inconsistent timed delta64 rescue accounting"
    for kind, minimum, maximum in (("raw", 528, 4095), ("lz4", 1, 3567)):
        if not (record[f"delta64_{kind}_rescues"] * minimum <=
                record[f"delta64_{kind}_payload_bytes_saved"] <=
                record[f"delta64_{kind}_rescues"] * maximum):
            return "inconsistent timed delta64 payload accounting"
    if sum(record[field] for field in CLOSE_REASON_FIELDS) != record["windows"]:
        return "timed window close-reason accounting is inconsistent"
    if sum(record[field] for field in ONE_PAGE_CLOSE_FIELDS) != record["one_page_windows"]:
        return "timed one-page close-reason accounting is inconsistent"
    if (sum(record[field] for field in (
            "k1_ready_wait_full", "k1_ready_wait_fence",
            "k1_ready_wait_other")) != record["k1_ready_wait_windows"] or
            record["k1_ready_wait_records"] < record["k1_ready_wait_windows"] or
            record["k1_ready_wait_max_records"] > 64 or
            record["k1_ready_wait_wall_ns"] >
            record["pipeline_finalize_wait_wall_ns"] or
            record["pipeline_post_lower_wall_ns"] >
            record["pipeline_active_wall_ns"]):
        return "timed K=1/post-lower attribution is inconsistent"
    if (record["batch_pause_crc_wall_ns"] +
            record["batch_resume_crc_wall_ns"] !=
            record["batch_snapshot_crc_wall_ns"]):
        return "batch snapshot CRC phase accounting is inconsistent"
    return None


def host_cpu_record(obj):
    """Keep only aggregate host CPU telemetry, never process names or paths."""
    raw = obj.get("host_cpu")
    if not isinstance(raw, dict):
        return {"status": "NOT_COLLECTED"}
    if raw.get("status") in ("UNAVAILABLE", "NOT_COLLECTED"):
        return {"status": raw["status"]}
    if raw.get("status") not in ("AVAILABLE", "PARTIAL"):
        return {"status": "INVALID"}
    if any(type(raw.get(key)) is not int or raw[key] <= 0
           for key in HOST_CPU_INT_FIELDS):
        return {"status": "INVALID"}
    for key in HOST_CPU_FLOAT_FIELDS:
        value = raw.get(key)
        if value is None and key == "pressure_some_fraction" and raw["status"] == "PARTIAL":
            continue
        if (type(value) not in (int, float) or not math.isfinite(value) or
                not 0 <= value <= 1):
            return {"status": "INVALID"}
    return {"status": raw["status"], **{key: raw.get(key) for key in HOST_CPU_FIELDS}}


def lower_inflight_error(record):
    if not isinstance(record, dict):
        return "missing lower in-flight telemetry"
    if any(type(record.get(field)) is not int or record[field] < 0
           for field in LOWER_INFLIGHT_INT_FIELDS):
        return "invalid lower in-flight integer telemetry"
    if record["target_interval_ns"] <= 0 or record["samples"] <= 0:
        return "empty lower in-flight telemetry"
    if any(not isinstance(record.get(field), (int, float)) or
           not math.isfinite(record[field]) or record[field] < 0
           for field in LOWER_INFLIGHT_FLOAT_FIELDS):
        return "invalid lower in-flight weighted telemetry"
    if (record["read_start"] > record["read_peak"] or
            record["write_start"] > record["write_peak"] or
            record["read_end"] > record["read_peak"] or
            record["write_end"] > record["write_peak"] or
            record["total_peak"] < max(record["read_peak"], record["write_peak"]) or
            record["total_peak"] > record["read_peak"] + record["write_peak"] or
            record["read_time_weighted"] > record["read_peak"] + 1e-9 or
            record["write_time_weighted"] > record["write_peak"] + 1e-9 or
            record["total_time_weighted"] > record["total_peak"] + 1e-9 or
            abs(record["total_time_weighted"] -
                record["read_time_weighted"] -
                record["write_time_weighted"]) > 1e-6):
        return "inconsistent lower in-flight telemetry"
    return None



def git_sha():
    """Return the nearest non-report code revision for the current checkout."""
    def git_text(*args):
        cmd = subprocess.run(["git", *args], cwd=ROOT, text=True,
                             capture_output=True, check=False)
        return cmd.stdout.strip() if cmd.returncode == 0 else None

    current = git_text("rev-parse", "HEAD")
    if not current or not re.fullmatch(r"[0-9a-f]{40}", current):
        return "unknown"
    while True:
        subject = git_text("show", "-s", "--format=%s", current)
        changed = git_text("diff-tree", "--no-commit-id", "--name-only",
                           "-r", current)
        if subject is None or changed is None:
            break
        names = [line for line in changed.splitlines() if line]
        if not (re.fullmatch(
                r"test: latest run for [0-9a-f]{12} \[skip ci\]",
                subject) and names == [GIT_RESULT]):
            break
        parent = git_text("rev-parse", f"{current}^")
        if not parent or not re.fullmatch(r"[0-9a-f]{40}", parent):
            break
        current = parent
    return current


def paired_provenance_error(row, label):
    """Require exact source/fixture/trace identity within every off/swapz pair."""
    arms = row.get("arms", {})
    for field in BENCHMARK_PROVENANCE_FIELDS:
        values = [arms.get(candidate, {}).get(field)
                  for candidate in ("off", "swapz")]
        if (any(not isinstance(value, str) or not value for value in values) or
                len(set(values)) != 1):
            return {"overall": "INCONCLUSIVE",
                    "reason": f"{label}: {field} missing or differs within pair"}
        agreed_value = values[0]
        if row.get(field) is not None and row[field] != agreed_value:
            return {"overall": "INCONCLUSIVE",
                    "reason": f"{label}: {field} aggregate differs from paired arms"}
        # Preserve the existing pair-level shape only after both arms agree.
        row[field] = agreed_value
    return None


def safe_lines(log):
    """Never put arbitrary host paths, device identities or raw JSON in report."""
    found = []
    for line in log.splitlines():
        text = line.strip()
        if text.startswith(("PASS:", "FAIL:", "BLOCKED:", "QUARANTINED:",
                            "PASS_", "FAIL_PRIMARY_NULLBLK_LIFECYCLE:",
                            "BLOCKED_PRIMARY_NULLBLK_LIFECYCLE:",
                            "BLOCKED_LOADED_QUALIFICATION")):
            label = text.split("=", 1)[0].split(":", 1)[0]
            if len(label) <= 90 and label.replace("_", "").replace("-", "").isalnum():
                found.append(label)
    return list(dict.fromkeys(found))[-20:]


def parse_kernel_debug_evidence(output):
    """Parse loaded-kernel sanitizer/lockdep evidence independently of native sanitizers."""
    features_re = re.compile(
        r"KERNEL_DEBUG_FEATURES=kasan:(0|1|unknown) kcsan:(0|1|unknown) "
        r"lockdep:(0|1|unknown) config:(proc|boot|build|unavailable)$")
    observation_re = re.compile(
        r"KERNEL_DEBUG_OBSERVATION=checked:([01]) baseline_stable:([01]) "
        r"reports:(\d+) swapz_reports:(\d+)$")
    feature_prefix = "KERNEL_DEBUG_FEATURES="
    observation_prefix = "KERNEL_DEBUG_OBSERVATION="
    features = []
    observations = []
    for line in output.splitlines():
        text = line.strip()
        if text.startswith(feature_prefix):
            match = features_re.fullmatch(text)
            if match is None:
                return {"overall": "INCOMPLETE",
                        "reason": "kernel debug evidence marker malformed"}
            features.append(match.groups())
        if text.startswith(observation_prefix):
            match = observation_re.fullmatch(text)
            if match is None:
                return {"overall": "INCOMPLETE",
                        "reason": "kernel debug evidence marker malformed"}
            observations.append(tuple(int(value) for value in match.groups()))
    if len(features) != 1 or len(observations) != 1:
        return {"overall": "INCOMPLETE",
                "reason": "kernel debug evidence marker missing or duplicated"}

    kasan, kcsan, lockdep, config_source = features[0]
    checked, baseline_stable, reports, swapz_reports = observations[0]
    evidence = {
        "kasan": kasan, "kcsan": kcsan, "lockdep": lockdep,
        "config_source": config_source, "checked": checked,
        "baseline_stable": baseline_stable, "reports": reports,
        "swapz_reports": swapz_reports,
    }
    if config_source == "unavailable":
        return {**evidence, "overall": "UNAVAILABLE",
                "reason": "running kernel configuration is unavailable"}
    if "unknown" in (kasan, kcsan, lockdep):
        return {**evidence, "overall": "INCOMPLETE",
                "reason": "running kernel debug configuration is ambiguous"}
    if (kasan, kcsan, lockdep) == ("0", "0", "0"):
        return {**evidence, "overall": "NOT_ENABLED",
                "reason": "KASAN, KCSAN and PROVE_LOCKING are disabled"}
    if not checked or not baseline_stable:
        return {**evidence, "overall": "INCOMPLETE",
                "reason": "kernel log could not be compared with a stable pre-test baseline"}
    if swapz_reports:
        return {**evidence, "overall": "FAIL",
                "reason": "new loaded-kernel debug diagnostics implicated swapz"}
    if reports:
        return {**evidence, "overall": "INCOMPLETE",
                "reason": "new non-swapz kernel debug diagnostics make the run ambiguous"}
    return {**evidence, "overall": "PASS"}


def parse_loaded_correctness(output):
    """Parse fixed, non-identifying owned-RAM correctness evidence."""
    patterns = {
        "constructor_cleanup": re.compile(
            r"PASS_LOADED_CONSTRUCTOR_FAILURE_CLEANUP=stages:(\d+) "
            r"lower_io_delta:(\d+)$"),
        "maximum_capacity": re.compile(
            r"PASS_LOADED_MAXIMUM_CAPACITY=logical_pages:(\d+) "
            r"logical_bytes:(\d+) lower_bytes:(\d+) physical_blocks:(\d+) "
            r"segments:(\d+) initial_mapper_read_bytes:(\d+) "
            r"constructor_lower_io_delta:(\d+) boundary_pages:(\d+) "
            r"boundary_page_bytes:(\d+) boundary_lower_read_bytes:(\d+) "
            r"boundary_lower_write_bytes:(\d+)$"),
        "raw_read": re.compile(
            r"PASS_LOADED_RAW_READ_FANOUT=profiles:(\d+) verified_pages:(\d+) "
            r"async_batches:(\d+) lower_read_reqs:(\d+)$"),
        "oracle": re.compile(
            r"PASS_LOADED_ORACLE_PROFILE=raw_pages:(\d+) zero_pages:(\d+) "
            r"flush_calls:(\d+)$"),
        "delta64_positive": re.compile(
            r"PASS_LOADED_DELTA64_POSITIVE=pages:(\d+) "
            r"classifier_pass:(\d+) adopted:(\d+)$"),
        "gc": re.compile(
            r"PASS_LOADED_LIVE_GC=victims:(\d+) rotations:(\d+) "
            r"pages:(\d+) read_bytes:(\d+) write_bytes:(\d+) "
            r"read_reqs:(\d+) write_reqs:(\d+) distinct:(\d+) "
            r"victim_min:(\d+) victim_max:(\d+) last:(\d+)->(\d+) "
            r"discards:(\d+) discard_sectors:(\d+) "
            r"discard_unsupported:(\d+) discard_failed:(\d+) "
            r"verified_pages:(\d+)$"),
        "gc_roll_forward": re.compile(
            r"PASS_LOADED_GC_ROLL_FORWARD_RECOVERY=foreground_writes:(\d+) "
            r"fault_nth:(\d+) injected:(\d+) retry_attempts:(\d+) "
            r"roll_forwards:(\d+) destination_advances:(\d+) "
            r"reserve_initial:(\d+) reserve_current:(\d+) "
            r"relocated_pages:(\d+) verified_pages:(\d+)$"),
        "gc_pressure": re.compile(
            r"PASS_LOADED_GC_PRESSURE=rounds:(\d+) write_wall_ns:(\d+) "
            r"baseline_p99_ns:(\d+) pressure_p99_ns:(\d+) "
            r"gc_wall_ns:(\d+) gc_fraction_ppm:(\d+) "
            r"choose_wall_ns:(\d+) choose_calls:(\d+) "
            r"choose_segment_entries:(\d+) "
            r"relocation_map_entries:(\d+) no_headroom_skips:(\d+) "
            r"alignment_hole_fg:(\d+) alignment_hole_gc:(\d+) "
            r"tail_waste_fg:(\d+) tail_waste_gc:(\d+) "
            r"run_splits_by_hole:(\d+) alloc_probe_segments:(\d+) "
            r"alloc_probe_full_scans:(\d+) alloc_probe_wall_ns:(\d+) "
            r"trim_skipped:(\d+) segment_program_min:(\d+) "
            r"segment_program_sum:(\d+) segment_program_max:(\d+) "
            r"segment_program_segments:(\d+)$"),
        "discard_trim": re.compile(
            r"PASS_LOADED_DISCARD_TRIM=pages:(\d+) immediate_discards:(\d+) "
            r"immediate_sectors:(\d+) reuse_skips:(\d+) verified_pages:(\d+)$"),
        "packed_placement": re.compile(
            r"PASS_LOADED_PACKED_PLACEMENT=verified_pages:(\d+) "
            r"holes:(\d+) run_splits:(\d+) failed:(\d+)$"),
        "suspend": re.compile(
            r"PASS_LOADED_SUSPEND_DRAIN=cycles:(\d+) "
            r"verified_pages:(\d+)$"),
        "completion_handoff": re.compile(
            r"PASS_LOADED_COMPLETION_HANDOFF=offloaded:(\d+) verified_pages:(\d+) "
            r"completed_writes:(\d+) active_after:(\d+) fault_offloaded:(\d+) "
            r"fault_injected:(\d+) post_failure_eio:(\d+)$"),
        "write_fault": re.compile(
            r"PASS_LOADED_SYNTHETIC_WRITE_FAULT="
            r"injected:(\d+) syscall_errno:EIO lower_write_delta:(\d+)$"),
        "read_fault": re.compile(
            r"PASS_LOADED_SYNTHETIC_READ_FAULT=page:(\d+) injected:(\d+) "
            r"syscall_errno:EIO lower_read_delta:(\d+) "
            r"submitted_delta:(\d+)$"),
        "flush_fault": re.compile(
            r"PASS_LOADED_SYNTHETIC_FLUSH_FAULT="
            r"injected:(\d+) data_write_reached_lower:(\d+)$"),
        "codec_errors": re.compile(
            r"PASS_LOADED_CODEC_ERROR_PATHS=owners:(\d+) injected:(\d+) "
            r"inline_lower_write_delta:(\d+) "
            r"submitter_lower_write_delta:(\d+) "
            r"background_error_completions:(\d+)$"),
        "id36": re.compile(
            r"PASS_ID36_RESOURCE_PRESSURE=memory_high_events:(\d+) "
            r"memory_peak_bytes:(\d+) cpu_some_usec:(\d+) "
            r"cpu_workers:(\d+) pressure_mib:(\d+) oom:(\d+) oom_kill:(\d+)$"),
        "primary_lifecycle": re.compile(
            r"PASS_LOADED_PRIMARY_NULLBLK_LIFECYCLE="
            r"run_id:[0-9a-f]{32} "
            r"partuuid:[0-9a-f][0-9a-f-]{6,62}[0-9a-f] "
            r"device:[0-9]+:[0-9]+ prepare:READY start:ACTIVE "
            r"swapon:true stop:COMPLETE recovery_required:false$"),
        "primary_interruption_recovery": re.compile(
            r"PASS_LOADED_PRIMARY_NULLBLK_INTERRUPTION_RECOVERY="
            r"cases:18 fresh_process:true host_swap_identity:preserved "
            r"repeat_recovery:safe$"),
        "primary_negative_recovery": re.compile(
            r"PASS_LOADED_PRIMARY_NULLBLK_NEGATIVE_RECOVERY="
            r"cases:(\d+) ambiguous_syscall:true inventory_failure:true "
            r"definite_io_error:true wrong_mapper:true failed_swapoff:true "
            r"stale_run:true fsync_failure:true lost_provenance:true "
            r"repeat_recovery:safe host_swap_identity:preserved$"),
    }
    expected_interruption_phases = (
        "start-starting", "start-header-verified", "start-module-inserted",
        "start-module-loaded", "start-mapper-inactive",
        "start-mapper-resumed", "start-mkswap", "start-swapon",
        "stop-stopping", "stop-swapoff", "stop-mapper-removed",
        "stop-module-unloaded", "stop-restored",
        "recover-recovering", "recover-swapoff",
        "recover-mapper-removed", "recover-module-unloaded",
        "recover-restored",
    )
    interruption_prefix = "PASS_LOADED_PRIMARY_NULLBLK_INTERRUPTION="
    interruption_pattern = re.compile(
        r"PASS_LOADED_PRIMARY_NULLBLK_INTERRUPTION=([a-z0-9-]+)$")
    marker_prefixes = {
        name: pattern.pattern.split("=", 1)[0] + "="
        for name, pattern in patterns.items()
    }
    observed_interruption_phases = []
    found = {}
    for line in output.splitlines():
        text = line.strip()
        if text.startswith(interruption_prefix):
            interruption_match = interruption_pattern.fullmatch(text)
            if interruption_match is None:
                return {
                    "overall": "INCOMPLETE",
                    "reason": (
                        "malformed primary lifecycle interruption evidence marker"),
                }
            observed_interruption_phases.append(interruption_match.group(1))
        for name, pattern in patterns.items():
            if not text.startswith(marker_prefixes[name]):
                continue
            match = pattern.fullmatch(text)
            if match is None:
                return {
                    "overall": "INCOMPLETE",
                    "reason": (
                        "malformed primary lifecycle evidence marker"
                        if name.startswith("primary_") else
                        "malformed loaded correctness evidence marker"),
                }
            # Repeated PASS claims are not independent proof.
            # Earlier matches must never be silently overwritten.
            if name in found:
                return {
                    "overall": "INCOMPLETE",
                    "reason": (
                        "duplicate primary lifecycle evidence marker"
                        if name.startswith("primary_") else
                        "duplicate loaded correctness evidence marker"),
                }
            found[name] = tuple(int(value) for value in match.groups())
    missing = [name for name in patterns if name not in found]
    if missing:
        # Reasons are operator/test diagnostics, not stable machine keys.
        # Render marker names with hyphens so multiword recovery paths such as
        # gc-roll-forward remain readable while the internal dictionary keys
        # stay unchanged.
        missing_labels = [name.replace("_", "-") for name in missing]
        return {"overall": "INCOMPLETE",
                "reason": "missing loaded correctness markers: " +
                          ",".join(missing_labels)}
    if tuple(observed_interruption_phases) != expected_interruption_phases:
        return {
            "overall": "INCOMPLETE",
            "reason": (
                "primary lifecycle interruption recovery evidence is incomplete"),
        }
    negative_recovery_cases, = found["primary_negative_recovery"]
    if negative_recovery_cases != 13:
        return {
            "overall": "INCOMPLETE",
            "reason": "primary lifecycle negative recovery evidence is incomplete",
        }

    constructor_cleanup_stages, constructor_cleanup_lower_io_delta = (
        found["constructor_cleanup"])
    if constructor_cleanup_stages != 8 or constructor_cleanup_lower_io_delta != 0:
        return {"overall": "INCOMPLETE",
                "reason": "constructor failure cleanup evidence is incomplete"}

    (capacity_pages, capacity_logical_bytes, capacity_lower_bytes,
     capacity_physical_blocks, capacity_segments, capacity_mapper_read_bytes,
     capacity_lower_io_delta, capacity_boundary_pages,
     capacity_boundary_page_bytes, capacity_boundary_read_bytes,
     capacity_boundary_write_bytes) = found["maximum_capacity"]
    if (capacity_pages != 3727616 or
            capacity_logical_bytes != 15268315136 or
            capacity_lower_bytes != 17178820608 or
            capacity_physical_blocks != 4194048 or
            capacity_segments != 16383 or capacity_lower_io_delta != 0 or
            capacity_boundary_pages != 2 or
            capacity_boundary_page_bytes != 4096 or
            capacity_boundary_read_bytes <= 0 or
            capacity_boundary_write_bytes <= 0):
        return {"overall": "INCOMPLETE",
                "reason": "loaded maximum-capacity boundary evidence is incomplete"}

    raw_read_profiles, raw_read_pages, raw_read_batches, raw_read_reqs = found["raw_read"]
    if (raw_read_profiles != 2 or raw_read_pages != 2048 or
            raw_read_batches <= 0 or raw_read_reqs <= 0):
        return {"overall": "INCOMPLETE",
                "reason": "RAW/mixed asynchronous READ evidence is incomplete"}
    raw_pages, zero_pages, flush_calls = found["oracle"]
    (delta64_positive_pages, delta64_positive_pass,
     delta64_positive_adopted) = found["delta64_positive"]
    (gc_victims, gc_rotations, gc_pages, gc_read_bytes, gc_write_bytes,
     gc_read_reqs, gc_write_reqs, gc_distinct_victims,
     gc_victim_min_evictions, gc_victim_max_evictions,
     gc_last_victim, gc_last_destination, gc_segment_discards,
     gc_segment_discard_sectors, gc_discard_unsupported,
     gc_discard_failed, gc_verified_pages) = found["gc"]
    (gc_roll_forward_foreground_writes, gc_roll_forward_fault_nth,
     gc_roll_forward_injected, gc_roll_forward_retry_attempts,
     gc_roll_forwards, gc_roll_forward_destination_advances,
     gc_roll_forward_reserve_initial, gc_roll_forward_reserve_current,
     gc_roll_forward_relocated_pages,
     gc_roll_forward_verified_pages) = found["gc_roll_forward"]
    (gc_pressure_rounds, gc_useful_write_wall_ns, gc_baseline_p99_ns,
     gc_pressure_p99_ns, gc_wall_ns, gc_fraction_ppm,
     gc_choose_wall_ns, gc_choose_calls,
     gc_choose_segment_entries, gc_relocation_map_entries,
     gc_no_headroom_skips, alignment_hole_fg, alignment_hole_gc,
     tail_waste_fg, tail_waste_gc, run_splits_by_hole,
     alloc_probe_segments, alloc_probe_full_scans, alloc_probe_wall_ns,
     trim_skipped, segment_program_min, segment_program_sum,
     segment_program_max, segment_program_segments) = found["gc_pressure"]
    (discard_trim_pages, discard_trim_immediate, discard_trim_sectors,
     discard_trim_reuse_skips, discard_trim_verified) = found["discard_trim"]
    (packed_verified_pages, packed_holes, packed_run_splits,
     packed_failed) = found["packed_placement"]
    suspend_cycles, verified_pages = found["suspend"]
    (completion_batches, completion_pages, completion_writes, completion_active,
     completion_fault_batches, completion_faults,
     completion_terminal_eio) = found["completion_handoff"]
    write_injected, write_lower_delta = found["write_fault"]
    (read_fault_page, read_injected, read_lower_delta,
     read_submitted_delta) = found["read_fault"]
    flush_injected, flush_data_lower = found["flush_fault"]
    (codec_error_owners, codec_error_injected, codec_inline_lower_delta,
     codec_submitter_lower_delta,
     codec_background_error_completions) = found["codec_errors"]
    (id36_high_events, id36_peak_bytes, id36_cpu_some_usec,
     id36_cpu_workers, id36_pressure_mib, id36_oom,
     id36_oom_kill) = found["id36"]
    if raw_pages != 64 or zero_pages != 9 or flush_calls < 2:
        return {"overall": "INCOMPLETE",
                "reason": "loaded RAW/zero/flush oracle counters are inconsistent"}
    # Production delta64 + DELTA64_SHUF8 + LZ4 positive path: every counter
    # page must pass the classifier and be adopted, then verify byte-exactly.
    if (delta64_positive_pages != 128 or
            delta64_positive_pass < delta64_positive_pages or
            delta64_positive_adopted < delta64_positive_pages):
        return {"overall": "INCOMPLETE",
                "reason": "loaded delta64 positive-path adoption is incomplete"}
    if (gc_victims < 2 or gc_rotations != gc_victims or gc_pages <= 0 or
            gc_read_bytes <= 0 or gc_write_bytes <= 0 or gc_read_reqs <= 0 or
            gc_write_reqs <= 0 or gc_distinct_victims < 3 or
            gc_victim_min_evictions <= 0 or
            gc_victim_max_evictions < gc_victim_min_evictions or
            gc_victim_max_evictions > gc_victims or
            gc_last_victim == gc_last_destination or
            gc_segment_discards <= 0 or
            gc_segment_discard_sectors != gc_segment_discards * 2048 or
            gc_discard_unsupported or gc_discard_failed or
            gc_verified_pages != 4096):
        return {"overall": "INCOMPLETE",
                "reason": "loaded live-GC evidence is incomplete"}
    if (gc_roll_forward_foreground_writes != 768 or
            gc_roll_forward_fault_nth != 769 or
            gc_roll_forward_injected != 1 or
            gc_roll_forward_retry_attempts != 2 or gc_roll_forwards != 0 or
            gc_roll_forward_destination_advances != 1 or
            gc_roll_forward_reserve_initial != 2 or
            gc_roll_forward_reserve_current != 2 or
            gc_roll_forward_relocated_pages < 255 or
            gc_roll_forward_verified_pages != 512):
        return {"overall": "INCOMPLETE",
                "reason": "loaded GC roll-forward recovery evidence is incomplete"}
    if (gc_pressure_rounds != 5 or gc_useful_write_wall_ns <= 0 or
            gc_baseline_p99_ns <= 0 or gc_pressure_p99_ns <= 0 or
            gc_wall_ns <= 0 or gc_choose_wall_ns <= 0 or
            gc_choose_calls < gc_victims or
            gc_choose_segment_entries <= 0 or
            gc_relocation_map_entries != gc_pages or
            alloc_probe_segments <= 0 or alloc_probe_full_scans <= 0 or
            alloc_probe_full_scans > alloc_probe_segments or
            tail_waste_fg != alignment_hole_fg or
            tail_waste_gc != alignment_hole_gc or
            run_splits_by_hole != 0 or
            segment_program_segments <= 0 or
            segment_program_min > segment_program_max or
            segment_program_sum < segment_program_max or
            gc_fraction_ppm !=
            gc_wall_ns * 1000000 // gc_useful_write_wall_ns):
        return {"overall": "INCOMPLETE",
                "reason": "loaded foreground-GC pressure evidence is incomplete"}
    if (discard_trim_pages != 256 or discard_trim_immediate != 1 or
            discard_trim_sectors != 2048 or discard_trim_reuse_skips < 1 or
            discard_trim_verified != 4096):
        return {"overall": "INCOMPLETE",
                "reason": "loaded discard-time TRIM evidence is incomplete"}
    if (packed_verified_pages != 128 or
            packed_holes != 0 or packed_run_splits != 0 or packed_failed != 0):
        return {"overall": "INCOMPLETE",
                "reason": "loaded packed-placement structural invariant failed"}
    if suspend_cycles != 8 or verified_pages != 128:
        return {"overall": "INCOMPLETE",
                "reason": "loaded suspend/drain evidence is incomplete"}
    if (completion_batches <= 0 or completion_pages != 128 or
            completion_writes != 16512 or completion_active != 0 or
            completion_faults != 1 or completion_terminal_eio != 1):
        return {"overall": "INCOMPLETE",
                "reason": "published completion handoff/drain/failure evidence is incomplete"}
    if write_injected != 1 or write_lower_delta != 0:
        return {"overall": "INCOMPLETE",
                "reason": "synthetic WRITE fault contract failed"}
    if (not 2048 <= read_fault_page < 4096 or read_injected != 1 or
            read_lower_delta != 0 or
            read_submitted_delta != 0):
        return {"overall": "INCOMPLETE",
                "reason": "synthetic READ fault contract failed"}
    if flush_injected != 1 or flush_data_lower != 1:
        return {"overall": "INCOMPLETE",
                "reason": "synthetic FLUSH fault contract failed"}
    if (codec_error_owners != 3 or codec_error_injected != 3 or
            codec_inline_lower_delta != 0 or
            codec_submitter_lower_delta != 0 or
            codec_background_error_completions <= 0):
        return {"overall": "INCOMPLETE",
                "reason": "loaded codec-error owner-path evidence is incomplete"}
    if (id36_high_events <= 0 or id36_peak_bytes <
            id36_pressure_mib * 1024 * 1024 or
            id36_cpu_some_usec <= 0 or id36_cpu_workers < 2 or
            id36_pressure_mib != 576 or id36_oom or id36_oom_kill):
        return {"overall": "INCOMPLETE",
                "reason": "ID36 low-RAM/heavy-CPU evidence is incomplete"}
    return {
        "overall": "PASS",
        "constructor_cleanup_stages": constructor_cleanup_stages,
        "constructor_cleanup_lower_io_delta": constructor_cleanup_lower_io_delta,
        "maximum_logical_pages": capacity_pages,
        "maximum_mapper_bytes": capacity_logical_bytes,
        "maximum_lower_bytes": capacity_lower_bytes,
        "maximum_physical_blocks": capacity_physical_blocks,
        "maximum_segments": capacity_segments,
        "maximum_mapper_read_bytes": capacity_mapper_read_bytes,
        "maximum_lower_io_delta": capacity_lower_io_delta,
        "maximum_boundary_pages": capacity_boundary_pages,
        "maximum_boundary_page_bytes": capacity_boundary_page_bytes,
        "maximum_boundary_lower_read_bytes": capacity_boundary_read_bytes,
        "maximum_boundary_lower_write_bytes": capacity_boundary_write_bytes,
        "raw_read_profiles": raw_read_profiles,
        "raw_read_verified_pages": raw_read_pages,
        "raw_read_async_batches": raw_read_batches,
        "raw_read_lower_requests": raw_read_reqs,
        "primary_lifecycle": "PASS",
        "primary_lifecycle_interruptions": len(expected_interruption_phases),
        "primary_lifecycle_negative_cases": negative_recovery_cases,
        "raw_pages": raw_pages,
        "zero_pages": zero_pages,
        "flush_calls": flush_calls,
        "delta64_positive_pages": delta64_positive_pages,
        "delta64_positive_classifier_pass": delta64_positive_pass,
        "delta64_positive_adopted": delta64_positive_adopted,
        "gc_victims": gc_victims,
        "gc_rotations": gc_rotations,
        "gc_pages": gc_pages,
        "gc_read_bytes": gc_read_bytes,
        "gc_write_bytes": gc_write_bytes,
        "gc_read_reqs": gc_read_reqs,
        "gc_write_reqs": gc_write_reqs,
        "gc_distinct_victims": gc_distinct_victims,
        "gc_victim_min_evictions": gc_victim_min_evictions,
        "gc_victim_max_evictions": gc_victim_max_evictions,
        "gc_segment_discards": gc_segment_discards,
        "gc_segment_discard_sectors": gc_segment_discard_sectors,
        "gc_verified_pages": gc_verified_pages,
        "gc_roll_forwards": gc_roll_forwards,
        "gc_roll_forward_retry_attempts": gc_roll_forward_retry_attempts,
        "gc_roll_forward_relocated_pages": gc_roll_forward_relocated_pages,
        "gc_roll_forward_verified_pages": gc_roll_forward_verified_pages,
        "gc_pressure_rounds": gc_pressure_rounds,
        "gc_useful_write_wall_ns": gc_useful_write_wall_ns,
        "gc_baseline_p99_ns": gc_baseline_p99_ns,
        "gc_pressure_p99_ns": gc_pressure_p99_ns,
        "gc_wall_ns": gc_wall_ns,
        "gc_fraction_ppm": gc_fraction_ppm,
        "gc_choose_wall_ns": gc_choose_wall_ns,
        "gc_choose_calls": gc_choose_calls,
        "gc_choose_segment_entries": gc_choose_segment_entries,
        "gc_relocation_map_entries": gc_relocation_map_entries,
        "gc_no_headroom_skips": gc_no_headroom_skips,
        "alignment_hole_blocks_foreground": alignment_hole_fg,
        "alignment_hole_blocks_gc": alignment_hole_gc,
        "segment_tail_waste_blocks_foreground": tail_waste_fg,
        "segment_tail_waste_blocks_gc": tail_waste_gc,
        "run_splits_by_hole": run_splits_by_hole,
        "alloc_probe_segments": alloc_probe_segments,
        "alloc_probe_full_scans": alloc_probe_full_scans,
        "alloc_probe_wall_ns": alloc_probe_wall_ns,
        "segment_discards_skipped_already_trimmed": trim_skipped,
        "segment_program_min": segment_program_min,
        "segment_program_sum": segment_program_sum,
        "segment_program_max": segment_program_max,
        "segment_program_segments": segment_program_segments,
        "discard_trim_pages": discard_trim_pages,
        "discard_trim_immediate": discard_trim_immediate,
        "discard_trim_sectors": discard_trim_sectors,
        "discard_trim_reuse_skips": discard_trim_reuse_skips,
        "discard_trim_verified_pages": discard_trim_verified,
        "packed_placement_verified_pages": packed_verified_pages,
        "packed_placement_holes": packed_holes,
        "packed_placement_run_splits": packed_run_splits,
        "suspend_cycles": suspend_cycles,
        "suspend_verified_pages": verified_pages,
        "completion_offloaded_batches": completion_batches,
        "completion_verified_pages": completion_pages,
        "completion_completed_writes": completion_writes,
        "completion_fault_offloaded_batches": completion_fault_batches,
        "synthetic_write_fault": "PRE_SUBMISSION_EIO_ZERO_LOWER_WRITE",
        "synthetic_read_fault": "PRE_SUBMISSION_EIO_ZERO_LOWER_READ",
        "synthetic_read_fault_page": read_fault_page,
        "synthetic_read_fault_submitted_delta": read_submitted_delta,
        "synthetic_flush_fault": "PRE_SUBMISSION_FLUSH_EIO_AFTER_DATA_WRITE",
        "codec_error_owners": codec_error_owners,
        "codec_error_injected": codec_error_injected,
        "codec_inline_lower_write_delta": codec_inline_lower_delta,
        "codec_submitter_lower_write_delta": codec_submitter_lower_delta,
        "codec_background_error_completions":
            codec_background_error_completions,
        "id36_memory_high_events": id36_high_events,
        "id36_memory_peak_bytes": id36_peak_bytes,
        "id36_cpu_some_usec": id36_cpu_some_usec,
        "id36_cpu_workers": id36_cpu_workers,
        "id36_pressure_mib": id36_pressure_mib,
        "scope": "OWNED_RAM_NULL_BLK_SYNTHETIC_FAILURE_AND_RESOURCE_PRESSURE",
    }


def qualification_artifact_digests():
    """Hash the exact final build artifacts without following path substitutions."""
    digests = {}
    for key, relative_path, executable in QUALIFIED_ARTIFACTS:
        path = ROOT / relative_path
        descriptor = -1
        try:
            descriptor = os.open(
                path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW |
                getattr(os, "O_CLOEXEC", 0))
            before = os.fstat(descriptor)
            if not stat.S_ISREG(before.st_mode) or before.st_size <= 0 or (
                    executable and not before.st_mode & 0o111):
                raise ValueError("artifact is not a usable regular file")
            digest = hashlib.sha256()
            remaining = before.st_size
            while remaining:
                chunk = os.read(descriptor, min(1024 * 1024, remaining))
                if not chunk:
                    raise ValueError("artifact changed while hashing")
                digest.update(chunk)
                remaining -= len(chunk)
            if os.read(descriptor, 1):
                raise ValueError("artifact changed while hashing")
            after = os.fstat(descriptor)
            if (before.st_dev, before.st_ino, before.st_size,
                    before.st_mtime_ns, before.st_ctime_ns) != (
                    after.st_dev, after.st_ino, after.st_size,
                    after.st_mtime_ns, after.st_ctime_ns):
                raise ValueError("artifact changed while hashing")
            digests[key] = digest.hexdigest()
        except (OSError, ValueError):
            return {"status": "UNAVAILABLE", "reason": f"{key} unavailable"}
        finally:
            if descriptor >= 0:
                os.close(descriptor)
    return {"status": "AVAILABLE", **digests}


def official_pass_binding_refusal(report, source_sha):
    """Fail closed before announcing or publishing source-qualified PASS."""
    if report.get("schema") != "swapz-test-results-v1":
        return "invalid_report_schema"
    if report.get("qualification") != "RAM_BACKED_NULL_BLK_ONLY":
        return "invalid_qualification_scope"
    # A RAM-only algorithm run must never be promoted to physical PASS by
    # a forged report or an external publication caller.
    if report.get("qualification_tier") == "ALGORITHM_PHYSICAL_PENDING":
        return "physical_admission_not_qualified"
    if (report.get("source_sha") != source_sha or
            report.get("tested_commit_sha") != source_sha):
        return "source_identity_mismatch"
    stages = report.get("stages")
    if (not isinstance(stages, list) or
            any(not isinstance(stage, dict) for stage in stages) or
            qualification_overall(0, stages) != "PASS"):
        return "incomplete_or_failed_stages"
    artifacts = report.get("qualified_artifacts")
    if not owner_qualification_artifacts_available(artifacts):
        return "unavailable_artifact_digests"
    if artifacts != qualification_artifact_digests():
        return "artifact_digest_mismatch_or_unavailable"
    identity = report.get("host_identity")
    if (not isinstance(identity, dict) or
            set(identity) != {"schema", "architecture", "id_sha256"} or
            identity.get("schema") != "swapz-host-v1" or
            not isinstance(identity.get("architecture"), str) or
            not _valid_sha256(identity.get("id_sha256")) or
            identity != report_host_identity()):
        return "host_identity_mismatch_or_unavailable"
    if report.get("kernel_release") != os.uname().release:
        return "kernel_release_mismatch"

    expected_header = (
        f'#define SWAPZ_BUILD_SOURCE_SHA "{source_sha}"\n'
        '#define SWAPZ_BUILD_SOURCE_CLEAN 1\n'
        '#define SWAPZ_BUILD_SOURCE_CLEAN_STRING "1"\n').encode("ascii")
    try:
        with os.fdopen(os.open(
                ROOT / "build/source-build-info.h",
                os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK |
                getattr(os, "O_CLOEXEC", 0)), "rb") as build_header:
            before = os.fstat(build_header.fileno())
            if (not stat.S_ISREG(before.st_mode) or
                    before.st_size != len(expected_header)):
                return "build_provenance_mismatch"
            header = build_header.read(len(expected_header) + 1)
            after = os.fstat(build_header.fileno())
    except OSError:
        return "build_provenance_unavailable"
    if (header != expected_header or
            (before.st_dev, before.st_ino, before.st_size,
             before.st_mtime_ns, before.st_ctime_ns) !=
            (after.st_dev, after.st_ino, after.st_size,
             after.st_mtime_ns, after.st_ctime_ns)):
        return "build_provenance_mismatch"
    return None


ALGORITHM_RAM_LEASE_REFUSALS = frozenset((
    "invalid_tested_source", "checkout_not_on_main",
    "main_head_unavailable", "main_not_aligned",
    "source_advanced_after_ram", "tracked_source_dirty",
    "source_raced_after_ram", "canonical_source_advanced",
    "canonical_source_unavailable",
))


def algorithm_ram_source_lease_refusal(tested_source_sha, expected_head_sha=None):
    """Check only the locally pinned source; GitHub is not an admission input."""
    if not isinstance(tested_source_sha, str) or not re.fullmatch(
            r"[0-9a-f]{40}", tested_source_sha):
        return "invalid_tested_source"
    run = _sync_git_runner()
    branch = run("symbolic-ref", "--quiet", "--short", "HEAD")
    if branch is None or branch.returncode or branch.stdout.strip() != b"main":
        return "checkout_not_on_main"
    local_head = _git_head(run, "HEAD")
    if local_head is None:
        return "main_head_unavailable"
    if expected_head_sha is not None and local_head != expected_head_sha:
        return "main_not_aligned"
    if git_sha() != tested_source_sha:
        return "source_advanced_after_ram"
    if tracked_source_checkout_preflight() is not None:
        return "tracked_source_dirty"
    # Check local HEAD/source again immediately before invoking the selector.
    # A remote ref may move arbitrarily; it is not read or fetched here.
    if (_git_head(run, "HEAD") != local_head or
            git_sha() != tested_source_sha or
            tracked_source_checkout_preflight() is not None):
        return "source_raced_after_ram"
    return None


def run_algorithm_physical_selector_if_leased(
        tested_source_sha, physical_env, error_stream, expected_head_sha=None):
    """Return (completed, refusal, attempted) with no remote Git dependency."""
    refusal = algorithm_ram_source_lease_refusal(
        tested_source_sha, expected_head_sha)
    if refusal is not None:
        return None, refusal, False
    try:
        trial = subprocess.run(
            [sys.executable, "-B",
             str(ROOT / "tests/tools/algorithm-physical.py")],
            cwd=ROOT, check=False, env=physical_env,
            stderr=error_stream)
    except (OSError, subprocess.SubprocessError):
        return None, "physical_selector_execution_unavailable", True
    return trial, None, True


def write_algorithm_ram_development_evidence(result, qualification_identity):
    """Publish one private nonce/boot/kernel-bound record from this RAM run."""
    stages = result.get("stages") if isinstance(result, dict) else None
    if (not isinstance(result, dict) or
            not isinstance(stages, list) or
            any(not isinstance(stage, dict) for stage in stages) or
            result.get("source_sha") != result.get("tested_commit_sha") or
            not re.fullmatch(r"[0-9a-f]{40}", str(result.get("source_sha", ""))) or
            [stage.get("name") for stage in stages] != list(OFFICIAL_STAGE_NAMES) or
            any(stage.get("status") != "PASS" or
                type(stage.get("exit_code")) is not int or
                stage["exit_code"] != 0
                for stage in stages) or
            len(stages) != len(OFFICIAL_STAGE_NAMES) or
            not owner_qualification_artifacts_available(
                result.get("qualified_artifacts"))):
        raise ValueError("algorithm RAM evidence requires five exact PASS stages")

    head_result = git_result(["rev-parse", "HEAD"])
    if head_result is None or head_result.returncode:
        raise ValueError("algorithm RAM evidence cannot identify current HEAD")
    head = head_result.stdout.decode("ascii", "replace").strip()
    source_sha = result["source_sha"]
    if (not re.fullmatch(r"[0-9a-f]{40}", head) or git_sha() != source_sha):
        raise ValueError("algorithm RAM evidence source changed after qualification")
    lease_refusal = algorithm_ram_source_lease_refusal(source_sha)
    if lease_refusal is not None:
        raise ValueError("algorithm RAM source lease refused: " + lease_refusal)

    artifacts = result["qualified_artifacts"]
    if artifacts != qualification_artifact_digests():
        raise ValueError("algorithm RAM evidence artifact digests changed")
    if (not ram_qualification_identity.valid_identity(qualification_identity) or
            ram_qualification_identity.current_identity() != qualification_identity):
        raise ValueError("algorithm RAM boot/kernel identity changed or unavailable")
    nonce = os.urandom(16).hex()
    if re.fullmatch(r"[0-9a-f]{32}", nonce) is None:
        raise ValueError("algorithm RAM evidence nonce unavailable")
    record = {
        "schema": ram_qualification_identity.SCHEMA,
        "boot_kernel_identity": qualification_identity,
        "head": head,
        "source_sha": source_sha,
        "nonce": nonce,
        "stages": [
            {"name": stage["name"], "status": stage["status"],
             "exit_code": stage["exit_code"]}
            for stage in result["stages"]
        ],
        "artifact_sha256": {
            key: artifacts[key] for key in (
                "formatter_sha256", "module_sha256", "oracle_sha256")
        },
    }
    evidence = ROOT / "build/tests/algorithm-ram-evidence.json"
    evidence.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(
        record, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8") + b"\n"
    if len(payload) > 65536:
        raise ValueError("algorithm RAM evidence exceeded its fixed bound")
    # mkstemp creates a unique owner-only file, avoiding fixed-name races
    # and leaving the previous complete record untouched on write failure.
    temporary_name = None
    descriptor = -1
    primary_error = None
    try:
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=".algorithm-ram-evidence.", suffix=".tmp",
            dir=evidence.parent)
        with os.fdopen(descriptor, "wb") as output:
            descriptor = -1
            output.write(payload)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary_name, evidence)
    except BaseException as error:
        primary_error = error
        raise
    finally:
        if descriptor >= 0:
            try:
                os.close(descriptor)
            except OSError:
                if primary_error is None:
                    raise
        if temporary_name is not None:
            try:
                Path(temporary_name).unlink(missing_ok=True)
            except OSError:
                if primary_error is None:
                    raise
    return evidence, nonce


def write_local_ram_checkpoint(result):
    """Durably retain exact five-stage local evidence without GitHub access."""
    write_report(result)
    descriptor = os.open(REPORT, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        with os.fdopen(descriptor, "rb", closefd=False) as saved:
            if json.load(saved) != result:
                raise ValueError("local RAM checkpoint differs from completed result")
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
    directory = os.open(REPORT.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def write_report(result):
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    # Newlines allow ranged reader requests. Omitting indentation keeps the
    # complete fixed matrix small enough for GitHub's contents reader.
    payload = json.dumps(result, sort_keys=True, indent=0,
                         allow_nan=False).encode("utf-8") + b"\n"
    temporary = REPORT.with_name(".test_results.json.tmp")
    primary_error = None
    try:
        with temporary.open("wb") as out:
            out.write(payload)
        # The package admission path rejects group/world-writable inputs.
        # Make the report's mode deterministic across caller umasks.
        os.chmod(temporary, 0o644)
        os.replace(temporary, REPORT)
    except BaseException as error:
        primary_error = error
        raise
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except BaseException:
            # Cleanup is secondary: never replace the originating write,
            # chmod, replace or interruption failure.
            if primary_error is None:
                raise


def jobserver_fds():
    """Pass GNU Make tokens through Python into its private child builds."""
    flags = os.environ.get("MAKEFLAGS", "")
    match = re.search(r"--jobserver-auth=(\d+),(\d+)", flags)
    if not match:
        return ()
    fds = tuple(map(int, match.groups()))
    try:
        for fd in fds:
            os.fstat(fd)
    except OSError:
        return ()
    return fds


def automatic_build_jobs():
    """Choose bounded compilation parallelism when no parent jobserver exists."""
    try:
        available = len(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        available = os.cpu_count() or 1
    return max(1, min(available, 16))


def make_invocation():
    """Use the caller's jobserver, otherwise create a bounded private one."""
    if jobserver_fds():
        os.environ.pop("SWAPZ_TEST_JOBS", None)
        return ["make"], "independent compilation uses inherited Make jobserver."
    jobs = automatic_build_jobs()
    os.environ["SWAPZ_TEST_JOBS"] = str(jobs)
    return ["make", f"-j{jobs}"], (
        f"independent compilation uses automatic -j{jobs}."
    )


def retain_direct_rootless_first_failure(output, child_exit_code):
    """Retain direct-rootless failure evidence in Bash's existing private log.

    This never authenticates a nested public unittest identity. The reporter
    already owns the failed rootless stage's merged stdout/stderr.
    """
    marker_pattern = re.compile(
        r"(?m)^FAIL: rootless phase=([A-Za-z0-9 ._:+-]{1,96}) "
        r"subtest=unavailable test=unavailable exit=([0-9]{1,3}) "
        r"reason=([a-z0-9_]{1,64}) phase_s=[0-9]+ stage_s=[0-9]+ "
        r"line=(?:[0-9]+|unavailable) "
        r"log=build/tests/(rootless-failure[.][A-Za-z0-9]{8})/diagnostic[.]log$")
    markers = list(marker_pattern.finditer(output))
    if not markers or int(markers[-1].group(2)) != child_exit_code:
        return
    marker = markers[-1]
    if marker.group(3) not in (
            "nonzero_exit", "timeout_or_exit_124", "signal_or_child_exit"):
        return
    phase = marker.group(1)
    # An earlier fixture or a different later failing rootless phase cannot
    # authenticate this capture. Bash's own marker must be the last one.
    all_markers = list(re.finditer(r"(?m)^FAIL: rootless phase=", output))
    if not all_markers or all_markers[-1].start() != marker.start():
        return
    transcript = output[:marker.start()]

    # Match only source classes from known unwrapped suites: older passing
    # test fixtures may themselves print synthetic FAIL/ERROR text.
    phase_classes = {
        "tmp-cleanup-test.py": "OwnedTemporaryCleanupTests",
        "test-report-test.py": (
            "ReportContract|QualificationReportEvidenceBoundaryTest|"
            "ProductionReadinessEvidenceTest"),
        "primary-lifecycle-audit-test.py": (
            "PrimaryLifecycleBehaviorTest|PrimaryLifecycleSourceGuardTest|"
            "PackageCrashToPrimaryAdmissionTest|PrimaryOwnerReleaseDurabilityTest"),
    }
    selected = None
    if (class_names := phase_classes.get(phase)) is not None:
        class_pattern = "(?:" + class_names + ")"
        progress = re.search(
            r"(?m)^[ \t]*(test_[A-Za-z0-9_]+) "
            r"\(__main__[.](" + class_pattern + r")[.]\1\)"
            r"(?:[ \t]+\([^\n]*\))?[ \t]+[.][.][.][ \t]+"
            r"(FAIL|ERROR)[ \t]*$", transcript)
        detailed_headers = list(re.finditer(
            r"(?m)^(FAIL|ERROR): (test_[A-Za-z0-9_]+) "
            r"\(__main__[.](" + class_pattern + r")[.]\2\)"
            r"(?:[ \t]+[^\n]*)?$", transcript))
        selected = next((
            header for header in detailed_headers
            if progress is not None and header.group(1) == progress.group(3)
            and header.group(2) == progress.group(1)
            and header.group(3) == progress.group(2)), None)
        if selected is None and progress is None and detailed_headers:
            selected = detailed_headers[0]
    first_block = b""
    if selected is not None:
        boundary = re.search(r"(?m)^={12,}[ \t]*$",
                             transcript[selected.end():])
        end = (selected.end() + boundary.start() if boundary is not None
               else len(transcript))
        first_block = transcript[selected.start():end].encode(
            "utf-8", errors="replace")

    # No new log or symlink traversal: only append to the exact existing
    # mode-0600 artifact named by the authenticated rootless marker.
    descriptors = []
    try:
        directory_flags = (os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW |
                           os.O_CLOEXEC)
        base = os.open(ROOT / "build/tests", directory_flags)
        descriptors.append(base)
        directory = os.open(marker.group(4), directory_flags, dir_fd=base)
        descriptors.append(directory)
        directory_stat = os.fstat(directory)
        if (not stat.S_ISDIR(directory_stat.st_mode) or
                directory_stat.st_uid != os.getuid() or
                stat.S_IMODE(directory_stat.st_mode) != 0o700):
            return
        log = os.open("diagnostic.log",
                      os.O_RDWR | os.O_APPEND | os.O_NOFOLLOW |
                      os.O_CLOEXEC, dir_fd=directory)
        descriptors.append(log)
        log_stat = os.fstat(log)
        if (not stat.S_ISREG(log_stat.st_mode) or log_stat.st_nlink != 1 or
                log_stat.st_uid != os.getuid() or
                stat.S_IMODE(log_stat.st_mode) != 0o600):
            return
        # Do not duplicate stderr from suites with pre-existing capture.
        # Only enrich Bash's attribution-only log created after failure.
        initial_bytes = os.pread(log, 48, 0).lstrip(b"\n")
        if not initial_bytes.startswith(b"--- swapz rootless attribution ---\n"):
            return
        remaining_bytes = 262144 - log_stat.st_size
        transcript_bytes = transcript.encode("utf-8", errors="replace")
        if first_block:
            first_label = (
                b"\n--- first matched tmp-cleanup unittest failure "
                if phase == "tmp-cleanup-test.py" else
                b"\n--- first matched direct rootless unittest failure "
            ) + b"(private; not a public test identity) ---\n"
            tail_label = (
                b"\n--- official stage merged stdout/stderr tail "
                b"(context only) ---\n")
        else:
            # A generic nonzero child may have no unittest traceback at all.
            # Preserve nonempty private context without claiming that one was
            # matched; an actually empty transcript needs no extra evidence.
            if not transcript_bytes:
                return
            first_label = b""
            tail_label = (
                b"\n--- official stage merged stdout/stderr tail "
                b"(private context only; no authenticated direct "
                b"unittest traceback) ---\n")
        fixed_bytes = len(first_label) + len(tail_label)
        if remaining_bytes <= fixed_bytes:
            return
        budget = remaining_bytes - fixed_bytes
        if first_block:
            # Keep the causal block preferentially. Guard zero-length suffix
            # arithmetic explicitly: data[-0:] means the whole buffer.
            first_budget = min(65536, max(1, budget // 2))
            if len(first_block) > first_budget:
                prefix_bytes = first_budget // 2
                suffix_bytes = first_budget - prefix_bytes
                first_block = (
                    first_block[:prefix_bytes] +
                    (first_block[-suffix_bytes:] if suffix_bytes else b""))
        tail_budget = budget - len(first_block)
        tail = (
            transcript_bytes[-tail_budget:]
            if tail_budget > 0 else b"")
        pending = memoryview(first_label + first_block + tail_label + tail)
        while pending:
            written = os.write(log, pending)
            if written <= 0:
                return
            pending = pending[written:]
    except OSError:
        # A secondary diagnostic error cannot replace the first child exit.
        pass
    finally:
        for descriptor in reversed(descriptors):
            try:
                os.close(descriptor)
            except OSError:
                pass


MAX_PRIVATE_STAGE_OUTPUT_BYTES = 1024 * 1024


def retain_private_stage_output(output, source_sha, stage_title):
    """Retain bounded child output privately without affecting its exit status."""
    if (not isinstance(source_sha, str) or
            not re.fullmatch(r"[0-9a-f]{40}", source_sha)):
        return None
    build_directory = ROOT / "build"
    tests_directory = build_directory / "tests"
    try:
        try:
            build_directory.mkdir(mode=0o700)
        except FileExistsError:
            pass
        build_metadata = build_directory.lstat()
        if (not stat.S_ISDIR(build_metadata.st_mode) or
                build_metadata.st_uid != os.geteuid()):
            return None
        try:
            tests_directory.mkdir(mode=0o700)
        except FileExistsError:
            pass
        tests_metadata = tests_directory.lstat()
        if (not stat.S_ISDIR(tests_metadata.st_mode) or
                tests_metadata.st_uid != os.geteuid()):
            return None

        header = (f"source_sha={source_sha}\nstage={stage_title}\n"
                  "private_child_output_begin\n").encode("ascii")
        body = output.encode("utf-8", "replace")
        budget = max(0, MAX_PRIVATE_STAGE_OUTPUT_BYTES - len(header))
        if len(body) > budget:
            marker = b"\n[child output truncated; retained prefix and suffix]\n"
            prefix_size = min(128 * 1024, max(0, budget - len(marker)) // 2)
            suffix_size = max(0, budget - len(marker) - prefix_size)
            body = body[:prefix_size] + marker + (
                body[-suffix_size:] if suffix_size else b"")

        descriptor, filename = tempfile.mkstemp(
            prefix="stage-failure-", suffix=".private.log",
            dir=tests_directory)
        try:
            os.fchmod(descriptor, 0o600)
            with os.fdopen(descriptor, "wb") as private_log:
                private_log.write(header)
                private_log.write(body)
                private_log.flush()
                os.fsync(private_log.fileno())
        except OSError:
            try:
                os.close(descriptor)
            except OSError:
                pass
            # Keep a partial file only when its created identity is still
            # private and unambiguous; never replace the stage's first error.
            try:
                metadata = os.stat(filename, follow_symlinks=False)
                if (stat.S_ISREG(metadata.st_mode) and
                        metadata.st_uid == os.geteuid() and
                        stat.S_IMODE(metadata.st_mode) == 0o600 and
                        metadata.st_nlink == 1):
                    return Path(filename).relative_to(ROOT).as_posix()
            except OSError:
                pass
            return None
        return Path(filename).relative_to(ROOT).as_posix()
    except OSError:
        return None


# Only this complete, fixed helper diagnostic is a recognized preflight
# classification. A mapper name/UUID is not physical recovery ownership.
PHYSICAL_TRIAL_PREFLIGHT_MARKER = (
    "BLOCKED: LOADED_PREFLIGHT=BLOCKED "
    "check=physical_trial_mapper_present errno=unavailable "
    "remedy=phase=preexisting_mapper resource_kind=physical_trial_mapper "
    "expected_proof=root_owned_same_boot_recovery_state "
    "observed_proof=name_and_uuid_only "
    "retained_state_action=retain_mapper_and_module "
    "safe_next_action=inspect_physical_trial_owner_state_read_only; "
    "RAM test must not remove this mapper; "
    "original_errno_or_exit=unavailable")
PHYSICAL_TRIAL_PREFLIGHT_PHASE = "preflight / retained physical-trial mapper"
PHYSICAL_TRIAL_PREFLIGHT_REASON = (
    "BLOCKED: physical_trial_mapper_present; mapper name and UUID match, "
    "but same-boot root-owned recovery state is not proven; "
    "mapper and module retained")



def retained_physical_trial_candidate():
    """Observe the one exact physical-trial mapper shape, without adopting it.

    The private physical helper, not this read-only hint, authenticates the
    original root-owned journal and decides whether recovery is permissible.
    """
    privileged = [] if os.geteuid() == 0 else ["sudo", "-n", "--"]
    try:
        inventory = subprocess.run(
            [*privileged, "dmsetup", "ls", "--target", "swapz",
             "--noheadings"],
            cwd=ROOT, text=True, encoding="utf-8", errors="replace",
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            check=False, timeout=10)
        if inventory.returncode or len(inventory.stdout) > 1024:
            return False
        match = re.fullmatch(
            r"(swapz-demo-physical-([0-9a-f]{16}))\s+"
            r"\((?:0|[1-9][0-9]{0,9})(?::|,\s+)"
            r"(?:0|[1-9][0-9]{0,9})\)",
            inventory.stdout.strip())
        if match is None:
            return False
        identity = subprocess.run(
            [*privileged, "dmsetup", "info", "-c", "--noheadings",
             "-o", "uuid", match.group(1)],
            cwd=ROOT, text=True, encoding="utf-8", errors="replace",
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            check=False, timeout=10)
        return (identity.returncode == 0 and len(identity.stdout) <= 128
                and identity.stdout.strip() ==
                "SWAPZ-TEST-PHYSICAL-" + match.group(2))
    except (OSError, subprocess.TimeoutExpired):
        # A failed read-only hint never grants bypass or recovery authority.
        return False



class PrivatePhysicalRecoveryScratchError(OSError):
    """A fixed, path-free reason for a refused recovery log directory."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def prepare_private_physical_recovery_log_directory():
    """Harden only owner-controlled scratch paths after explicit recovery consent.

    Pin each directory without following symlinks before changing permissions.
    A foreign-owned or substituted path cannot authorize recovery.
    """
    directory_flags = (os.O_RDONLY | os.O_DIRECTORY |
                       os.O_NOFOLLOW | os.O_CLOEXEC)
    unsafe_write_bits = stat.S_IWGRP | stat.S_IWOTH
    descriptors = []
    try:
        try:
            checkout_descriptor = os.open(ROOT, directory_flags)
        except OSError as error:
            raise PrivatePhysicalRecoveryScratchError(
                "checkout_open_failed") from error
        descriptors.append(checkout_descriptor)
        checkout = os.fstat(checkout_descriptor)
        if (not stat.S_ISDIR(checkout.st_mode) or
                checkout.st_uid != os.geteuid()):
            raise PrivatePhysicalRecoveryScratchError(
                "checkout_not_owner_controlled")
        if checkout.st_mode & unsafe_write_bits:
            # This checkout supplies the script later invoked with sudo.
            # Never chmod it implicitly or execute group-writable code as root.
            raise PrivatePhysicalRecoveryScratchError(
                "checkout_group_or_world_writable")

        for name, private_mode in (("build", None), ("tests", 0o700)):
            try:
                descriptor = os.open(name, directory_flags,
                                     dir_fd=descriptors[-1])
            except OSError as error:
                raise PrivatePhysicalRecoveryScratchError(
                    name + "_open_failed") from error
            descriptors.append(descriptor)
            directory = os.fstat(descriptor)
            if (not stat.S_ISDIR(directory.st_mode) or
                    directory.st_uid != os.geteuid()):
                raise PrivatePhysicalRecoveryScratchError(
                    name + "_not_owner_controlled")

            # An ordinary umask 0002 can leave build/tests group-writable.
            # Repair only verified, opened inodes, never a path or symlink.
            mode = stat.S_IMODE(directory.st_mode)
            required_mode = (mode & ~unsafe_write_bits
                             if private_mode is None else private_mode)
            if mode != required_mode:
                try:
                    os.fchmod(descriptor, required_mode)
                except OSError as error:
                    raise PrivatePhysicalRecoveryScratchError(
                        name + "_permission_repair_failed") from error
            verified = os.fstat(descriptor)
            if (not stat.S_ISDIR(verified.st_mode) or
                    verified.st_uid != os.geteuid() or
                    stat.S_IMODE(verified.st_mode) != required_mode):
                raise PrivatePhysicalRecoveryScratchError(
                    name + "_permission_verification_failed")
    finally:
        for descriptor in reversed(descriptors):
            os.close(descriptor)



def offer_retained_physical_trial_reconciliation():
    """Offer one explicit owner choice before loaded RAM qualification.

    A declined, unavailable, or unsuccessful choice changes no admission gate.
    On explicit consent, only the original private helper may touch swap; its
    entire unbounded-by-console diagnostic is retained in a 0600 private file.
    """
    if not (sys.stdin.isatty() and sys.stdout.isatty()
            and retained_physical_trial_candidate()):
        return
    print("  Retained physical-trial swap detected before loaded RAM tests.")
    print("    1) Keep the physical trial active (loaded RAM test stays BLOCKED).")
    print("    2) Request original-owner recovery (may drain live swap pages, "
          "remove its verified mapper, and restore original swap policy).")
    print("       Only the original journal-validated helper may act; "
          "recovery may refuse.")
    print("  Choice [1]: ", end="", flush=True)
    try:
        selection = sys.stdin.readline(16)
    except (OSError, UnicodeError):
        selection = ""
    if selection not in ("2\n", "2\r\n", "2"):
        print("  Physical trial retained; loaded preflight will enforce BLOCKED.",
              flush=True)
        return

    diagnostic_dir = ROOT / "build/tests"
    refusal_category = "private_scratch_directory_untrusted"
    try:
        prepare_private_physical_recovery_log_directory()
        refusal_category = "private_log_creation_failed"
        diagnostic_fd, diagnostic_path = tempfile.mkstemp(
            prefix="physical-owner-recovery-", suffix=".private.log",
            dir=diagnostic_dir)
    except OSError as error:
        if isinstance(error, PrivatePhysicalRecoveryScratchError):
            refusal_category = error.reason
        if refusal_category == "checkout_group_or_world_writable":
            safe_action = (
                "verify checkout ownership, then from the repository root "
                "remove group/world write bits on that directory only "
                "(chmod go-w -- .); do not alter swap devices")
        else:
            safe_action = (
                "inspect checkout/build/tests ownership and permissions "
                "read-only; do not alter swap devices")
        print("  BLOCKED: private recovery log unavailable; "
              f"reason={refusal_category}; no owner recovery attempted. "
              f"Safe next step: {safe_action}.", flush=True)
        return

    command_prefix = ([] if os.geteuid() == 0
                      else ["sudo", "-n", "--"])
    command = [
        *command_prefix, sys.executable, "-I", "-B",
        str(ROOT / "tests/tools/physical-swap-probe.py"),
        "recover-pending",
    ]
    print("  Requested original-owner reconciliation; do not interrupt "
          "the recovery helper.", flush=True)
    recovery_exit = None
    try:
        with os.fdopen(diagnostic_fd, "wb") as diagnostic:
            try:
                recovery = subprocess.run(
                    command, cwd=ROOT, stdin=subprocess.DEVNULL,
                    stdout=diagnostic, stderr=subprocess.STDOUT,
                    check=False)  # No timeout: never kill an in-progress drain.
                recovery_exit = recovery.returncode
            except OSError:
                # Whether the process started is unknown; do not retry.
                pass
    finally:
        print("  Private owner-recovery log (mode 0600): " +
              str(Path(diagnostic_path).relative_to(ROOT)), flush=True)
    if recovery_exit == 0:
        print("  Original helper completed; loaded preflight will "
              "recheck all host admission gates.", flush=True)
    else:
        print("  BLOCKED: owner recovery refused or was interrupted; "
              "loaded preflight still decides. Resources not claimed by "
              "the RAM test.", flush=True)


def late_race_failed_case(output, marker):
    """Name the first failed late-race case, using source-owned labels only."""
    end = output.rfind(marker)
    source = (ROOT / "tests/runtime/native/userspace" /
              "swapz-primary-late-race-test.py")
    try:
        labels = source.read_text(encoding="utf-8")
    except OSError:
        return None
    # Bound the window so an earlier suite's expected refusal is never used.
    for match in re.finditer(
            r"(?m)^FAIL: ([A-Za-z0-9 /-]{1,96}): (?:refusal|safe) result=",
            output[max(0, end - 32768):max(0, end)]):
        if f'"{match.group(1)}"' in labels:
            return match.group(1)
    return None


# Every failure line of tests/tools/device-roundtrip.c, and nothing with a path
# or an identity in it.
DEVICE_TEST_FAILURE = re.compile(
    r"FAIL ([A-Za-z0-9][A-Za-z0-9 -]{2,79}"
    r"(?: page=[0-9]{1,8})?"
    r"(?: (?:round|pass|version|gen|expected_round)=[0-9]{1,6}"
    r"| n=-?[0-9]{1,6} errno=[0-9]{1,3})?"
    r"(?:: (?:Input/output error|[A-Z][A-Za-z ]{2,50}))?)")


def device_test_failure(lines, blocked):
    """Return what the test program said right before the script's refusal.

    Many writers can fail at once: the first line of that block is the cause.
    """
    detail = None
    for line in reversed(lines[:blocked]):
        line = line.strip()
        if not line.startswith("FAIL "):
            break
        match = DEVICE_TEST_FAILURE.fullmatch(line)
        if match and not re.search(r"[0-9a-fA-F]{12,}", line):
            detail = match.group(1)
    return detail


def failure_context(output, *, loaded=True, default_phase=None,
                    child_exit_code=None):
    """Return a sanitized failure phase/reason without leaking host details.

    Loaded diagnostics track the last named owned-device phase. Earlier
    build/rootless stages retain their own stage name and must never be
    mislabeled as administrator-authorization failures.
    """
    phase = default_phase or "preflight / administrator authorization"
    pair_number = 0
    regime = None
    shared_plan_step = None
    output_lines = output.splitlines()
    diagnostic_start = 0
    if loaded:
        for line_index, line in enumerate(output_lines):
            previous_phase = phase
            if line.startswith("START_LOADED_MAXIMUM_CAPACITY"):
                phase = "owned RAM maximum-capacity constructor"
            elif line.startswith("START_LOADED_GC_ROLL_FORWARD_RECOVERY"):
                phase = "owned RAM GC full-destination roll-forward recovery"
            elif line.startswith("START_LOADED_OWNED_NULLBLK_SMOKE"):
                phase = "owned RAM kernel smoke"
            elif line.startswith("START_LOADED_OWNED_RAM_RECOVERY"):
                phase = "owned RAM interrupted-resource recovery"
            elif line.startswith("START_LOADED_COMPOUND_BIO"):
                phase = "owned RAM compound/segmented BIO observation"
            elif line.startswith("START_LOADED_LIVE_GC"):
                phase = "owned RAM live-GC pressure"
            elif line.startswith("START_LOADED_READ_AHEAD"):
                phase = "owned RAM read-ahead"
            elif line.startswith("START_LOADED_FULL_DEVICE"):
                phase = "owned RAM completely full device"
            elif line.startswith("START_LOADED_DISCARD_TRIM"):
                phase = "owned RAM discard-time TRIM reclamation"
            elif line.startswith("START_LOADED_SUSPEND_DRAIN"):
                phase = "owned RAM suspend/drain"
            elif line.startswith("START_LOADED_SYNTHETIC_WRITE_FAULT"):
                phase = "owned RAM synthetic WRITE fault"
            elif line.startswith("START_LOADED_SYNTHETIC_READ_FAULT"):
                phase = "owned RAM synthetic lower READ fault"
            elif line.startswith("START_LOADED_SYNTHETIC_FLUSH_FAULT"):
                phase = "owned RAM synthetic FLUSH fault"
            elif line.startswith("START_LOADED_PACKED_PLACEMENT"):
                phase = "owned RAM packed placement verification"
            elif line.startswith("START_LOADED_COMPLETION_HANDOFF"):
                phase = "owned RAM published completion handoff/drain/failure"
            elif line.startswith("START_LOADED_CODEC_ERROR_PATHS"):
                phase = "owned RAM codec-error owner paths"
            elif (match := re.fullmatch(
                    r"START_LOADED_PRIMARY_NULLBLK_LIFECYCLE="
                    r"(setup|prepare|start|stop)", line)):
                phase = "owned RAM primary lifecycle " + match.group(1)
            elif line.startswith("START_LOADED_PRIMARY_NULLBLK_LIFECYCLE"):
                phase = "owned RAM primary lifecycle rehearsal"
            elif line.startswith("START_LOADED_PRIMARY_NULLBLK_NEGATIVE="):
                negative_match = PRIMARY_NEGATIVE_CASE_START.fullmatch(line)
                phase = (
                    "owned RAM primary lifecycle negative " +
                    negative_match.group(1)
                    if negative_match is not None else
                    "owned RAM primary lifecycle negative case")
            elif (match := re.fullmatch(
                    r"START_LOADED_PRIMARY_NULLBLK_INTERRUPTION=([a-z0-9-]+)"
                    r"(?:\s+.*)?", line)):
                phase = (
                    "owned RAM primary lifecycle interruption "
                    + match.group(1))
            elif line.startswith("PASS_LOADED_PRIMARY_NULLBLK_LIFECYCLE"):
                phase = "owned RAM primary lifecycle interruption setup"
            elif line.startswith("START_ID36_RESOURCE_PRESSURE="):
                phase = "ID36 low-RAM/heavy-CPU pressure"
            elif (match := re.fullmatch(
                    r"START_STORAGE_ENVELOPE=(sd_card|sata_ssd|nvme_gen4|nvme_gen5)",
                    line)):
                phase = f"{match.group(1)} synthetic service envelope"
            elif line.startswith("START_LOADED_CONSTRUCTOR_FAILURE_CLEANUP"):
                phase = "constructor failure cleanup matrix"
            elif line.startswith("PASS_LOADED_CONSTRUCTOR_FAILURE_CLEANUP"):
                phase = "owned RAM target construction"
            elif line.startswith("PASS_LOADED_OWNED_NULLBLK_SMOKE"):
                phase = "shared fixture allocation and workload generation"
            elif (match := re.fullmatch(
                    r"START_LOADED_SHARED_BENCHMARK_PLAN="
                    r"(allocation|fixture|trace|write-plans|verify)", line)):
                shared_plan_step = match.group(1)
                phase = "shared fixture preparation " + shared_plan_step
            elif line.startswith("PASS_LOADED_SHARED_BENCHMARK_PLAN"):
                shared_plan_step = None
                phase = "shared fixture preparation complete"
            elif line.startswith("START_LOADED_RAW_READ_FANOUT"):
                phase = "owned RAM raw-read fanout verification"
            elif line.startswith("START_OWNED_RAM_REGIME="):
                label = line.partition("=")[2]
                if label in MODEL_ORDER:
                    regime = label
            elif line.startswith("START_OWNED_RAM_PAIR_ASYNC_PREPARE="):
                pair_number += 1
                mode = "async" if line.rstrip().endswith("=1") else "sync"
                where = (regime + " " if regime else "")
                phase = f"owned RAM {where}comparison {pair_number}/8 ({mode})"
            elif (match := re.fullmatch(
                    r"BENCH_IO_PHASE=(off|swapz):(prefill|mixed|packed_read)", line)):
                # The same envelope can execute hundreds of subphases. Only
                # its latest subphase is diagnostic; concatenation makes the
                # failure label unbounded and obscures the first real block.
                phase = (phase.split(" [", 1)[0] +
                         f" [{match.group(1)} {match.group(2)}]")
            elif line.startswith("PASS_OWNED_RAM_PAIR_ASYNC_PREPARE="):
                phase = f"after completed owned RAM comparison {pair_number}/8"
            elif line == "FAIL: loaded kernel debug diagnostics implicated swapz":
                phase = "loaded kernel debug evidence"
            if phase != previous_phase:
                diagnostic_start = line_index

    diagnostic_lines = (
        output_lines[diagnostic_start:] if loaded else output_lines)

    # A previously retained physical-trial mapper is a host-state admission
    # conflict, not a source assertion. Demand the exact, complete producer
    # marker and no competing failure; malformed/spoofed variants fall back to
    # the ordinary privacy-preserving failure classification.
    if loaded and phase == "preflight / administrator authorization":
        refusal_lines = [
            line.strip() for line in diagnostic_lines
            if line.strip().startswith(("BLOCKED:", "FAIL:", "ERROR:"))]
        if refusal_lines == [PHYSICAL_TRIAL_PREFLIGHT_MARKER]:
            return (PHYSICAL_TRIAL_PREFLIGHT_PHASE,
                    PHYSICAL_TRIAL_PREFLIGHT_REASON)

    primary_lifecycle_command_failure = None
    primary_prepare_failure = None
    mount_inventory_failure = None
    if loaded:
        # Preserve only fixed coordinator phases and strerror-shaped text;
        # never copy paths, IDs or arbitrary child output. The prepare helper
        # validates and re-emits its phase record, but intentionally keeps the
        # coordinator wrapper private, so the report must not depend on it.
        negative_case = None
        for line in diagnostic_lines:
            if line.startswith("START_LOADED_PRIMARY_NULLBLK_NEGATIVE="):
                negative_match = PRIMARY_NEGATIVE_CASE_START.fullmatch(line)
                negative_case = (
                    negative_match.group(1)
                    if negative_match is not None else None)
                continue
            if line.startswith(
                    "PASS_LOADED_PRIMARY_NULLBLK_NEGATIVE_RECOVERY="):
                negative_case = None
                continue
            # Never trust host paths or task identities from a child marker.
            mount_match = re.fullmatch(
                r"SWAPZ_PRIMARY_MOUNT_INVENTORY_FAILURE "
                r"step=(namespace-fd|root-object|init-root|root-walk|"
                r"mount-list|listed-mount|root-revalidation|"
                r"mountinfo-read|mountinfo-aggregate) errno=(11|75)"
                r"(?: reason=(init-root-statx-race|"
                r"process-root-not-directory|init-root-not-directory|"
                r"root-inode-mismatch|root-device-mismatch|"
                r"process-root-device-mismatch|init-root-device-mismatch|"
                r"root-superblock-device-mismatch|"
                r"statmount-buffer-too-small|root-parent-depth-limit|"
                r"mount-count-limit|listmount-overflow|per-table-byte-limit|"
                r"read-overflow|aggregate-byte-limit))?"
                r"(?: peer_root=(matches-process|differs-process))?",
                line.strip())
            if mount_match and mount_inventory_failure is None:
                step, marker_errno, cause, peer_root = mount_match.groups()
                eagain_shape = (
                    marker_errno == "11" and
                    (cause is None or
                     (step == "init-root" and
                      cause != "root-superblock-device-mismatch") or
                     (step == "root-walk" and
                      cause == "root-superblock-device-mismatch")) and
                    (peer_root is None or
                     (step == "init-root" and
                      cause == "process-root-device-mismatch")))
                overflow_shape = (
                    marker_errno == "75" and peer_root is None and
                    ((cause == "statmount-buffer-too-small" and
                      step in ("root-walk", "listed-mount")) or
                     (cause == "root-parent-depth-limit" and
                      step == "root-walk") or
                     (cause in ("mount-count-limit", "listmount-overflow") and
                      step == "mount-list") or
                     (cause in ("per-table-byte-limit", "read-overflow") and
                      step == "mountinfo-read") or
                     (cause == "aggregate-byte-limit" and
                      step == "mountinfo-aggregate")))
                if eagain_shape or overflow_shape:
                    mount_inventory_failure = mount_match.groups()
            prepare_match = re.fullmatch(
                r"PRIMARY_PREPARE=FAILED phase=([a-z0-9-]{1,64}) "
                r"errno=([0-9]{1,3}) error=([A-Za-z0-9 .()_-]{1,64})"
                r"(?:\s+.*)?",
                line.strip())
            if prepare_match:
                # The coordinator's phase is a fixed, path-free admission
                # label. Keep the numeric errno and libc error text so a
                # generic EPERM report can be traced to the rejecting gate.
                primary_prepare_failure = prepare_match.groups()
            match = re.fullmatch(
                r"BLOCKED: primary-swap "
                r"(preparation|start|stop|recovery) failed: "
                r"([A-Za-z0-9 .()_-]{1,96})",
                line.strip())
            if match:
                if expected_primary_negative_refusal(line, negative_case):
                    continue
                primary_lifecycle_command_failure = match.groups()

    unittest_failure = None
    rootless_compile_failure = None
    rootless_late_race_failure = None
    rootless_invalid_late_race_identity = False
    is_rootless_stage = (
        not loaded and default_phase == OFFICIAL_STAGE_NAMES[1])
    if is_rootless_stage:
        # Stage 2 is an aggregate transcript. A passing earlier suite may emit
        # synthetic FAIL/ERROR text, so a rootless failure marker owns the
        # failing-suite boundary. Use only an authenticated nested identity; if
        # it says test=unavailable, do not guess from earlier transcript lines.
        rootless_failure_marker_seen = False
        rootless_reported_test = None
        rootless_last_marker = None
        rootless_marker_re = re.compile(
            r"FAIL: rootless phase=([A-Za-z0-9 ._:+-]{1,96}) "
            r"subtest=(unavailable|[a-z0-9-]{1,64}) "
            r"test=(unavailable|test_[A-Za-z0-9_]{1,96}|"
            r"swapz-primary-late-race-test[.]py) "
            r"exit=([0-9]{1,3}) reason=([a-z0-9_]{1,64}) "
            r"phase_s=[0-9]+ stage_s=[0-9]+ line=(?:[0-9]+|unavailable) "
            r"log=(?:unavailable|build/tests/rootless-failure\."
            r"[A-Za-z0-9]{8}/diagnostic[.]log)")
        for line in output.splitlines():
            candidate = line.strip()
            if not candidate.startswith("FAIL: rootless "):
                continue
            # The prefix itself proves this is an aggregated rootless failure.
            # Only the complete sanitized grammar may contribute test identity.
            rootless_failure_marker_seen = True
            rootless_reported_test = None
            rootless_last_marker = None
            rootless_compile_failure = None
            rootless_late_race_failure = None
            rootless_invalid_late_race_identity = False
            match = rootless_marker_re.fullmatch(candidate)
            if match and (child_exit_code is None or
                          int(match.group(4)) == child_exit_code):
                rootless_last_marker = match
                marker_phase, marker_subtest, marker_test, marker_exit, marker_reason = (
                    match.groups())
                if marker_test == "swapz-primary-late-race-test.py":
                    if (marker_phase == "Makefile native and metadata" and
                            marker_subtest == "compile" and marker_exit == "2" and
                            marker_reason == "native_compile"):
                        rootless_compile_failure = marker_test
                    elif (marker_phase == "Makefile native and metadata" and
                            marker_subtest == "test-userspace" and
                            marker_exit == "2" and
                            marker_reason == "nonzero_exit"):
                        rootless_late_race_failure = marker_test
                    else:
                        rootless_invalid_late_race_identity = True
                else:
                    rootless_reported_test = marker_test
        if rootless_failure_marker_seen:
            if (rootless_compile_failure is None and
                    rootless_late_race_failure is None and
                    rootless_reported_test != "unavailable"):
                unittest_failure = rootless_reported_test
        else:
            for line in output.splitlines():
                match = re.match(
                    r"^(?:FAIL|ERROR): (test_[A-Za-z0-9_]+) \(",
                    line.strip())
                if match:
                    unittest_failure = match.group(1)
                    break

    # The fixed failing source phase and complete private-log pointer are
    # authenticated by Bash; a nested unittest identity is not.
    # Preserve this attribution for every failed source phase, not just the
    # tmp-cleanup suite; outer Make errors and cleanup diagnostics are secondary.
    rootless_attribution = None
    if is_rootless_stage and rootless_last_marker is not None:
        marker_phase, marker_subtest, marker_test, marker_exit, marker_reason = (
            rootless_last_marker.groups())
        phase = marker_phase
        if rootless_invalid_late_race_identity:
            # A rejected native-compile claim cannot become a public test name.
            marker_subtest = marker_test = "unavailable"
        rootless_attribution = (
            f"child_exit={marker_exit} reason={marker_reason} "
            f"subtest={marker_subtest} test={marker_test} "
            f"log={rootless_last_marker.group(0).rsplit(' log=', 1)[1]}")
        if marker_test == "unavailable":
            summary = ("Rootless late-race failure identity was not authenticated"
                       if rootless_invalid_late_race_identity else
                       "Rootless child failed")
            return phase, summary + "; " + rootless_attribution
    elif is_rootless_stage and rootless_failure_marker_seen:
        # An invalid final marker cannot borrow an earlier phase/test identity.
        return phase, "Rootless failure marker malformed or unverified"

    native_diagnostic = None
    if not loaded:
        for line in output.splitlines():
            candidate = line.strip()
            # A unittest ERROR heading is not a compiler diagnostic.
            if re.match(
                    r"^ERROR: (?:test_[A-Za-z0-9_]+|setUp(?:Class|Module)?|"
                    r"tearDown(?:Class|Module)?) \(", candidate):
                continue
            helper = re.match(
                r"^((?:predictor|routed production planner) .+?\b"
                r"(?:failed|rejected)):\s*(.*)$", candidate, re.I)
            compiler = re.search(
                r"\b(?:fatal )?error:\s*(.+)$", candidate, re.I)
            if helper:
                detail = f"{helper.group(1)}: {helper.group(2)}"
                native_diagnostic = "Native helper: " + detail
            elif compiler:
                native_diagnostic = "Native build error: " + compiler.group(1)
            elif "undefined reference to" in candidate:
                native_diagnostic = "Native link error: undefined reference"
            if native_diagnostic:
                native_diagnostic = re.sub(
                    r"(?<![A-Za-z0-9])/(?:[^\s'\"<>]+)",
                    "[path]", native_diagnostic)
                native_diagnostic = re.sub(
                    r"\b(?:[a-f0-9]{16,}|[0-9a-f]{8}-[0-9a-f-]{18,})\b",
                    "[id]", native_diagnostic, flags=re.I)
                native_diagnostic = re.sub(
                    r"[^A-Za-z0-9 .,:;()_+=/\-\[\]]", "?",
                    native_diagnostic)[:155]
                break

    if rootless_compile_failure is not None:
        reason = "Native fixture compile failed: " + rootless_compile_failure
    elif rootless_late_race_failure is not None:
        reason = "Native userspace test failed: " + rootless_late_race_failure
        failed_case = late_race_failed_case(
            output, rootless_last_marker.group(0))
        if failed_case is not None:
            reason += "; first failed case: " + failed_case
    elif rootless_invalid_late_race_identity:
        reason = "Rootless late-race failure identity was not authenticated"
    elif unittest_failure is not None:
        nested_phase = None
        nested_reason = None
        incremental_phase = None
        for line in output.splitlines():
            candidate = line.strip()
            if candidate.startswith("MAKE_INCREMENTAL_PHASE="):
                value = candidate.partition("=")[2]
                if re.fullmatch(r"[a-z0-9_-]{1,32}", value):
                    incremental_phase = value
            elif candidate.startswith("Failed during: "):
                value = candidate.partition(": ")[2]
                if re.fullmatch(r"[A-Za-z0-9 ._+/-]{1,96}", value):
                    nested_phase = re.sub(
                        r"(?<![A-Za-z0-9])/[^\s'\"<>]+", "[path]", value)
            elif candidate.startswith("Reason: "):
                value = candidate.partition(": ")[2]
                value = re.sub(
                    r"(?<![A-Za-z0-9])/[^\s'\"<>]+", "[path]", value)
                value = re.sub(r"[^A-Za-z0-9 .,:;()_+=/\-\[\]%]", "?", value)
                if value:
                    nested_reason = value[:155]
        reason = f"Unit test failed: {unittest_failure}"
        if unittest_failure == (
                "test_parallel_build_is_incremental_and_test_stages_stay_ordered"
        ) and incremental_phase:
            reason += f" [{incremental_phase}]"
        if not rootless_failure_marker_seen and nested_phase and nested_reason:
            reason += f"; nested {nested_phase}: {nested_reason}"
    elif native_diagnostic is not None:
        reason = native_diagnostic
    elif loaded and any(
            "BLOCKED_LOADED_QUALIFICATION" in line
            for line in diagnostic_lines):
        reason = "Noninteractive root/sudo authorization is unavailable"
    elif loaded and any("QUARANTINED:" in line for line in diagnostic_lines):
        reason = None
        for line in reversed(diagnostic_lines):
            candidate = line.strip()
            if not candidate.startswith("QUARANTINED: "):
                continue
            msg = candidate.partition(": ")[2]
            msg = re.sub(r"(?<![A-Za-z0-9])/[^\s'\"<>]+", "[path]", msg)
            msg = re.sub(r"\b(?:[a-f0-9]{16,}|[0-9a-f]{8}-[0-9a-f-]{18,})\b",
                         "[id]", msg, flags=re.I)
            msg = re.sub(r"[^A-Za-z0-9 .,:;()_+=/\-\[\]>]", "?", msg)
            reason = f"Safety quarantine: {msg[:155]}"
            break
        if reason is None:
            reason = ("Safety quarantine: owned device or swap identity "
                      "could not be safely released")
    elif loaded and any("mktemp:" in line and "Permission denied" in line
                        for line in diagnostic_lines):
        reason = ("Cannot allocate the shared fixture: directory is not writable "
                  "(check build/tests permissions)")
    else:
        # A deliberately small allowlist preserves actionable errors without
        # exposing paths, UUIDs, usernames, raw JSON or system swap entries.
        # Replay helpers may emit a detailed BLOCKED/FAIL line before a generic
        # shell epilogue, so preserve the detailed marker regardless of order.
        reason = None
        for line in reversed(diagnostic_lines):
            candidate = line.strip()
            if candidate.startswith("BLOCKED/FAIL: "):
                msg = candidate.partition(": ")[2]
                msg = re.sub(r"(?<![A-Za-z0-9])/[^\s'\"<>]+", "[path]", msg)
                msg = re.sub(r"\b(?:[a-f0-9]{16,}|[0-9a-f]{8}-[0-9a-f-]{18,})\b",
                             "[id]", msg, flags=re.I)
                msg = re.sub(r"[^A-Za-z0-9 .,:;()_+=/\-\[\]]", "?", msg)
                reason = f"FAIL: {msg[:155]}"
                break
        for index in (reversed(range(len(diagnostic_lines)))
                      if reason is None else ()):
            candidate = diagnostic_lines[index].strip()
            if re.fullmatch(
                    r"FAIL: test exit [0-9]{1,3}; safe teardown attempted",
                    candidate):
                continue
            lifecycle_prefix = next((
                prefix for prefix in (
                    "FAIL_PRIMARY_NULLBLK_LIFECYCLE: ",
                    "BLOCKED_PRIMARY_NULLBLK_LIFECYCLE: ")
                if candidate.startswith(prefix)), None)
            if lifecycle_prefix is not None:
                msg = candidate[len(lifecycle_prefix):]
                msg = re.sub(r"(?<![A-Za-z0-9])/[^\s'\"<>]+", "[path]", msg)
                msg = re.sub(
                    r"\b(?:[a-f0-9]{16,}|[0-9a-f]{8}-[0-9a-f-]{18,})\b",
                    "[id]", msg, flags=re.I)
                msg = re.sub(r"[^A-Za-z0-9 .,:;()_+=/\-\[\]]", "?", msg)
                label = lifecycle_prefix.partition(":")[0]
                if primary_prepare_failure is not None:
                    detail_phase, error_number, detail_error = (
                        primary_prepare_failure)
                    reason = (
                        f"{label}: coordinator preparation phase="
                        f"{detail_phase} errno={error_number} "
                        f"error={detail_error}")
                    if (detail_phase in (
                            "cross-namespace-mount-inventory",
                            "repeated-cross-namespace-mount-inventory") and
                            mount_inventory_failure is not None and
                            mount_inventory_failure[1] == error_number):
                        reason += f"; mount_step={mount_inventory_failure[0]}"
                        if mount_inventory_failure[2] is not None:
                            reason += (
                                f"; mount_cause={mount_inventory_failure[2]}")
                        if mount_inventory_failure[3] is not None:
                            reason += (
                                f"; peer_root={mount_inventory_failure[3]}")
                    reason = reason[:256]
                elif primary_lifecycle_command_failure is not None:
                    operation, coordinator_error = (
                        primary_lifecycle_command_failure)
                    reason = (
                        f"{label}: coordinator {operation}: "
                        f"{coordinator_error}")[:180]
                else:
                    reason = f"{label}: {msg[:155]}"
                break
            if candidate.startswith(("BLOCKED: ", "FAIL: ")):
                msg = candidate.partition(": ")[2]
                msg = re.sub(r"(?<![A-Za-z0-9])/[^\s'\"<>]+", "[path]", msg)
                # Child failure text may also contain relative paths,
                # but single-letter technical abbreviations such as I/O
                # and A/B are not host paths.
                msg = re.sub(
                    r"(?<![A-Za-z0-9._-])"
                    r"(?![A-Z]/[A-Z](?=$|[\s,.;:]))"
                    r"[A-Za-z0-9._-]+/[^\s'\"<>]+", "[path]", msg)
                msg = re.sub(r"\b(?:[a-f0-9]{16,}|[0-9a-f]{8}-[0-9a-f-]{18,})\b",
                             "[id]", msg, flags=re.I)
                msg = re.sub(r"[^A-Za-z0-9 .,:;()_+=/\-\[\]]", "?", msg)
                reason = f"{candidate.split(':', 1)[0]}: {msg[:155]}"
                detail = device_test_failure(diagnostic_lines, index)
                if detail is not None:
                    reason += "; test program: " + detail
                break
            if ": FAIL:" in candidate:
                msg = candidate.rsplit(": FAIL:", 1)[1].strip()
                msg = re.sub(r"[^A-Za-z0-9 .,:;()_+=/\-\[\]]", "?", msg)
                reason = f"FAIL: {msg[:155]}"
                break
            if "PermissionError:" in candidate or "Permission denied" in candidate:
                reason = "Filesystem permissions rejected the operation"
                break
            if "FileNotFoundError:" in candidate:
                reason = "A required generated file or helper was not found"
                break
            if "AssertionError" in candidate:
                reason = "A fixture, manifest or correctness assertion failed"
                break
            if "TimeoutExpired" in candidate or "timed out" in candidate:
                reason = "Operation exceeded its bounded timeout"
                break
        if reason is None and shared_plan_step is not None:
            reason = (
                "Shared benchmark plan " + shared_plan_step +
                " step returned nonzero")
        if reason is None:
            reason = (("Child returned nonzero without a sanitized loaded diagnostic marker")
                      if loaded else
                      "Child returned nonzero in this non-privileged stage")
    if rootless_attribution is not None:
        reason += "; " + rootless_attribution
    return phase, reason

# A fault-injection refusal is not an overall qualification refusal.
# Each of these source-controlled cases has an independently validated
# negative/recovery oracle. Never suppress an unrelated or malformed BLOCKED,
# any FAIL, a missing case, a nonzero child exit or an incomplete loaded gate.
PRIMARY_NEGATIVE_CASE_REFUSALS = {
    "swapon-eintr-applied": None,
    "swapon-eintr-noeffect": ("start", "Interrupted system call"),
    "swapon-eio-noeffect": ("start", "Input/output error"),
    "post-swapon-inventory-eio": ("start", "Input/output error"),
    "swapoff-eintr-applied": None,
    "swapoff-eintr-noeffect": ("stop", "Interrupted system call"),
    "swapoff-eio-noeffect": ("stop", "Input/output error"),
    "swapoff-ebusy-noeffect": ("stop", "Device or resource busy"),
    "post-swapoff-inventory-eio": ("stop", "Input/output error"),
    "state-dir-fsync": ("start", "Input/output error"),
    "stale-run-id": ("recovery", "Operation not permitted"),
    "lost-state-provenance": ("recovery", "Operation not permitted"),
    "wrong-mapper-identity": ("recovery", "File exists"),
}

PRIMARY_NEGATIVE_CASE_START = re.compile(
    r"START_LOADED_PRIMARY_NULLBLK_NEGATIVE=([a-z0-9-]+) "
    r"run_id:[0-9a-f]{32}")


def expected_primary_negative_refusal(line, case):
    """Match exactly the source-controlled refusal for one injected fault."""
    expected = PRIMARY_NEGATIVE_CASE_REFUSALS.get(case)
    if expected is None:
        return False
    operation, error_text = expected
    return line.strip() == (
        f"BLOCKED: primary-swap {operation} failed: {error_text}")


def authenticated_primary_negative_refusal_indices(
        lines, loaded_correctness, observed_exit_code, *,
        allow_completed_prefix=False):
    """Return exact expected-refusal indices, or None if evidence is invalid.

    A successful loaded run requires all thirteen ordered cases, exact
    case-specific refusals, the recovery and terminal markers, and exit zero.
    When a later raw-read phase fails nonzero, the completed recovery prefix
    may still authenticate those earlier refusals. That never qualifies the
    loaded stage or exempts the later BLOCKED/FAIL. Any malformed or missing
    refusal still fails authentication.
    """
    if (not isinstance(loaded_correctness, dict) or
            (observed_exit_code != 0 and not allow_completed_prefix)):
        return None
    ordered_cases = tuple(PRIMARY_NEGATIVE_CASE_REFUSALS)
    expected_refusal_count = sum(
        contract is not None
        for contract in PRIMARY_NEGATIVE_CASE_REFUSALS.values())
    observed_cases = []
    permitted = set()
    current_case = None
    current_case_refusal_seen = False
    recovery_complete = False
    loaded_complete = False
    later_raw_read_started = False

    def prior_case_complete():
        return (current_case is None or
                PRIMARY_NEGATIVE_CASE_REFUSALS[current_case] is None or
                current_case_refusal_seen)

    for line_number, line in enumerate(lines):
        if line.startswith("START_LOADED_PRIMARY_NULLBLK_NEGATIVE="):
            match = PRIMARY_NEGATIVE_CASE_START.fullmatch(line)
            if (match is None or recovery_complete or
                    not prior_case_complete() or
                    len(observed_cases) >= len(ordered_cases) or
                    match.group(1) != ordered_cases[len(observed_cases)]):
                return None
            current_case = match.group(1)
            observed_cases.append(current_case)
            current_case_refusal_seen = False
        elif line.startswith("PASS_LOADED_PRIMARY_NULLBLK_NEGATIVE_RECOVERY="):
            if (recovery_complete or not prior_case_complete() or
                    tuple(observed_cases) != ordered_cases):
                return None
            recovery_complete = True
            current_case = None
        elif line.startswith("PASS_LOADED_TEST_EXECUTION:"):
            if not recovery_complete or loaded_complete:
                return None
            loaded_complete = True
        elif line == "START_LOADED_RAW_READ_FANOUT" and recovery_complete:
            later_raw_read_started = True
        elif line.startswith("BLOCKED:") and current_case is not None:
            if (current_case_refusal_seen or
                    not expected_primary_negative_refusal(line, current_case)):
                return None
            permitted.add(line_number)
            current_case_refusal_seen = True

    if (not recovery_complete or
            len(permitted) != expected_refusal_count):
        return None
    if observed_exit_code == 0:
        if not loaded_complete:
            return None
    elif not (allow_completed_prefix and later_raw_read_started and
              not loaded_complete):
        # A failed or interrupted negative-recovery matrix still cannot
        # borrow expected BLOCKED lines from a partially observed run.
        return None
    return frozenset(permitted)


LOADED_PROGRESS_PREFIXES = (
    "START_LOADED_", "PASS_LOADED_",
    "START_OWNED_RAM_REGIME=", "PASS_OWNED_RAM_REGIME=",
    "START_OWNED_RAM_PAIR_ASYNC_PREPARE=", "PASS_OWNED_RAM_PAIR_ASYNC_PREPARE=",
    "START_STORAGE_ENVELOPE=", "PASS_STORAGE_ENVELOPE=",
    "START_READ_COALESCE_AB=", "PASS_READ_COALESCE_AB=",
    "START_SD_READ_COALESCE_AB=", "PASS_SD_READ_COALESCE_AB=",
    "START_WRITE_SATURATION_REGIME=", "PASS_WRITE_SATURATION_REGIME=",
    "START_WRITE_SATURATION_PAIR_QD=", "PASS_WRITE_SATURATION_PAIR_QD=",
    "START_ID36_RESOURCE_PRESSURE=", "PASS_ID36_RESOURCE_PRESSURE=",
)


def loaded_progress_line(line, *, negative_case=None):
    """Return concise live stage-5 progress while retaining full captured output."""
    stripped = line.strip()
    if expected_primary_negative_refusal(stripped, negative_case):
        return "OBSERVED_PRIMARY_NEGATIVE_REFUSAL"
    if stripped.startswith(("BLOCKED:", "BLOCKED_LOADED_QUALIFICATION:", "FAIL:")):
        # Live child output may contain private paths; stage diagnostics follow.
        return stripped.split(":", 1)[0] + ": diagnostic retained for stage summary"
    for prefix in (
            "FAIL_PRIMARY_NULLBLK_LIFECYCLE:",
            "BLOCKED_PRIMARY_NULLBLK_LIFECYCLE:"):
        if stripped.startswith(prefix):
            return prefix.rstrip(":")
    if not stripped.startswith(LOADED_PROGRESS_PREFIXES):
        return None
    if stripped.startswith(("PASS_LOADED_", "START_ID36_RESOURCE_PRESSURE=",
                            "PASS_ID36_RESOURCE_PRESSURE=")):
        return re.split(r"[=:]", stripped, maxsplit=1)[0]
    return stripped


def safe_assertion_details(traceback):
    """Expose bounded, allowlisted assertion facts without raw actual text.

    The actual value can contain an entire document, host path, private
    command output, partition identity or secret. Never print it. Only fixed
    status types, short integers, controlled ownership/phase markers and
    narrowly constrained human-readable expected text are permitted.
    """
    assertion = re.search(
        r"(?m)^AssertionError: (['\"])([^'\"\r\n]{1,96})\1 "
        r"(not found in|unexpectedly found in)\b", traceback)
    if assertion:
        expected_text = assertion.group(2)
        condition = assertion.group(3)
        structured = re.fullmatch(
            r"(?:phase=[a-z]{2,16}(?:-[a-z]{2,16}){0,5}|"
            r"ownership=(?:claimed|none|retained|released)|"
            r"status=(?:PASS|FAIL|BLOCKED|INCOMPLETE|UNAVAILABLE))",
            expected_text)
        human_text = (
            re.fullmatch(r"[A-Za-z][A-Za-z0-9 ,.()_-]{2,95}",
                         expected_text) is not None and
            len(expected_text.split()) >= 3 and
            re.search(r"[A-Za-z0-9]{18,}", expected_text) is None)
        if structured:
            kind = ("Missing expected marker" if condition == "not found in"
                    else "Unexpected marker")
            details = [f"{kind}: {expected_text}"]
        elif human_text:
            kind = ("Missing expected text" if condition == "not found in"
                    else "Unexpected text")
            details = [f"{kind}: {expected_text}"]
        else:
            details = [
                "Assertion detail: expected value withheld; inspect private log"]
        # Identify Bash nounset without exposing a variable name, command,
        # raw actual stderr or any host/device/private identity.
        if (condition == "not found in" and
                re.search(r"\bunbound variable\b",
                          traceback[assertion.end():][:2048])):
            details.append("Observed shell error: unset variable (set -u)")
        return details

    # Only compare the fixed, already-sanitized status markers. Anything
    # child-authored or otherwise unrecognized stays in the private log.
    fixed_comparison = re.search(
        r"(?m)^AssertionError: '([^'\r\n]{1,96})' != '([^'\r\n]{1,96})'$",
        traceback)
    allowed_markers = (
        "FAIL: unittest identity withheld",
        "ERROR: unittest identity withheld",
        "AssertionError: [private exception detail omitted]",
        "RuntimeError: [private exception detail omitted]",
        "ValueError: [private exception detail omitted]",
        "KeyError: [private exception detail omitted]",
    )
    if (fixed_comparison is not None and
            all(value in allowed_markers
                for value in fixed_comparison.groups())):
        return [
            "Assertion mismatch: observed " + fixed_comparison.group(1)
            + "; expected " + fixed_comparison.group(2)]

    comparison = re.search(
        r"(?m)^AssertionError: (?:(?:'(?P<actual_state>PASS|FAIL|BLOCKED|"
        r"INCOMPLETE|UNAVAILABLE)' != '(?P<expected_state>PASS|FAIL|"
        r"BLOCKED|INCOMPLETE|UNAVAILABLE)')|"
        r"(?P<actual_number>[0-9]{1,3}) != (?P<expected_number>[0-9]{1,3}))"
        r"(?:$|[ \t])", traceback)
    if comparison:
        observed = (comparison.group("actual_state") or
                    comparison.group("actual_number"))
        expected = (comparison.group("expected_state") or
                    comparison.group("expected_number"))
        return [f"Assertion mismatch: observed {observed}; expected {expected}"]
    if re.search(r"(?m)^AssertionError: False is not true(?:$|[ \t])",
                 traceback):
        return ["Assertion mismatch: observed false; expected true"]
    return []


def first_unittest_failure_details(output):
    """Return only safe first-cause facts for a failed rootless unittest.

    Full tracebacks, host paths, assertion payloads and local device identity
    remain in the existing private failure log, never the public console/report.
    This is observational and runs only after a failing child.
    """
    markers = list(re.finditer(
        r"(?m)^FAIL: rootless phase=[A-Za-z0-9 ._:+-]{1,96} ", output))
    if not markers:
        return []
    # Require the final rootless failure to immediately follow a real unittest
    # FAILED footer. Earlier negative fixtures can print synthetic failures.
    marker_start = markers[-1].start()
    footers = list(re.finditer(
        r"(?m)^FAILED \([^\r\n]{1,120}\)$", output[:marker_start]))
    # The physical fixture may print large, legitimate post-test smoke
    # markers and private report pointers after unittest's FAILED footer.
    # An exact source-owned phase permits a larger gap, but only a matching
    # PhysicalSwapProbeTests failure can be promoted from that window.
    marker_line = output[marker_start:].splitlines()[0]
    physical_probe_failure = re.fullmatch(
        r"FAIL: rootless phase=physical-swap-probe-test[.]py "
        r"subtest=unavailable test=unavailable exit=[1-9][0-9]{0,2} "
        r"reason=nonzero_exit phase_s=[0-9]+ stage_s=[0-9]+ "
        r"line=(?:[0-9]+|unavailable) "
        r"log=(?:unavailable|build/tests/rootless-failure[.]"
        r"[A-Za-z0-9]{8}/diagnostic[.]log)",
        marker_line) is not None
    footer_gap_limit = 32768 if physical_probe_failure else 2048
    if not footers or marker_start - footers[-1].end() > footer_gap_limit:
        return []
    transcript = output[max(0, footers[-1].start() - 131072):
                        footers[-1].start()]
    headers = list(re.finditer(
        r"(?m)^(FAIL|ERROR): (test_[A-Za-z0-9_]{1,96}) "
        r"\(__main__\.([A-Za-z0-9_]{1,96})\.\2\)"
        r"(?: \([^\r\n]{1,160}\))?$", transcript))
    if physical_probe_failure:
        headers = [
            header for header in headers
            if header.group(3) == "PhysicalSwapProbeTests"]
    if not headers:
        return []
    progress_records = re.finditer(
        r"(?m)^[ \t]*(test_[A-Za-z0-9_]{1,96}) "
        r"\(__main__\.([A-Za-z0-9_]{1,96})\.\1\)"
        r"(?: \([^\r\n]{1,160}\))? \.\.\. (FAIL|ERROR)$",
        transcript)
    first_header = next((
        header for progress in progress_records for header in headers
        if header.group(2) == progress.group(1) and
           header.group(3) == progress.group(2) and
           header.group(1) == progress.group(3)), headers[0])
    details = [f"First failing unittest: {first_header.group(2)}"]
    subtest = re.search(
        r"\(naming_policy='(docs/[A-Za-z0-9_-]{1,64}\.md)'\)",
        first_header.group(0))
    if subtest:
        details[0] += f" [naming_policy={subtest.group(1)}]"
    # Emit only source-defined action/checkpoint names, never arbitrary
    # subTest() values that may contain a host path or device identity.
    crash_context = re.search(
        r" \(action='(install|uninstall)', phase='"
        r"(source-created|module-promoted|cli-published|dkms-removed|"
        r"systemd-reload-complete|committed)'\)$",
        first_header.group(0))
    if (first_header.group(3) == "PackageCrashToPrimaryAdmissionTest"
            and crash_context):
        details.append(
            f"Subtest: action={crash_context.group(1)} "
            f"phase={crash_context.group(2)}")

    following = next((
        header.start() for header in headers
        if header.start() > first_header.start()), len(transcript))
    traceback = transcript[first_header.end():following]
    location = re.search(
        r'(?m)^[ \t]*File "([^"\r\n]{1,400})", line ([1-9][0-9]{0,6}), in '
        + re.escape(first_header.group(2)) + r"$", traceback)
    if location:
        basename = Path(location.group(1)).name
        if re.fullmatch(r"[A-Za-z0-9_-]{1,100}\.py", basename):
            details.append(f"Location: {basename}:{location.group(2)}")
    # An authenticated recovery-test traceback can reveal the exact internal
    # source line without exposing the host checkout path or any device name.
    if first_header.group(3) == "PhysicalSwapProbeTests":
        recovery_frames = re.findall(
            r'(?m)^[ \t]*File "[^"\r\n]{0,380}[/\\]tests[/\\]tools'
            r'[/\\]physical-swap-probe[.]py", line ([1-9][0-9]{0,6}), '
            r'in [A-Za-z_][A-Za-z0-9_]{0,95}$',
            traceback)
        if recovery_frames:
            details.append(
                f"Cause location: physical-swap-probe.py:{recovery_frames[-1]}")
    exception = re.search(
        r"(?m)^(AssertionError|PackageInvocationTimeout|"
        r"swapz_package_crash_tests[.]PackageInvocationTimeout|"
        r"physical_swap_probe[.]ProbeError|"
        r"subprocess[.]TimeoutExpired|TimeoutExpired|"
        r"[A-Za-z][A-Za-z0-9_]{0,60}"
        r"(?:Error|Exception|Failure))(?::|$)", traceback)
    if exception:
        details.append("Exception: " + exception.group(1).removeprefix(
            "swapz_package_crash_tests."))
        # Field names are finite, source-controlled recovery binding keys.
        # Never print actual values, host paths or unrecognized child fields.
        if (first_header.group(3) == "PhysicalSwapProbeTests" and
                exception.group(1) == "physical_swap_probe.ProbeError"):
            binding_error = re.search(
                r"(?m)^physical_swap_probe[.]ProbeError: "
                r"saved physical results/state binding mismatch: "
                r"([a-z_]{1,48}); "
                r"safe_next_step=inspect_records_read_only$",
                traceback)
            if (binding_error and binding_error.group(1) in {
                    "run_id", "source_commit_sha", "helper_git_sha",
                    "helper_sha256", "device_uuid_path", "canonical_device",
                    "partuuid", "device_size_bytes", "original_header_sha256",
                    "dm_name", "dm_uuid", "parent_major_minor", "parent_model",
                    "parent_transport", "parent_size_bytes",
                    "parent_removable", "card_identity_sha256",
                    "swap_was_active", "ownership_phase"}):
                details.append(
                    "Recovery binding mismatch: " + binding_error.group(1)
                    + "; action=inspect_records_read_only")
    # Only derive assertion specifics from a recognized first error.
    # Raw expected/actual payloads remain in the existing private log.
    if exception and exception.group(1) == "AssertionError":
        if (first_header.group(3) == "PhysicalSwapProbeTests" and
                first_header.group(2) ==
                "test_algorithm_pageout_oracle_unit_contracts"):
            # The outer source-bound test can report a nested Python oracle
            # failure. Accept only exact known methods and integer comparisons;
            # never relay the nested stderr, paths or assertion payload.
            nested = re.search(
                r"(?m)^AssertionError: Nested pageout oracle failure: "
                r"test=(test_[A-Za-z0-9_]{1,96}|unavailable) "
                r"kind=(FAIL|ERROR|unavailable)"
                r"(?: observed=([0-9]{1,3}) expected=([0-9]{1,3}))?"
                r"(?:; private log retained)?$", traceback)
            known_methods = {
                "test_page_patterns_cover_entire_pages_and_differ",
                "test_byte_exact_verification_and_corruption_detection",
                "test_invalid_inputs_fail_before_allocating",
                "test_positive_protocol_does_not_claim_unobserved_device_io",
                "test_madvise_refusal_cannot_print_success",
            }
            if nested and nested.group(1) in known_methods:
                details.append(
                    f"Nested pageout oracle: test={nested.group(1)} "
                    f"kind={nested.group(2)}")
                if nested.group(3) is not None:
                    details.append(
                        f"Nested assertion: observed {nested.group(3)}; "
                        f"expected {nested.group(4)}")
            else:
                details.append(
                    "Nested pageout oracle: cause unavailable; "
                    "private failure log retained")
        if first_header.group(3) == "PhysicalSwapProbeTests":
            # Reveal only fixed internal restoration states, not arbitrary
            # values from a failed assertion or a physical-device identity.
            recovery_states = {
                "BACKED_UP", "MAPPED", "ORACLE_PASS",
                "RECOVERY_REQUIRED", "PRE_DESTRUCTIVE_FAILED", "COMPLETE"}
            recovery_comparison = re.search(
                r"(?m)^AssertionError: '([A-Z_]{2,32})' != "
                r"'([A-Z_]{2,32})'$", traceback)
            if (recovery_comparison is not None and
                    all(value in recovery_states
                        for value in recovery_comparison.groups())):
                details.append(
                    "Recovery state mismatch: observed "
                    + recovery_comparison.group(1)
                    + "; expected " + recovery_comparison.group(2))
        details.extend(safe_assertion_details(traceback))
    elif (exception and exception.group(1) ==
          "swapz_package_crash_tests.PackageInvocationTimeout"
          and first_header.group(3) == "PackageCrashToPrimaryAdmissionTest"):
        # Only this source-matched unittest and a complete path-free timeout
        # envelope may authorize extra diagnostic fields. Never print the
        # exception's shell command or the sandbox identity.
        final_marker_line = output[markers[-1].start():].splitlines()[0]
        marker = re.fullmatch(
            r"FAIL: rootless phase=primary-lifecycle-audit-test[.]py "
            r"subtest=(?:unavailable|[a-z0-9-]{1,64}) "
            r"test=(test_[A-Za-z0-9_]{1,96}) "
            r"exit=[0-9]{1,3} reason=unittest_(?:timeout|error) "
            r"phase_s=[0-9]+ stage_s=[0-9]+ "
            r"line=(?:[0-9]+|unavailable) "
            r"log=(?:unavailable|build/tests/rootless-failure[.]"
            r"[A-Za-z0-9]{8}/diagnostic[.]log)",
            final_marker_line)
        timeout = re.search(
            r"(?m)^swapz_package_crash_tests[.]PackageInvocationTimeout: "
            r"SWAPZ_PACKAGE_TEST_TIMEOUT "
            r"codec_variant=(uncompressed|unknown|mixed|[.](?:zst|xz|gz)) "
            r"operation=(install|uninstall|recover) "
            r"elapsed_seconds=([0-9]{1,5}[.][0-9]{3}) "
            r"budget_seconds=([0-9]{1,5}(?:[.][0-9]{1,3})?) "
            r"budget_reason=(ordinary_fixture_watchdog|"
            r"compressed_dkms_durable_io|explicit_test_watchdog) "
            r"final_process_disposition=(reaped_exit_-?[0-9]{1,3}|"
            r"kill_sent_reap_timeout) "
            r"original_process_exit_status=(still_running|-?[0-9]{1,3}) "
            r"fixture_phase=(command_watchdog|pipe_drain) "
            r"recovery_disposition=journal_not_assessed "
            r"first_cause=(fixture_watchdog_expired|"
            r"package_exit_before_pipe_drain)$",
            traceback)
        if marker and marker.group(1) == first_header.group(2) and timeout:
            (codec, action, elapsed, budget, budget_reason, disposition,
             original_status, phase, first_cause) = timeout.groups()
            if ((phase == "command_watchdog" and
                    first_cause == "fixture_watchdog_expired" and
                    original_status == "still_running") or
                    (phase == "pipe_drain" and
                     first_cause == "package_exit_before_pipe_drain" and
                     original_status != "still_running")):
                details.append(
                    f"Package watchdog: action={action} codec={codec} "
                    f"elapsed={elapsed}s budget={budget}s "
                    f"first_cause={first_cause} "
                    f"budget_reason={budget_reason} "
                    f"process_disposition={disposition} "
                    "recovery=journal_not_assessed")
    elif (exception and exception.group(1) == "PackageInvocationTimeout"
          and first_header.group(3) == "PackageLifecycle"):
        # The outer Bash marker, not a preceding negative fixture, owns the
        # failing method. Only a complete, source-bound marker may authorize
        # bounded fields from the private Python watchdog exception.
        marker = re.fullmatch(
            r"FAIL: rootless phase=package-dkms-test[.]py "
            r"subtest=(?:unavailable|[a-z0-9-]{1,64}) "
            r"test=(test_[A-Za-z0-9_]{1,96}) "
            r"exit=[0-9]{1,3} reason=unittest_(?:timeout|error) "
            r"phase_s=[0-9]+ stage_s=[0-9]+ "
            r"line=(?:[0-9]+|unavailable) "
            r"log=(?:unavailable|build/tests/rootless-failure[.]"
            r"[A-Za-z0-9]{8}/diagnostic[.]log)",
            output[markers[-1].start():].splitlines()[0])
        if marker and marker.group(1) == first_header.group(2):
            # Do not print an arbitrary exception message: only the exact
            # finite-domain, numeric and path-free PackageInvocationTimeout
            # envelope is eligible for automatic failure diagnostics.
            timeout = re.search(
                r"(?m)^PackageInvocationTimeout: SWAPZ_PACKAGE_TEST_TIMEOUT "
                r"codec_variant=(uncompressed|unknown|mixed|[.](?:zst|xz|gz)) "
                r"operation=(install|uninstall|recover) "
                r"elapsed_seconds=([0-9]{1,5}[.][0-9]{3}) "
                r"budget_seconds=([0-9]{1,5}(?:[.][0-9]{1,3})?) "
                r"budget_reason=(ordinary_fixture_watchdog|"
                r"compressed_dkms_durable_io|explicit_test_watchdog) "
                r"final_process_disposition=(reaped_exit_-?[0-9]{1,3}|"
                r"kill_sent_reap_timeout) "
                r"original_process_exit_status=(still_running|-?[0-9]{1,3}) "
                r"fixture_phase=(command_watchdog|pipe_drain) "
                r"recovery_disposition=journal_not_assessed "
                r"first_cause=(fixture_watchdog_expired|"
                r"package_exit_before_pipe_drain)$", traceback)
            if timeout:
                (codec, operation, elapsed, budget, budget_reason, disposition,
                 original_status, fixture_phase, first_cause) = timeout.groups()
                # Distinguish an active shell from an exited shell whose child
                # still owns an output pipe; never replace the first failure.
                if ((fixture_phase == "command_watchdog" and
                        original_status == "still_running" and
                        first_cause == "fixture_watchdog_expired") or
                        (fixture_phase == "pipe_drain" and
                         original_status != "still_running" and
                         first_cause == "package_exit_before_pipe_drain")):
                    details.append(
                        f"Package fixture watchdog: action={operation} "
                        f"elapsed={elapsed}s budget={budget}s codec={codec} "
                        f"budget_reason={budget_reason} "
                        f"process_disposition={disposition} "
                        f"phase={fixture_phase} first_cause={first_cause} "
                        f"original_status={original_status} "
                        "recovery=journal_not_assessed")

    return details



def first_nullblk_fixture_failure_details(output):
    """Report only a source-owned null_blk fixture case and safe cause."""
    markers = list(re.finditer(r"(?m)^FAIL: rootless phase=", output))
    if not markers:
        return []
    last_marker = markers[-1]
    final_line = output[last_marker.start():].splitlines()[0]
    failure = re.fullmatch(
        r"FAIL: rootless phase=nullblk-identity-test[.]sh "
        r"subtest=unavailable test=unavailable "
        r"exit=([1-9][0-9]{0,2}) reason=nonzero_exit "
        r"phase_s=[0-9]+ stage_s=[0-9]+ "
        r"line=(?:[0-9]+|unavailable) "
        r"log=(?:unavailable|build/tests/rootless-failure[.]"
        r"[A-Za-z0-9]{8}/diagnostic[.]log)",
        final_line)
    if failure is None:
        return []
    fixture_output = output[max(0, last_marker.start() - 8192):
                            last_marker.start()]
    candidates = list(re.finditer(
        r"(?m)^FAIL: rootless nullblk fixture "
        r"case=([a-z][a-z0-9_-]{0,63}) "
        r"line=([1-9][0-9]{0,6}|unavailable) "
        r"reason=(fixture_assertion|command_exit) "
        r"status=([1-9][0-9]{0,2})$",
        fixture_output))
    if not candidates:
        return []
    case_name, line, cause, status = candidates[-1].groups()
    if status != failure.group(1):
        return []
    # Only actual source-defined cases can reach the console. This read
    # happens after a failure, never on the normal passing path.
    try:
        source = (ROOT / "tests/runtime/native/nullblk-identity-test.sh"
                  ).read_text(encoding="utf-8")
    except OSError:
        return []
    allowed_cases = set(re.findall(
        r"(?m)^run_case ([a-z][a-z0-9_-]{0,63}) ", source))
    allowed_cases.update(("setup", "native_creator_source_proof"))
    if case_name not in allowed_cases:
        return []
    details = [f"First failing null_blk fixture: {case_name}"]
    if line != "unavailable":
        details.append(f"Location: nullblk-identity-test.sh:{line}")
    details.append(f"Cause: {cause} (child_exit={status})")
    if case_name == "native_creator_source_proof":
        proof = re.search(
            r"(?m)^FAIL: phase=([a-z_]{1,64}) "
            r"expected_proof=(pinned_creator_config_directory_and_canonical_attributes|"
            r"source_execution_without_host_mutations) "
            r"observed_proof=([a-z_]{1,64}) "
            r"original_errno=(unavailable|[0-9]{1,4}) "
            r"original_exit=(unavailable|[0-9]{1,3}) "
            r"ownership=retained$",
            fixture_output)
        if proof:
            phase, expected, observed, error_number, original_exit = proof.groups()
            # These two classifications must appear as literal source strings
            # in the private fixture's own Python negative controls.
            if ((f'"{phase}"' in source and f'"{observed}"' in source) or
                    (phase == "isolated_source_control" and
                     observed == "fixture_error")):
                details.append(
                    f"Native configfs proof: phase={phase} "
                    f"observed={observed} original_exit={original_exit} "
                    "ownership=retained")
    return details



def _first_native_make_failure_details(output, target_name, source_directory):
    """Explain an authenticated native Make target failure, without child text."""
    allowed_targets = {
        "test-lower-io": "io",
        "test-userspace": "userspace",
    }
    if allowed_targets.get(target_name) != source_directory:
        return []
    rootless_markers = list(re.finditer(r"(?m)^FAIL: rootless phase=", output))
    if not rootless_markers:
        return []
    terminal_marker = rootless_markers[-1]
    terminal_line = output[terminal_marker.start():].splitlines()[0]
    if not re.fullmatch(
            r"FAIL: rootless phase=Makefile native and metadata "
            r"subtest=" + re.escape(target_name) + r" test=unavailable "
            r"exit=2 reason=nonzero_exit "
            r"phase_s=[0-9]+ stage_s=[0-9]+ "
            r"line=(?:[0-9]+|unavailable) "
            r"log=(?:unavailable|build/tests/rootless-failure[.]"
            r"[A-Za-z0-9]{8}/diagnostic[.]log)",
            terminal_line):
        return []
    # Nested Make output is synchronized by target. Use a bounded window
    # before the terminal status, not an unrelated earlier negative fixture.
    native_output = output[max(0, terminal_marker.start() - 32768):
                           terminal_marker.start()]
    native_failures = list(re.finditer(
        r"(?m)^FAIL: native " + re.escape(target_name) +
        r" binary=([a-z][a-z0-9-]{1,63}) exit=([1-9][0-9]{0,2})$",
        native_output))
    if not native_failures:
        return []
    executable, native_exit = native_failures[-1].groups()
    try:
        makefile = (ROOT / "tests/suites/Makefile").read_text(encoding="utf-8")
    except OSError:
        return []
    target = re.search(
        r"(?m)^" + re.escape(target_name) + r": (.+)$", makefile)
    if target is None:
        return []
    # The binary must be a literal prerequisite of this target, and the
    # nested Make failure must have the same original exit status.
    dependencies = target.group(1).split()
    if f"$(OUT)/{executable}" not in dependencies:
        return []
    make_error = re.search(
        r"(?m)^make(?:\[[0-9]+\])?: \*\*\* "
        r"\[Makefile:[0-9]+: " + re.escape(target_name) + r"\] Error "
        + re.escape(native_exit) + r"$",
        native_output)
    if make_error is None:
        return []
    details = [
        f"First failing native test: {executable} (exit={native_exit})"]
    source = (ROOT / "tests/runtime/native" / source_directory /
              (executable + ".c"))
    # Only display a source-controlled .c basename and source line.
    try:
        source_line_count = len(source.read_text(encoding="utf-8").splitlines())
    except OSError:
        return details
    source_failures = list(re.finditer(
        r"(?m)^(?:FAIL: |[^\r\n]{1,350}[/\\])?"
        + re.escape(executable)
        + r"[.]c:([1-9][0-9]{0,5})(?: failed |: | expression=)",
        native_output[:native_failures[-1].start()]))
    if source_failures:
        line_number = int(source_failures[-1].group(1))
        if line_number <= source_line_count:
            details.append(
                f"Native assertion location: {executable}.c:{line_number}")
    return details


def first_native_lower_io_failure_details(output):
    return _first_native_make_failure_details(output, "test-lower-io", "io")


def first_native_userspace_failure_details(output):
    return _first_native_make_failure_details(
        output, "test-userspace", "userspace")

def first_compiler_failure_location(output):
    """Locate a native compiler error without printing host paths or source."""
    match = re.search(
        r"(?m)^(?:[^\r\n]*[/\\])?([A-Za-z0-9._-]{1,100}"
        r"\.(?:c|cc|cpp|h|py)):(\d{1,7})(?::(\d{1,5}))?: "
        r"(?:fatal )?error:", output)
    if match:
        location = f"{match.group(1)}:{match.group(2)}"
        if match.group(3):
            location += ":" + match.group(3)
        return ["Compiler location: " + location]
    return []


def parse_rootless_timing(output):
    """Return optional wall-time attribution, never a qualification gate."""
    matches = re.findall(
        r"(?m)^ROOTLESS_TIMING native_make_s=(0|[1-9][0-9]{0,7}) "
        r"remaining_contracts_s=(0|[1-9][0-9]{0,7})$", output)
    if len(matches) != 1:
        return None
    native_make_seconds, contracts_seconds = map(int, matches[0])
    return {"native_make_s": native_make_seconds,
            "remaining_contracts_s": contracts_seconds}


def rootless_phase_names():
    """Names declared by the rootless harness, not from child test output."""
    try:
        source = (ROOT / "tests/tools/test-rootless.sh").read_text(
            encoding="utf-8")
    except (OSError, UnicodeError):
        return frozenset()
    return frozenset(re.findall(
        r"(?m)^rootless_phase='([^'\r\n]{1,128})'$", source))


def rootless_phase_name_allowed(name, allowed_names):
    """Accept only source-controlled suite names and bounded syntax labels."""
    return name in allowed_names or (
        name.startswith("bash syntax ") and
        re.fullmatch(
            r"(?:[A-Za-z0-9_-]{1,64}\.sh|swapz-primary-boot-verify)",
            name[12:]) is not None)


ROOTLESS_PROGRESS_PATTERN = re.compile(
    r"ROOTLESS_PHASE_PROGRESS state=(START|PASS|REUSED) "
    r"index=(0|[1-9][0-9]{0,2}) "
    r"elapsed_s=(0|[1-9][0-9]{0,7}) "
    r"label=([A-Za-z0-9_./ :+-]{1,128})")
# Ordinary progress is observational. Only a matching per-invocation marker
# from the rootless shell is allowed to create a persistent PASS checkpoint.
ROOTLESS_CHECKPOINT_PASS_PATTERN = re.compile(
    r"ROOTLESS_CHECKPOINT_PASS token=([0-9a-f]{32}) "
    r"index=(0|[1-9][0-9]{0,2}) "
    r"label=([A-Za-z0-9_./ :+-]{1,128})")


def rootless_phase_progress(line, allowed_names):
    """Validate an observational start/completion event before displaying."""
    match = ROOTLESS_PROGRESS_PATTERN.fullmatch(line.rstrip("\n"))
    if match is None or not rootless_phase_name_allowed(
            match.group(4), allowed_names):
        return None
    return match.group(1), int(match.group(2)), int(match.group(3)), match.group(4)


ROOTLESS_SUITE_DISPLAY_NAMES = {
    "rootless initialization": "Rootless initialization",
    "tests/Makefile native and metadata": "Native build and metadata",
    "tests/runtime/native/source-contract-test.py": "Source code and safety checks",
    "tests/runtime/native/userspace/swapzctl-active-swap-provenance-test.py": "swapzctl swap provenance",
    "tests/runtime/native/tmp-cleanup-test.py": "Temporary-file cleanup",
    "tests/runtime/native/owned-ram-resources-test.py": "Abandoned RAM resource cleanup",
    "tests/runtime/native/resource-admission-test.py": "Resource admission",
    "tests/runtime/native/resource-pressure-cleanup-ownership-test.py": "Pressure cleanup ownership",
    "tests/runtime/native/primary-lifecycle-audit-test.py": "Primary lifecycle audit",
    "tests/runtime/native/primary-lifecycle-nullblk-qualifier-test.py": "Primary null_blk lifecycle",
    "tests/runtime/native/primary-real-swap-test.py": "Real swap contracts",
    "tests/runtime/native/primary-real-swap-parent-ownership-test.py": "Real swap parent ownership",
    "tests/runtime/native/primary-real-swap-oracle-terminal-test.py": "Real swap terminal oracle",
    "tests/runtime/benchmark/metadata-ram-evidence-test.py": "Metadata RAM evidence",
    "tests/runtime/benchmark/io-replay-test.py": "I/O replay",
    "tests/runtime/native/make-interface-test.py": "Make interface",
    "tests/runtime/native/test-report-test.py": "Qualification report",
    "tests/runtime/native/production-readiness-test.py": "Production readiness",
    "tests/runtime/native/rootless-direct-evidence-test.py": "Rootless evidence",
    "tests/runtime/native/rootless-attribution-test.py": "Rootless failure attribution",
    "tests/runtime/native/ci-failure-diagnostics-test.py": "CI failure diagnostics",
    "tests/runtime/native/package-dkms-test.py": "DKMS packaging",
    "tests/runtime/native/systemd/swapz-primary-systemd-test.py": "Primary systemd units",
    "tests/runtime/native/systemd/swapz-primary-generator-transaction-test.py": "Systemd generator transactions",
    "tests/runtime/native/physical-swap-probe-test.py": "Physical swap probe",
    "C syntax: owned nullblk lifecycle seam": "Owned null_blk lifecycle syntax",
    "C syntax: physical lifecycle seam": "Physical lifecycle syntax",
    "C syntax: unqualified physical seam rejection": "Unqualified physical seam rejection",
    "C syntax: mutually exclusive lifecycle seams": "Exclusive lifecycle seam syntax",
    "tests/runtime/benchmark/resource-pressure.py --help": "Resource-pressure CLI",
    "loaded-preflight executable contract": "Loaded preflight executable",
    "source-contract single test runner": "Source contract runner",
    "tests/runtime/native/nullblk-identity-test.sh": "null_blk identity",
    "tests/runtime/native/quiet-lower-io-test.sh": "Quiet lower I/O",
    "tests/runtime/native/swap-inventory-test.sh": "Swap inventory",
    "x86_64 native SIMD disassembly contracts": "x86-64 SIMD disassembly",
    "static source/interface contract assertions": "Static source/interface assertions",
}
ROOTLESS_NAME_WIDTH = 40


def rootless_suite_display_name(label):
    """Short display labels; original paths remain in authenticated markers."""
    known = ROOTLESS_SUITE_DISPLAY_NAMES.get(label)
    if known is not None:
        return known
    if label.startswith("bash syntax "):
        name = "Bash syntax: " + label[12:]
    else:
        name = (label.rsplit("/", 1)[-1].removesuffix(".py")
                .removesuffix(".sh").removesuffix("-test")
                .replace("-", " ").replace("_", " "))
    return name if len(name) <= ROOTLESS_NAME_WIDTH else name[:37] + "..."


def progress_table_row(index, name, verdict, duration):
    """Share one fixed-width format between rootless and loaded suites."""
    return (f"    {index + 1:>2} | "
            f"{name:<{ROOTLESS_NAME_WIDTH}} | "
            f"{verdict:<10} | {duration:>8}")


def rootless_suite_table_row(index, label, verdict, duration):
    """Keep active and completed rows exactly the same terminal width."""
    return progress_table_row(
        index, rootless_suite_display_name(label), verdict, duration)


def print_progress_table_header():
    """Use identical column alignment for every qualification layer."""
    print(f"    {'ID':>2} | {'Name':<{ROOTLESS_NAME_WIDTH}} | "
          f"{'Verdict':<10} | {'Time':>8}", flush=True)
    print(f"    {'-' * 2}-+-{'-' * ROOTLESS_NAME_WIDTH}-+-"
          f"{'-' * 10}-+-{'-' * 8}", flush=True)


def disable_terminal_focus_reporting():
    """Prevent xterm focus notifications from being echoed into result rows."""
    # Focus mode 1004 sends ESC [ I / ESC [ O to the terminal input side.
    # With canonical-mode input echo, these can appear as ^[[I / ^[[O in a
    # long-running qualification table. Disable only on interactive terminals;
    # do not enable it again after reporting because the previous state is
    # unknown and doing so would reintroduce stray input during the shell.
    if sys.stdin.isatty() and sys.stdout.isatty():
        sys.stdout.write("\x1b[?1004l")
        sys.stdout.flush()


class QualificationProgressTable:
    """Single stream of source-controlled results with globally unique IDs."""

    def __init__(self):
        disable_terminal_focus_reporting()
        self.next_index = 0
        print("  Unified qualification results (tests and benchmark phases):",
              flush=True)
        print(f"    {'ID':>2} | {'Suite':<8} | "
              f"{'Name':<{ROOTLESS_NAME_WIDTH}} | "
              f"{'Verdict':<10} | {'Time':>8}", flush=True)
        print(f"    {'-' * 2}-+-{'-' * 8}-+-"
              f"{'-' * ROOTLESS_NAME_WIDTH}-+-{'-' * 10}-+-"
              f"{'-' * 8}", flush=True)

    def row(self, suite, name, verdict, duration):
        return (f"    {self.next_index + 1:>2} | {suite:<8} | "
                f"{name:<{ROOTLESS_NAME_WIDTH}} | "
                f"{verdict:<10} | {duration:>8}")

    def running(self, suite, name):
        if sys.stdout.isatty():
            sys.stdout.write("\r" + self.row(suite, name, "RUNNING", "-"))
            sys.stdout.flush()

    def complete(self, suite, name, verdict, duration, *, overwrite=False):
        sys.stdout.write(("\r" if overwrite else "") +
                         self.row(suite, name, verdict, duration) + "\n")
        sys.stdout.flush()
        self.next_index += 1


def print_stage_results(configured_stages, completed_stages, progress_table=None):
    """Show all five stages, including explicit NOT RUN rows after failure."""
    if progress_table is None:
        print("  Qualification stage results:", flush=True)
        print_progress_table_header()
    for index, (name, _) in enumerate(configured_stages):
        record = (completed_stages[index]
                  if index < len(completed_stages) else None)
        if record is None:
            verdict, duration = "NOT RUN", "-"
        else:
            verdict = record.get("status", "INCOMPLETE")
            duration = f"{record['elapsed_s']:.2f}s"
        if progress_table is None:
            print(progress_table_row(index, name, verdict, duration),
                  flush=True)
        else:
            progress_table.complete("Stage", name, verdict, duration)


def owned_pair_phase_time_summary(benchmarks):
    """Aggregate only source-validated complete pair timing records.

    Results are observational and contain no names, host paths, device
    identities or per-session evidence. Partial pairs are never invented.
    """
    if not isinstance(benchmarks, dict):
        return None
    coverage = benchmarks.get("owned_pair_timing_coverage")
    pairs = benchmarks.get("owned_pair_phase_timings")
    if (not isinstance(coverage, dict) or
            coverage.get("status") != "COLLECTED" or
            not isinstance(pairs, list) or not 0 < len(pairs) <= 160 or
            type(coverage.get("complete_pairs")) is not int or
            coverage["complete_pairs"] != len(pairs)):
        return None
    phases = ("setup", "fixture", "replay", "verification", "teardown")
    elapsed_by_phase = {phase: [] for phase in phases}
    for index, pair in enumerate(pairs):
        if (not isinstance(pair, dict) or
                type(pair.get("pair_index")) is not int or
                pair["pair_index"] != index):
            return None
        records = pair.get("phase_elapsed_ms")
        if not isinstance(records, list) or len(records) != len(phases):
            return None
        for phase, record in zip(phases, records):
            if (not isinstance(record, dict) or
                    record.get("phase") != phase or
                    type(record.get("elapsed_ms")) is not int or
                    not 0 <= record["elapsed_ms"] <= 99_999_999):
                return None
            elapsed_by_phase[phase].append(record["elapsed_ms"])
    summary = []
    for phase in phases:
        ordered = sorted(elapsed_by_phase[phase])
        count = len(ordered)
        summary.append({
            "phase": phase,
            "total_ms": sum(ordered),
            "median_ms": (ordered[(count - 1) // 2] +
                          ordered[count // 2]) / 2,
            "p95_ms": ordered[math.ceil(count * .95) - 1],
        })
    # Largest aggregate cost first; ties retain the source-owned phase order.
    summary.sort(key=lambda record: -record["total_ms"])
    return {"complete_pairs": len(pairs),
            "recorded_total_ms": sum(x["total_ms"] for x in summary),
            "phases": summary}


def print_owned_pair_phase_time_summary(benchmarks):
    """Print compact, bounded runtime attribution outside verdict rows."""
    summary = owned_pair_phase_time_summary(benchmarks)
    if summary is None:
        return
    total = summary["recorded_total_ms"]
    print("  Owned RAM benchmark pair timing (observational; "
          f"{summary['complete_pairs']} completed pairs only):", flush=True)
    for record in summary["phases"]:
        fraction = (record["total_ms"] * 100 / total) if total else 0.0
        print(f"    {record['phase']:<12} "
              f"total={record['total_ms'] / 1000:.2f}s "
              f"share={fraction:5.1f}% "
              f"median={record['median_ms'] / 1000:.3f}s "
              f"p95={record['p95_ms'] / 1000:.3f}s",
              flush=True)


def print_rootless_timing_summary(completed_stages):
    """Keep optional timing evidence outside the live qualification table."""
    for stage in completed_stages:
        if stage.get("name") != "Native and rootless contracts":
            continue
        timing = stage.get("substage_elapsed_s")
        if timing is not None:
            print("  Rootless stage timing (observational only): "
                  f"native make={timing['native_make_s']}s; "
                  f"remaining contracts={timing['remaining_contracts_s']}s",
                  flush=True)


def parse_algorithm_pageout_diagnostic(error_output):
    """Accept only one bounded, source-defined physical failure observation.

    The root probe owns live-device observations. Never copy arbitrary stderr
    (which may contain host paths or identifiers) into the public JSON report.
    """
    prefix = "PHYSICAL_ALGORITHM_DEBUG="
    if not isinstance(error_output, str) or len(error_output) > 32768:
        return None
    records = [line[len(prefix):] for line in error_output.splitlines()
               if line.startswith(prefix)]
    if len(records) != 1 or len(records[0]) > 3072:
        return None

    def unique_fields(pairs):
        result = {}
        for name, value in pairs:
            if name in result:
                raise ValueError("duplicate diagnostic field")
            result[name] = value
        return result

    try:
        diagnostic = json.loads(records[0], object_pairs_hook=unique_fields)
    except (ValueError, UnicodeError, TypeError):
        return None
    if not isinstance(diagnostic, dict):
        return None
    if diagnostic.get("schema") == "swapz-algorithm-lifecycle-diagnostic-v1":
        expected_fields = {"schema", "phase", "gate", "reason"}
        if "activation" in diagnostic:
            expected_fields.add("activation")
        if "admission" in diagnostic:
            expected_fields.add("admission")
        if (set(diagnostic) != expected_fields or
                any(type(diagnostic[key]) is not str for key in (
                    "schema", "phase", "gate", "reason")) or
                diagnostic["phase"] not in {
                    "physical_setup", "opened_dm_oracle",
                    "anonymous_swap_activation", "anonymous_swap_oracle",
                    "post_oracle_validation"} or
                diagnostic["gate"] != "physical_execution" or
                (diagnostic["reason"] not in {
                    "mapper_entry_missing", "initial_swap_usage_nonzero",
                    "swap_usage_unavailable"}
                 if diagnostic["phase"] == "anonymous_swap_activation"
                 else diagnostic["reason"] != "phase_refused")):
            return None
        if "admission" in diagnostic:
            admission = diagnostic["admission"]
            checks = {
                "control_build_source_clean", "target_config_read",
                "target_device_preflight", "original_swap_signature",
                "target_device_chain_checked", "module_mapper_inventory_read",
                "swapz_mapper_absent", "mount_inventory_read", "target_not_mounted",
                "root_mount_source_chain_checked", "root_same_physical_disk_as_target",
                "shared_root_parent_exception_required", "swap_inventory_read",
                "target_swap_size_ok", "target_swap_priority_ok"}
            if (diagnostic["phase"] != "physical_setup" or
                    "activation" in diagnostic or not isinstance(admission, dict) or
                    set(admission) != {"check", "observed", "original_exit"} or
                    type(admission["check"]) is not str or
                    admission["check"] not in checks or
                    type(admission["observed"]) is not str or
                    admission["observed"] not in {"missing", "false", "invalid"} or
                    type(admission["original_exit"]) is not int or
                    admission["original_exit"] not in (0, 2)):
                return None
        if "activation" in diagnostic:
            activation = diagnostic["activation"]
            if (diagnostic["phase"] != "anonymous_swap_activation" or
                    not isinstance(activation, dict) or
                    set(activation) != {
                        "mapper_used_kib", "mem_available_mib",
                        "memory_psi_some_avg10_milli_pct"}):
                return None
            for name, upper in (
                    ("mapper_used_kib", (1 << 64) - 1),
                    ("mem_available_mib", (1 << 64) - 1),
                    ("memory_psi_some_avg10_milli_pct", 100000)):
                value = activation[name]
                if value is not None and (
                        type(value) is not int or not 0 <= value <= upper):
                    return None
            used_kib = activation["mapper_used_kib"]
            if ((diagnostic["reason"] == "initial_swap_usage_nonzero" and
                 (used_kib is None or used_kib == 0)) or
                    (diagnostic["reason"] != "initial_swap_usage_nonzero" and
                     used_kib is not None)):
                return None
        return diagnostic
    if diagnostic.get("schema") == "swapz-algorithm-workload-diagnostic-v1":
        fields = {"schema", "phase", "gate", "reason", "original_errno"}
        if "pressure" in diagnostic:
            fields.add("pressure")
        if "release" in diagnostic:
            fields.add("release")
        if "release_lifetime" in diagnostic:
            fields.add("release_lifetime")
        if "oracle" in diagnostic:
            fields.add("oracle")
        if "attribution" in diagnostic:
            fields.add("attribution")
        if set(diagnostic) != fields:
            return None
        if any(not isinstance(diagnostic[key], str) for key in ("phase", "gate", "reason")):
            return None
        reasons = {
            "swapz_read", "lower_read", "kernel_swapin", "swapz_write",
            "lower_write", "kernel_swapout", "swapout_attribution",
            "byte_oracle", "cgroup_oom", "memory_pressure",
            "swap_slot_release", "producer_refused",
            "swap_attribution", "raw_swap_floor", "raw_io", "cgroup_swap_limit",
            "oracle_child_exit", "oracle_timeout", "oracle_transport",
            "oracle_protocol", "oracle_cgroup_ownership"}
        if diagnostic["phase"] == "anonymous_preflight":
            reasons = {"controls_unavailable"}
        elif diagnostic["phase"] != "anonymous_workload":
            return None
        value = diagnostic["original_errno"]
        if (diagnostic["gate"] != "bounded_primary_workload" or
                diagnostic["reason"] not in reasons or
                (value is not None and (type(value) is not int or not 1 <= value <= 4095))):
            return None
        if "attribution" in diagnostic:
            # Preserve only bounded source-produced first-error numbers.
            # These are independent non-atomic observations, not ownership proof.
            attribution = diagnostic["attribution"]
            names = {
                "round_index", "expected_baseline_used_kib",
                "initial_cgroup_swap_bytes", "initial_mapper_used_kib",
                "cgroup_swap_bytes", "mapper_used_kib",
                "mapper_used_delta_kib", "gap_bytes",
                "recheck_samples", "recheck_elapsed_usec"}
            # The original ten-field diagnostic remains valid. Newly
            # source-derived observational classes require an exact, independently
            # validated extension; never accept arbitrary extra data.
            with_class = (isinstance(attribution, dict) and
                          "classification" in attribution)
            maximum = (1 << 64) - 1
            if (diagnostic["reason"] != "swap_attribution" or
                    diagnostic["phase"] != "anonymous_workload" or
                    not isinstance(attribution, dict) or
                    set(attribution) != (names | {"classification"}
                                         if with_class else names) or
                    any(type(attribution[name]) is not int for name in names)):
                return None
            baseline = attribution["expected_baseline_used_kib"]
            initial_charge = attribution["initial_cgroup_swap_bytes"]
            initial_mapper = attribution["initial_mapper_used_kib"]
            charge = attribution["cgroup_swap_bytes"]
            mapper = attribution["mapper_used_kib"]
            delta = attribution["mapper_used_delta_kib"]
            gap = attribution["gap_bytes"]
            if (not 1 <= attribution["round_index"] <= 2 or
                    not all(0 <= attribution[name] <= maximum
                            for name in names - {"gap_bytes"}) or
                    not -maximum <= gap <= maximum or
                    not 0 <= attribution["recheck_samples"] <= 256 or
                    not 0 <= attribution["recheck_elapsed_usec"] <= 10_000_000 or
                    initial_mapper < baseline or mapper < baseline or
                    (initial_mapper - baseline) > maximum // 1024 or
                    delta > maximum // 1024 or
                    delta != mapper - baseline or
                    (initial_mapper - baseline) * 1024 == initial_charge or
                    gap != delta * 1024 - charge):
                return None
            if with_class:
                initial_gap = (initial_mapper - baseline) * 1024 - initial_charge
                if (attribution["recheck_samples"] == 0 and
                        (charge != initial_charge or mapper != initial_mapper)):
                    return None
                expected = (
                    "no_recheck_sample" if attribution["recheck_samples"] == 0 else
                    "unconfirmed_matching_pair" if gap == 0 else
                    "sign_changed" if (initial_gap > 0 > gap or
                                       initial_gap < 0 < gap) else
                    "mapper_excess" if gap > 0 else "cgroup_excess")
                if attribution["classification"] != expected:
                    return None
        if "release" in diagnostic:
            release = diagnostic["release"]
            release_fields = {
                "expected_baseline_used_kib", "cgroup_swap_bytes",
                "mapper_used_kib", "mapper_used_delta_kib"}
            if (diagnostic["reason"] != "swap_slot_release" or
                    diagnostic["phase"] != "anonymous_workload" or
                    not isinstance(release, dict) or
                    set(release) != release_fields or
                    any(type(release[key]) is not int or
                        not 0 <= release[key] <= (1 << 64) - 1
                        for key in release_fields)):
                return None
            baseline = release["expected_baseline_used_kib"]
            delta = release["mapper_used_delta_kib"]
            if (release["mapper_used_kib"] < baseline or
                    delta != release["mapper_used_kib"] - baseline or
                    (release["cgroup_swap_bytes"] == 0 and delta == 0)):
                return None
        if "release_lifetime" in diagnostic:
            lifetime = diagnostic["release_lifetime"]
            expected_fields = {
                "classification", "expected_baseline_used_kib", "round_index",
                "owned_workers", "previous", "last"}
            if (diagnostic["reason"] != "swap_slot_release" or
                    diagnostic["phase"] != "anonymous_workload" or
                    not isinstance(lifetime, dict) or
                    set(lifetime) != expected_fields):
                return None
            baseline = lifetime["expected_baseline_used_kib"]
            round_index = lifetime["round_index"]
            workers = lifetime["owned_workers"]
            if (type(baseline) is not int or not 0 <= baseline <= (1 << 64) - 1 or
                    (round_index is not None and
                     (type(round_index) is not int or not 1 <= round_index <= 2)) or
                    (workers is not None and (type(workers) is not int or workers != 0)) or
                    (round_index is None) != (workers is None)):
                return None
            previous = lifetime["previous"]
            last = lifetime["last"]
            def valid_sample(sample):
                return (isinstance(sample, dict) and
                        set(sample) == {"elapsed_usec", "cgroup_swap_bytes",
                                        "mapper_used_kib"} and
                        all(type(sample[key]) is int and 0 <= sample[key] <= (
                            30_000_000 if key == "elapsed_usec" else (1 << 64) - 1)
                            for key in sample) and
                        sample["mapper_used_kib"] >= baseline)
            if ((previous is not None and not valid_sample(previous)) or
                    (last is not None and not valid_sample(last)) or
                    (previous is not None and (last is None or
                     previous["elapsed_usec"] >= last["elapsed_usec"]))):
                return None
            if last is None:
                if (lifetime["classification"] != "last_sample_missing" or
                        "release" in diagnostic):
                    return None
            else:
                charge = last["cgroup_swap_bytes"]
                delta = last["mapper_used_kib"] - baseline
                if charge == 0 and delta == 0:
                    return None
                flipped = previous is not None and (
                    ((previous["cgroup_swap_bytes"] > 0 and
                      previous["mapper_used_kib"] == baseline) and
                     (charge == 0 and delta > 0)) or
                    ((previous["cgroup_swap_bytes"] == 0 and
                      previous["mapper_used_kib"] > baseline) and
                     (charge > 0 and delta == 0)))
                expected = ("non_atomic_inconsistent" if flipped else
                            "both_positive" if charge > 0 and delta > 0 and
                            charge == delta * 1024 else
                            "non_atomic_inconsistent" if charge > 0 and delta > 0 else
                            "cgroup_positive_only" if charge > 0 else
                            "mapper_positive_only")
                released = diagnostic.get("release")
                if (lifetime["classification"] != expected or
                        not isinstance(released, dict) or
                        released["expected_baseline_used_kib"] != baseline or
                        released["cgroup_swap_bytes"] != charge or
                        released["mapper_used_kib"] != last["mapper_used_kib"] or
                        released["mapper_used_delta_kib"] != delta):
                    return None
        if (diagnostic["reason"] in {"oracle_child_exit", "oracle_timeout"}
                and "oracle" not in diagnostic):
            return None
        if "oracle" in diagnostic:
            oracle = diagnostic["oracle"]
            if (diagnostic["phase"] != "anonymous_workload" or
                    diagnostic["reason"] not in {
                        "oracle_child_exit", "oracle_timeout",
                        "oracle_transport", "oracle_protocol"} or
                    not isinstance(oracle, dict) or
                    set(oracle) != {"expected_event", "child_exit"} or
                    type(oracle["expected_event"]) is not str or
                    oracle["expected_event"] not in {
                        "WAITING", "FILLED", "VERIFIED", "TERMINAL"}):
                return None
            exit_status = oracle["child_exit"]
            if (exit_status is not None and
                    (type(exit_status) is not int or
                     not -255 <= exit_status <= 255)):
                return None
            if ((diagnostic["reason"] == "oracle_child_exit" and
                     exit_status is None) or
                    (diagnostic["reason"] == "oracle_timeout" and
                     exit_status is not None)):
                return None
        if "pressure" in diagnostic:
            pressure = diagnostic["pressure"]
            pressure_fields = {
                "window_usec", "stalled_usec", "limit_usec", "mem_available_mib",
                "cgroup_memory_bytes", "cgroup_swap_bytes", "workload_phase",
                "swapz_logical_write_total", "swapz_physical_write_total",
                "swapz_logical_read_total", "swapz_physical_read_total",
                "swapz_write_submitted_total", "swapz_upper_write_completed_ok",
                "swapz_failed", "swapz_error",
                "lower_read_sectors_total", "lower_write_sectors_total"}
            stall_fields = {"cgroup_io_some_usec", "cgroup_io_full_usec",
                            "cgroup_memory_max_events"}
            timing_fields = {"swapz_lower_write_wall_ns", "swapz_ordered_worker_wall_ns",
                             "swapz_prep_wait_wall_ns", "swapz_commit_nonio_wall_ns",
                             "swapz_lower_write_service_ewma_ns"}
            liveness_fields = {
                "swapz_lower_write_inflight", "swapz_lower_write_age_ms",
                "swapz_ordered_worker_running", "swapz_ordered_worker_queued",
                "swapz_ordered_queue_pending", "backing_inflight_requests"}
            progress_fields = {
                "progress_window_usec", "cgroup_io_some_delta_usec",
                "cgroup_io_full_delta_usec", "cgroup_cpu_some_delta_usec",
                "swapz_physical_write_delta", "swapz_write_submitted_delta",
                "swapz_write_completed_delta", "swapz_worker_wall_delta_ns",
                "swapz_lower_write_wall_delta_ns",
                "swapz_commit_nonio_wall_delta_ns",
                "swapz_prep_wait_wall_delta_ns",
                "lower_write_sectors_delta", "lower_write_requests_delta",
                "workload_elapsed_usec", "phase_elapsed_usec", "round_index"}
            if isinstance(pressure, dict):
                optional_fields = set(pressure) - pressure_fields
                if progress_fields <= optional_fields:
                    pressure_fields |= progress_fields
                    optional_fields -= progress_fields
                if timing_fields <= optional_fields:
                    pressure_fields |= timing_fields
                    optional_fields -= timing_fields
                if stall_fields <= optional_fields:
                    pressure_fields |= stall_fields
                    optional_fields -= stall_fields
                if liveness_fields <= optional_fields:
                    pressure_fields |= liveness_fields
                    optional_fields -= liveness_fields
            if (diagnostic["reason"] != "memory_pressure" or
                    diagnostic["phase"] != "anonymous_workload" or
                    not isinstance(pressure, dict) or set(pressure) != pressure_fields or
                    pressure["workload_phase"] not in ("waiting", "fill", "verify", "release", "final")):
                return None
            for key in pressure_fields - {"workload_phase"}:
                value = pressure[key]
                lower, upper = (-4095, 4095) if key == "swapz_error" else (0, (1 << 64) - 1)
                if value is not None and (type(value) is not int or not lower <= value <= upper):
                    return None
            if (any(pressure[key] is None for key in
                    ("window_usec", "stalled_usec", "limit_usec")) or
                    pressure["window_usec"] <= 0 or
                    pressure["stalled_usec"] <= pressure["limit_usec"]):
                return None
        return diagnostic
    readback = diagnostic.get("phase") == "anonymous_pagein"
    fields = {
            "schema", "phase", "gate", "mapper_used_kib",
            "lower_write_bytes", "zswap_enabled", "host_global_vmstat_delta"}
    if readback:
        fields.add("lower_read_bytes")
    if set(diagnostic) != fields:
        return None
    if (diagnostic["schema"] != "swapz-algorithm-pageout-diagnostic-v1"
            or diagnostic["phase"] not in ("anonymous_pageout", "anonymous_pagein")
            or diagnostic["zswap_enabled"] not in ("YES", "NO", "UNKNOWN")):
        return None
    for name in (("mapper_used_kib", "lower_write_bytes", "lower_read_bytes")
                 if readback else ("mapper_used_kib", "lower_write_bytes")):
        value = diagnostic[name]
        if type(value) is not int or not 0 <= value <= (1 << 64) - 1:
            return None
    if readback:
        expected_gate = ("lower_read" if diagnostic["mapper_used_kib"] > 0 and
                         diagnostic["lower_write_bytes"] > 0 and
                         diagnostic["lower_read_bytes"] == 0 else None)
    else:
        expected_gate = ("mapper_usage" if diagnostic["mapper_used_kib"] == 0
                         else "lower_write"
                         if diagnostic["lower_write_bytes"] == 0 else None)
    if diagnostic["gate"] != expected_gate or expected_gate is None:
        return None
    counters = diagnostic["host_global_vmstat_delta"]
    if not isinstance(counters, dict) or set(counters) != {
            "pswpout", "pswpin", "zswpout", "zswpwb"}:
        return None
    if any(value is not None and (
            type(value) is not int or not 0 <= value <= (1 << 64) - 1)
            for value in counters.values()):
        return None
    return diagnostic


def print_algorithm_lifecycle_failure_diagnostic(diagnostic):
    """Show a validated phase without printing privileged stderr."""
    print("  Physical first failure: "
          f"phase={diagnostic['phase']} gate={diagnostic['gate']} "
          f"reason={diagnostic['reason']}", flush=True)
    admission = diagnostic.get("admission")
    if admission is not None:
        print("        Shared-root admission: "
              f"failed_check={admission['check']} expected=true "
              f"observed={admission['observed']} "
              f"original_exit={admission['original_exit']} mutation=not_started "
              "safe_next_action=inspect_primary_plan_read_only", flush=True)
    activation = diagnostic.get("activation")
    if activation is not None:
        def observed(name):
            value = activation[name]
            return "unavailable" if value is None else str(value)
        print("        Activation snapshot (read-only; no workload attribution): "
              + " ".join(
                  f"{name}={observed(name)}" for name in (
                      "mapper_used_kib", "mem_available_mib",
                      "memory_psi_some_avg10_milli_pct")), flush=True)
    print("        Next: compare with the automatic recovery evidence above; "
          "investigate first cause before another physical trial", flush=True)


def print_algorithm_workload_diagnostic(diagnostic):
    original_errno = diagnostic["original_errno"]
    print("  Physical first refusal: "
          f"phase={diagnostic['phase']} check={diagnostic['gate']} "
          f"reason={diagnostic['reason']} "
          f"original_errno={original_errno if original_errno is not None else 'unavailable'}",
          flush=True)
    release = diagnostic.get("release")
    if release is not None:
        print("        Slot-release timeout (last independent kernel samples; "
              "not an atomic snapshot): "
              f"baseline_mapper_used_kib={release['expected_baseline_used_kib']} "
              f"cgroup_swap_bytes={release['cgroup_swap_bytes']} "
              f"mapper_used_kib={release['mapper_used_kib']} "
              f"mapper_used_delta_kib={release['mapper_used_delta_kib']}",
              flush=True)
        print("        Next: distinguish a remaining cgroup charge from mapper-only "
              "slot usage; neither permits accepting partial release", flush=True)
    attribution = diagnostic.get("attribution")
    if attribution is not None:
        print("        Swap attribution first failure (sequential kernel samples; "
              "not atomic or ownership proof): "
              f"round={attribution['round_index']} "
              f"baseline_mapper_kib={attribution['expected_baseline_used_kib']} "
              f"initial_cgroup_bytes={attribution['initial_cgroup_swap_bytes']} "
              f"initial_mapper_kib={attribution['initial_mapper_used_kib']} "
              f"current_cgroup_bytes={attribution['cgroup_swap_bytes']} "
              f"current_mapper_kib={attribution['mapper_used_kib']} "
              f"mapper_delta_kib={attribution['mapper_used_delta_kib']} "
              f"signed_gap_bytes={attribution['gap_bytes']} "
              f"recheck_samples={attribution['recheck_samples']} "
              f"recheck_elapsed_usec={attribution['recheck_elapsed_usec']}"
              + (f" observational_class={attribution['classification']}"
                 if "classification" in attribution else ""),
              flush=True)
        print("        Next: inspect the original private first-error log and "
              "verified recovery; no nonzero gap grants physical PASS",
              flush=True)
    lifetime = diagnostic.get("release_lifetime")
    if lifetime is not None:
        previous = lifetime["previous"]
        last = lifetime["last"]
        print("        Slot lifetime (independent sequential samples; "
              "not atomic proof): "
              f"class={lifetime['classification']} "
              f"round={lifetime['round_index'] if lifetime['round_index'] is not None else 'unavailable'} "
              f"owned_workers={lifetime['owned_workers'] if lifetime['owned_workers'] is not None else 'unavailable'}",
              flush=True)
        for label, sample in (("previous", previous), ("last", last)):
            if sample is None:
                print(f"        {label}_sample=unavailable", flush=True)
            else:
                print(f"        {label}_sample_elapsed_usec={sample['elapsed_usec']} "
                      f"{label}_cgroup_swap_bytes={sample['cgroup_swap_bytes']} "
                      f"{label}_mapper_used_kib={sample['mapper_used_kib']}",
                      flush=True)
        next_actions = {
            "cgroup_positive_only":
                "inspect retained dedicated-cgroup charge and verified worker exit",
            "mapper_positive_only":
                "inspect owned mapper slot lifetime and independent swap inventory",
            "both_positive":
                "inspect both cgroup charge and mapper slot lifetime after recovery",
            "non_atomic_inconsistent":
                "compare independently sampled counters; do not infer ownership",
            "last_sample_missing":
                "inspect first guard/error and retained private evidence",
        }
        print("        Next: " + next_actions[lifetime["classification"]] +
              "; verify recovery before any separately authorized trial",
              flush=True)
    oracle = diagnostic.get("oracle")
    if oracle is not None:
        child_exit = oracle["child_exit"]
        print("        Oracle terminal (no verified byte evidence): "
              f"expected_event={oracle['expected_event']} "
              f"child_exit={child_exit if child_exit is not None else 'unavailable'} "
              "evidence_complete=false", flush=True)
    if diagnostic["reason"] in {
            "oracle_child_exit", "oracle_timeout", "oracle_transport",
            "oracle_protocol", "oracle_cgroup_ownership"}:
        print("        Next: inspect the automatically retained private workload "
              "log and verified recovery before considering another trial; "
              "no cgroup/byte-identity gate was waived", flush=True)
    elif diagnostic["reason"] == "producer_refused":
        print("        Next: first producer cause UNKNOWN; review the retained "
              "private workload evidence and verified recovery. Do not infer "
              "a kernel, codec or device fault or rerun the physical trial",
              flush=True)
    pressure = diagnostic.get("pressure")
    if pressure is not None:
        def observed(key):
            value = pressure[key]
            return "unavailable" if value is None else str(value)
        print("        Pressure stop (dedicated-cgroup PSI FULL stall-time; "
              "NOT host RAM utilization): " + " ".join(
            f"{key}={observed(key)}" for key in (
                "workload_phase", "window_usec", "stalled_usec", "limit_usec",
                "mem_available_mib", "cgroup_memory_bytes", "cgroup_swap_bytes")), flush=True)
        if "cgroup_io_some_usec" in pressure:
            print("        Cgroup stall context (fresh-cgroup totals, not window deltas): "
                  + " ".join(f"{key}={observed(key)}" for key in (
                      "cgroup_io_some_usec", "cgroup_io_full_usec",
                      "cgroup_memory_max_events")), flush=True)
        if "swapz_lower_write_wall_ns" in pressure:
            print("        Target timing (cumulative/overlapping ns; service is EWMA): "
                  + " ".join(f"{key}={observed(key)}" for key in (
                      "swapz_lower_write_wall_ns", "swapz_ordered_worker_wall_ns",
                      "swapz_prep_wait_wall_ns", "swapz_commit_nonio_wall_ns",
                      "swapz_lower_write_service_ewma_ns")), flush=True)
        if "swapz_lower_write_inflight" in pressure:
            print("        Live lower I/O (instantaneous; worker running != CPU runnable): "
                  + " ".join(f"{key}={observed(key)}" for key in (
                      "swapz_lower_write_inflight", "swapz_lower_write_age_ms",
                      "swapz_ordered_worker_running", "swapz_ordered_worker_queued",
                      "swapz_ordered_queue_pending", "backing_inflight_requests")),
                  flush=True)
        if "progress_window_usec" in pressure:
            print("        Progress sampling (best-effort window deltas; ns/us as labeled): "
                  + " ".join(f"{key}={observed(key)}" for key in (
                      "progress_window_usec", "round_index",
                      "workload_elapsed_usec", "phase_elapsed_usec",
                      "cgroup_io_some_delta_usec", "cgroup_io_full_delta_usec",
                      "cgroup_cpu_some_delta_usec",
                      "swapz_physical_write_delta",
                      "swapz_write_submitted_delta", "swapz_write_completed_delta",
                      "swapz_worker_wall_delta_ns",
                      "swapz_lower_write_wall_delta_ns",
                      "swapz_commit_nonio_wall_delta_ns",
                      "swapz_prep_wait_wall_delta_ns",
                      "lower_write_sectors_delta", "lower_write_requests_delta")),
                  flush=True)
        print("        I/O snapshots (totals, not attributed deltas): " + " ".join(
            f"{key}={observed(key)}" for key in (
                "swapz_logical_write_total", "swapz_physical_write_total",
                "swapz_logical_read_total", "swapz_physical_read_total",
                "swapz_write_submitted_total", "swapz_upper_write_completed_ok",
                "swapz_failed", "swapz_error",
                "lower_read_sectors_total", "lower_write_sectors_total")), flush=True)
    print("        Next: inspect retained private workload evidence after "
          "normal owned recovery; do not weaken swap I/O proof", flush=True)


def parse_algorithm_source_admission_diagnostic(error_output):
    """Promote one finite source-owned refusal without host identities.

    The unprivileged selector and privileged probe emit distinct, enumerated
    markers. Arbitrary child stderr and unrecognized reasons remain private.
    """
    prefix = "PHYSICAL_ALGORITHM_SOURCE_ADMISSION="
    if not isinstance(error_output, str) or len(error_output) > 32768:
        return None
    matches = [line[len(prefix):] for line in error_output.splitlines()
               if line.startswith(prefix)]
    if len(matches) != 1 or len(matches[0]) > 127:
        return None
    reason = matches[0]
    if reason == "privileged_canonical_source_advanced":
        return {
            "schema": "swapz-algorithm-source-admission-v1",
            "phase": "before_device_mutation",
            "reason": "canonical_source_advanced",
        }
    canonical_reasons = {
        "canonical_source_advanced", "canonical_source_raced",
        "canonical_source_verification_unavailable",
        "local_checkout_not_main", "local_tracking_main_mismatch",
    }
    dirty_kinds = {
        "tracked_source", "generated_report", "untracked", "unclassified",
        "tracked_source_generated_report", "tracked_source_untracked",
        "generated_report_untracked",
        "tracked_source_generated_report_untracked",
    }
    if (reason not in canonical_reasons and
            not (reason.startswith("local_checkout_changed_kind_") and
                 reason[len("local_checkout_changed_kind_"):] in dirty_kinds)):
        return None
    return {
        "schema": "swapz-algorithm-source-admission-v1",
        "phase": "before_consent",
        "reason": reason,
    }


def print_physical_trial_result(verdict, duration, progress_table=None):
    """Display the optional physical trial without changing its admission."""
    if progress_table is None:
        print("  Optional physical algorithm trial:", flush=True)
        print_progress_table_header()
        print(progress_table_row(
            0, "Authorized physical swap trial (dev)", verdict, duration),
            flush=True)
    else:
        progress_table.complete(
            "Physical", "Authorized physical swap trial (dev)",
            verdict, duration)


LOADED_MAPPER_INVENTORY_SOURCE_PATTERN = re.compile(
    r"LOADED_MAPPER_INVENTORY_SOURCE=(dmsetup|record_parser) "
    r"status=([1-9][0-9]{0,2})")


def parse_loaded_mapper_inventory_failure(output):
    """Classify only a source-controlled read-only preflight refusal."""
    matches = [line for line in output.splitlines()
               if line.startswith("LOADED_MAPPER_INVENTORY_SOURCE=")]
    if len(matches) != 1:
        return None
    match = LOADED_MAPPER_INVENTORY_SOURCE_PATTERN.fullmatch(matches[0])
    if match is None or int(match.group(2)) > 255:
        return None
    return {"source": match.group(1), "exit_code": int(match.group(2))}


OWNED_PAIR_PHASE_PATTERN = re.compile(
    r"OWNED_PAIR_PHASE_TIMING phase=(setup|fixture|replay|verification|teardown) "
    r"elapsed_ms=(0|[1-9][0-9]{0,7})")


def parse_owned_pair_phase_timings(output):
    """Capture complete in-order pair boundaries without trusting child labels.

    This is optional wall-time evidence, not a benchmark or cleanup gate.
    An interrupted pair retains any earlier completed pairs, not an invented
    zero-duration teardown for the unfinished session.
    """
    lines = [line for line in output.splitlines()
             if line.startswith("OWNED_PAIR_PHASE_TIMING ")]
    if len(lines) > 800:
        return None
    phases = ("setup", "fixture", "replay", "verification", "teardown")
    complete_pairs = []
    current = []
    for line in lines:
        match = OWNED_PAIR_PHASE_PATTERN.fullmatch(line)
        if match is None or match.group(1) != phases[len(current)]:
            return None
        current.append({"phase": match.group(1),
                        "elapsed_ms": int(match.group(2))})
        if len(current) == len(phases):
            complete_pairs.append({
                "pair_index": len(complete_pairs),
                "phase_elapsed_ms": current,
            })
            current = []
    return complete_pairs


PRIMARY_LIFECYCLE_TIMING_PATTERN = re.compile(
    r"PRIMARY_LIFECYCLE_CASE_TIMING index=(0|[1-9][0-9]{0,3}) "
    r"elapsed_ms=(0|[1-9][0-9]{0,9}) "
    r"class=([A-Za-z_][A-Za-z0-9_]{0,127}) "
    r"method=(test_[A-Za-z0-9_]{1,126})")


def primary_lifecycle_source_case_methods():
    """Source-defined methods expected from the full rootless audit."""
    try:
        tree = ast.parse((ROOT / "tests/runtime/native/"
                          "primary-lifecycle-audit-test.py").read_text(
                              encoding="utf-8"))
    except (OSError, SyntaxError, UnicodeError, ValueError):
        return None
    return frozenset(
        (node.name, child.name)
        for node in tree.body if isinstance(node, ast.ClassDef)
        for child in node.body if isinstance(child, ast.FunctionDef)
        and child.name.startswith("test_"))


def parse_primary_lifecycle_case_timings(output):
    """Accept indexed case durations only for source-defined unittest methods.

    The source AST is the allowlist, not the child-provided marker. These
    diagnostics cannot modify PASS/FAIL or expose untrusted test output.
    """
    records = [line for line in output.splitlines()
               if line.startswith("PRIMARY_LIFECYCLE_CASE_TIMING ")]
    if not records or len(records) > 2048:
        return None
    allowlisted = primary_lifecycle_source_case_methods()
    if not allowlisted:
        return None
    timings = []
    seen_methods = set()
    for line in records:
        match = PRIMARY_LIFECYCLE_TIMING_PATTERN.fullmatch(line)
        if match is None:
            return None
        method_identity = (match.group(3), match.group(4))
        if (int(match.group(1)) != len(timings)
                or method_identity not in allowlisted
                or method_identity in seen_methods):
            return None
        seen_methods.add(method_identity)
        timings.append({
            "class": match.group(3),
            "method": match.group(4),
            "elapsed_ms": int(match.group(2)),
        })
    return timings


def primary_lifecycle_case_timing_coverage(output, timings):
    """Make missing or rejected case telemetry visible without changing gates."""
    source_methods = primary_lifecycle_source_case_methods()
    observed = min(2049, sum(
        line.startswith("PRIMARY_LIFECYCLE_CASE_TIMING ")
        for line in output.splitlines()))
    accepted = len(timings) if timings is not None else 0
    expected = len(source_methods) if source_methods is not None else 0
    if source_methods is None:
        status = "SOURCE_UNAVAILABLE"
    elif timings is None:
        status = "MISSING" if observed == 0 else "REJECTED"
    else:
        status = ("COMPLETE" if accepted == expected and observed == expected
                  else "PARTIAL")
    return {
        "status": status,
        "expected_cases": expected,
        "accepted_cases": accepted,
        "observed_records": observed,
    }


def parse_rootless_phase_timings(output):
    """Return bounded, source-allowlisted suite times, never a PASS gate."""
    prefix = "ROOTLESS_PHASE_TIMING "
    records = [line for line in output.splitlines() if line.startswith(prefix)]
    if not records or len(records) > 128:
        return None
    allowed_names = rootless_phase_names()
    pattern = re.compile(
        r"ROOTLESS_PHASE_TIMING index=(0|[1-9][0-9]{0,2}) "
        r"elapsed_s=(0|[1-9][0-9]{0,7}) "
        r"label=([A-Za-z0-9_./ :+-]{1,128})")
    timings = []
    seen_labels = set()
    for line in records:
        match = pattern.fullmatch(line)
        if match is None or int(match.group(1)) != len(timings):
            return None
        label = match.group(3)
        if (label in seen_labels or
                not rootless_phase_name_allowed(label, allowed_names)):
            return None
        seen_labels.add(label)
        timings.append({"name": label, "elapsed_s": int(match.group(2))})
    return timings


def rootless_phase_timings_fit_stage(timings, stage_elapsed_seconds):
    """Bound optional worker timings without equating CPU time to wall time.

    Rootless worker groups may run in parallel, so the sum of durations is
    *not* the stage elapsed time. A worker cannot outlive its stage, and
    no more than 18 rootless workers may be concurrently scheduled.
    """
    if (not timings or type(stage_elapsed_seconds) not in (int, float) or
            not math.isfinite(stage_elapsed_seconds) or
            stage_elapsed_seconds < 0):
        return False
    # The script uses integer Bash SECONDS, while the stage uses monotonic
    # fractional seconds; two seconds covers boundary/rounding differences.
    worker_budget_seconds = stage_elapsed_seconds + 2
    return (all(phase["elapsed_s"] <= worker_budget_seconds
                for phase in timings) and
            sum(phase["elapsed_s"] for phase in timings)
            <= worker_budget_seconds * 18)


# Only literal, source-controlled phase labels enter the report. Approximate
# timing boundaries follow unbuffered loaded-script markers observed by the
# existing reporter; they are not kernel or per-I/O latency measurements.
LOADED_TIMING_BOUNDARIES = (
    ("LOADED_QUALIFICATION_SOURCE=", "kernel-debug-config"),
    ("START_LOADED_MAXIMUM_CAPACITY", "maximum-capacity"),
    ("START_LOADED_GC_ROLL_FORWARD_RECOVERY", "gc-roll-forward"),
    ("START_LOADED_OWNED_NULLBLK_SMOKE", "owned-nullblk-smoke"),
    ("START_LOADED_OWNED_RAM_RECOVERY", "owned-ram-recovery"),
    ("START_LOADED_PRIMARY_NULLBLK_LIFECYCLE", "primary-lifecycle"),
    ("START_LOADED_SHARED_BENCHMARK_PLAN=allocation", "plan-allocation"),
    ("START_LOADED_SHARED_BENCHMARK_PLAN=fixture", "plan-fixture"),
    ("START_LOADED_SHARED_BENCHMARK_PLAN=trace", "plan-traces"),
    ("START_LOADED_SHARED_BENCHMARK_PLAN=write-plans", "plan-write-traces"),
    ("START_LOADED_SHARED_BENCHMARK_PLAN=verify", "plan-verification"),
    ("START_LOADED_RAW_READ_FANOUT", "raw-read-fanout"),
    ("START_OWNED_RAM_REGIME=sd_emulated", "mixed-sd"),
    ("START_OWNED_RAM_REGIME=ssd_emulated", "mixed-ssd"),
    ("START_STORAGE_ENVELOPE=sd_card", "storage-sd-card"),
    ("START_STORAGE_ENVELOPE=sata_ssd", "storage-sata-ssd"),
    ("START_STORAGE_ENVELOPE=nvme_gen4", "storage-nvme-gen4"),
    ("START_STORAGE_ENVELOPE=nvme_gen5", "storage-nvme-gen5"),
    ("START_READ_COALESCE_AB=", "read-coalesce-fast"),
    ("START_SD_READ_COALESCE_AB=", "read-coalesce-serial"),
    ("START_WRITE_SATURATION_REGIME=sd_emulated", "write-saturation-sd"),
    ("START_WRITE_SATURATION_REGIME=ssd_emulated", "write-saturation-ssd"),
    ("PASS_WRITE_SATURATION_REGIME=ssd_emulated", "id36-pressure"),
    ("START_LOADED_RESOURCE_PRESSURE", "id36-pressure"),
    ("KERNEL_DEBUG_OBSERVATION=", "kernel-debug-final"),
    ("PASS_LOADED_TEST_EXECUTION:", "final-cleanup"),
)


# Display-only phase names. The original markers and report keys are unchanged.
LOADED_PHASE_DISPLAY_NAMES = {
    "preflight": "Loaded host preflight",
    "kernel-debug-config": "Kernel debug configuration",
    "maximum-capacity": "Maximum swap capacity",
    "gc-roll-forward": "GC roll-forward recovery",
    "owned-nullblk-smoke": "Owned RAM null_blk correctness",
    "owned-ram-recovery": "Interrupted RAM resource recovery",
    "primary-lifecycle": "Primary swap lifecycle and recovery",
    "plan-allocation": "Benchmark plan allocation",
    "plan-fixture": "Benchmark fixture preparation",
    "plan-traces": "Benchmark trace generation",
    "plan-write-traces": "Benchmark write trace planning",
    "plan-verification": "Benchmark plan verification",
    "raw-read-fanout": "Raw read fanout verification",
    "mixed-sd": "SD mixed workloads",
    "mixed-ssd": "SSD mixed workloads",
    "storage-sd-card": "SD card storage envelope",
    "storage-sata-ssd": "SATA SSD storage envelope",
    "storage-nvme-gen4": "NVMe Gen4 storage envelope",
    "storage-nvme-gen5": "NVMe Gen5 storage envelope",
    "read-coalesce-fast": "Fast read coalescing A/B",
    "read-coalesce-serial": "SD serial read coalescing A/B",
    "write-saturation-sd": "SD write saturation",
    "write-saturation-ssd": "SSD write saturation",
    "id36-pressure": "Low-memory + heavy-CPU stress test",
    "kernel-debug-final": "Final kernel debug checks",
    "final-cleanup": "Loaded qualification cleanup",
}

# Timing boundaries are NOT PASS gates. A phase gets a visible PASS only
# after its corresponding source-controlled child completion marker.
LOADED_PHASE_PASS_MARKERS = {
    "maximum-capacity": "PASS_LOADED_MAXIMUM_CAPACITY",
    "gc-roll-forward": "PASS_LOADED_GC_ROLL_FORWARD_RECOVERY",
    "owned-nullblk-smoke": "PASS_LOADED_OWNED_NULLBLK_SMOKE",
    "owned-ram-recovery": "PASS_LOADED_OWNED_RAM_RECOVERY",
    "primary-lifecycle": "PASS_LOADED_PRIMARY_NULLBLK_NEGATIVE_RECOVERY",
    "plan-verification": "PASS_LOADED_SHARED_BENCHMARK_PLAN",
    "raw-read-fanout": "PASS_LOADED_RAW_READ_FANOUT",
    "mixed-sd": "PASS_OWNED_RAM_REGIME=sd_emulated",
    "mixed-ssd": "PASS_OWNED_RAM_REGIME=ssd_emulated",
    "storage-sd-card": "PASS_STORAGE_ENVELOPE=sd_card",
    "storage-sata-ssd": "PASS_STORAGE_ENVELOPE=sata_ssd",
    "storage-nvme-gen4": "PASS_STORAGE_ENVELOPE=nvme_gen4",
    "storage-nvme-gen5": "PASS_STORAGE_ENVELOPE=nvme_gen5",
    "write-saturation-sd": "PASS_WRITE_SATURATION_REGIME=sd_emulated",
    "write-saturation-ssd": "PASS_WRITE_SATURATION_REGIME=ssd_emulated",
    "id36-pressure": "PASS_ID36_RESOURCE_PRESSURE",
}


def loaded_phase_has_success_marker(phase, line):
    marker = LOADED_PHASE_PASS_MARKERS.get(phase)
    if marker is None:
        return False
    text = line.rstrip("\n")
    return (text == marker or text.startswith(marker + "=") or
            text.startswith(marker + ":"))


def loaded_phase_table_row(index, phase, verdict, duration):
    """Match the rootless table width without printing child-supplied labels."""
    return progress_table_row(
        index, LOADED_PHASE_DISPLAY_NAMES[phase], verdict, duration)


def loaded_timing_phase(line):
    """Identify an observational loaded boundary; ignore all other output."""
    for marker, phase in LOADED_TIMING_BOUNDARIES:
        if line.startswith(marker):
            return phase
    return None


def run_stage(title, command, result, *, parse_bench=False,
              speed_comparisons=True,
              stream_rootless_progress=False, progress_table=None,
              retain_private_failure_output=False,
              rootless_resume_suites=(), rootless_suite_completed=None,
              native_cache_mode=None, native_cache_kdir=None):
    start = time.monotonic()
    loaded_timing_phases = []
    loaded_current_phase = "preflight"
    loaded_current_phase_started = start
    loaded_phase_index = 0
    loaded_phase_passed = False
    loaded_phase_problem = None
    loaded_is_tty = False
    loaded_phase_open = False
    rootless_active_phase = None
    rootless_active_started = start
    rootless_is_tty = False
    rootless_reused_suites = []
    native_reused_suites = []
    rootless_unexpected_reuse = False
    rootless_checkpoint_token = None
    rootless_pending_checkpoint = None

    def emit_progress_row(suite, phase_index, phase, verdict, duration,
                          *, overwrite=False):
        """Render only authenticated phase labels with official global IDs."""
        if progress_table is not None:
            name = (LOADED_PHASE_DISPLAY_NAMES[phase] if suite == "Loaded"
                    else rootless_suite_display_name(phase))
            if verdict == "RUNNING":
                progress_table.running(suite, name)
            else:
                progress_table.complete(
                    suite, name, verdict, duration, overwrite=overwrite)
            return
        row = (loaded_phase_table_row(phase_index, phase, verdict, duration)
               if suite == "Loaded" else
               rootless_suite_table_row(phase_index, phase, verdict, duration))
        # A legacy direct-stage TTY test still expects its active row to
        # begin with CR; the unified production table owns the same behavior.
        sys.stdout.write(("\r" if overwrite or verdict == "RUNNING" else "") +
                         row + ("" if verdict == "RUNNING" else "\n"))
        sys.stdout.flush()

    try:
        child_env = os.environ.copy()
        # The one-time main-sync re-exec binding belongs only to this runner.
        # Child stages may spawn independent test repositories; they must not
        # inherit the checkout's source SHA or an already-closed lock FD.
        # Also reject caller-supplied development selectors, particularly on
        # make test_full or in nested synthetic runner invocations.
        for selector in (
                MAIN_SYNC_REEXEC, MAIN_SYNC_LOCK_FD,
                MAIN_SYNC_EXPECTED_SOURCE,
                "RESUME", "SWAPZ_NATIVE_CACHE_MODE", "SWAPZ_NATIVE_CACHE_KDIR",
                "SWAPZ_ROOTLESS_RESUME_SUITES",
                "SWAPZ_ROOTLESS_RESUME_FORMATTER_SHA256",
                "SWAPZ_ROOTLESS_RESUME_MODULE_SHA256",
                "SWAPZ_ROOTLESS_RESUME_ORACLE_SHA256",
                "SWAPZ_ROOTLESS_CHECKPOINT_TOKEN"):
            child_env.pop(selector, None)
        tested_source = result.get("tested_commit_sha")
        if isinstance(tested_source, str) and re.fullmatch(
                r"[0-9a-f]{40}", tested_source):
            child_env["SWAPZ_TESTED_SOURCE_SHA"] = tested_source
        if title == "Build module and helpers":
            child_env["SWAPZ_SIGN_NONINTERACTIVE"] = "1"
        if (stream_rootless_progress and
                native_cache_mode in ("record", "resume") and
                isinstance(native_cache_kdir, str) and native_cache_kdir):
            child_env["SWAPZ_NATIVE_CACHE_MODE"] = native_cache_mode
            child_env["SWAPZ_NATIVE_CACHE_KDIR"] = native_cache_kdir
        if stream_rootless_progress and rootless_suite_completed is not None:
            # An unexported Bash local retains this token, while each test
            # command inherits an environment with the selector removed.
            rootless_checkpoint_token = secrets.token_hex(16)
            child_env["SWAPZ_ROOTLESS_CHECKPOINT_TOKEN"] = (
                rootless_checkpoint_token)
        if stream_rootless_progress and rootless_resume_suites:
            artifacts = qualification_artifact_digests()
            if owner_qualification_artifacts_available(artifacts):
                child_env["SWAPZ_ROOTLESS_RESUME_SUITES"] = ",".join(
                    rootless_resume_suites)
                for key in ("formatter_sha256", "module_sha256", "oracle_sha256"):
                    child_env["SWAPZ_ROOTLESS_RESUME_" + key.upper()] = (
                        artifacts[key])
        if parse_bench or stream_rootless_progress:
            if parse_bench:
                loaded_is_tty = sys.stdout.isatty()
                loaded_phase_open = True
            if progress_table is None:
                print("       loaded qualification progress:"
                      if parse_bench else "       Rootless suite results:",
                      flush=True)
                print_progress_table_header()
            if loaded_is_tty:
                emit_progress_row("Loaded", loaded_phase_index,
                                  loaded_current_phase, "RUNNING", "-")
            rootless_allowed_names = (
                rootless_phase_names() if stream_rootless_progress
                else frozenset())
            rootless_next_index = 0
            rootless_is_tty = stream_rootless_progress and sys.stdout.isatty()
            proc = subprocess.Popen(
                command, cwd=ROOT, text=True, encoding="utf-8",
                errors="replace", stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, pass_fds=jobserver_fds(),
                env=child_env, bufsize=1)
            chunks = []
            negative_case = None
            assert proc.stdout is not None
            for line in proc.stdout:
                if (stream_rootless_progress and
                        line.startswith("ROOTLESS_CHECKPOINT_PASS")):
                    if rootless_checkpoint_token is not None:
                        marker = ROOTLESS_CHECKPOINT_PASS_PATTERN.fullmatch(
                            line.rstrip("\n"))
                        if (marker is not None and
                                marker.group(1) == rootless_checkpoint_token and
                                rootless_pending_checkpoint ==
                                (int(marker.group(2)), marker.group(3))):
                            # Only the shell's matching completed-suite
                            # boundary can authorize a development checkpoint.
                            rootless_pending_checkpoint = None
                            rootless_suite_completed(marker.group(3))
                    # These are private proof records, never test evidence.
                    # Discard forged, malformed and delayed markers too,
                    # including wrong separators and truncated keywords.
                    # A private protocol prefix cannot enter reports,
                    # parsers or failure diagnostics through child output.
                    continue
                chunks.append(line)
                if stream_rootless_progress:
                    for native_suite in DEVELOPMENT_RESUME_NATIVE_SUITES:
                        marker = (
                            "ROOTLESS_NATIVE_RESUME suite=" + native_suite +
                            " state=REUSED\n")
                        if (native_cache_mode == "resume" and line == marker and
                                rootless_active_phase ==
                                "tests/Makefile native and metadata" and
                                native_suite not in native_reused_suites):
                            native_reused_suites.append(native_suite)
                    event = rootless_phase_progress(line, rootless_allowed_names)
                    if event is not None:
                        state, index, seconds, name = event
                        if (state == "START" and seconds == 0 and
                                index == rootless_next_index and
                                rootless_active_phase is None):
                            # A delayed marker from a previous phase is not
                            # eligible once the next phase begins.
                            rootless_pending_checkpoint = None
                            rootless_active_phase = name
                            rootless_active_started = time.monotonic()
                            if rootless_is_tty:
                                emit_progress_row(
                                    "Rootless", index, name, "RUNNING", "-")
                        elif (state in ("PASS", "REUSED") and
                              index == rootless_next_index and
                              name == rootless_active_phase):
                            if state == "REUSED":
                                if name not in rootless_resume_suites:
                                    rootless_unexpected_reuse = True
                                else:
                                    rootless_reused_suites.append(name)
                            elif (rootless_checkpoint_token is not None and
                                  name in DEVELOPMENT_RESUME_ROOTLESS_SUITES):
                                # PASS progress does not, by itself, authorize
                                # a resumable checkpoint on a merged stream.
                                rootless_pending_checkpoint = (index, name)
                            effective_state = (
                                "REUSED" if name ==
                                "tests/Makefile native and metadata" and
                                native_reused_suites and state == "PASS"
                                else state)
                            emit_progress_row(
                                "Rootless", index, name, effective_state,
                                f"{seconds}s", overwrite=rootless_is_tty)
                            rootless_next_index += 1
                            rootless_active_phase = None
                if parse_bench:
                    # Some PASS markers are also boundaries for the next phase.
                    if loaded_phase_has_success_marker(loaded_current_phase, line):
                        loaded_phase_passed = True
                    if line.startswith("START_LOADED_PRIMARY_NULLBLK_NEGATIVE="):
                        match = PRIMARY_NEGATIVE_CASE_START.fullmatch(line.strip())
                        negative_case = (match.group(1) if match and
                                         match.group(1) in
                                         PRIMARY_NEGATIVE_CASE_REFUSALS else None)
                    elif line.startswith(
                            "PASS_LOADED_PRIMARY_NULLBLK_NEGATIVE_RECOVERY="):
                        negative_case = None
                    progress = loaded_progress_line(
                        line, negative_case=negative_case)
                    if progress is not None:
                        if progress.startswith((
                                "FAIL:", "FAIL_PRIMARY_NULLBLK_LIFECYCLE")):
                            loaded_phase_problem = "FAIL"
                        elif progress.startswith((
                                "BLOCKED:", "BLOCKED_LOADED_QUALIFICATION:",
                                "BLOCKED_PRIMARY_NULLBLK_LIFECYCLE")):
                            if loaded_phase_problem != "FAIL":
                                loaded_phase_problem = "BLOCKED"
                    next_phase = loaded_timing_phase(line)
                    if next_phase is not None and next_phase != loaded_current_phase:
                        boundary = time.monotonic()
                        duration = round(
                            boundary - loaded_current_phase_started, 3)
                        loaded_timing_phases.append({
                            "name": loaded_current_phase,
                            "elapsed_s": duration})
                        verdict = loaded_phase_problem or (
                            "PASS" if loaded_phase_passed else "DONE")
                        emit_progress_row(
                            "Loaded", loaded_phase_index, loaded_current_phase,
                            verdict, f"{duration:.3f}s",
                            overwrite=loaded_is_tty)
                        loaded_phase_index += 1
                        loaded_current_phase = next_phase
                        loaded_current_phase_started = boundary
                        loaded_phase_passed = False
                        loaded_phase_problem = None
                        if loaded_is_tty:
                            emit_progress_row(
                                "Loaded", loaded_phase_index,
                                loaded_current_phase, "RUNNING", "-")
                        sys.stdout.flush()
            rc = proc.wait()
            proc.stdout.close()
            if parse_bench:
                duration = round(
                    time.monotonic() - loaded_current_phase_started, 3)
                loaded_timing_phases.append({
                    "name": loaded_current_phase,
                    "elapsed_s": duration})
                verdict = loaded_phase_problem or (
                    "FAIL" if rc else
                    "PASS" if loaded_phase_passed else "DONE")
                emit_progress_row(
                    "Loaded", loaded_phase_index, loaded_current_phase,
                    verdict, f"{duration:.3f}s",
                    overwrite=loaded_is_tty)
                loaded_phase_open = False
            output = "".join(chunks)
        else:
            proc = subprocess.run(
                command, cwd=ROOT, text=True, encoding="utf-8",
                errors="replace", stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, check=False,
                pass_fds=jobserver_fds(), env=child_env)
            output, rc = proc.stdout, proc.returncode
    except OSError as exc:
        output, rc = type(exc).__name__, 127
    if parse_bench and loaded_phase_open:
        duration = round(time.monotonic() - loaded_current_phase_started, 3)
        emit_progress_row(
            "Loaded", loaded_phase_index, loaded_current_phase,
            "FAIL", f"{duration:.3f}s", overwrite=loaded_is_tty)
    if stream_rootless_progress and rootless_active_phase is not None:
        # No authenticated completion: finalize the active row, not a PASS.
        elapsed_s = max(0.0, time.monotonic() - rootless_active_started)
        emit_progress_row(
            "Rootless", rootless_next_index, rootless_active_phase,
            "FAIL" if rc else "INCOMPLETE", f"{elapsed_s:.1f}s",
            overwrite=rootless_is_tty)
    observed_exit_code = rc
    if title == "Native and rootless contracts" and rc != 0:
        retain_direct_rootless_first_failure(output, rc)
    predictor_evidence = parse_predictor_evidence(output)
    native_evidence_required = title == "Native and rootless contracts"
    predictor_failure = (native_evidence_required and rc == 0 and
                         predictor_evidence is None)
    if predictor_failure:
        rc = 1
    loaded_correctness = parse_loaded_correctness(output) if parse_bench else None
    kernel_debug_evidence = (
        parse_kernel_debug_evidence(output) if parse_bench else None)
    kernel_debug_failure = (
        parse_bench and rc == 0 and
        kernel_debug_evidence.get("overall") not in
        ("PASS", "NOT_ENABLED", "UNAVAILABLE"))
    read_coalesce_sessions = parse_read_coalesce_ab(output) if parse_bench else []
    read_coalesce_diagnostic = (
        read_coalesce_ab_verdict(read_coalesce_sessions)
        if parse_bench else None)
    sd_coalesce_sessions = parse_sd_read_coalesce_ab(output) if parse_bench else []
    sd_coalesce_diagnostic = (
        sd_read_coalesce_ab_verdict(sd_coalesce_sessions)
        if parse_bench else None)
    storage_envelope_sessions = (
        parse_storage_envelope_sessions(output) if parse_bench else [])
    storage_envelope_diagnostic = (
        storage_envelope_verdict(storage_envelope_sessions)
        if storage_envelope_sessions else
        {"overall": "NOT_RUN", "reason": "storage-envelope sweep not executed"})
    loaded_lines = output.splitlines() if parse_bench else ()
    negative_refusal_evidence_present = parse_bench and any(
        line.startswith((
            "START_LOADED_PRIMARY_NULLBLK_NEGATIVE=",
            "PASS_LOADED_PRIMARY_NULLBLK_NEGATIVE_RECOVERY="))
        for line in loaded_lines)
    negative_refusal_contract_required = (
        parse_bench and
        (negative_refusal_evidence_present or
         (isinstance(loaded_correctness, dict) and
          loaded_correctness.get("overall") == "PASS")))
    negative_refusal_indices = (
        authenticated_primary_negative_refusal_indices(
            loaded_lines, loaded_correctness, observed_exit_code,
            allow_completed_prefix=observed_exit_code != 0)
        if negative_refusal_contract_required else frozenset())
    negative_refusal_auth_failure = (
        negative_refusal_contract_required and
        negative_refusal_indices is None)
    expected_negative_refusals = (
        frozenset() if negative_refusal_indices is None
        else negative_refusal_indices)
    marker_failure = (parse_bench and rc == 0 and
                      (loaded_correctness.get("overall") != "PASS" or
                       negative_refusal_auth_failure or
                       kernel_debug_failure or
                       (speed_comparisons and (
                           read_coalesce_diagnostic.get("overall") !=
                           "PASS_READ_COALESCE_AB_CONFIRMATION" or
                           sd_coalesce_diagnostic.get("overall") !=
                           "PASS_SD_READ_COALESCE_AB_CONFIRMATION" or
                           storage_envelope_diagnostic.get("overall") !=
                           "PASS_DIRECTIONAL_STORAGE_ENVELOPES"))))
    if marker_failure:
        rc = 1
    if rootless_unexpected_reuse and rc == 0:
        rc = 2
    secure_boot_signing_blocked = (
        title == "Build module and helpers" and any(
            line.startswith("BLOCKED: Secure Boot module signing:")
            for line in output.splitlines()))
    blocked_marker = secure_boot_signing_blocked or (parse_bench and any(
        line.startswith((
            "BLOCKED:", "BLOCKED_LOADED_QUALIFICATION",
            "BLOCKED_PRIMARY_NULLBLK_LIFECYCLE:")) and
        line_index not in expected_negative_refusals
        for line_index, line in enumerate(loaded_lines)))
    # A coordinator BLOCKED diagnostic may precede a genuine lifecycle FAIL.
    # An explicit qualifier FAIL wins even if its process exit is wrong.
    explicit_primary_failure = parse_bench and any(
        line.startswith("FAIL_PRIMARY_NULLBLK_LIFECYCLE:")
        for line in output.splitlines())
    explicit_loaded_failure = parse_bench and any(
        line.startswith("FAIL: ") for line in output.splitlines())
    inconsistent_exit = (observed_exit_code == 0 and (
        blocked_marker or explicit_primary_failure or explicit_loaded_failure))
    if inconsistent_exit and rc == 0:
        rc = 1
    status = ("PASS" if rc == 0 else
              "FAIL" if (explicit_primary_failure or explicit_loaded_failure or
                         negative_refusal_auth_failure)
              else "BLOCKED" if blocked_marker else "FAIL")
    if (rootless_reused_suites or native_reused_suites) and rc == 0:
        status = "REUSED"
    record = {"name": title, "status": status, "elapsed_s":
              round(time.monotonic() - start, 3), "exit_code": rc}
    if rootless_reused_suites:
        record["reused_rootless_suites"] = rootless_reused_suites
    if native_reused_suites:
        record["reused_native_suites"] = native_reused_suites
    if rc and retain_private_failure_output:
        private_log = retain_private_stage_output(
            output, result.get("tested_commit_sha"), title)
        if private_log is None:
            print("        Private stage output unavailable; original stage "
                  "failure retained", flush=True)
        else:
            print("        Private stage log (mode 0600): " + private_log,
                  flush=True)
    if title == "Native and rootless contracts":
        rootless_timing = parse_rootless_timing(output)
        if rootless_timing is not None and (
                sum(rootless_timing.values()) <= record["elapsed_s"] + 2):
            record["substage_elapsed_s"] = rootless_timing
            rootless_phases = parse_rootless_phase_timings(output)
            if rootless_phases is not None and rootless_phase_timings_fit_stage(
                    rootless_phases, record["elapsed_s"]):
                record["phase_elapsed_s"] = rootless_phases
        # This suite may be skipped after an earlier failure. Only report
        # case coverage when the harness actually started its audit phase.
        lifecycle_start = (
            "label=tests/runtime/native/primary-lifecycle-audit-test.py")
        if any(
                line.startswith("ROOTLESS_PHASE_PROGRESS state=START ") and
                line.endswith(lifecycle_start)
                for line in output.splitlines()):
            case_timings = parse_primary_lifecycle_case_timings(output)
            if case_timings is not None:
                record["primary_lifecycle_case_elapsed_ms"] = case_timings
            record["primary_lifecycle_case_timing_coverage"] = (
                primary_lifecycle_case_timing_coverage(
                    output, case_timings))
    if parse_bench and loaded_timing_phases:
        record["phase_elapsed_s"] = loaded_timing_phases
    if parse_bench and rc and "LOADED_QUALIFICATION_SOURCE=" not in output:
        mapper_inventory_failure = parse_loaded_mapper_inventory_failure(output)
        if mapper_inventory_failure is not None:
            record["mapper_inventory_failure"] = mapper_inventory_failure
    if rc:
        if rc != observed_exit_code:
            record["child_exit_code"] = observed_exit_code
        record["signals"] = safe_lines(output)
        # The sanitized report may be published via Git only.
        # Do not publish an untrusted last log line: it can contain a host
        # path, swap inventory, block-device identity or local username.
        # Explicit operation/loaded FAIL evidence keeps its own phase even
        # when a nonzero child exit also invalidates refusal authentication.
        # failure_context() attaches only sanitized, allowlisted detail.
        if explicit_primary_failure or explicit_loaded_failure:
            record["failed_phase"], record["diagnostic"] = failure_context(
                output, loaded=parse_bench,
                default_phase=None if parse_bench else title,
                child_exit_code=observed_exit_code)
            if inconsistent_exit:
                record["diagnostic"] += (
                    f"; expected=nonzero observed_exit={observed_exit_code}"
                    " evidence=recognized-failure-marker")
        elif negative_refusal_auth_failure:
            record["failed_phase"] = (
                "owned RAM primary lifecycle negative recovery")
            record["diagnostic"] = (
                "Negative-recovery refusal evidence failed authentication")
        elif blocked_marker:
            record["failed_phase"], record["diagnostic"] = failure_context(
                output, loaded=parse_bench,
                default_phase=None if parse_bench else title,
                child_exit_code=observed_exit_code)
            if inconsistent_exit:
                record["diagnostic"] += (
                    f"; expected=nonzero observed_exit={observed_exit_code}"
                    " evidence=recognized-failure-marker")
        elif predictor_failure:
            record["failed_phase"] = "predictive-compression screening"
            record["diagnostic"] = (
                "Native predictor evidence marker missing, malformed or incomplete")
        elif marker_failure:
            if loaded_correctness.get("overall") != "PASS":
                record["failed_phase"] = "owned RAM lifecycle evidence"
                record["diagnostic"] = loaded_correctness.get(
                    "reason", "Loaded correctness evidence is incomplete")
            elif kernel_debug_failure:
                record["failed_phase"] = "loaded kernel debug evidence"
                record["diagnostic"] = kernel_debug_evidence.get(
                    "reason", "Loaded kernel debug evidence is incomplete")
            elif read_coalesce_diagnostic.get("overall") != (
                    "PASS_READ_COALESCE_AB_CONFIRMATION"):
                record["failed_phase"] = "adjacent READ coalescing A/B evidence"
                record["diagnostic"] = read_coalesce_diagnostic.get(
                    "reason", "adjacent-range READ coalescing evidence is incomplete")
            elif sd_coalesce_diagnostic.get("overall") != (
                    "PASS_SD_READ_COALESCE_AB_CONFIRMATION"):
                record["failed_phase"] = "SD adjacent READ coalescing A/B evidence"
                record["diagnostic"] = sd_coalesce_diagnostic.get(
                    "reason", "serial-depth adjacent-range READ coalescing evidence is incomplete")
            elif storage_envelope_diagnostic.get("overall") != (
                    "PASS_DIRECTIONAL_STORAGE_ENVELOPES"):
                record["failed_phase"] = "modern storage service-envelope evidence"
                record["diagnostic"] = storage_envelope_diagnostic.get(
                    "reason", "storage-envelope evidence is incomplete")
        else:
            record["failed_phase"], record["diagnostic"] = failure_context(
                output, loaded=parse_bench,
                default_phase=None if parse_bench else title,
                child_exit_code=observed_exit_code)
        if title == "Native and rootless contracts":
            native_make_details = first_native_lower_io_failure_details(output)
            if not native_make_details:
                native_make_details = first_native_userspace_failure_details(output)
            if native_make_details:
                record["diagnostic"] += "; " + "; ".join(
                    native_make_details)
    result["stages"].append(record)
    if predictor_evidence is not None:
        result.setdefault("evidence", {})["predictor"] = predictor_evidence
    if parse_bench:
        result["benchmarks"]["loaded_correctness"] = loaded_correctness
        result.setdefault("evidence", {})["kernel_debug"] = kernel_debug_evidence
        result["benchmarks"]["sessions"] = parse_sessions(output)
        owned_pair_timings = parse_owned_pair_phase_timings(output)
        if owned_pair_timings is not None:
            result["benchmarks"]["owned_pair_phase_timings"] = (
                owned_pair_timings)
        observed_pair_markers = min(801, sum(
            line.startswith("OWNED_PAIR_PHASE_TIMING ")
            for line in output.splitlines()))
        result["benchmarks"]["owned_pair_timing_coverage"] = {
            "status": (
                "REJECTED" if owned_pair_timings is None else
                "COLLECTED" if owned_pair_timings else
                "NOT_RECORDED"),
            "complete_pairs": (len(owned_pair_timings)
                               if owned_pair_timings is not None else 0),
            "observed_records": observed_pair_markers,
        }
        result["benchmarks"]["verdicts"] = benchmark_verdicts(
            result["benchmarks"]["sessions"])
        if (loaded_correctness.get("overall") == "PASS" and
                result["benchmarks"]["verdicts"].get("overall") ==
                "PASS_BOUNDED_RAM_MATRIX"):
            result["benchmarks"]["verdicts"]["gc"] = (
                "LIVE_VICTIMS_EXERCISED_OWNED_RAM")
        result["benchmarks"]["read_coalesce_ab_sessions"] = read_coalesce_sessions
        result["benchmarks"]["read_coalesce_ab"] = read_coalesce_diagnostic
        result["benchmarks"]["sd_read_coalesce_ab_sessions"] = sd_coalesce_sessions
        result["benchmarks"]["sd_read_coalesce_ab"] = sd_coalesce_diagnostic
        result["benchmarks"]["write_saturation_sessions"] = parse_write_saturation(output)
        result["benchmarks"]["write_saturation"] = write_saturation_verdict(
            result["benchmarks"]["write_saturation_sessions"])
        result["benchmarks"]["storage_envelope_sessions"] = (
            storage_envelope_sessions)
        result["benchmarks"]["storage_envelopes"] = storage_envelope_diagnostic
        if not speed_comparisons:
            # Not measured is neither a win nor an inconclusive comparison.
            for name in ("verdicts", "read_coalesce_ab", "sd_read_coalesce_ab",
                         "write_saturation", "storage_envelopes"):
                result["benchmarks"][name] = {
                    "overall": "NOT_RUN", "reason": INSTALL_SCOPE_REASON}
    # Observational rootless timing is printed after the complete progress
    # table, not between the last rootless and first loaded result rows.
    if rc and "diagnostic" in record:
        if "mapper_inventory_failure" in record:
            inventory_failure = record["mapper_inventory_failure"]
            print("        Mapper inventory read-only source: "
                  f"{inventory_failure['source']} "
                  f"(exit {inventory_failure['exit_code']})", flush=True)
        print(f"        Failed during: {record['failed_phase']}", flush=True)
        print(f"        Reason: {record['diagnostic']}", flush=True)
        if (record["failed_phase"] == "adjacent READ coalescing A/B evidence"
                and record["diagnostic"].startswith(
                    "merge-on arm executed no sequential READ coalescing; ")):
            print("        Merge-on round evidence (kernel counters; "
                  "all five paired rounds):", flush=True)
            for measured_line in read_coalesce_failure_rounds(
                    read_coalesce_sessions):
                print(measured_line, flush=True)
            print("        Interpretation: gap skips reject noncontiguous "
                  "required READ ranges.", flush=True)
            print("        Safe next step: retain the failed gate; compare "
                  "placement and cache geometry.", flush=True)
        if (record["failed_phase"] == "owned RAM primary lifecycle prepare"
                and record["diagnostic"].endswith(
                    "; mount_cause=process-root-device-mismatch; "
                    "peer_root=matches-process")):
            # Fixed, source-derived interpretation; never print live paths
            # or device/inode values from a failed admission.
            print("        Root comparison: coordinator and PID 1 root "
                  "objects agree; self mountinfo root device differs "
                  "from statx.", flush=True)
            print("        Safe next step: inspect the host root-mount "
                  "snapshot; keep primary admission blocked.", flush=True)
        # The complete child output stays private. Give the operator enough
        # source-bound first-error detail to diagnose without a manual log tail.
        details = (first_unittest_failure_details(output)
                   if title == "Native and rootless contracts" else [])
        if not details and title == "Native and rootless contracts":
            details = first_nullblk_fixture_failure_details(output)
        if not details and title == "Native and rootless contracts":
            details = first_native_lower_io_failure_details(output)
        if not details and title == "Native and rootless contracts":
            details = first_native_userspace_failure_details(output)
        if not details:
            details = first_compiler_failure_location(output)
        for detail in details:
            print(f"        {detail}", flush=True)
        physical_trial_conflict = (
            title == "Owned RAM smoke + mixed/QD pilot" and
            record["failed_phase"] == PHYSICAL_TRIAL_PREFLIGHT_PHASE and
            record["diagnostic"] == PHYSICAL_TRIAL_PREFLIGHT_REASON)
        if not details:
            if physical_trial_conflict:
                print("        Source-bound gate: tests/tools/loaded-preflight.sh "
                      "(physical_trial_mapper_present; host-state refusal)",
                      flush=True)
            else:
                print("        Source-bound location: unavailable; inspect "
                      "retained private failure evidence", flush=True)
        if physical_trial_conflict:
            print("        Safe next step: inspect the original root-owned "
                  "same-boot physical-trial journal and active mapper read-only. "
                  "Only the verified original owner may reconcile the trial; "
                  "never force-remove, swapoff, unload its module, or reformat "
                  "the backing partition.", flush=True)
        elif record["failed_phase"] not in (
                "adjacent READ coalescing A/B evidence",
                "owned RAM primary lifecycle prepare"):
            print("        Safe next step: fix the first reported gate, "
                  "then rerun make test on clean main", flush=True)
    return rc


def parse_sessions(output):
    sessions, current, regime = [], None, None
    for line in output.splitlines():
        line = line.strip()
        if line.startswith("START_OWNED_RAM_PAIR_ASYNC_PREPARE="):
            current = {"async_prepare": int(line.rsplit("=", 1)[-1]),
                       "regime": regime, "status": "INCOMPLETE", "arms": {},
                       "order": "unknown", "device_model": None}
            sessions.append(current)
        elif line.startswith("START_OWNED_RAM_REGIME="):
            current = None
            regime = line.partition("=")[2]
        elif line.startswith("START_") or line.startswith("PASS_OWNED_RAM_REGIME="):
            current = None
        elif current is not None and line.startswith("REPLAY_ORDER="):
            current["order"] = line.partition("=")[2].strip()
        elif current is not None and line.startswith("PASS_RAM_MODEL_LOWER_MBPS="):
            match = re.fullmatch(
                r"PASS_RAM_MODEL_LOWER_MBPS=(\d+) COMPLETION_NSEC=(\d+) IRQMODE=(\d+) QUEUE_MODE=(\d+) SUBMIT_QUEUES=(\d+) HW_QUEUE_DEPTH=(\d+)",
                line)
            if match:
                current["device_model"] = {
                    "cap_mib_s": int(match.group(1)),
                    "completion_nsec": int(match.group(2)),
                    "irqmode": int(match.group(3)),
                    "queue_mode": int(match.group(4)),
                    "submit_queues": int(match.group(5)),
                    "hw_queue_depth": int(match.group(6)),
                }
        elif current is not None and line.startswith(
                ("SWAPZ_STATUS_BEFORE=", "SWAPZ_STATUS_AFTER=")):
            # Full-process status includes prefill/warmup/post-mixed work.
            # Keep it in the private session log only; report diagnostics come
            # from io-replay's exact timed kernel_write_path snapshots.
            continue
        elif current is not None and line.startswith(
                "PASS_OWNED_RAM_PAIR_ASYNC_PREPARE="):
            current["status"] = "PASS"
            current = None
        elif current is not None and line.startswith(
                "PASS_ASYNC_LOWER_IO_OVERLAP_STARTS="):
            current["overlap_starts"] = int(line.rsplit("=", 1)[-1])
        elif current is not None and line.startswith(
                "PASS_ASYNC_PREPARATION_ACTIVITY="):
            match = re.fullmatch(
                r"PASS_ASYNC_PREPARATION_ACTIVITY="
                r"producer_lower_write_overlap:(\d+) submitter_pages:(\d+)",
                line)
            if match:
                current["overlap_starts"] = int(match.group(1))
                current["submitter_prepared_pages"] = int(match.group(2))
        elif current is not None and line.startswith("{"):
            try:
                obj = json.loads(line)
            except (ValueError, TypeError):
                continue
            if obj.get("candidate") in ("off", "swapz") and \
                    obj.get("verdict") == "PASS":
                candidate = obj["candidate"]
                rates = obj.get("throughput_mbps") or {}
                lower = obj.get("lower_io") or {}
                # Only aggregate numeric values; exclude paths, host IDs,
                # UUIDs, device serials, mounted swap inventory and timing logs.
                current["arms"][candidate] = {
                    "source_sha": obj.get("source_sha"),
                    "fixture_sha256": obj.get("fixture_sha256"),
                    "trace_sha256": obj.get("trace_sha256"),
                    "input_write_mbps": rates.get("logical_write_mbps"),
                    "output_lower_write_mbps": rates.get("lower_write_mbps"),
                    "swap_in_read_mbps": rates.get("logical_read_mbps"),
                    "swap_in_read_p95_ms": (obj.get("read_p95_ns") / 1e6
                                            if isinstance(obj.get("read_p95_ns"), (int, float))
                                            else 0.0),
                    "swap_in_read_p99_ms": (obj.get("read_p99_ns") / 1e6
                                            if isinstance(obj.get("read_p99_ns"), (int, float))
                                            else 0.0),
                    "write_p99_ms": (obj.get("write_p99_ns") / 1e6
                                     if isinstance(obj.get("write_p99_ns"), (int, float))
                                     else 0.0),
                    "lower_write_bytes": lower.get("lower_write_bytes"),
                    "lower_write_requests": lower.get("lower_write_requests"),
                    "lower_read_bytes": lower.get("lower_read_bytes"),
                    "lower_read_requests": lower.get("lower_read_requests"),
                    "verified_pages": obj.get("verified_pages"),
                    "logical_read_bytes": rates.get("logical_read_bytes"),
                    "logical_write_bytes": rates.get("logical_write_bytes"),
                    "seconds": obj.get("seconds"),
                    "mixed_replay_cpu_user_s": obj.get("mixed_replay_cpu_user_s"),
                    "mixed_replay_cpu_system_s": obj.get("mixed_replay_cpu_system_s"),
                    "mixed_replay_peak_rss_kb": obj.get("mixed_replay_peak_rss_kb"),
                    "lower_inflight": lower_inflight_record(obj),
                    "host_cpu": host_cpu_record(obj),
                    "workload_opportunity": workload_opportunity_record(obj),
                    "kernel_write_path": obj.get("kernel_write_path"),
                    "lane_gap": lane_gap_record(obj.get("kernel_write_path")),
                    "kernel_read_path": obj.get("kernel_read_path"),
                    "packed_read": None,
                }
                packed = obj.get("packed_read")
                if isinstance(packed, dict):
                    measures = {}
                    for mode in ("sequential", "seeded_random"):
                        phase = packed.get("passes", {}).get(mode) or {}
                        lower_read = phase.get("lower_io") or {}
                        measures[mode] = {
                            "logical_bytes": phase.get("logical_bytes"),
                            "verified_pages": phase.get("verified_pages"),
                            "verified_image_sha256": phase.get("verified_image_sha256"),
                            "seconds": phase.get("seconds"),
                            "useful_read_mbps": phase.get("useful_read_mbps"),
                            "read_p99_ms": phase.get("read_p99_ms"),
                            "host_cpu": host_cpu_record(phase),
                            "lower_read_bytes": lower_read.get("lower_read_bytes"),
                            "lower_read_requests": lower_read.get("lower_read_requests"),
                            "kernel_read_path": phase.get("kernel_read_path"),
                            "replay_cpu_user_s": phase.get("replay_cpu_user_s"),
                            "replay_cpu_system_s": phase.get("replay_cpu_system_s"),
                            "replay_peak_rss_kb": phase.get("replay_peak_rss_kb")
                        }
                    current["arms"][candidate]["packed_read"] = {
                        "logical_bytes": packed.get("logical_bytes"),
                        "logical_image_sha256": packed.get("logical_image_sha256"),
                        "packed_saved_blocks": packed.get("packed_saved_blocks"),
                        "qualification": packed.get("qualification"),
                        "passes": measures,
                    }
                if obj.get("source_sha"):
                    current["source_sha"] = obj["source_sha"]
                if obj.get("fixture_sha256"):
                    current["fixture_sha256"] = obj["fixture_sha256"]
                if obj.get("trace_sha256"):
                    current["trace_sha256"] = obj["trace_sha256"]
    return sessions




def parse_storage_envelope_sessions(output):
    """Parse directional modern-storage off/swapz pairs without host identity."""
    sessions, current = [], None
    start_re = re.compile(
        r"START_STORAGE_ENVELOPE=(sd_card|sata_ssd|nvme_gen4|nvme_gen5)")
    pass_re = re.compile(
        r"PASS_STORAGE_ENVELOPE=(sd_card|sata_ssd|nvme_gen4|nvme_gen5)")
    model_re = re.compile(
        r"PASS_RAM_MODEL_LOWER_MBPS=(\d+) COMPLETION_NSEC=(\d+) "
        r"IRQMODE=(\d+) QUEUE_MODE=(\d+) SUBMIT_QUEUES=(\d+) "
        r"HW_QUEUE_DEPTH=(\d+)")
    for raw in output.splitlines():
        line = raw.strip()
        match = start_re.fullmatch(line)
        if match:
            current = {
                "envelope": match.group(1),
                "delta64_rescue": PRODUCTION_DELTA64_RESCUE,
                "offered_qd": 32,
                "status": "INCOMPLETE",
                "device_model": None,
                "arms": {},
            }
            sessions.append(current)
            continue
        match = pass_re.fullmatch(line)
        if match:
            if current is not None and current["envelope"] == match.group(1):
                current["status"] = "PASS"
            current = None
            continue
        if current is None:
            continue
        match = model_re.fullmatch(line)
        if match:
            current["device_model"] = {
                "cap_mib_s": int(match.group(1)),
                "completion_nsec": int(match.group(2)),
                "irqmode": int(match.group(3)),
                "queue_mode": int(match.group(4)),
                "submit_queues": int(match.group(5)),
                "hw_queue_depth": int(match.group(6)),
                "purpose": STORAGE_ENVELOPE_SPECS[
                    current["envelope"]]["purpose"],
            }
            continue
        if not line.startswith("{"):
            continue
        try:
            obj = json.loads(line)
        except (ValueError, TypeError):
            continue
        candidate = obj.get("candidate")
        if candidate not in ("off", "swapz") or obj.get("verdict") != "PASS":
            continue
        rates = obj.get("throughput_mbps") or {}
        lower = obj.get("lower_io") or {}
        current["arms"][candidate] = {
            "source_sha": obj.get("source_sha"),
            "fixture_sha256": obj.get("fixture_sha256"),
            "trace_sha256": obj.get("trace_sha256"),
            "input_write_mbps": rates.get("logical_write_mbps"),
            "input_read_mbps": rates.get("logical_read_mbps"),
            "lower_write_bytes": lower.get("lower_write_bytes"),
            "lower_write_requests": lower.get("lower_write_requests"),
            "lower_read_bytes": lower.get("lower_read_bytes"),
            "lower_read_requests": lower.get("lower_read_requests"),
            "write_p99_ms": (obj.get("write_p99_ns") / 1e6
                             if isinstance(obj.get("write_p99_ns"), (int, float))
                             else 0.0),
            "read_p99_ms": (obj.get("read_p99_ns") / 1e6
                            if isinstance(obj.get("read_p99_ns"), (int, float))
                            else 0.0),
            "seconds": obj.get("seconds"),
            "replay_engine": obj.get("replay_engine"),
            "lower_inflight": lower_inflight_record(obj),
            "host_cpu": host_cpu_record(obj),
            "kernel_write_path": obj.get("kernel_write_path"),
            "lane_gap": lane_gap_record(obj.get("kernel_write_path")),
        }
    return sessions



def storage_envelope_verdict(sessions):
    expected = set(STORAGE_ENVELOPE_ORDER)
    if len(sessions) != len(expected):
        return {"overall": "INCOMPLETE",
                "reason": "four production-policy storage-envelope sessions required"}
    observed = {row.get("envelope") for row in sessions}
    if observed != expected or len(observed) != len(sessions):
        return {"overall": "INCONCLUSIVE",
                "reason": "storage-envelope model matrix mismatch"}

    rows = []
    for session in sessions:
        envelope = session["envelope"]
        expected_model = STORAGE_ENVELOPE_SPECS[envelope]
        model = session.get("device_model") or {}
        if (session.get("status") != "PASS" or
                any(model.get(key) != expected_model[key] for key in (
                    "cap_mib_s", "completion_nsec", "irqmode", "queue_mode",
                    "submit_queues", "hw_queue_depth"))):
            return {"overall": "INCONCLUSIVE",
                    "reason": f"{envelope} service envelope was incomplete or changed"}
        arms = session.get("arms") or {}
        if set(arms) != {"off", "swapz"}:
            return {"overall": "INCOMPLETE",
                    "reason": f"{envelope} missing raw/off or swapz arm"}
        off, swapz = arms["off"], arms["swapz"]
        if (off.get("replay_engine") != "native-c" or
                swapz.get("replay_engine") != "native-c"):
            return {"overall": "INCONCLUSIVE",
                    "reason": f"{envelope} did not use the native replay engine"}
        if (off.get("source_sha") != swapz.get("source_sha") or
                off.get("fixture_sha256") != swapz.get("fixture_sha256") or
                off.get("trace_sha256") != swapz.get("trace_sha256")):
            return {"overall": "INCONCLUSIVE",
                    "reason": f"{envelope} did not compare identical source/work"}
        kernel = swapz.get("kernel_write_path") or {}
        if kernel.get("delta64_rescue") != PRODUCTION_DELTA64_RESCUE:
            return {"overall": "INCONCLUSIVE",
                    "reason": f"{envelope} did not use the production compression stack"}
        numeric = (
            off.get("input_write_mbps"), swapz.get("input_write_mbps"),
            off.get("lower_write_bytes"), swapz.get("lower_write_bytes"),
            off.get("lower_write_requests"), swapz.get("lower_write_requests"),
            swapz.get("seconds"),
        )
        if any(type(value) not in (int, float) or not math.isfinite(value) or
               value <= 0 for value in numeric):
            return {"overall": "INCONCLUSIVE",
                    "reason": f"{envelope} missing positive throughput/lower-I/O evidence"}

        byte_speedup = off["lower_write_bytes"] / swapz["lower_write_bytes"]
        request_speedup = (
            off["lower_write_requests"] / swapz["lower_write_requests"])
        useful_speedup = swapz["input_write_mbps"] / off["input_write_mbps"]
        capture = ((useful_speedup - 1.0) / (byte_speedup - 1.0)
                   if byte_speedup > 1.0 else None)
        inflight = swapz.get("lower_inflight") or {}
        elapsed_ns = swapz["seconds"] * 1e9

        def wall_fraction(field):
            value = kernel.get(field)
            return (value / elapsed_ns
                    if type(value) in (int, float) and value >= 0 else None)

        samples = kernel.get("prep_lower_write_samples")
        start_queued = kernel.get("prep_lower_write_start_queued")
        end_queued = kernel.get("prep_lower_write_end_queued")
        start_nonempty = kernel.get("prep_lower_write_start_nonempty")
        end_nonempty = kernel.get("prep_lower_write_end_nonempty")
        if not all(type(value) is int and value >= 0 for value in (
                samples, start_queued, end_queued, start_nonempty,
                end_nonempty)):
            samples = start_queued = end_queued = start_nonempty = end_nonempty = 0

        rows.append({
            "envelope": envelope,
            "delta64_rescue": session["delta64_rescue"],
            "offered_qd": 32,
            "device_model": model,
            "device_limits": device_model_limits(expected_model, offered_qd=32),
            "replay_engine": swapz.get("replay_engine"),
            "byte_speedup": byte_speedup,
            "request_speedup": request_speedup,
            "useful_write_speedup": useful_speedup,
            "bandwidth_opportunity_capture_fraction": capture,
            "swapz_write_depth_peak": inflight.get("write_peak"),
            "swapz_write_depth_mean": inflight.get("write_time_weighted"),
            "k1_ready_wait_windows": kernel.get("k1_ready_wait_windows"),
            "k1_ready_wait_max_records": kernel.get("k1_ready_wait_max_records"),
            "k1_ready_wait_fraction": wall_fraction("k1_ready_wait_wall_ns"),
            "run_slot_active_fraction": wall_fraction("pipeline_active_wall_ns"),
            "post_lower_hold_fraction": wall_fraction("pipeline_post_lower_wall_ns"),
            "preparation_wait_fraction": wall_fraction("prep_wait_wall_ns"),
            "commit_nonio_fraction": wall_fraction("window_commit_nonio_wall_ns"),
            "plan_fraction": wall_fraction("engine_plan_wall_ns"),
            "pack_fraction": wall_fraction("engine_pack_wall_ns"),
            "publish_fraction": wall_fraction("engine_publish_wall_ns"),
            "publish_crc_fraction": wall_fraction("engine_publish_crc_wall_ns"),
            "prep_queue_start_mean": (start_queued / samples if samples else 0.0),
            "prep_queue_end_mean": (end_queued / samples if samples else 0.0),
            "prep_queue_start_nonempty_fraction": (
                start_nonempty / samples if samples else 0.0),
            "prep_queue_end_nonempty_fraction": (
                end_nonempty / samples if samples else 0.0),
        })
    rows.sort(key=lambda row: STORAGE_ENVELOPE_ORDER.index(row["envelope"]))
    return {
        "overall": "PASS_DIRECTIONAL_STORAGE_ENVELOPES",
        "scope": "SYNTHETIC_NULL_BLK_DIRECTIONAL_NOT_PHYSICAL_MEDIA",
        "rows": rows,
    }


def parse_read_coalesce_ab(output):
    """Parse five matched fast-model rounds varying only ID63 coalescing."""
    sessions, current = [], None
    for line in output.splitlines():
        line = line.strip()
        match = re.fullmatch(r"START_READ_COALESCE_AB=([01])", line)
        if match:
            current = {"read_coalesce": int(match.group(1)),
                       "status": "INCOMPLETE", "order": "unknown",
                       "device_model": None, "swapz": None}
            sessions.append(current)
            continue
        if current is None:
            continue
        if line.startswith("REPLAY_ORDER="):
            current["order"] = line.partition("=")[2].strip()
        elif line.startswith("PASS_RAM_MODEL_LOWER_MBPS="):
            model = re.fullmatch(
                r"PASS_RAM_MODEL_LOWER_MBPS=(\d+) COMPLETION_NSEC=(\d+) IRQMODE=(\d+) QUEUE_MODE=(\d+) SUBMIT_QUEUES=(\d+) HW_QUEUE_DEPTH=(\d+)",
                line)
            if model:
                current["device_model"] = {
                    "cap_mib_s": int(model.group(1)),
                    "completion_nsec": int(model.group(2)),
                    "irqmode": int(model.group(3)),
                    "queue_mode": int(model.group(4)),
                    "submit_queues": int(model.group(5)),
                    "hw_queue_depth": int(model.group(6)),
                }
        elif line.startswith("{"):
            try:
                obj = json.loads(line)
            except (ValueError, TypeError):
                continue
            if obj.get("candidate") != "swapz" or obj.get("verdict") != "PASS":
                continue
            packed = obj.get("packed_read") or {}
            passes = {}
            for mode in ("sequential", "seeded_random"):
                phase = (packed.get("passes") or {}).get(mode) or {}
                lower = phase.get("lower_io") or {}
                passes[mode] = {
                    "logical_bytes": phase.get("logical_bytes"),
                    "verified_pages": phase.get("verified_pages"),
                    "verified_image_sha256": phase.get("verified_image_sha256"),
                    "useful_read_mbps": phase.get("useful_read_mbps"),
                    "read_p99_ms": phase.get("read_p99_ms"),
                    "host_cpu": host_cpu_record(phase),
                    "lower_read_bytes": lower.get("lower_read_bytes"),
                    "lower_read_requests": lower.get("lower_read_requests"),
                    "kernel_read_path": phase.get("kernel_read_path"),
                }
            current["swapz"] = {
                "source_sha": obj.get("source_sha"),
                "fixture_sha256": obj.get("fixture_sha256"),
                "trace_sha256": obj.get("trace_sha256"),
                "logical_image_sha256": packed.get("logical_image_sha256"),
                "packed_saved_blocks": packed.get("packed_saved_blocks"),
                "passes": passes,
            }
        else:
            done = re.fullmatch(r"PASS_READ_COALESCE_AB=([01])", line)
            if done and int(done.group(1)) == current["read_coalesce"]:
                current["status"] = "PASS"
                current = None
    return sessions


def read_coalesce_failure_rounds(sessions):
    """Format only bounded measured merge-on counters for a failed A/B gate.

    The fields are source-controlled nonnegative counters. Do not print raw
    workload rows, device names, report JSON, or successful-run chatter.
    """
    lines = []
    fields = (
        "parallel_read_coalesced_pairs",
        "parallel_read_pairs",
        "parallel_read_adjacent_extent_pairs",
        "parallel_read_coalesce_skip_gap",
        "parallel_read_coalesce_skip_cached",
        "parallel_read_coalesce_skip_noncontig_slot",
        "parallel_read_adjacent_chain_3plus",
        "parallel_read_coalesce_skip_other",
    )
    for index, session in enumerate(sessions[:10], 1):
        if not isinstance(session, dict) or session.get("read_coalesce") != 1:
            continue
        swapz = session.get("swapz")
        passes = swapz.get("passes") if isinstance(swapz, dict) else None
        for mode, label in (("sequential", "seq"), ("seeded_random", "rand")):
            phase = passes.get(mode) if isinstance(passes, dict) else None
            kernel = (phase.get("kernel_read_path")
                      if isinstance(phase, dict) else None)
            if not isinstance(kernel, dict) or any(
                    type(kernel.get(field)) is not int or
                    not 0 <= kernel[field] <= 1000000000
                    for field in fields):
                lines.append(f"        round={index} {label}: counters=unavailable")
                continue
            (merged, parallel, adjacent, gap, cached, noncontig,
             chains3, other) = (kernel[field] for field in fields)
            lines.append(
                f"        round={index} {label}: merged={merged} "
                f"parallel={parallel} adjacent={adjacent}")
            lines.append(
                f"        round={index} {label}: gap={gap} cached={cached} "
                f"noncontig={noncontig}")
            lines.append(
                f"        round={index} {label}: chain3={chains3} other={other}")
    return lines


def read_coalesce_ab_verdict(sessions):
    """Validate five same-cache rounds varying only ID63 with the off arm on ordinary FIFO."""
    try:
        pairs = matched_binary_pairs(sessions, "read_coalesce")
    except ValueError as exc:
        return {"overall": "INCOMPLETE", "reason": str(exc)}
    expected = MODEL_SPECS["ssd_emulated"]
    for index, row in enumerate(sessions):
        if row.get("status") != "PASS" or row.get("order") != (
                "swapz-first" if index % 2 else "off-first"):
            return {"overall": "INCOMPLETE",
                    "reason": "adjacent-range READ confirmation order/status mismatch"}
        model = row.get("device_model")
        if not isinstance(model, dict) or any(model.get(key) != expected[key]
                for key in ("cap_mib_s", "completion_nsec", "irqmode",
                            "queue_mode", "submit_queues", "hw_queue_depth")):
            return {"overall": "INCOMPLETE",
                    "reason": "adjacent-range READ confirmation device model mismatch"}
        arm = row.get("swapz")
        if not isinstance(arm, dict) or not re.fullmatch(
                r"[0-9a-f]{40}", str(arm.get("source_sha", ""))):
            return {"overall": "INCOMPLETE",
                    "reason": "adjacent-range READ confirmation source missing"}
        if not isinstance(arm.get("packed_saved_blocks"), int) or \
                arm["packed_saved_blocks"] <= 0:
            return {"overall": "INCOMPLETE",
                    "reason": "adjacent-range READ packed population missing"}
        for mode in ("sequential", "seeded_random"):
            phase = arm["passes"].get(mode)
            if not isinstance(phase, dict) or \
                    phase.get("logical_bytes") != 4194304 or \
                    phase.get("verified_pages") != 1024:
                return {"overall": "INCOMPLETE",
                        "reason": "adjacent-range READ packed verification incomplete"}
            if any(not isinstance(phase.get(key), (int, float)) or
                   phase[key] < 0 for key in
                   ("useful_read_mbps", "read_p99_ms",
                    "lower_read_bytes", "lower_read_requests")):
                return {"overall": "INCOMPLETE",
                        "reason": "adjacent-range READ metrics missing"}
            kernel = phase.get("kernel_read_path")
            if not isinstance(kernel, dict) or any(
                    type(kernel.get(name)) is not int or kernel[name] < 0
                    for name in KERNEL_READ_FIELDS) or not read_metadata_counters_consistent(kernel):
                return {"overall": "INCOMPLETE",
                        "reason": "adjacent-range READ kernel telemetry missing"}
            if not row["read_coalesce"] and any(kernel[field] for field in (
                    "parallel_read_adjacent_extent_pairs",
                    "parallel_read_adjacent_extent_blocks",
                    "parallel_read_adjacent_chain_3plus",
                    "parallel_read_coalesced_pairs",
                    "parallel_read_coalesced_reqs_saved",
                    "parallel_read_coalesced_blocks",
                    "parallel_read_coalesce_extra_blocks",
                    "parallel_read_coalesce_skip_cached",
                    "parallel_read_coalesce_skip_noncontig_slot",
                    "parallel_read_coalesce_skip_gap",
                    "parallel_read_coalesce_skip_other")):
                return {"overall": "INCOMPLETE",
                        "reason": "merge-off arm executed adjacent-range READ coalescing"}
        if row["read_coalesce"] and not arm["passes"]["sequential"][
                "kernel_read_path"]["parallel_read_coalesced_pairs"]:
            # The source-bound per-round gate remains mandatory. Emit
            # path-free measured counters here so a failed make test does
            # not require an operator to manually mine its report JSON.
            sequential = arm["passes"]["sequential"]["kernel_read_path"]
            return {
                "overall": "INCOMPLETE",
                "reason": (
                    "merge-on arm executed no sequential READ coalescing; "
                    f"round={index + 1} "
                    f"parallel={sequential['parallel_read_pairs']} "
                    f"adjacent={sequential['parallel_read_adjacent_extent_pairs']} "
                    f"gap={sequential['parallel_read_coalesce_skip_gap']} "
                    f"cached={sequential['parallel_read_coalesce_skip_cached']} "
                    f"noncontig={sequential['parallel_read_coalesce_skip_noncontig_slot']}"
                ),
            }
        if row["read_coalesce"] and any(
                arm["passes"][mode]["kernel_read_path"][
                    "parallel_read_coalesce_skip_other"]
                for mode in ("sequential", "seeded_random")):
            return {"overall": "INCOMPLETE",
                    "reason": "merge-on arm hit an unexpected READ merge skip reason"}
    if len({row["swapz"]["source_sha"] for row in sessions}) != 1 or \
            len({row["swapz"]["fixture_sha256"] for row in sessions}) != 1 or \
            len({row["swapz"]["trace_sha256"] for row in sessions}) != 1 or \
            len({row["swapz"]["logical_image_sha256"] for row in sessions}) != 1:
        return {"overall": "INCONCLUSIVE",
                "reason": "adjacent-range READ confirmation provenance mismatch"}

    modes = {}
    for enabled in (0, 1):
        rows = [row["swapz"] for row in sessions
                if row["read_coalesce"] == enabled]
        passes = {}
        for mode in ("sequential", "seeded_random"):
            phases = [row["passes"][mode] for row in rows]
            passes[mode] = {
                "useful_read_mbps":
                    statistics.mean(p["useful_read_mbps"] for p in phases),
                "read_p99_ms":
                    statistics.mean(p["read_p99_ms"] for p in phases),
                "lower_read_bytes":
                    statistics.mean(p["lower_read_bytes"] for p in phases),
                "lower_read_requests":
                    statistics.mean(p["lower_read_requests"] for p in phases),
            }
            for field in (
                    "parallel_read_pairs",
                    "parallel_read_same_extent_pairs",
                    "parallel_read_distinct_extent_pairs",
                    "parallel_read_adjacent_extent_pairs",
                    "parallel_read_adjacent_extent_blocks",
                    "parallel_read_coalesced_pairs",
                    "parallel_read_coalesced_reqs_saved",
                    "parallel_read_coalesced_blocks",
                    "parallel_read_coalesce_extra_blocks",
                    "parallel_read_coalesce_skip_cached",
                    "parallel_read_coalesce_skip_noncontig_slot",
                    "parallel_read_coalesce_skip_gap",
                    "parallel_read_coalesce_skip_other"):
                passes[mode][field] = statistics.mean(
                    p["kernel_read_path"][field] for p in phases)
        modes[str(enabled)] = passes

    paired = {}
    for mode in ("sequential", "seeded_random"):
        p99, throughput, lower_bytes, lower_requests = [], [], [], []
        for pair in pairs:
            off = pair[0]["swapz"]["passes"][mode]
            on = pair[1]["swapz"]["passes"][mode]
            if not off["read_p99_ms"] or not off["useful_read_mbps"] or \
                    not off["lower_read_bytes"] or not off["lower_read_requests"]:
                return {"overall": "INCOMPLETE",
                        "reason": "adjacent-range READ confirmation has a zero denominator"}
            p99.append(on["read_p99_ms"] / off["read_p99_ms"] - 1.0)
            throughput.append(
                on["useful_read_mbps"] / off["useful_read_mbps"] - 1.0)
            lower_bytes.append(
                on["lower_read_bytes"] / off["lower_read_bytes"] - 1.0)
            lower_requests.append(
                on["lower_read_requests"] / off["lower_read_requests"] - 1.0)
        paired[mode] = {
            "p99_change_fraction": paired_ci95(p99),
            "throughput_change_fraction": paired_ci95(throughput),
            "lower_bytes_change_fraction": paired_ci95(lower_bytes),
            "lower_requests_change_fraction": paired_ci95(lower_requests),
        }
    return {
        "overall": "PASS_READ_COALESCE_AB_CONFIRMATION",
        "matched_pairs": 5,
        "confidence": "PAIRED_95PCT_CI_REPORTED",
        "device_model": expected,
        "modes": modes,
        "paired": paired,
        "interpretation":
            "SAME_SOURCE_ID63_TOGGLE_COMMON_INDEPENDENT_FANOUT_SYNTHETIC_RAM_ONLY",
    }



def _parse_sd_read_toggle_ab(output, start_marker, pass_marker, field):
    """Parse one five-pair depth-one READ isolation with one binary toggle."""
    sessions, current = [], None
    start_re = re.compile(re.escape(start_marker) + r"=([01])")
    pass_re = re.compile(re.escape(pass_marker) + r"=([01])")
    for line in output.splitlines():
        line = line.strip()
        match = start_re.fullmatch(line)
        if match:
            current = {field: int(match.group(1)), "status": "INCOMPLETE",
                       "order": "unknown", "device_model": None, "swapz": None}
            sessions.append(current)
            continue
        if current is None:
            continue
        if line.startswith("REPLAY_ORDER="):
            current["order"] = line.partition("=")[2].strip()
        elif line.startswith("PASS_RAM_MODEL_LOWER_MBPS="):
            model = re.fullmatch(
                r"PASS_RAM_MODEL_LOWER_MBPS=(\d+) COMPLETION_NSEC=(\d+) IRQMODE=(\d+) QUEUE_MODE=(\d+) SUBMIT_QUEUES=(\d+) HW_QUEUE_DEPTH=(\d+)",
                line)
            if model:
                current["device_model"] = {
                    "cap_mib_s": int(model.group(1)),
                    "completion_nsec": int(model.group(2)),
                    "irqmode": int(model.group(3)),
                    "queue_mode": int(model.group(4)),
                    "submit_queues": int(model.group(5)),
                    "hw_queue_depth": int(model.group(6)),
                }
        elif line.startswith("{"):
            try:
                obj = json.loads(line)
            except (ValueError, TypeError):
                continue
            if obj.get("candidate") != "swapz" or obj.get("verdict") != "PASS":
                continue
            packed = obj.get("packed_read") or {}
            passes = {}
            for mode in ("sequential", "seeded_random"):
                phase = (packed.get("passes") or {}).get(mode) or {}
                lower = phase.get("lower_io") or {}
                passes[mode] = {
                    "logical_bytes": phase.get("logical_bytes"),
                    "verified_pages": phase.get("verified_pages"),
                    "verified_image_sha256": phase.get("verified_image_sha256"),
                    "useful_read_mbps": phase.get("useful_read_mbps"),
                    "read_p99_ms": phase.get("read_p99_ms"),
                    "host_cpu": host_cpu_record(phase),
                    "lower_read_bytes": lower.get("lower_read_bytes"),
                    "lower_read_requests": lower.get("lower_read_requests"),
                    "kernel_read_path": phase.get("kernel_read_path"),
                }
            current["swapz"] = {
                "source_sha": obj.get("source_sha"),
                "fixture_sha256": obj.get("fixture_sha256"),
                "trace_sha256": obj.get("trace_sha256"),
                "logical_image_sha256": packed.get("logical_image_sha256"),
                "packed_saved_blocks": packed.get("packed_saved_blocks"),
                "passes": passes,
            }
        else:
            done = pass_re.fullmatch(line)
            if done and int(done.group(1)) == current[field]:
                current["status"] = "PASS"
                current = None
    return sessions


def parse_sd_read_coalesce_ab(output):
    return _parse_sd_read_toggle_ab(
        output, "START_SD_READ_COALESCE_AB", "PASS_SD_READ_COALESCE_AB",
        "read_coalesce")


def _sd_read_ab_verdict(sessions, field, kind):
    """Validate a five-pair hwq=1 READ isolation and report paired CIs."""
    try:
        pairs = matched_binary_pairs(sessions, field)
    except ValueError as exc:
        return {"overall": "INCOMPLETE", "reason": str(exc)}
    expected = MODEL_SPECS["sd_emulated"]
    for index, row in enumerate(sessions):
        if row.get("status") != "PASS" or row.get("order") != (
                "swapz-first" if index % 2 else "off-first"):
            return {"overall": "INCOMPLETE",
                    "reason": f"SD {kind} order/status mismatch"}
        model = row.get("device_model")
        if not isinstance(model, dict) or any(model.get(key) != expected[key]
                for key in ("cap_mib_s", "completion_nsec", "irqmode",
                            "queue_mode", "submit_queues", "hw_queue_depth")):
            return {"overall": "INCOMPLETE",
                    "reason": f"SD {kind} device model mismatch"}
        arm = row.get("swapz")
        if not isinstance(arm, dict) or not re.fullmatch(
                r"[0-9a-f]{40}", str(arm.get("source_sha", ""))):
            return {"overall": "INCOMPLETE",
                    "reason": f"SD {kind} source missing"}
        if not isinstance(arm.get("packed_saved_blocks"), int) or \
                arm["packed_saved_blocks"] <= 0:
            return {"overall": "INCOMPLETE",
                    "reason": f"SD {kind} packed population missing"}
        for mode in ("sequential", "seeded_random"):
            phase = arm["passes"].get(mode)
            if not isinstance(phase, dict) or \
                    phase.get("logical_bytes") != 4194304 or \
                    phase.get("verified_pages") != 1024:
                return {"overall": "INCOMPLETE",
                        "reason": f"SD {kind} packed read incomplete"}
            if any(not isinstance(phase.get(key), (int, float)) or
                   phase[key] < 0 for key in
                   ("useful_read_mbps", "read_p99_ms",
                    "lower_read_bytes", "lower_read_requests")):
                return {"overall": "INCOMPLETE",
                        "reason": f"SD {kind} metrics missing"}
            kernel = phase.get("kernel_read_path")
            if not isinstance(kernel, dict) or any(
                    type(kernel.get(name)) is not int or kernel[name] < 0
                    for name in KERNEL_READ_FIELDS) or not read_metadata_counters_consistent(kernel):
                return {"overall": "INCOMPLETE",
                        "reason": f"SD {kind} C telemetry missing"}
            if kernel["parallel_read_coalesce_skip_other"]:
                return {"overall": "INCOMPLETE",
                        "reason": f"SD {kind} hit unexpected coalesce skip reason"}
        seq_kernel = arm["passes"]["sequential"]["kernel_read_path"]
        if not row[field] and any(
                arm["passes"][mode]["kernel_read_path"][name]
                for mode in ("sequential", "seeded_random")
                for name in (
                    "parallel_read_adjacent_extent_pairs",
                    "parallel_read_adjacent_extent_blocks",
                    "parallel_read_adjacent_chain_3plus",
                    "parallel_read_coalesced_pairs",
                    "parallel_read_coalesced_reqs_saved",
                    "parallel_read_coalesced_blocks",
                    "parallel_read_coalesce_extra_blocks",
                    "parallel_read_coalesce_skip_cached",
                    "parallel_read_coalesce_skip_noncontig_slot",
                    "parallel_read_coalesce_skip_gap",
                    "parallel_read_coalesce_skip_other")):
            return {"overall": "INCOMPLETE",
                    "reason": "serial-depth merge-off arm executed a retired grouped READ path"}
        if row[field] and not seq_kernel["parallel_read_coalesced_pairs"]:
            return {"overall": "INCOMPLETE",
                    "reason": "serial-depth merge-on arm executed no sequential READ coalescing"}
    if len({row["swapz"]["source_sha"] for row in sessions}) != 1 or \
            len({row["swapz"]["fixture_sha256"] for row in sessions}) != 1 or \
            len({row["swapz"]["trace_sha256"] for row in sessions}) != 1 or \
            len({row["swapz"]["logical_image_sha256"] for row in sessions}) != 1:
        return {"overall": "INCONCLUSIVE",
                "reason": f"SD {kind} provenance mismatch"}

    modes = {}
    for enabled in (0, 1):
        rows = [row["swapz"] for row in sessions if row[field] == enabled]
        passes = {}
        for mode in ("sequential", "seeded_random"):
            phases = [row["passes"][mode] for row in rows]
            passes[mode] = {
                "useful_read_mbps":
                    statistics.mean(p["useful_read_mbps"] for p in phases),
                "read_p99_ms":
                    statistics.mean(p["read_p99_ms"] for p in phases),
                "lower_read_bytes":
                    statistics.mean(p["lower_read_bytes"] for p in phases),
                "lower_read_requests":
                    statistics.mean(p["lower_read_requests"] for p in phases),
            }
            for name in KERNEL_READ_FIELDS:
                passes[mode][name] = statistics.mean(
                    p["kernel_read_path"][name] for p in phases)
        modes[str(enabled)] = passes

    paired = {}
    for mode in ("sequential", "seeded_random"):
        req, p99, throughput, lower_bytes = [], [], [], []
        for pair in pairs:
            off = pair[0]["swapz"]["passes"][mode]
            on = pair[1]["swapz"]["passes"][mode]
            if not off["lower_read_requests"] or not off["read_p99_ms"] or \
                    not off["useful_read_mbps"] or not off["lower_read_bytes"]:
                return {"overall": "INCOMPLETE",
                        "reason": f"SD {kind} zero denominator"}
            req.append(on["lower_read_requests"] /
                       off["lower_read_requests"] - 1.0)
            p99.append(on["read_p99_ms"] / off["read_p99_ms"] - 1.0)
            throughput.append(on["useful_read_mbps"] /
                              off["useful_read_mbps"] - 1.0)
            lower_bytes.append(on["lower_read_bytes"] /
                               off["lower_read_bytes"] - 1.0)
        paired[mode] = {
            "lower_requests_change_fraction": paired_ci95(req),
            "p99_change_fraction": paired_ci95(p99),
            "throughput_change_fraction": paired_ci95(throughput),
            "lower_bytes_change_fraction": paired_ci95(lower_bytes),
        }
    return {
        "overall": "PASS_SD_READ_COALESCE_AB_CONFIRMATION",
        "matched_pairs": 5,
        "confidence": "PAIRED_95PCT_CI_REPORTED",
        "device_model": expected,
        "modes": modes,
        "paired": paired,
        "interpretation":
            "SAME_SOURCE_HWQ1_ID63_TOGGLE_COMMON_INDEPENDENT_FANOUT_SYNTHETIC_RAM",
    }


def sd_read_coalesce_ab_verdict(sessions):
    return _sd_read_ab_verdict(sessions, "read_coalesce", "coalescing")




def parse_write_saturation(output):
    """Parse only the bounded sustained write-only QD pilot."""
    sessions, current, regime = [], None, None
    for line in output.splitlines():
        line = line.strip()
        if line.startswith("START_WRITE_SATURATION_REGIME="):
            regime = line.partition("=")[2]
            current = None
        elif line.startswith("START_WRITE_SATURATION_PAIR_QD="):
            match = re.fullmatch(
                r"START_WRITE_SATURATION_PAIR_QD=(1|4|8|32) ASYNC_PREPARE=([01])",
                line)
            if not match:
                continue
            current = {
                "regime": regime, "qd": int(match.group(1)),
                "async_prepare": int(match.group(2)),
                "status": "INCOMPLETE", "order": "unknown",
                "device_model": None, "arms": {},
            }
            sessions.append(current)
        elif current is not None and line.startswith("REPLAY_ORDER="):
            current["order"] = line.partition("=")[2].strip()
        elif current is not None and line.startswith("PASS_RAM_MODEL_LOWER_MBPS="):
            match = re.fullmatch(
                r"PASS_RAM_MODEL_LOWER_MBPS=(\d+) COMPLETION_NSEC=(\d+) IRQMODE=(\d+) QUEUE_MODE=(\d+) SUBMIT_QUEUES=(\d+) HW_QUEUE_DEPTH=(\d+)",
                line)
            if match:
                current["device_model"] = {
                    "cap_mib_s": int(match.group(1)),
                    "completion_nsec": int(match.group(2)),
                    "irqmode": int(match.group(3)),
                    "queue_mode": int(match.group(4)),
                    "submit_queues": int(match.group(5)),
                    "hw_queue_depth": int(match.group(6)),
                }
        elif current is not None and line.startswith(
                ("SWAPZ_STATUS_BEFORE=", "SWAPZ_STATUS_AFTER=")):
            # Never use full-process window counters for the QD pilot.
            continue
        elif current is not None and line.startswith("{"):
            try:
                obj = json.loads(line)
            except (ValueError, TypeError):
                continue
            if obj.get("candidate") not in ("off", "swapz") or obj.get("verdict") != "PASS":
                continue
            candidate = obj["candidate"]
            rates = obj.get("throughput_mbps") or {}
            lower = obj.get("lower_io") or {}
            current["arms"][candidate] = {
                "source_sha": obj.get("source_sha"),
                "fixture_sha256": obj.get("fixture_sha256"),
                "trace_sha256": obj.get("trace_sha256"),
                "replay_mode": obj.get("replay_mode"),
                "input_write_mbps": rates.get("logical_write_mbps"),
                "output_lower_write_mbps": rates.get("lower_write_mbps"),
                "logical_write_bytes": rates.get("logical_write_bytes"),
                "logical_read_bytes": rates.get("logical_read_bytes"),
                "lower_write_bytes": lower.get("lower_write_bytes"),
                "lower_write_requests": lower.get("lower_write_requests"),
                "lower_read_bytes": lower.get("lower_read_bytes"),
                "lower_read_requests": lower.get("lower_read_requests"),
                "write_p99_ms": (obj.get("write_p99_ns") / 1e6
                                 if isinstance(obj.get("write_p99_ns"), (int, float))
                                 else 0.0),
                "seconds": obj.get("seconds"),
                "cpu_user_s": obj.get("mixed_replay_cpu_user_s"),
                "cpu_system_s": obj.get("mixed_replay_cpu_system_s"),
                "peak_rss_kb": obj.get("mixed_replay_peak_rss_kb"),
                "lower_inflight": lower_inflight_record(obj),
                "host_cpu": host_cpu_record(obj),
                "kernel_write_path": obj.get("kernel_write_path"),
                "lane_gap": lane_gap_record(obj.get("kernel_write_path")),
            }
            for field in ("source_sha", "fixture_sha256", "trace_sha256"):
                if obj.get(field):
                    current[field] = obj[field]
        elif current is not None and line.startswith("PASS_WRITE_SATURATION_PAIR_QD="):
            match = re.fullmatch(
                r"PASS_WRITE_SATURATION_PAIR_QD=(1|4|8|32) ASYNC_PREPARE=([01])",
                line)
            if match and int(match.group(1)) == current["qd"] and \
                    int(match.group(2)) == current["async_prepare"]:
                current["status"] = "PASS"
                current = None
    return sessions


def write_saturation_verdict(sessions):
    """Validate bounded QD controls plus matched fast-QD8/QD32 rounds."""
    regimes = {}
    expected_total = 0
    for regime in MODEL_ORDER:
        rows = [row for row in sessions if row.get("regime") == regime]
        expected_shape = []
        for qd in (1, 4, 8, 32):
            modes = (CONFIRMATION_SEQUENCE
                     if ((regime == "ssd_emulated" and qd in (4, 8, 32)) or
                         (regime == "sd_emulated" and qd == 32))
                     else (0, 1))
            expected_shape.extend((qd, mode) for mode in modes)
        expected_total += len(expected_shape)
        shape = [(row.get("qd"), row.get("async_prepare")) for row in rows]
        if shape != expected_shape:
            return {"overall": "INCOMPLETE",
                    "reason": f"{regime}: write-only evidence shape mismatch"}
        expected = MODEL_SPECS[regime]
        for index, row in enumerate(rows):
            if row.get("status") != "PASS" or                     set(row.get("arms", {})) != {"off", "swapz"}:
                return {"overall": "INCOMPLETE",
                        "reason": f"{regime}: incomplete write-only pair"}
            provenance_error = paired_provenance_error(
                row, f"{regime}: write-only")
            if provenance_error is not None:
                return provenance_error
            if row.get("order") != (
                    "swapz-first" if index % 2 else "off-first"):
                return {"overall": "INCOMPLETE",
                        "reason": f"{regime}: write-only replay order mismatch"}
            model = row.get("device_model")
            if not isinstance(model, dict) or any(
                    model.get(key) != expected[key]
                    for key in ("cap_mib_s", "completion_nsec", "irqmode",
                                "queue_mode", "submit_queues",
                                "hw_queue_depth")):
                return {"overall": "INCOMPLETE",
                        "reason": f"{regime}: write-only device model mismatch"}
            timed = row["arms"].get("swapz", {}).get("kernel_write_path")
            if not isinstance(timed, dict) or any(
                    type(timed.get(field)) is not int or timed[field] < 0
                    for field in KERNEL_WRITE_FIELDS) or                     timed_window_error(timed) is not None:
                return {"overall": "INCOMPLETE",
                        "reason":
                            f"{regime}: write-only timed attribution missing"}
            if timed["delta64_rescue"] != PRODUCTION_DELTA64_RESCUE:
                return {"overall": "INCOMPLETE",
                        "reason": f"{regime}: standard write-only policy mismatch"}
            row["timed_window_delta"] = {
                field: timed[field] for field in TIMED_WINDOW_COUNTER_FIELDS
            }
            row["window_delta"] = {
                field: timed[field] for field in SATURATION_WINDOW_FIELDS
            }
            row["preparation_delta"] = {
                field: timed[field] for field in PREPARATION_FIELDS
            }
            if not row["async_prepare"] and (
                    timed["pipeline_async_runs"] or
                    timed["pipeline_active_wall_ns"]):
                return {"overall": "INCOMPLETE",
                        "reason":
                            f"{regime}: write-only sync arm used async run"}
            for arm in row["arms"].values():
                if arm.get("replay_mode") != "persistent-write":
                    return {"overall": "INCOMPLETE",
                            "reason":
                                f"{regime}: write-only replay is not sustained"}
                required = (
                    "input_write_mbps", "output_lower_write_mbps",
                    "logical_write_bytes", "logical_read_bytes",
                    "lower_write_bytes", "lower_write_requests",
                    "write_p99_ms", "seconds")
                if any(not isinstance(arm.get(key), (int, float))
                       for key in required):
                    return {"overall": "INCOMPLETE",
                            "reason": f"{regime}: write-only metrics missing"}
                if arm["logical_read_bytes"] != 0:
                    return {"overall": "INCOMPLETE",
                            "reason":
                                f"{regime}: write-only trace contained reads"}
                if arm["logical_write_bytes"] <= 0 or                         arm["lower_write_bytes"] <= 0:
                    return {"overall": "INCOMPLETE",
                            "reason":
                                f"{regime}: write-only byte accounting invalid"}
                if lower_inflight_error(arm.get("lower_inflight")) is not None:
                    return {"overall": "INCOMPLETE",
                            "reason":
                                f"{regime}: write-only in-flight invalid"}
            if not re.fullmatch(r"[0-9a-f]{40}",
                                row.get("source_sha", "")):
                return {"overall": "INCONCLUSIVE",
                        "reason":
                            f"{regime}: write-only source SHA unavailable"}
        regimes[regime] = rows
    if len(sessions) != expected_total:
        return {"overall": "INCOMPLETE",
                "reason": "exactly 48 write-only evidence sessions required"}
    if len({row["source_sha"] for row in sessions}) != 1 or \
            len({row.get("fixture_sha256") for row in sessions}) != 1:
        return {"overall": "INCONCLUSIVE",
                "reason": "write-only source/fixture differs"}
    for regime, rows in regimes.items():
        for qd in (1, 4, 8, 32):
            traces = {row.get("trace_sha256") for row in rows
                      if row["qd"] == qd}
            if None in traces or len(traces) != 1:
                return {"overall": "INCONCLUSIVE",
                        "reason":
                            f"{regime}: QD{qd} write-only trace mismatch"}

    summaries = {}
    for regime, rows in regimes.items():
        points = []
        for qd in (1, 4, 8, 32):
            for enabled in (0, 1):
                group = [row for row in rows
                         if row["qd"] == qd and
                         row["async_prepare"] == enabled]
                def arm_mean(candidate, field):
                    return statistics.mean(
                        row["arms"][candidate][field] for row in group)
                def dict_mean(key, fields):
                    return {
                        field: statistics.mean(row[key][field] for row in group)
                        for field in fields
                    }
                lower_fields = tuple(LOWER_INFLIGHT_FIELDS)
                points.append({
                    "qd": qd,
                    "mode": "async" if enabled else "sync",
                    "observations": len(group),
                    "raw_write_mbps": arm_mean("off", "input_write_mbps"),
                    "swapz_write_mbps":
                        arm_mean("swapz", "input_write_mbps"),
                    "swapz_to_raw_write_ratio": statistics.mean(
                        row["arms"]["swapz"]["input_write_mbps"] /
                        row["arms"]["off"]["input_write_mbps"]
                        for row in group),
                    "swapz_logical_to_lower_ratio": statistics.mean(
                        row["arms"]["swapz"]["logical_write_bytes"] /
                        row["arms"]["swapz"]["lower_write_bytes"]
                        for row in group),
                    "raw_lower_write_requests":
                        arm_mean("off", "lower_write_requests"),
                    "swapz_lower_write_requests":
                        arm_mean("swapz", "lower_write_requests"),
                    "raw_write_p99_ms": arm_mean("off", "write_p99_ms"),
                    "swapz_write_p99_ms":
                        arm_mean("swapz", "write_p99_ms"),
                    "timed_window_delta": dict_mean(
                        "timed_window_delta", TIMED_WINDOW_COUNTER_FIELDS),
                    "window_delta":
                        dict_mean("window_delta", SATURATION_WINDOW_FIELDS),
                    "preparation_delta":
                        dict_mean("preparation_delta", PREPARATION_FIELDS),
                    "raw_lower_inflight": {
                        field: statistics.mean(
                            row["arms"]["off"]["lower_inflight"][field]
                            for row in group)
                        for field in lower_fields
                    },
                    "swapz_lower_inflight": {
                        field: statistics.mean(
                            row["arms"]["swapz"]["lower_inflight"][field]
                            for row in group)
                        for field in lower_fields
                    },
                })
        summaries[regime] = points

    paired_results = {}
    for qd in (4, 8, 32):
        fast_rows = [row for row in regimes["ssd_emulated"]
                     if row["qd"] == qd]
        try:
            pairs = matched_binary_pairs(fast_rows, "async_prepare")
        except ValueError as exc:
            return {"overall": "INCOMPLETE",
                    "reason": f"fast QD{qd}: {exc}"}
        throughput, requests, lower_bytes = [], [], []
        for pair in pairs:
            sync = pair[0]["arms"]["swapz"]
            asynchronous = pair[1]["arms"]["swapz"]
            throughput.append(
                asynchronous["input_write_mbps"] /
                sync["input_write_mbps"] - 1.0)
            requests.append(
                asynchronous["lower_write_requests"] /
                sync["lower_write_requests"] - 1.0)
            lower_bytes.append(
                asynchronous["lower_write_bytes"] /
                sync["lower_write_bytes"] - 1.0)
        paired_results[qd] = {
            "throughput_change_fraction": paired_ci95(throughput),
            "lower_requests_change_fraction": paired_ci95(requests),
            "lower_bytes_change_fraction": paired_ci95(lower_bytes),
        }

    serial_qd32_rows = [row for row in regimes["sd_emulated"]
                         if row["qd"] == 32]
    try:
        serial_qd32_pairs = matched_binary_pairs(
            serial_qd32_rows, "async_prepare")
    except ValueError as exc:
        return {"overall": "INCOMPLETE",
                "reason": f"serial QD32: {exc}"}
    serial_throughput, serial_requests, serial_lower_bytes = [], [], []
    for pair in serial_qd32_pairs:
        sync = pair[0]["arms"]["swapz"]
        asynchronous = pair[1]["arms"]["swapz"]
        serial_throughput.append(
            asynchronous["input_write_mbps"] /
            sync["input_write_mbps"] - 1.0)
        serial_requests.append(
            asynchronous["lower_write_requests"] /
            sync["lower_write_requests"] - 1.0)
        serial_lower_bytes.append(
            asynchronous["lower_write_bytes"] /
            sync["lower_write_bytes"] - 1.0)
    serial_qd32_paired = {
        "throughput_change_fraction": paired_ci95(serial_throughput),
        "lower_requests_change_fraction": paired_ci95(serial_requests),
        "lower_bytes_change_fraction": paired_ci95(serial_lower_bytes),
    }

    return {
        "overall": "PASS_WRITE_SATURATION_EVIDENCE",
        "serial_qd32_matched_pairs": 5,
        "fast_qd4_matched_pairs": 5,
        "fast_qd8_matched_pairs": 5,
        "fast_qd32_matched_pairs": 5,
        "replay_mode": "persistent-write",
        "confidence":
            "FAST_QD4_QD8_QD32_AND_SERIAL_QD32_PAIRED_95PCT_CI_QD1_DIRECTIONAL",
        "model_limits": {
            regime: device_model_limits(MODEL_SPECS[regime])
            for regime in MODEL_ORDER
        },
        "fast_qd4_paired": paired_results[4],
        "fast_qd8_paired": paired_results[8],
        "fast_qd32_paired": paired_results[32],
        "serial_qd32_paired": serial_qd32_paired,
        "regimes": summaries,
        "interpretation":
            "SYNTHETIC_RAM_SUSTAINED_FAST_QD4_QD8_QD32_SERIAL_QD32_CONFIRMATION_QD1_DIRECTIONAL",
    }


def mean(items, key):
    vals = [arm[key] for arm in items if isinstance(arm.get(key), (int, float))]
    return statistics.mean(vals) if vals else None


def benchmark_verdicts(sessions):
    """Validate 8 loaded sessions; keep capped/uncapped conclusions separate."""
    regimes = {}
    for regime in MODEL_ORDER:
        rows = [s for s in sessions if s.get("regime") == regime]
        expected_modes = (list(CONFIRMATION_SEQUENCE)
                          if regime == "ssd_emulated" else [0, 1, 1, 0])
        if len(rows) != len(expected_modes) or \
                [s.get("async_prepare") for s in rows] != expected_modes or \
                any(s.get("status") != "PASS" or
                       set(s.get("arms", {})) != {"off", "swapz"} or
                       s.get("order") != ("swapz-first" if i % 2 else "off-first")
                       for i, s in enumerate(rows)):
            return {"overall": "INCOMPLETE",
                    "reason":
                        f"{regime}: required counterbalanced sessions missing"}
        expected = MODEL_SPECS[regime]
        for row in rows:
            actual = row.get("device_model")
            if not isinstance(actual, dict) or any(
                    actual.get(key) != expected[key]
                    for key in ("cap_mib_s", "completion_nsec", "irqmode", "queue_mode", "submit_queues", "hw_queue_depth")):
                return {"overall": "INCOMPLETE",
                        "reason": f"{regime}: exact owned-RAM bandwidth/timer model was not verified"}
            provenance_error = paired_provenance_error(row, f"{regime}: benchmark")
            if provenance_error is not None:
                return provenance_error
        regimes[regime] = rows
    if len(sessions) != 14:
        return {"overall": "INCOMPLETE",
                "reason": "exactly 14 modeled RAM-only sessions required"}
    all_rows = [row for regime in MODEL_ORDER for row in regimes[regime]]
    opportunities = [
        row["arms"][candidate].get("workload_opportunity")
        for row in all_rows for candidate in ("off", "swapz")]
    if (any(record is None for record in opportunities) or
            any(record != opportunities[0] for record in opportunities[1:])):
        return {"overall": "INCOMPLETE",
                "reason": "workload opportunity evidence missing or mismatched"}
    workload_opportunity = opportunities[0]
    for row in all_rows:
        timed = row["arms"].get("swapz", {}).get("kernel_write_path")
        error = timed_window_error(timed)
        if error is not None:
            return {"overall": "INCOMPLETE",
                    "reason": f"timed mixed window telemetry: {error}"}
        if timed["delta64_rescue"] != PRODUCTION_DELTA64_RESCUE:
            return {"overall": "INCOMPLETE",
                    "reason": "standard mixed sessions require the production delta64 default"}
        row["kernel_counter_delta"] = {
            key: timed[key]
            for key in TIMED_WINDOW_COUNTER_FIELDS + PREPARATION_FIELDS
        }
    for digest in ("source_sha", "fixture_sha256", "trace_sha256"):
        vals = [row.get(digest) for row in all_rows]
        if None in vals or len(set(vals)) != 1:
            return {"overall": "INCONCLUSIVE",
                    "reason": f"benchmark {digest} differs across regimes"}

    verdicts = {}
    for regime, rows in regimes.items():
        arms = {"off": [s["arms"]["off"] for s in rows],
                "sync": [s["arms"]["swapz"] for s in rows if not s["async_prepare"]],
                "async": [s["arms"]["swapz"] for s in rows if s["async_prepare"]]}
        columns = {}
        keys = ("input_write_mbps", "output_lower_write_mbps",
                "swap_in_read_mbps", "swap_in_read_p99_ms",
                "write_p99_ms", "lower_write_bytes", "lower_write_requests",
                "lower_read_bytes", "lower_read_requests",
                "mixed_replay_cpu_user_s", "mixed_replay_cpu_system_s",
                "mixed_replay_peak_rss_kb", "seconds")
        for name, rows_for_arm in arms.items():
            columns[name] = {key: mean(rows_for_arm, key) for key in keys}
            host_records = [host_cpu_record(arm) for arm in rows_for_arm]
            columns[name]["host_cpu"] = {
                **{key: mean(host_records, key) for key in HOST_CPU_FIELDS},
                "observations": sum(record.get("status") in ("AVAILABLE", "PARTIAL")
                                    for record in host_records),
                "expected_observations": len(rows_for_arm),
                "pressure_observations": sum(record.get("pressure_some_fraction") is not None
                                             for record in host_records),
            }
            input_bytes = mean(rows_for_arm, "logical_write_bytes")
            backing_bytes = columns[name]["lower_write_bytes"]
            columns[name]["write_input_per_lower_byte"] = (
                input_bytes / backing_bytes if input_bytes and backing_bytes else None)
            inflight_records = [arm.get("lower_inflight") for arm in rows_for_arm]
            if any(lower_inflight_error(record) is not None
                   for record in inflight_records):
                return {"overall": "INCOMPLETE",
                        "reason": f"{regime}: missing/inconsistent lower in-flight telemetry"}
            for field in LOWER_INFLIGHT_FIELDS:
                columns[name][f"lower_inflight_{field}"] = statistics.mean(
                    record[field] for record in inflight_records)
            if name != "off":
                # kernel_write_path is an interval delta. Histogram totals
                # must remain exact, but a follow-up can land inside this
                # interval after its matching dry close occurred just before
                # the starting snapshot.
                diagnostics = [arm.get("kernel_write_path") for arm in rows_for_arm]
                if any(not isinstance(record, dict) or
                       any(type(record.get(field)) is not int or
                           record[field] < 0 for field in KERNEL_WRITE_FIELDS) or
                       sum(record[field] for field in WRITE_WAIT_BINS) !=
                           record["physical_write_reqs"] or
                       record["window_commit_nonio_wall_ns"] >
                           record["window_commit_wall_ns"] or
                       sum(record[field] for field in
                           ("engine_plan_wall_ns", "engine_pack_wall_ns",
                            "engine_publish_wall_ns")) >
                           record["window_commit_nonio_wall_ns"] or
                       record["engine_publish_crc_wall_ns"] +
                           record["engine_publish_auth_wall_ns"] !=
                           record["engine_publish_wall_ns"] or
                       record["sync4_lower_write_ns"] +
                           record["sync4_nonio_ns"] !=
                           record["sync4_wall_ns"] or
                       record["sync4_reissue_samples"] >
                           record["sync4_windows"] or
                       timed_window_error(record) is not None or
                       record["prep_lower_write_start_nonempty"] >
                           record["prep_lower_write_samples"] or
                       record["prep_lower_write_end_nonempty"] >
                           record["prep_lower_write_samples"] or
                       record["prep_lower_write_start_queued"] <
                           record["prep_lower_write_start_nonempty"] or
                       record["prep_lower_write_end_queued"] <
                           record["prep_lower_write_end_nonempty"]
                       for record in diagnostics):
                    return {"overall": "INCOMPLETE",
                            "reason": f"{regime}: missing/inconsistent timed swapz C write counters"}
                for field in KERNEL_WRITE_FIELDS:
                    columns[name][f"mixed_{field}"] = statistics.mean(
                        record[field] for record in diagnostics)
                if name == "sync" and any(
                        record["pipeline_async_runs"] or
                        record["pipeline_active_wall_ns"] or
                        record["pipeline_post_lower_wall_ns"]
                        for record in diagnostics):
                    return {"overall": "INCOMPLETE",
                            "reason": f"{regime}: sync arm used async run occupancy"}
                if any(record["pipeline_active_wall_ns"] >
                       arm["seconds"] * 1e9 + 1000000
                       for record, arm in zip(diagnostics, rows_for_arm)):
                    return {"overall": "INCOMPLETE",
                            "reason": f"{regime}: K=1 run occupancy exceeds timed interval"}
                columns[name]["mixed_pipeline_active_mean"] = statistics.mean(
                    record["pipeline_active_wall_ns"] / (arm["seconds"] * 1e9)
                    for record, arm in zip(diagnostics, rows_for_arm))
                columns[name]["mixed_pipeline_active_peak"] = max(
                    1 if record["pipeline_async_runs"] else 0
                    for record in diagnostics)
            for mode in ("sequential", "seeded_random"):
                reads = [(arm.get("packed_read") or {}).get("passes", {}).get(mode)
                         for arm in rows_for_arm]
                if any(not isinstance(item, dict) or
                       item.get("logical_bytes") != 4194304 or
                       item.get("verified_pages") != 1024 or
                       not item.get("verified_image_sha256") for item in reads):
                    return {"overall": "INCOMPLETE",
                            "reason": f"{regime}: measured 4MiB {mode} read missing"}
                columns[name][f"{mode}_4mib_s"] = statistics.mean(
                    item["seconds"] for item in reads)
                columns[name][f"{mode}_read_p99_ms"] = statistics.mean(
                    item["read_p99_ms"] for item in reads)
                columns[name][f"{mode}_lower_read_bytes"] = statistics.mean(
                    item["lower_read_bytes"] for item in reads)
                columns[name][f"{mode}_lower_read_requests"] = statistics.mean(
                    item["lower_read_requests"] for item in reads)
                if name != "off":
                    diagnostics = [item.get("kernel_read_path") for item in reads]
                    if any(not isinstance(record, dict) or
                           any(type(record.get(field)) is not int or
                               record[field] < 0 for field in KERNEL_READ_FIELDS) or
                           not read_metadata_counters_consistent(record) or
                           record["parallel_read_same_extent_pairs"] >
                               record["parallel_read_pairs"] or
                           record["parallel_read_distinct_extent_pairs"] >
                               record["parallel_read_pairs"] or
                           record["parallel_read_adjacent_extent_pairs"] >
                               record["parallel_read_distinct_extent_pairs"] or
                           record["parallel_read_adjacent_extent_blocks"] <
                               2 * record["parallel_read_adjacent_extent_pairs"] or
                           record["parallel_read_adjacent_extent_blocks"] >
                               8 * record["parallel_read_adjacent_extent_pairs"] or
                           record["parallel_read_coalesced_pairs"] >
                               record["parallel_read_adjacent_extent_pairs"] or
                           record["parallel_read_coalesced_reqs_saved"] <
                               record["parallel_read_coalesced_pairs"] or
                           record["parallel_read_coalesced_reqs_saved"] >
                               7 * record["parallel_read_coalesced_pairs"] or
                           record["parallel_read_coalesced_blocks"] <
                               2 * record["parallel_read_coalesced_pairs"] or
                           record["parallel_read_coalesced_blocks"] >
                               8 * record["parallel_read_coalesced_pairs"] or
                           record["parallel_read_coalesce_extra_blocks"] != 0 or
                           record["parallel_read_coalesce_skip_other"] != 0
                           for record in diagnostics):
                        return {"overall": "INCOMPLETE",
                                "reason": f"{regime}: missing/inconsistent measured swapz {mode} C read counters"}
                    for field in KERNEL_READ_FIELDS:
                        columns[name][f"{mode}_{field}"] = statistics.mean(
                            record[field] for record in diagnostics)
            if name != "off" and any(
                    not (arm["packed_read"].get("packed_saved_blocks") or 0) > 0
                    for arm in rows_for_arm):
                return {"overall": "INCOMPLETE",
                        "reason": f"{regime}: packed WRITEs not demonstrated"}

        raw = columns["off"]
        criteria = {}
        for mode in ("sync", "async"):
            paired = [s for s in rows if s["async_prepare"] == (mode == "async")]
            change = [(s["arms"]["swapz"]["input_write_mbps"] /
                       s["arms"]["off"]["input_write_mbps"] - 1)
                      for s in paired]
            def decision(vals):
                return ("MATERIAL_GAIN_PRELIMINARY" if all(v >= .05 for v in vals)
                        else "MATERIAL_LOSS_PRELIMINARY" if all(v <= -.05 for v in vals)
                        else "NO_ESTABLISHED_GAIN")
            criteria[mode] = {
                "throughput_vs_raw": decision(change),
                "paired_write_gain_fraction": change,
                "lower_write_saved_fraction": (
                    1 - columns[mode]["lower_write_bytes"] / raw["lower_write_bytes"]),
                "lower_write_savings": (
                    "PASS" if all(s["arms"]["swapz"]["lower_write_bytes"] <
                                  s["arms"]["off"]["lower_write_bytes"]
                                  for s in paired) else "NO_GAIN"),
                "mixed_read_p99": (
                    "LOWER" if all(s["arms"]["swapz"]["swap_in_read_p99_ms"] <
                                   s["arms"]["off"]["swap_in_read_p99_ms"]
                                   for s in paired) else "NOT_LOWER"),
                "packed_4mib_sequential": (
                    "FASTER" if all(
                        s["arms"]["swapz"]["packed_read"]["passes"]["sequential"]["seconds"] <
                        s["arms"]["off"]["packed_read"]["passes"]["sequential"]["seconds"]
                        for s in paired) else "NOT_FASTER"),
            }
        delta = (columns["async"]["input_write_mbps"] /
                 columns["sync"]["input_write_mbps"] - 1)
        if regime == "ssd_emulated":
            try:
                mixed_pairs = matched_binary_pairs(rows, "async_prepare")
            except ValueError as exc:
                return {"overall": "INCOMPLETE",
                        "reason": f"{regime}: {exc}"}
            pair_deltas = []
            pair_request_deltas = []
            pair_request_absolute_deltas = []
            for pair in mixed_pairs:
                sync = pair[0]["arms"]["swapz"]
                asynchronous = pair[1]["arms"]["swapz"]
                pair_deltas.append(
                    asynchronous["input_write_mbps"] /
                    sync["input_write_mbps"] - 1.0)
                pair_request_deltas.append(
                    asynchronous["lower_write_requests"] /
                    sync["lower_write_requests"] - 1.0)
                pair_request_absolute_deltas.append(
                    asynchronous["lower_write_requests"] -
                    sync["lower_write_requests"])
            throughput_ci = paired_ci95(pair_deltas)
            request_ci = paired_ci95(pair_request_deltas)
            request_absolute_ci = paired_ci95(pair_request_absolute_deltas)
            if throughput_ci["low"] >= .05:
                throughput_result = "CONFIRMED_5PCT_GAIN"
            elif throughput_ci["high"] <= -.05:
                throughput_result = "CONFIRMED_5PCT_LOSS"
            else:
                throughput_result = "NO_CONFIRMED_5PCT_GAIN"
            criteria["async_vs_sync"] = {
                "write_gain_fraction": throughput_ci["mean"],
                "write_throughput": throughput_result,
                "matched_pairs": 5,
                "paired_95pct_ci": throughput_ci,
                "lower_request_change_paired_95pct_ci": request_ci,
                "lower_request_absolute_delta_paired_95pct_ci":
                    request_absolute_ci,
                "caution": "Synthetic RAM model; five matched pairs",
            }
        else:
            criteria["async_vs_sync"] = {
                "write_gain_fraction": delta,
                "write_throughput": (
                    "PRELIMINARY_5PCT_GAIN" if delta >= .05 else
                    "PRELIMINARY_5PCT_LOSS" if delta <= -.05 else
                    "NO_SIGNIFICANT_ASYNC_GAIN"),
                "caution":
                    "Only two observations per mode; no confidence interval",
            }
        verdicts[regime] = {
            "columns": columns, "criteria": criteria,
            "device_model": MODEL_SPECS[regime],
            "interpretation": "SYNTHETIC_RAM_MODEL_ONLY_NOT_PHYSICAL_MEDIA",
            "kernel_counters": {
                key: statistics.mean(row["kernel_counter_delta"][key]
                                     for row in rows)
                for key in (("windows", "one_page_windows", "gc_victims") +
                            K1_READY_WAIT_FIELDS + CLOSE_REASON_FIELDS +
                            ONE_PAGE_CLOSE_FIELDS)
            },
            "preparation_counters": {
                key: statistics.mean(row["kernel_counter_delta"][key]
                                     for row in rows if row["async_prepare"])
                for key in PREPARATION_FIELDS
            },
        }
    return {
        "overall": "PASS_BOUNDED_RAM_MATRIX",
        "regimes": verdicts,
        "endurance": "PROXY_ONLY: lower RAM device writes, no flash endurance",
        "packed_read": "MEASURED_4MIB_QD32_NO_COLD_CACHE_PROOF",
        "gc": "SEPARATE_LOADED_EVIDENCE_REQUIRED",
        "cpu_scope":
            "worker-boundary sum_exec_runtime is a scheduler-accounted diagnostic "
            "that may omit pending runtime or charge earlier execution at boundaries; ACK helper has no dedicated CPU measurement; "
            "phase timers measure partial wall time including preemption, not CPU bounds",
        "physical_media": "NOT_TESTED",
        "host_load_scope": "WHOLE_HOST_INCLUDING_BENCHMARK_AND_BACKGROUND",
        "idle_host_control": "NOT_ESTABLISHED",
        "cross_report_cpu_comparability": "REQUIRES_EQUIVALENT_HOST_LOAD",
        "delta64_scope": "FOREGROUND_PREPARATION_ATTEMPTS_NOT_COMMITTED_OR_LOWER_IO",
        "delta64_timing_scope": "WALL_INCLUDING_PREEMPTION_AND_SECOND_LZ4_OVERLAP",
        "workload_opportunity": workload_opportunity,
        "statistical_confidence":
            "FAST_MIXED_FIVE_MATCHED_PAIRS_WITH_PAIRED_95PCT_CI; "
            "SLOW_TWO_OBSERVATIONS_PER_MODE",
        "real_swap_device": "NOT_AUTHORIZED_NOT_TESTED",
    }


TABLE_HEADER_LEGEND = {
    "class": "owner-adopted device class and workload",
    "bound": "what limits raw service: the device, per-I/O latency or the host",
    "goal": "useful-WRITE goal versus raw: >0% target or the parity guard floor",
    "W vs raw": "async swapz useful WRITE percent change versus raw/off",
    "bytes saved": "lower WRITE bytes saved versus raw, percent",
    "req saved": "lower WRITE requests saved versus raw, percent",
    "status": "MET, MISSED or UNAVAILABLE for the class service plus lower-WRITE goal",
    "A/raw": "async swapz useful WRITE percent change versus raw/off",
    "mode": "arm: off=raw, sync=ordered swapz, async=prepared swapz",
    "W": "useful logical WRITE throughput in decimal MB/s",
    "lower W": "backing-device WRITE throughput in decimal MB/s",
    "W req": "backing-device WRITE request count",
    "R": "useful logical READ throughput in decimal MB/s",
    "R p99": "READ 99th-percentile latency in milliseconds",
    "QD": "upper workload queue depth",
    "raw": "raw, uncompressed WRITE throughput in MB/s",
    "async": "asynchronous-preparation swapz WRITE throughput in MB/s",
}

TABLE_HEADER_GOAL = {
    "W vs raw": "higher is better; must clear the goal column",
    "bytes saved": "higher is better; targets need >0, guards need >=0",
    "req saved": "higher is better; targets need >0, guards need >=0",
    "A/raw": "positive is better; requires correct lower-I/O and latency tradeoffs",
    "W": "higher is better",
    "lower W": "lower is better for equivalent useful work",
    "W req": "lower is better",
    "R": "higher is better",
    "R p99": "lower is better",
    "raw": "higher is better",
    "async": "higher is better",
}


def _table_number(value):
    """Read a scalar measurement; slash-separated tuples are not scalars."""
    value = str(value).strip()
    if "/" in value:
        return None
    match = re.match(r"^([+-]?(?:\d+(?:\.\d*)?|\.\d+))", value)
    return float(match.group(1)) if match else None


def _print_table_note(label, message):
    prefix = f"  {label}: "
    print(textwrap.fill(message, width=94, initial_indent=prefix,
                         subsequent_indent="    "))


def _percent_change(candidate, baseline):
    if baseline in (None, 0) or candidate is None:
        return None
    return candidate / baseline - 1.0


def _directional_project_state(changes):
    """Classify mean directions only; confidence intervals still qualify claims."""
    benefits = 0
    regressions = 0
    for change, lower_is_better in changes:
        if change is None or change == 0:
            continue
        helpful = change < 0 if lower_is_better else change > 0
        if helpful:
            benefits += 1
        else:
            regressions += 1
    if benefits and not regressions:
        return "ALIGNED"
    if benefits and regressions:
        return "TRADE-OFF"
    if regressions:
        return "NOT ALIGNED"
    return "NEUTRAL"


def _table_interpretation(headers, rows):
    """Summarize table data without turning descriptive rows into a verdict."""
    header_index = {str(header): index for index, header in enumerate(headers)}
    if "bound" in header_index and "status" in header_index:
        states = [str(row[header_index["status"]]) for row in rows]
        missed = [str(row[header_index["class"]]) for row in rows
                  if row[header_index["status"]] == "MISSED"]
        return (f"{states.count('MET')} of {len(rows)} classes met their goal, "
                f"{states.count('MISSED')} missed and {states.count('UNAVAILABLE')} "
                "were unavailable" + (f"; missed: {', '.join(missed)}" if missed else "") +
                ". Each row is one report's matched-arm means, not a paired interval.")
    # The primary loaded table answers the product question first: does swapz
    # beat raw useful service while reducing lower-device work and preserving
    # READ service? Sync remains a scheduling control, not the product baseline.
    if ("mode" in header_index and "W" in header_index and
            "off" in {str(row[header_index["mode"]]) for row in rows} and
            "async" in {str(row[header_index["mode"]]) for row in rows}):
        by_mode = {str(row[header_index["mode"]]): row for row in rows}
        raw_w = _table_number(by_mode["off"][header_index["W"]])
        async_w = _table_number(by_mode["async"][header_index["W"]])
        sync_w = (_table_number(by_mode["sync"][header_index["W"]])
                  if "sync" in by_mode else None)
        if raw_w is not None and async_w is not None and raw_w:
            write_change = _percent_change(async_w, raw_w)
            changes = [(write_change, False)]
            details = [
                f"Async useful WRITE throughput is {async_w:.2f} MB/s, "
                f"{write_change * 100:+.1f}% versus raw"
            ]
            if sync_w:
                details.append(f"{_percent_change(async_w, sync_w) * 100:+.1f}% versus sync")

            if "lower W" in header_index:
                raw_lower = _table_number(by_mode["off"][header_index["lower W"]])
                async_lower = _table_number(by_mode["async"][header_index["lower W"]])
                if raw_lower is not None and async_lower is not None and raw_lower:
                    raw_bytes_per_useful = raw_lower / raw_w
                    async_bytes_per_useful = async_lower / async_w
                    change = _percent_change(async_bytes_per_useful,
                                             raw_bytes_per_useful)
                    changes.append((change, True))
                    details.append("backing WRITE bytes/useful byte "
                                   f"{change * 100:+.1f}% vs raw")

            if "W req" in header_index:
                raw_req = _table_number(by_mode["off"][header_index["W req"]])
                async_req = _table_number(by_mode["async"][header_index["W req"]])
                change = _percent_change(async_req, raw_req)
                if change is not None:
                    changes.append((change, True))
                    details.append(f"lower WRITE requests {change * 100:+.1f}% vs raw")

            for column, label, lower_is_better in (
                    ("R", "mixed READ throughput", False),
                    ("R p99", "mixed READ p99", True)):
                if column not in header_index:
                    continue
                raw_value = _table_number(by_mode["off"][header_index[column]])
                async_value = _table_number(by_mode["async"][header_index[column]])
                change = _percent_change(async_value, raw_value)
                if change is not None:
                    changes.append((change, lower_is_better))
                    details.append(f"{label} {change * 100:+.1f}% vs raw")

            state = _directional_project_state(changes)
            return (f"Directional project view vs raw: {state}. " +
                    "; ".join(details) +
                    ". Reduced lower-WRITE bytes per useful byte supports I/O efficiency and the "
                    "host-write endurance proxy; it is not physical NAND lifetime proof. "
                    "Higher useful throughput and lower p99 support performance. Mean values "
                    "only; paired intervals decide qualification.")

    if all(name in header_index for name in ("QD", "raw", "async", "A/raw")):
        comparisons = []
        changes = []
        for row in rows:
            raw_value = _table_number(row[header_index["raw"]])
            async_value = _table_number(row[header_index["async"]])
            change = _percent_change(async_value, raw_value)
            if change is None:
                continue
            changes.append((change, False))
            comparisons.append(f"QD{row[header_index['QD']]} {change * 100:+.1f}%")
        if comparisons:
            state = _directional_project_state(changes)
            return (f"Directional performance view vs raw: {state}. "
                    "Async useful WRITE changes: " + ", ".join(comparisons) +
                    ". Native/raw service direction is not a paired confidence result. "
                    "Check lower WRITE bytes/requests, p99, READ service and resource "
                    "cost before treating higher throughput as a project win.")
    # Fallback: prefer a directional measurement over identifiers or workload
    # sizes. Never treat a descriptive maximum as automatically preferable.
    metric_index = None
    values = []
    prioritized = [index for index, name in enumerate(headers)
                   if index and name in TABLE_HEADER_GOAL]
    for index in prioritized + [index for index in range(1, len(headers))
                                if index not in prioritized]:
        parsed = [(_table_number(row[index]), str(row[0])) for row in rows]
        parsed = [(value, label) for value, label in parsed if value is not None]
        if parsed:
            metric_index = index
            values = parsed
            break
    if values:
        low = min(values, key=lambda item: item[0])
        high = max(values, key=lambda item: item[0])
        metric = str(headers[metric_index])
        if len(rows) == 1:
            return (f"{metric}={low[0]:g} in this single observation. "
                    "No across-setting comparison or performance claim is possible.")
        if low[0] == high[0]:
            return f"{metric} is {low[0]:g} across {len(rows)} rows; no difference is visible."
        direction = TABLE_HEADER_GOAL.get(metric)
        return (f"{metric}: {low[0]:g} ({low[1]}) to {high[0]:g} "
                f"({high[1]}). " +
                (f"Preference: {direction}; verify other outcomes and scope."
                 if direction else "Descriptive range, not a performance verdict."))

    if not rows:
        return "No rows were reported."
    return (f"{len(rows)} named status or scope rows are listed; read each value as "
            "a check result or evidence limit.")


def _table_project_reasoning(title, headers, rows, interpretation):
    """Connect each table to the project decision chain without overclaiming."""
    lower_title = title.lower()
    header_index = {str(header): index for index, header in enumerate(headers)}

    if not rows:
        return ("Evidence: no rows were reported -> Goal implication: there is no evidence "
                "for correctness, useful service, lower I/O or resource cost -> "
                "Verdict: INCOMPLETE.")

    if lower_title.startswith("per-device-class product goals"):
        return ("Evidence: each class row compares useful WRITE and lower-WRITE work "
                "against its own raw control -> Goal implication: device-bound classes "
                "must beat raw and save lower bytes/requests; latency- and host-bound "
                "guards must stay within the parity floor without adding lower work -> "
                "Verdict: DESCRIPTIVE SCORECARD; it never changes qualification, and "
                "cross-report movement is not a causal gain.")

    directional = re.search(
        r"Directional (?:project|performance) view(?: vs raw)?: "
        r"(ALIGNED|TRADE-OFF|NOT ALIGNED|NEUTRAL)",
        interpretation)
    if directional:
        state = directional.group(1)
        if all(name in header_index for name in ("mode", "W", "lower W", "W req")):
            implication = (
                "useful WRITE/READ service and lower-WRITE work jointly test performance "
                "and the host-write endurance proxy")
        else:
            implication = (
                "higher useful service is favorable, but lower-WRITE bytes/requests must "
                "be shown separately before claiming the endurance proxy")
        if state == "ALIGNED":
            conclusion = "the measured mean directions support the relevant project goals"
        elif state == "TRADE-OFF":
            conclusion = "some project metrics improve while others regress, so there is no unqualified win"
        elif state == "NOT ALIGNED":
            conclusion = "the measured direction does not satisfy the project goal in this table"
        else:
            conclusion = "no directional project change is visible in this table"
        return (f"Evidence: {state} mean direction -> Goal implication: {implication} -> "
                f"Verdict: {state}; {conclusion}. Paired evidence still decides repeatability.")

    if any(name in TABLE_HEADER_GOAL for name in headers):
        return ("Evidence: the Legend states the preferred direction for the measured "
                "metrics -> Goal implication: a favorable component matters only when "
                "correctness holds and no material opposing service/lower-I/O metric "
                "regresses -> Verdict: COMPONENT EVIDENCE; combine it with the nearest "
                "product-facing table before changing swapz.")

    return ("Evidence: this table is descriptive/status evidence -> Goal implication: it "
            "does not directly compare useful service and lower-device work against the "
            "appropriate control -> Verdict: CONTEXT ONLY; no optimization claim follows "
            "from this table alone.")


def print_table(title, headers, rows):
    """Print a GFM table plus evidence, goal implication, and decision chain."""
    text_headers = [str(header) for header in headers]
    text_rows = [[str(value) for value in row] for row in rows]
    # GFM requires at least three dashes after an alignment colon. Keep
    # the terminal divider exactly as wide as the data column by making four
    # characters the minimum printable column width.
    widths = [
        max(4, len(text_headers[index]),
            *(len(row[index]) for row in text_rows))
        for index in range(len(headers))
    ]
    print(f"\n**{title}**")
    print("| " + " | ".join(
        f"{header:<{widths[index]}}"
        for index, header in enumerate(text_headers)) + " |")
    print("| " + " | ".join(
        ":" + "-" * (width - 1) for width in widths) + " |")
    for row in text_rows:
        print("| " + " | ".join(
            f"{value:<{widths[index]}}"
            for index, value in enumerate(row)) + " |")
    # Define each column once; omit repetitive context-dependent boilerplate.
    legend = "; ".join(
        f"{header}: {TABLE_HEADER_LEGEND.get(header, 'reported ' + header)}" +
        (f" [{TABLE_HEADER_GOAL[header]}]" if header in TABLE_HEADER_GOAL else "")
        for header in text_headers)
    _print_table_note("Legend", legend)
    interpretation = _table_interpretation(text_headers, text_rows)
    _print_table_note("Interpretation", interpretation)
    _print_table_note(
        "Project reasoning",
        _table_project_reasoning(title, text_headers, text_rows, interpretation))
    print("---")


def print_bench(result):
    """Show the decision first; everything else is in test_results.json."""
    benchmarks = result.get("benchmarks", {})
    verdict = benchmarks.get("verdicts", {})
    owner_overall = result.get("overall")
    if (result.get("qualification_tier") == QUALIFICATION_TIERS["install"] and
            owner_overall == "PASS"):
        print("\n  Install scope: all safety checks passed; speed was not measured.")
        _print_table_note(
            "Not run here",
            "speed comparisons, and the installer, systemd and test-tool suites. "
            "CI runs those suites for every push; make test_full runs everything.")
        return
    print("\n  Product decision snapshot — synthetic owned-RAM evidence only")
    artifacts = result.get("qualified_artifacts")
    artifact_identity_valid = owner_qualification_artifacts_available(artifacts)
    if (owner_overall != "PASS" or not artifact_identity_valid or
            verdict.get("overall") != "PASS_BOUNDED_RAM_MATRIX"):
        stages = result.get("stages", [])
        passed = sum(stage.get("status") == "PASS" for stage in stages)
        print(f"  Stages passed: {passed}/5; loaded service: NOT QUALIFIED")
        gate = verdict.get("reason", verdict.get("overall", "NOT_RUN"))
        if verdict.get("overall") == "PASS_BOUNDED_RAM_MATRIX":
            if not artifact_identity_valid:
                reason = (artifacts.get("reason") if isinstance(artifacts, dict)
                          else None)
                gate = reason or "qualified artifact identity is incomplete"
            else:
                gate = f"overall qualification {owner_overall or 'INCOMPLETE'}"
        _print_table_note("Gate", gate)
        _print_table_note(
            "Goal implication",
            "No new byte-exact loaded mixed/QD comparison against raw is qualified. "
            "Do not infer a throughput, latency, lower-I/O or endurance-proxy win "
            "from the native compression model.")
        if isinstance(result.get("evidence", {}).get("predictor"), dict):
            print("  Native diagnostics captured: compression "
                  "(supporting only; full data in test_results.json).")
        return

    print("  Qualified mixed workload: useful READ/WRITE vs raw, lower WRITE work and READ p99.")
    print("  Both device profiles are synthetic null_blk; sync isolates scheduling only.")
    for regime in MODEL_ORDER:
        data = verdict["regimes"][regime]
        columns = data["columns"]
        label = "Serial-depth" if regime == "sd_emulated" else "Fast"
        print_table(
            f"{label} QD32 mixed-I/O service and lower WRITE cost",
            ("mode", "W", "lower W", "W req", "R", "R p99"),
            [(mode,
              f"{columns[mode]['input_write_mbps']:.2f}",
              f"{columns[mode]['output_lower_write_mbps']:.2f}",
              f"{columns[mode]['lower_write_requests']:.1f}",
              f"{columns[mode]['swap_in_read_mbps']:.2f}",
              f"{columns[mode]['swap_in_read_p99_ms']:.2f}")
             for mode in COLUMNS])
        raw, asynchronous = columns["off"], columns["async"]
        direction = _directional_project_state((
            (_percent_change(asynchronous["input_write_mbps"],
                             raw["input_write_mbps"]), False),
            (_percent_change(asynchronous["swap_in_read_mbps"],
                             raw["swap_in_read_mbps"]), False),
            (_percent_change(asynchronous["output_lower_write_mbps"],
                             raw["output_lower_write_mbps"]), True),
            (_percent_change(asynchronous["lower_write_requests"],
                             raw["lower_write_requests"]), True),
            (_percent_change(asynchronous["swap_in_read_p99_ms"],
                             raw["swap_in_read_p99_ms"]), True),
        ))
        print(f"  {label} vs raw: {direction} mean directions; not a paired confidence verdict.")
        counters = data["kernel_counters"]
        def counter_ms(field):
            value = counters.get(field)
            return (f"{value / 1_000_000:.1f}"
                    if isinstance(value, (int, float)) else "N/A")
        print(f"  {label} K=1 ready-run wait: "
              f"{counter_ms('k1_ready_wait_wall_ns')} ms")
        if regime == "ssd_emulated":
            interval = data["criteria"]["async_vs_sync"]["paired_95pct_ci"]
            status = ("overlaps zero" if interval["low"] <= 0 <= interval["high"]
                      else "excludes zero")
            print(f"  Fast mixed async-minus-sync WRITE 95% paired CI: "
                  f"{interval['mean'] * 100:+.1f}% "
                  f"[{interval['low'] * 100:+.1f}%, "
                  f"{interval['high'] * 100:+.1f}%]; {status}.")
            print("  Async-vs-sync measures scheduling; raw remains the product control.")

    saturation = benchmarks.get("write_saturation", {})
    if saturation.get("overall") == "PASS_WRITE_SATURATION_EVIDENCE":
        print("\n  Sustained lane-owned WRITE — MB/s, raw is the product control")
        for regime in MODEL_ORDER:
            label = "Serial-depth" if regime == "sd_emulated" else "Fast"
            points = {point["qd"]: point for point in saturation["regimes"][regime]
                      if point["mode"] == "async"}
            print_table(
                f"{label} sustained-QD useful WRITE throughput",
                ("QD", "raw", "async", "A/raw"),
                [(qd, f"{points[qd]['raw_write_mbps']:.2f}",
                  f"{points[qd]['swapz_write_mbps']:.2f}",
                  f"{_percent_change(points[qd]['swapz_write_mbps'], points[qd]['raw_write_mbps']) * 100:+.1f}%")
                 for qd in (1, 4, 8, 32)])
        for qd in (4, 8, 32):
            interval = saturation[f"fast_qd{qd}_paired"]["throughput_change_fraction"]
            status = ("overlaps zero" if interval["low"] <= 0 <= interval["high"]
                      else "excludes zero")
            print(f"  Fast QD{qd} async-minus-sync paired 95% CI: "
                  f"{interval['mean'] * 100:+.1f}% "
                  f"[{interval['low'] * 100:+.1f}%, "
                  f"{interval['high'] * 100:+.1f}%]; {status}.")
        print("  QD1 and the raw gaps are directional; paired CIs above compare async vs sync.")
    else:
        _print_table_note(
            "Sustained QD", "NOT QUALIFIED: " +
            str(saturation.get("reason", saturation.get("overall", "NOT_RUN"))))

    goals = benchmarks.get("goal_scorecard", {})
    if goals.get("rows"):
        print("\n  Owner-adopted class goals: device-bound must beat raw; latency/host-bound")
        print(f"  rows are guards within {abs(product_goals.GUARD_FLOOR_PCT):g}% of raw. "
              "Every class must not add lower WRITE work.")

        def scorecard_percent(value):
            return "n/a" if value is None else f"{value:+.1f}%"

        print_table(
            "Per-device-class product goals versus raw",
            ("class", "bound", "goal", "W vs raw", "bytes saved", "req saved", "status"),
            [(row["label"], row["bound"],
              ">0%" if row["bound"] == product_goals.DEVICE_BOUND
              else f">={row['service_floor_pct']:g}%",
              scorecard_percent(row["write_gain_pct"]),
              scorecard_percent(row["lower_write_bytes_saved_pct"]),
              scorecard_percent(row["lower_write_requests_saved_pct"]),
              row["status"]) for row in goals["rows"]])

    print("  Resource, lifecycle, GC, lower READ and full telemetry: test_results.json.")
    if result.get("overall") not in (None, "PASS"):
        print(f"  Overall gate remains {result['overall']}; partial performance is not promotion.")
    # ID178 attribution is required in the normal operator output too.
    print_lane_gap_attribution(
        result["benchmarks"].get("lane_gap_attribution", []))


def git_result(command, *, data=None, timeout=15, env=None):
    """Run noninteractive Git plumbing without exposing remote/credential stderr."""
    process = None
    completed = False
    try:
        # Git may spawn SSH/credential children. Its private session makes
        # timeout cleanup specific to this invocation, never the test runner.
        process = subprocess.Popen(
            ["git", *command], cwd=ROOT, env=env, start_new_session=True,
            stdin=subprocess.PIPE if data is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        stdout, stderr = process.communicate(input=data, timeout=timeout)
        completed = True
        return subprocess.CompletedProcess(process.args, process.returncode, stdout, stderr)
    except (OSError, subprocess.TimeoutExpired):
        return None
    finally:
        if process is not None and not completed:
            # Match subprocess.run's timeout kill, including this invocation's
            # descendants. A secondary cleanup error cannot mask the first exit.
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except OSError:
                pass
            try:
                process.communicate(timeout=1)
            except (OSError, subprocess.TimeoutExpired):
                # A detached child may retain a pipe; never wait indefinitely
                # or search for processes by name to manufacture cleanup.
                for stream in (process.stdin, process.stdout, process.stderr):
                    if stream is not None:
                        try:
                            stream.close()
                        except OSError:
                            pass
                try:
                    process.wait(timeout=1)
                except (OSError, subprocess.TimeoutExpired):
                    pass


# Reported scope of each tier, from the weakest to the strongest.
QUALIFICATION_TIERS = {
    "algorithm": "ALGORITHM_PHYSICAL_PENDING",
    "install": "INSTALL_SAFETY_RAM_ONLY",
    "full": "FULL_INTEGRATION_RAM_ONLY",
}
INSTALL_SCOPE_REASON = "install scope measures no speed; run make test_full"


def stronger_published_qualification_scope(existing_report, new_report):
    """A narrower run cannot displace same-source evidence of a wider one."""
    order = list(QUALIFICATION_TIERS.values())
    if (not isinstance(existing_report, dict) or
            not isinstance(new_report, dict) or
            new_report.get("qualification_tier") not in order[:-1] or
            existing_report.get("schema") != "swapz-test-results-v1" or
            existing_report.get("qualification") != "RAM_BACKED_NULL_BLK_ONLY" or
            existing_report.get("overall") not in (
                "PASS", "FAIL", "BLOCKED", "INCOMPLETE")):
        return False
    tested_source = new_report.get("tested_commit_sha")
    if (not isinstance(tested_source, str) or
            existing_report.get("tested_commit_sha") != tested_source or
            existing_report.get("source_sha") != tested_source):
        return False
    # Missing tier means the legacy complete five-stage qualification.
    existing_tier = existing_report.get("qualification_tier", order[-1])
    return existing_tier in order and (
        order.index(existing_tier) > order.index(new_report["qualification_tier"]))


def _publication_retry_sleep(seconds):
    """Back off report publication without coupling tests to subprocess waits."""
    time.sleep(seconds)


def git_publication_failure_reason(completed):
    """Classify a failed Git operation without exposing remote or credential text."""
    if completed is None:
        return "git_command_unavailable_or_timed_out"
    if completed.returncode == 0:
        return "none"
    # Git's stderr can contain credential helpers, remote URLs and host paths.
    # Recognize only fixed causes; never copy remote-controlled text to a report.
    output = (completed.stderr + completed.stdout)[:16384].lower()
    if any(marker in output for marker in (
            b"authentication failed", b"could not read username",
            b"could not read password", b"permission denied (publickey)",
            b"terminal prompts disabled", b"invalid username or password",
            b"repository not found")):
        return "credentials_or_repository_access"
    if any(marker in output for marker in (
            b"protected branch", b"pre-receive hook declined",
            b"permission to ", b"not allowed to push", b"gh006",
            b"403 forbidden")):
        return "remote_permission_or_policy"
    if any(marker in output for marker in (
            b"non-fast-forward", b"fetch first", b"stale info",
            b"updates were rejected", b"failed to push some refs")):
        return "remote_advanced"
    if any(marker in output for marker in (
            b"could not resolve host", b"network is unreachable",
            b"connection timed out", b"connection reset",
            b"could not connect to server", b"tls handshake")):
        return "network_or_transport"
    return "git_command_failed"


def git_push_with_credential_fallback(run, origin_url, report_sha):
    """Try existing gh HTTPS authentication without persisting a token.

    Do not change configured credential helpers or output arbitrary Git stderr.
    If gh is unavailable or unauthenticated, preserve the original refusal.
    """
    destination = f"{report_sha}:refs/heads/main"
    return git_command_with_credential_fallback(
        run, origin_url, ("push", "origin", destination), timeout=60)


def git_command_with_credential_fallback(run, origin_url, command, timeout=60):
    """Run one bounded Git operation, retaining configured auth first."""
    initial = run(*command, timeout=timeout)
    if (not origin_url.startswith("https://github.com/") or
            git_publication_failure_reason(initial) !=
            "credentials_or_repository_access"):
        return initial
    recovered = run("-c", "credential.helper=",
                    "-c", "credential.helper=!gh auth git-credential",
                    *command, timeout=timeout)
    return (recovered if recovered is not None and
            recovered.returncode == 0 else initial)


MAIN_SYNC_LOCK = "swapz-make-test.lock"
MAIN_SYNC_REEXEC = "SWAPZ_MAKE_TEST_SYNC_REEXEC"
MAIN_SYNC_LOCK_FD = "SWAPZ_MAKE_TEST_LOCK_FD"
MAIN_SYNC_EXPECTED_SOURCE = "SWAPZ_MAKE_TEST_EXPECTED_SOURCE"


def _sync_git_environment():
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    if not env.get("GIT_SSH_COMMAND"):
        env["GIT_SSH_COMMAND"] = "ssh -o BatchMode=yes -o ConnectTimeout=8"
    return env


def _sync_git_runner():
    env = _sync_git_environment()

    def run(*args, timeout=15):
        return git_result(list(args), env=env, timeout=timeout)

    return run


def _repository_git_directory(run):
    result = run("rev-parse", "--absolute-git-dir")
    if result is None or result.returncode:
        return None
    try:
        directory = Path(os.fsdecode(result.stdout).strip())
        info = directory.lstat()
    except (OSError, ValueError):
        return None
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid()):
        return None
    return directory


def _main_sync_lock_path(run):
    git_directory = _repository_git_directory(run)
    if git_directory is None:
        return None
    return git_directory / MAIN_SYNC_LOCK


def acquire_make_test_lock():
    """Serialize local official test runs and validate a one-time re-exec FD."""
    run = _sync_git_runner()
    lock_path = _main_sync_lock_path(run)
    if lock_path is None:
        return None, None, "repository_lock_path_unavailable"

    reexec_marker = os.environ.get(MAIN_SYNC_REEXEC)
    if reexec_marker is not None:
        expected_source = os.environ.get(MAIN_SYNC_EXPECTED_SOURCE, "")
        raw_fd = os.environ.get(MAIN_SYNC_LOCK_FD, "")
        if (reexec_marker != "1" or
                re.fullmatch(r"[0-9a-f]{40}", expected_source) is None or
                not raw_fd.isdecimal()):
            return None, None, "invalid_internal_sync_reexec_binding"
        lock_fd = int(raw_fd)
        try:
            opened = os.fstat(lock_fd)
            current = lock_path.lstat()
            if (not stat.S_ISREG(opened.st_mode) or
                    not stat.S_ISREG(current.st_mode) or
                    opened.st_dev != current.st_dev or
                    opened.st_ino != current.st_ino or
                    opened.st_uid != os.geteuid() or
                    opened.st_nlink != 1 or
                    opened.st_mode & 0o077):
                return None, None, "internal_sync_lock_identity_changed"
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            os.set_inheritable(lock_fd, False)
        except OSError:
            return None, None, "internal_sync_lock_unavailable"
        return lock_fd, expected_source, None

    try:
        lock_fd = os.open(
            lock_path,
            os.O_RDWR | os.O_CREAT | os.O_CLOEXEC | os.O_NOFOLLOW,
            0o600)
        opened = os.fstat(lock_fd)
        if (not stat.S_ISREG(opened.st_mode) or
                opened.st_uid != os.geteuid() or opened.st_nlink != 1):
            os.close(lock_fd)
            return None, None, "main_sync_lock_identity_invalid"
        os.fchmod(lock_fd, 0o600)
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return lock_fd, None, None
    except BlockingIOError:
        try:
            os.close(lock_fd)
        except (OSError, UnboundLocalError):
            pass
        return None, None, "another_official_test_is_running"
    except OSError:
        try:
            os.close(lock_fd)
        except (OSError, UnboundLocalError):
            pass
        return None, None, "main_sync_lock_unavailable"


def _canonical_swapz_origin(url):
    return re.fullmatch(
        r"(?:git@github[.]com:|ssh://git@github[.]com/|"
        r"https://github[.]com/)k1moradi/swapz(?:[.]git)?", url) is not None


def _remote_origin_url(run, *, push=False):
    command = ["remote", "get-url", "--all"]
    if push:
        command.append("--push")
    command.append("origin")
    result = run(*command)
    if result is None or result.returncode:
        return None
    try:
        urls = [line.decode("utf-8", "strict")
                for line in result.stdout.splitlines() if line]
    except UnicodeDecodeError:
        return None
    if len(urls) != 1 or not _canonical_swapz_origin(urls[0]):
        return None
    return urls[0]


def _private_report_snapshot(run):
    """Preserve both staged and working report bytes before a fast-forward."""
    tracked = run("ls-files", "--error-unmatch", "--", GIT_RESULT)
    staged = run("diff", "--cached", "--quiet", "--", GIT_RESULT)
    working = run("diff", "--quiet", "--", GIT_RESULT)
    if (tracked is None or tracked.returncode or staged is None or
            staged.returncode not in (0, 1) or working is None or
            working.returncode not in (0, 1)):
        return None, "report_state_unavailable"
    if staged.returncode == 0 and working.returncode == 0:
        return None, None

    git_directory = _repository_git_directory(run)
    if git_directory is None:
        return None, "private_snapshot_directory_unavailable"
    snapshot_root = git_directory / "swapz-test-report-snapshots"
    snapshot_directory = None
    snapshot_relative = None
    try:
        snapshot_root.mkdir(mode=0o700, exist_ok=True)
        root_info = snapshot_root.lstat()
        if (not stat.S_ISDIR(root_info.st_mode) or
                root_info.st_uid != os.geteuid() or
                root_info.st_mode & 0o077):
            return None, "private_snapshot_directory_unsafe"
        os.chmod(snapshot_root, 0o700)
        snapshot_directory = Path(tempfile.mkdtemp(
            prefix="report-", dir=snapshot_root))
        os.chmod(snapshot_directory, 0o700)
        snapshot_relative = snapshot_directory.relative_to(ROOT).as_posix()
        files = {}

        def save(name, contents):
            path = snapshot_directory / name
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL |
                         os.O_NOFOLLOW, 0o600)
            try:
                view = memoryview(contents)
                while view:
                    count = os.write(fd, view)
                    if count <= 0:
                        raise OSError("short private report snapshot write")
                    view = view[count:]
                os.fsync(fd)
            finally:
                os.close(fd)
            files[name] = hashlib.sha256(contents).hexdigest()

        if staged.returncode:
            index_report = run("show", f":{GIT_RESULT}")
            if index_report is None:
                return snapshot_relative, "staged_report_snapshot_unavailable"
            if index_report.returncode == 0:
                save("index.json", index_report.stdout)
                index_state = "saved"
            elif index_report.returncode == 128:
                index_state = "absent"
            else:
                return snapshot_relative, "staged_report_snapshot_unavailable"
        else:
            index_state = "unchanged"

        try:
            report_info = REPORT.lstat()
        except FileNotFoundError:
            report_state = "absent"
        except OSError:
            return snapshot_relative, "working_report_snapshot_unavailable"
        else:
            if (not stat.S_ISREG(report_info.st_mode) or
                    report_info.st_uid != os.geteuid() or
                    report_info.st_nlink != 1 or
                    report_info.st_size < 0 or
                    report_info.st_size > 128 * 1024 * 1024):
                return snapshot_relative, "working_report_identity_unsafe"
            descriptor = os.open(
                REPORT, os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW |
                os.O_NONBLOCK)
            try:
                opened = os.fstat(descriptor)
                if (not stat.S_ISREG(opened.st_mode) or
                        opened.st_dev != report_info.st_dev or
                        opened.st_ino != report_info.st_ino or
                        opened.st_uid != os.geteuid() or opened.st_nlink != 1):
                    return snapshot_relative, "working_report_identity_changed"
                contents = bytearray()
                while len(contents) <= report_info.st_size:
                    chunk = os.read(
                        descriptor,
                        min(1024 * 1024,
                            report_info.st_size + 1 - len(contents)))
                    if not chunk:
                        break
                    contents.extend(chunk)
                after = os.fstat(descriptor)
                if (after.st_dev != opened.st_dev or
                        after.st_ino != opened.st_ino or
                        after.st_size != opened.st_size or
                        after.st_mtime_ns != opened.st_mtime_ns or
                        after.st_ctime_ns != opened.st_ctime_ns or
                        len(contents) != report_info.st_size):
                    return snapshot_relative, "working_report_changed_during_snapshot"
            finally:
                os.close(descriptor)
            save("worktree.json", bytes(contents))
            report_state = "saved"

        metadata = {
            "schema": "swapz-test-report-snapshot-v1",
            "head": git_sha(),
            "index_state": index_state,
            "worktree_state": report_state,
            "sha256": files,
        }
        save("snapshot.json", (json.dumps(metadata, sort_keys=True) + "\n")
             .encode("utf-8"))
        directory_fd = os.open(snapshot_directory, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
        parent_fd = os.open(snapshot_root, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(parent_fd)
        finally:
            os.close(parent_fd)
        return snapshot_relative, None
    except (OSError, ValueError, UnicodeError):
        return snapshot_relative, "private_report_snapshot_failed"


def _prepare_report_for_fast_forward(run):
    snapshot, error = _private_report_snapshot(run)
    if error or snapshot is None:
        return snapshot, error
    restore = run("restore", "--source=HEAD", "--staged", "--worktree",
                  "--", GIT_RESULT)
    if restore is None or restore.returncode:
        return snapshot, "report_restore_after_snapshot_failed"
    return snapshot, None


def _git_head(run, reference):
    result = run("rev-parse", "--verify", reference)
    if result is None or result.returncode:
        return None
    value = result.stdout.decode("ascii", "replace").strip()
    return value if re.fullmatch(r"[0-9a-f]{40}", value) else None


def _is_git_ancestor(run, older, newer):
    result = run("merge-base", "--is-ancestor", older, newer)
    if result is None or result.returncode not in (0, 1):
        return None
    return result.returncode == 0


def _untracked_fast_forward_collisions(run, local_head, remote_head):
    untracked = run("ls-files", "--others", "--exclude-standard", "-z")
    changed = run("diff", "--name-only", "-z", local_head, remote_head)
    if (untracked is None or untracked.returncode or changed is None or
            changed.returncode):
        return None
    local_paths = [path for path in untracked.stdout.split(b"\0") if path]
    remote_paths = [path for path in changed.stdout.split(b"\0") if path]
    collisions = 0
    for local_path in local_paths:
        for remote_path in remote_paths:
            if (local_path == remote_path or
                    local_path.startswith(remote_path + b"/") or
                    remote_path.startswith(local_path + b"/")):
                collisions += 1
                break
    return collisions


def local_main_source_for_test(expected_source_sha=None):
    """Pin only clean local main; never access or mutate remote refs."""
    run = _sync_git_runner()
    top = run("rev-parse", "--show-toplevel")
    branch = run("symbolic-ref", "--quiet", "--short", "HEAD")
    if (top is None or top.returncode or
            Path(os.fsdecode(top.stdout).strip()).resolve() != ROOT):
        return {"status": "BLOCKED", "reason": "not_the_repository_root"}
    if branch is None or branch.returncode or branch.stdout.strip() != b"main":
        return {"status": "BLOCKED", "reason": "checkout_not_on_main"}
    preflight = tracked_source_checkout_preflight()
    if preflight is not None:
        return {"status": "BLOCKED", "reason": preflight["reason"],
                "changed_paths": preflight.get("changed_paths", []),
                "total_changed_paths": preflight.get("total_changed_paths", 0)}
    head = _git_head(run, "HEAD")
    source = git_sha()
    if head is None or re.fullmatch(r"[0-9a-f]{40}", source) is None:
        return {"status": "BLOCKED", "reason": "local_source_unavailable"}
    if expected_source_sha is not None and source != expected_source_sha:
        return {"status": "BLOCKED", "reason": "local_source_changed_before_start"}
    return {"status": "PASS", "reason": "local_source_pinned",
            "source_sha": source, "head_sha": head,
            "source_changed": False}


def sync_main_before_test(expected_source_sha=None):
    """Fast-forward clean main before tests, refusing ambiguous local state."""
    run = _sync_git_runner()
    top = run("rev-parse", "--show-toplevel")
    if (top is None or top.returncode or
            Path(os.fsdecode(top.stdout).strip()).resolve() != ROOT):
        return {"status": "BLOCKED", "reason": "not_the_repository_root"}
    snapshot, snapshot_error = _prepare_report_for_fast_forward(run)
    if snapshot_error:
        result = {"status": "BLOCKED", "reason": snapshot_error}
        if snapshot is not None:
            result["report_snapshot"] = snapshot
        return result

    def blocked(reason, **evidence):
        result = {"status": "BLOCKED", "reason": reason}
        if snapshot is not None:
            result["report_snapshot"] = snapshot
        result.update(evidence)
        return result

    branch = run("symbolic-ref", "--quiet", "--short", "HEAD")
    if branch is None or branch.returncode or branch.stdout.strip() != b"main":
        return blocked("checkout_not_on_main")
    source_preflight = tracked_source_checkout_preflight()
    if source_preflight is not None:
        return blocked(
            source_preflight["reason"],
            changed_paths=source_preflight.get("changed_paths", []),
            total_changed_paths=source_preflight.get("total_changed_paths", 0))

    fetch_url = _remote_origin_url(run)
    push_url = _remote_origin_url(run, push=True)
    if fetch_url is None or push_url is None:
        return blocked("origin_not_canonical")
    source_before = git_sha()
    if re.fullmatch(r"[0-9a-f]{40}", source_before) is None:
        return blocked("source_sha_unavailable")

    fetch = git_command_with_credential_fallback(
        run, fetch_url,
        ("fetch", "--no-tags", "origin",
         "refs/heads/main:refs/remotes/origin/main"), timeout=60)
    if fetch is None or fetch.returncode:
        return blocked("fetch_" + git_publication_failure_reason(fetch),
                       source_sha=source_before)

    local_head = _git_head(run, "HEAD")
    remote_head = _git_head(run, "refs/remotes/origin/main")
    if local_head is None or remote_head is None:
        return blocked("main_head_unavailable", source_sha=source_before)

    local_is_ancestor = _is_git_ancestor(run, local_head, remote_head)
    if local_is_ancestor is None:
        return blocked("ancestry_check_failed", source_sha=source_before)
    if not local_is_ancestor:
        remote_is_ancestor = _is_git_ancestor(run, remote_head, local_head)
        reason = ("local_main_ahead_of_remote" if remote_is_ancestor
                  else "local_main_diverged_from_remote")
        return blocked(reason, source_sha=source_before,
                       head_sha=local_head, remote_sha=remote_head)

    if local_head != remote_head:
        collisions = _untracked_fast_forward_collisions(
            run, local_head, remote_head)
        if collisions is None:
            return blocked("untracked_collision_check_failed",
                           source_sha=source_before)
        if collisions:
            return blocked("untracked_paths_overlap_remote_changes",
                           collision_count=collisions,
                           source_sha=source_before)
        # The report's exact worktree and index bytes are already preserved in
        # .git before this checked fast-forward. No other local path is reset.
        merge = run("merge", "--ff-only", "--no-edit", remote_head,
                    timeout=60)
        if merge is None or merge.returncode:
            return blocked("fast_forward_failed", source_sha=source_before)

    final_head = _git_head(run, "HEAD")
    final_remote = _git_head(run, "refs/remotes/origin/main")
    source_after = git_sha()
    if (final_head is None or final_remote is None or
            final_head != final_remote):
        return blocked("main_not_aligned_after_fetch",
                       source_sha=source_after, head_sha=final_head,
                       remote_sha=final_remote)
    postflight = tracked_source_checkout_preflight()
    if postflight is not None:
        return blocked(postflight["reason"],
                       changed_paths=postflight.get("changed_paths", []),
                       total_changed_paths=postflight.get(
                           "total_changed_paths", 0),
                       source_sha=source_after, head_sha=final_head)
    if re.fullmatch(r"[0-9a-f]{40}", source_after) is None:
        return blocked("source_sha_unavailable_after_sync",
                       head_sha=final_head)
    if (expected_source_sha is not None and
            source_after != expected_source_sha):
        return blocked("source_advanced_again_before_test_start",
                       source_sha=source_after, head_sha=final_head,
                       remote_sha=final_remote)
    return {"status": "PASS", "reason":
            "fast_forwarded" if final_head != local_head else "already_current",
            "source_sha": source_after,
            "head_sha": final_head,
            "remote_sha": final_remote,
            "source_changed": source_after != source_before,
            "report_snapshot": snapshot}


def preserve_make_jobserver_fds():
    """Keep pipe-based GNU Make jobserver descriptors across one re-exec."""
    flags = []
    match = re.search(
        r"(?:^|\s)--jobserver-(?:auth|fds)=(\d+),(\d+)(?:\s|$)",
        os.environ.get("MAKEFLAGS", ""))
    if match is None:
        return flags
    for raw_fd in match.groups():
        fd = int(raw_fd)
        try:
            previous = os.get_inheritable(fd)
            flags.append((fd, previous))
            os.set_inheritable(fd, True)
        except OSError:
            for changed_fd, was_inheritable in flags:
                try:
                    os.set_inheritable(changed_fd, was_inheritable)
                except OSError:
                    pass
            return None
    return flags


def reexecute_make_after_source_sync(args, lock_fd, source_sha):
    """Reparse the root Makefile once when sync changes executable source."""
    if os.environ.get(MAIN_SYNC_REEXEC) is not None:
        return "source_changed_after_sync_reexec"
    make_program = os.environ.get("MAKE", "make").strip()
    if (not make_program or any(character.isspace() for character in make_program)
            or make_program.startswith("-")):
        return "make_executable_unavailable"
    previous_lock_inheritable = os.get_inheritable(lock_fd)
    jobserver_flags = preserve_make_jobserver_fds()
    if jobserver_flags is None:
        return "make_jobserver_descriptor_unavailable"
    env = os.environ.copy()
    env[MAIN_SYNC_REEXEC] = "1"
    env[MAIN_SYNC_LOCK_FD] = str(lock_fd)
    env[MAIN_SYNC_EXPECTED_SOURCE] = source_sha
    target = "test" if args.tier == "algorithm" else "test_full"
    argv = [make_program, "--no-print-directory", target,
            f"KDIR={args.kdir}"]
    if args.tier == "install":
        argv.append("SCOPE=install")
    try:
        os.set_inheritable(lock_fd, True)
        os.execvpe(make_program, argv, env)
    except OSError:
        os.set_inheritable(lock_fd, previous_lock_inheritable)
        for fd, was_inheritable in jobserver_flags:
            try:
                os.set_inheritable(fd, was_inheritable)
            except OSError:
                pass
        return "make_reexec_failed"
    return "make_reexec_returned"


def source_checkout_stability(expected_head, expected_source_sha):
    head = _git_head(_sync_git_runner(), "HEAD")
    source_sha = git_sha()
    if head != expected_head:
        return {"stable": False, "reason": "head_changed_during_test",
                "head_sha": head, "source_sha": source_sha}
    if source_sha != expected_source_sha:
        return {"stable": False, "reason": "source_sha_changed_during_test",
                "head_sha": head, "source_sha": source_sha}
    dirty = tracked_source_checkout_preflight()
    if dirty is not None:
        return {"stable": False, "reason": dirty["reason"],
                "changed_paths": dirty.get("changed_paths", []),
                "total_changed_paths": dirty.get("total_changed_paths", 0),
                "head_sha": head, "source_sha": source_sha}
    return {"stable": True, "reason": "unchanged",
            "head_sha": head, "source_sha": source_sha}


def sync_main_after_test():
    """Fast-forward a clean tested checkout after report publication."""
    run = _sync_git_runner()
    branch = run("symbolic-ref", "--quiet", "--short", "HEAD")
    if branch is None or branch.returncode or branch.stdout.strip() != b"main":
        return {"status": "BLOCKED", "reason": "checkout_not_on_main"}
    fetch_url = _remote_origin_url(run)
    push_url = _remote_origin_url(run, push=True)
    if fetch_url is None or push_url is None:
        return {"status": "BLOCKED", "reason": "origin_not_canonical"}
    fetch = git_command_with_credential_fallback(
        run, fetch_url,
        ("fetch", "--no-tags", "origin",
         "refs/heads/main:refs/remotes/origin/main"), timeout=60)
    if fetch is None or fetch.returncode:
        return {"status": "BLOCKED", "reason":
                "fetch_" + git_publication_failure_reason(fetch)}
    preflight = tracked_source_checkout_preflight()
    if preflight is not None:
        return {"status": "BLOCKED", "reason": preflight["reason"],
                "changed_paths": preflight.get("changed_paths", []),
                "total_changed_paths": preflight.get("total_changed_paths", 0)}
    local_head = _git_head(run, "HEAD")
    remote_head = _git_head(run, "refs/remotes/origin/main")
    if local_head is None or remote_head is None:
        return {"status": "BLOCKED", "reason": "main_head_unavailable"}
    if local_head == remote_head:
        return {"status": "PASS", "reason": "already_aligned",
                "head_sha": local_head, "remote_sha": remote_head}
    local_is_ancestor = _is_git_ancestor(run, local_head, remote_head)
    if local_is_ancestor is None:
        return {"status": "BLOCKED", "reason": "ancestry_check_failed"}
    if not local_is_ancestor:
        remote_is_ancestor = _is_git_ancestor(run, remote_head, local_head)
        return {"status": "BLOCKED", "reason":
                "local_main_ahead_of_remote" if remote_is_ancestor else
                "local_main_diverged_from_remote",
                "head_sha": local_head, "remote_sha": remote_head}
    collisions = _untracked_fast_forward_collisions(
        run, local_head, remote_head)
    if collisions is None:
        return {"status": "BLOCKED",
                "reason": "untracked_collision_check_failed"}
    if collisions:
        return {"status": "BLOCKED",
                "reason": "untracked_paths_overlap_remote_changes",
                "collision_count": collisions}
    snapshot, error = _prepare_report_for_fast_forward(run)
    if error:
        result = {"status": "BLOCKED", "reason": error}
        if snapshot is not None:
            result["report_snapshot"] = snapshot
        return result
    merge = run("merge", "--ff-only", "--no-edit", remote_head,
                timeout=60)
    if merge is None or merge.returncode:
        return {"status": "BLOCKED", "reason": "fast_forward_failed",
                "report_snapshot": snapshot}
    final_head = _git_head(run, "HEAD")
    final_remote = _git_head(run, "refs/remotes/origin/main")
    if final_head is None or final_head != final_remote:
        return {"status": "BLOCKED", "reason": "main_not_aligned_after_fetch",
                "head_sha": final_head, "remote_sha": final_remote,
                "report_snapshot": snapshot}
    return {"status": "PASS", "reason": "fast_forwarded",
            "head_sha": final_head, "remote_sha": final_remote,
            "report_snapshot": snapshot}


def pretrial_report_blob_sha():
    """Fingerprint our published checkpoint before a report-only fast-forward."""
    if REPORT != ROOT / GIT_RESULT:
        return None
    completed = _sync_git_runner()(
        "hash-object", "--no-filters", "--", str(REPORT))
    if completed is None or completed.returncode:
        return None
    value = completed.stdout.decode("ascii", "replace").strip()
    return value if re.fullmatch(r"[0-9a-f]{40}", value) else None


def archived_pretrial_checkpoint_refusal(notice, source_sha, report_blob_sha):
    """Authenticate our immutable archived report, not merely its Git notice.

    A different host may already own canonical test_results.json. This gate
    authenticates only the exact pretrial blob published by this host in a
    reachable report-only commit followed by its checked canonical restoration.
    It does not decide whether newer source is qualified for physical use:
    the privileged physical helper independently binds the RAM evidence to
    current source and build artifacts before any device mutation.
    """
    pattern = (r"ARCHIVED_GIT: https://github[.]com/" + re.escape(REPO) +
               r"/blob/(?P<archive>[0-9a-f]{40})/" + re.escape(GIT_RESULT) +
               r" \(report_commit=(?P=archive); "
               r"main_commit=(?P<restoration>[0-9a-f]{40}); "
               r"tested=(?P<source>[0-9a-f]{40}); "
               r"canonical test_results[.]json unchanged\)")
    receipt = re.fullmatch(pattern, notice) if isinstance(notice, str) else None
    if (receipt is None or
            not isinstance(source_sha, str) or
            receipt.group("source") != source_sha or
            not isinstance(report_blob_sha, str) or
            re.fullmatch(r"[0-9a-f]{40}", report_blob_sha) is None):
        return "invalid_archive_receipt"

    run = _sync_git_runner()
    current_head = _git_head(run, "HEAD")
    tracking_head = _git_head(run, "refs/remotes/origin/main")
    # Source identity belongs to the independent privileged physical gate.
    # Report-only publication and later source commits cannot invalidate the
    # authenticity of an already published immutable RAM checkpoint.
    if current_head is None or current_head != tracking_head:
        return "main_not_aligned"
    if tracked_source_checkout_preflight() is not None:
        return "tracked_source_dirty"

    archived_sha = receipt.group("archive")
    restoration_sha = receipt.group("restoration")
    archive_parent = _git_head(run, f"{archived_sha}^")
    if (archive_parent is None or
            _git_head(run, f"{restoration_sha}^") != archived_sha or
            _is_git_ancestor(run, restoration_sha, current_head) is not True or
            _is_git_ancestor(run, source_sha, archived_sha) is not True):
        return "archive_not_in_canonical_history"

    archived_blob = _git_head(run, f"{archived_sha}:{GIT_RESULT}")
    restored_tree = _git_head(run, f"{restoration_sha}^{{tree}}")
    original_tree = _git_head(run, f"{archive_parent}^{{tree}}")
    if (archived_blob != report_blob_sha or
            restored_tree is None or restored_tree != original_tree):
        return "archive_blob_or_restoration_mismatch"

    # Reject merged, fabricated, or source-changing report receipts, even if
    # their notice names an existing Git object.
    archive_parents = run("rev-list", "--parents", "-n", "1", archived_sha)
    restore_parents = run("rev-list", "--parents", "-n", "1", restoration_sha)
    archive_paths = run(
        "diff-tree", "--no-commit-id", "--name-only", "-r",
        archive_parent, archived_sha, "--")
    archive_message = run("show", "-s", "--format=%B", archived_sha)
    restore_message = run("show", "-s", "--format=%B", restoration_sha)
    if any(value is None or value.returncode for value in (
            archive_parents, restore_parents, archive_paths,
            archive_message, restore_message)):
        return "archive_metadata_unavailable"
    subject = f"test: latest run for {source_sha[:12]} [skip ci]".encode()
    if (archive_parents.stdout.split() != [
            archived_sha.encode(), archive_parent.encode()] or
            restore_parents.stdout.split() != [
            restoration_sha.encode(), archived_sha.encode()] or
            archive_paths.stdout.splitlines() != [GIT_RESULT.encode()] or
            archive_message.stdout.rstrip(b"\n") != subject or
            restore_message.stdout.rstrip(b"\n") != (
                subject + b"\n\nswapz-canonical-restore: true")):
        return "archive_metadata_invalid"
    return None


def public_main_sync_record(sync_result):
    """Keep only bounded, nonprivate synchronization facts in test JSON."""
    fields = ("status", "reason", "source_sha", "head_sha", "remote_sha",
              "source_changed", "collision_count", "total_changed_paths",
              "changed_paths")
    return {key: sync_result[key] for key in fields if key in sync_result}


def _blocked_sync_result(reason, expected_source=None, observed_source=None,
                         **extra):
    result = {"status": "BLOCKED", "reason": reason}
    if expected_source is not None:
        result["expected_source_sha"] = expected_source
    if observed_source is not None:
        result["source_sha"] = observed_source
    result.update(extra)
    return result


def publish(source_sha):
    """Publish the canonical report with bounded nonforce retry.

    source_sha names the nearest non-report code commit. HEAD may already be a
    generated report-only commit. Publication always builds on the actual main
    head so report-on-report updates stay fast-forward, while ancestry checks
    ensure a concurrent source advance still descends from the tested code.
    """
    if not re.fullmatch(r"[0-9a-f]{40}", source_sha):
        return "SKIPPED_GIT_SYNC: tested source commit unavailable"
    if REPORT != ROOT / GIT_RESULT or not REPORT.is_file():
        return "SKIPPED_GIT_SYNC: canonical report missing"

    try:
        with REPORT.open("rt", encoding="utf-8") as stream:
            contents = json.load(stream)
        if not isinstance(contents, dict) or \
                contents.get("tested_commit_sha") != source_sha or \
                contents.get("source_sha") != source_sha:
            return "SKIPPED_GIT_SYNC: report does not match tested Git commit"
    except (OSError, ValueError):
        return "SKIPPED_GIT_SYNC: JSON report is unreadable"
    if contents.get("overall") not in ("PASS", "FAIL", "BLOCKED", "INCOMPLETE"):
        return "SKIPPED_GIT_SYNC: phase=report-admission reason=invalid_overall"
    if contents["overall"] == "PASS":
        refusal = official_pass_binding_refusal(contents, source_sha)
        if refusal:
            return f"SKIPPED_GIT_SYNC: phase=report-admission reason={refusal}"

    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    if not env.get("GIT_SSH_COMMAND"):
        env["GIT_SSH_COMMAND"] = "ssh -o BatchMode=yes -o ConnectTimeout=8"

    def run(*args, data=None, timeout=15):
        return git_result(list(args), data=data, env=env, timeout=timeout)

    location = run("rev-parse", "--show-toplevel")
    branch = run("symbolic-ref", "--quiet", "--short", "HEAD")
    head = run("rev-parse", "HEAD")
    if any(item is None or item.returncode for item in (location, branch, head)):
        return "SKIPPED_GIT_SYNC: not an authenticated Git checkout"
    if Path(os.fsdecode(location.stdout).strip()).resolve() != ROOT or \
            branch.stdout.strip() != b"main":
        return "SKIPPED_GIT_SYNC: only the canonical main checkout may publish"
    head_sha = head.stdout.decode("ascii", "replace").strip()
    if not re.fullmatch(r"[0-9a-f]{40}", head_sha) or git_sha() != source_sha:
        return "SKIPPED_GIT_SYNC: checkout changed during testing"

    # When the local canonical report is stronger, retain it as HEAD while
    # archiving this run through a report-only commit pair.
    preserve_canonical = False
    current_report = run("show", f"{head_sha}:{GIT_RESULT}")
    if current_report is not None and current_report.returncode == 0:
        try:
            previous = json.loads(current_report.stdout.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            previous = None
        preserve_canonical = stronger_published_qualification_scope(
            previous, contents)

    remote = run("remote", "get-url", "--push", "origin")
    if remote is None or remote.returncode:
        return "SKIPPED_GIT_SYNC: Git remote origin missing"
    url = os.fsdecode(remote.stdout).strip()
    if not re.fullmatch(
            r"(?:git@github[.]com:|ssh://git@github[.]com/|https://github[.]com/)"
            r"k1moradi/swapz(?:[.]git)?", url):
        return "SKIPPED_GIT_SYNC: origin is not k1moradi/swapz"

    tracked = run("diff", "--quiet", "--", ".", f":(exclude){GIT_RESULT}")
    # The generated report is not source, even when a previous run staged it.
    cached = run("diff", "--cached", "--quiet", "--", ".",
                 f":(exclude){GIT_RESULT}")
    report_tracked = run("ls-files", "--error-unmatch", "--", GIT_RESULT)
    if any(item is None or item.returncode
           for item in (tracked, cached, report_tracked)):
        return "SKIPPED_GIT_SYNC: tracked source/index is not clean"

    blob = run("hash-object", "-w", "--no-filters", str(REPORT))
    if blob is None or blob.returncode:
        return "GIT_SYNC_FAILED: could not prepare report Git objects"
    blob_id = blob.stdout.decode("ascii", "replace").strip()
    if not re.fullmatch(r"[0-9a-f]{40}", blob_id):
        return "GIT_SYNC_FAILED: invalid report blob"

    message = (f"test: latest run for {source_sha[:12]} "
               "[skip ci]").encode("utf-8")

    def build_report_commit(parent_sha):
        root_tree = run("ls-tree", "-z", parent_sha)
        if root_tree is None or root_tree.returncode:
            return None, "GIT_SYNC_FAILED: could not prepare report Git objects"
        entries = []
        for item in root_tree.stdout.split(b"\0"):
            if not item:
                continue
            try:
                _, name = item.split(b"\t", 1)
            except ValueError:
                return None, "GIT_SYNC_FAILED: malformed root Git tree"
            if name != GIT_RESULT.encode("ascii"):
                entries.append(item)
        entries.append(f"100644 blob {blob_id}\t{GIT_RESULT}".encode())
        entries.sort(key=lambda item: item.split(b"\t", 1)[1])
        tree = run("mktree", "-z", data=b"\0".join(entries) + b"\0")
        if tree is None or tree.returncode:
            return None, "GIT_SYNC_FAILED: could not assemble report-only tree"
        tree_id = tree.stdout.decode("ascii", "replace").strip()
        commit = run("commit-tree", tree_id, "-p", parent_sha, data=message)
        if commit is None or commit.returncode:
            return None, ("SKIPPED_GIT_SYNC: Git commit identity unavailable "
                          "(configure user.name/user.email)")
        report_sha = commit.stdout.decode("ascii", "replace").strip()
        if not re.fullmatch(r"[0-9a-f]{40}", report_sha):
            return None, "GIT_SYNC_FAILED: invalid report commit"
        return report_sha, None

    def build_archived_report_pair(parent_sha):
        """Archive this report, restoring the existing canonical tree atomically.

        The remote advances by two report-only commits in one nonforce push;
        the intermediate commit remains addressable in Git history. No new
        source paths are introduced and the canonical report bytes are stable.
        """
        previous_tree = run("rev-parse", f"{parent_sha}^{{tree}}")
        previous_blob = run("rev-parse", f"{parent_sha}:{GIT_RESULT}")
        if any(item is None or item.returncode for item in (
                previous_tree, previous_blob)):
            return None, "GIT_SYNC_FAILED: canonical report snapshot unavailable"
        tree_id = previous_tree.stdout.decode("ascii", "replace").strip()
        previous_id = previous_blob.stdout.decode("ascii", "replace").strip()
        if not all(re.fullmatch(r"[0-9a-f]{40}", value)
                   for value in (tree_id, previous_id)):
            return None, "GIT_SYNC_FAILED: malformed canonical report snapshot"
        if previous_id == blob_id:
            return None, "SKIPPED_GIT_SYNC: identical canonical report already published"
        archived_sha, error = build_report_commit(parent_sha)
        if error:
            return None, error
        restoration_message = (
            message + b"\n\nswapz-canonical-restore: true\n")
        restoration = run(
            "commit-tree", tree_id, "-p", archived_sha,
            data=restoration_message)
        if restoration is None or restoration.returncode:
            return None, "GIT_SYNC_FAILED: canonical restoration commit unavailable"
        restoration_sha = restoration.stdout.decode("ascii", "replace").strip()
        if not re.fullmatch(r"[0-9a-f]{40}", restoration_sha):
            return None, "GIT_SYNC_FAILED: malformed canonical restoration commit"
        return restoration_sha, None

    report_sha, error = (
        build_archived_report_pair(head_sha) if preserve_canonical
        else build_report_commit(head_sha))
    if error:
        return error
    push = git_push_with_credential_fallback(run, url, report_sha)
    concurrent_parent = None

    if push is None or push.returncode:
        last_failure_phase = "push"
        last_failure_reason = git_publication_failure_reason(push)
        # Repeating an authenticated permission refusal cannot advance main.
        # Preserve the local report without waiting through useless retries.
        if last_failure_reason in (
                "credentials_or_repository_access",
                "remote_permission_or_policy"):
            return (f"GIT_SYNC_FAILED: phase=push reason={last_failure_reason}; "
                    "report remains local; inspect Git authentication or branch policy")
        report_sha = None
        for attempt in range(5):
            _publication_retry_sleep(1 << attempt)
            fetch = run("fetch", "--no-tags", "origin", "main", timeout=60)
            if fetch is None or fetch.returncode:
                last_failure_phase = "fetch"
                last_failure_reason = git_publication_failure_reason(fetch)
                continue
            remote_head = run("rev-parse", "FETCH_HEAD")
            if remote_head is None or remote_head.returncode:
                continue
            remote_sha = remote_head.stdout.decode("ascii", "replace").strip()
            if not re.fullmatch(r"[0-9a-f]{40}", remote_sha):
                return "GIT_SYNC_FAILED: fetched origin/main is malformed"
            if remote_sha != head_sha:
                ancestor = run("merge-base", "--is-ancestor",
                               source_sha, remote_sha)
                if ancestor is None:
                    continue
                if ancestor.returncode:
                    return ("GIT_SYNC_FAILED: origin/main no longer descends "
                            "from the tested source; report remains local")
                advanced_paths = run(
                    "diff", "--name-only", "-z", source_sha, remote_sha,
                    "--", ".")
                if advanced_paths is None or advanced_paths.returncode:
                    continue
                changed_paths = [
                    path for path in advanced_paths.stdout.split(b"\0") if path]
                # Markdown-only edits do not invalidate the tested runtime
                # source. Any other tracked advance (except the generated
                # report itself) must keep delayed evidence history-only.
                if any(path != GIT_RESULT.encode("ascii") and
                       not path.lower().endswith(b".md")
                       for path in changed_paths):
                    preserve_canonical = True
                remote_blob = run("show", f"{remote_sha}:{GIT_RESULT}",
                                  timeout=60)
                if remote_blob is not None and not remote_blob.returncode:
                    try:
                        remote_json = json.loads(
                            remote_blob.stdout.decode("utf-8", "replace"))
                        remote_tested = (remote_json.get("tested_commit_sha") or
                                         remote_json.get("source_sha"))
                        if isinstance(remote_tested, str) and \
                                re.fullmatch(r"[0-9a-f]{40}", remote_tested):
                            if remote_tested == source_sha:
                                report_changed = run(
                                    "diff", "--quiet", head_sha, remote_sha,
                                    "--", GIT_RESULT)
                                if report_changed is None:
                                    continue
                                if report_changed.returncode > 1:
                                    return (
                                        "GIT_SYNC_FAILED: could not compare "
                                        "concurrent qualification evidence")
                                if report_changed.returncode:
                                    # Preserve the remote canonical snapshot,
                                    # but commit the delayed host's evidence
                                    # into the same report-only Git history.
                                    preserve_canonical = True
                            else:
                                tested_ancestor = run(
                                    "merge-base", "--is-ancestor",
                                    source_sha, remote_tested)
                                if tested_ancestor is None:
                                    continue
                                if tested_ancestor.returncode > 1:
                                    return (
                                        "GIT_SYNC_FAILED: git merge-base "
                                        "failed while evaluating remote "
                                        "qualification evidence")
                                if not tested_ancestor.returncode:
                                    return (
                                        "SKIPPED_GIT_SYNC: newer-source "
                                        "qualification evidence already "
                                        f"published ({remote_tested[:12]})")
                    except (ValueError, UnicodeDecodeError):
                        pass
            retry_sha, error = (
                build_archived_report_pair(remote_sha) if preserve_canonical
                else build_report_commit(remote_sha))
            if error:
                return error
            retry = git_push_with_credential_fallback(run, url, retry_sha)
            if retry is not None and not retry.returncode:
                report_sha = retry_sha
                if remote_sha != head_sha:
                    concurrent_parent = remote_sha
                break
            last_failure_phase = "push"
            last_failure_reason = git_publication_failure_reason(retry)
            if last_failure_reason in (
                    "credentials_or_repository_access",
                    "remote_permission_or_policy"):
                break
        if report_sha is None:
            return (f"GIT_SYNC_FAILED: phase={last_failure_phase} "
                    f"reason={last_failure_reason}; bounded noninteractive "
                    "push/fetch retries exhausted; report remains local")

    if preserve_canonical:
        # The final main commit restores the previous canonical report. Link
        # the intermediate report-only parent so delayed host evidence is
        # readable by its immutable full commit ID, not the current main file.
        archived = run("rev-parse", f"{report_sha}^")
        archived_sha = (archived.stdout.decode("ascii", "replace").strip()
                        if archived is not None and not archived.returncode
                        else "")
        if not re.fullmatch(r"[0-9a-f]{40}", archived_sha):
            return (f"ARCHIVED_GIT: https://github.com/{REPO}/commit/{report_sha} "
                    f"(main_commit={report_sha}; archived_report_commit=unavailable; "
                    f"tested={source_sha}; canonical test_results.json unchanged)")
        return (f"ARCHIVED_GIT: https://github.com/{REPO}/blob/"
                f"{archived_sha}/{GIT_RESULT} "
                f"(report_commit={archived_sha}; main_commit={report_sha}; "
                f"tested={source_sha}; canonical test_results.json unchanged)")

    if concurrent_parent is not None:
        head_now = run("rev-parse", "HEAD")
        tracked_now = run("diff", "--quiet", "--", ".",
                          f":(exclude){GIT_RESULT}")
        cached_now = run("diff", "--cached", "--quiet", "--", ".",
                         f":(exclude){GIT_RESULT}")
        clean_for_refresh = (
            head_now is not None and not head_now.returncode and
            head_now.stdout.decode("ascii", "replace").strip() == head_sha and
            tracked_now is not None and not tracked_now.returncode and
            cached_now is not None and not cached_now.returncode)
        if clean_for_refresh:
            refresh = run("reset", "--hard", report_sha, timeout=30)
            if refresh is not None and not refresh.returncode:
                return (f"SYNCED_GIT_AFTER_ADVANCE: "
                        f"https://github.com/{REPO}/blob/{report_sha}/{GIT_RESULT} "
                        f"(report_commit={report_sha}; tested={source_sha}; "
                        f"preserved main {concurrent_parent[:12]})")
        return (f"SYNCED_GIT_REMOTE: https://github.com/{REPO}/blob/"
                f"{report_sha}/{GIT_RESULT} "
                f"(report_commit={report_sha}; tested={source_sha}; "
                "local refresh skipped after concurrent main advance)")

    local_ref = run("update-ref", "refs/heads/main", report_sha, head_sha)
    if local_ref is None or local_ref.returncode:
        return (f"SYNCED_GIT_REMOTE: https://github.com/{REPO}/blob/"
                f"{report_sha}/{GIT_RESULT} "
                f"(report_commit={report_sha}; local main refresh failed)")
    index = run("read-tree", report_sha)
    if index is None or index.returncode:
        return (f"SYNCED_GIT_REMOTE: https://github.com/{REPO}/blob/"
                f"{report_sha}/{GIT_RESULT} "
                f"(report_commit={report_sha}; local index refresh failed)")

    return (f"SYNCED_GIT: https://github.com/{REPO}/blob/"
            f"{report_sha}/{GIT_RESULT} "
            f"(report_commit={report_sha}; tested={source_sha})")

def write_failure_diagnostic(result, git_notice, post_test_sync=None):
    """Retain a private, shareable failure summary without raw host identifiers.

    This is never an admission input or a Git publication artifact. It captures
    the measured coalescing rounds automatically even when report push fails.
    """
    post_test_failed = (isinstance(post_test_sync, dict) and
                        post_test_sync.get("status") != "PASS")
    if (result.get("overall") not in ("FAIL", "BLOCKED", "INCOMPLETE") and
            not git_notice.startswith("GIT_SYNC_FAILED") and
            not post_test_failed):
        return None
    benchmarks = result.get("benchmarks") or {}
    if not isinstance(benchmarks, dict):
        benchmarks = {}

    def collect_sessions(name):
        sessions = []
        for index, row in enumerate(benchmarks.get(name, [])[:10], 1):
            if not isinstance(row, dict):
                continue
            arm = row.get("swapz") or {}
            if not isinstance(arm, dict):
                arm = {}
            passes = {}
            for mode in ("sequential", "seeded_random"):
                phase = (arm.get("passes") or {}).get(mode) or {}
                if not isinstance(phase, dict):
                    phase = {}
                kernel = phase.get("kernel_read_path") or {}
                passes[mode] = {
                    key: phase.get(key)
                    for key in (
                        "logical_bytes", "verified_pages",
                        "useful_read_mbps", "read_p99_ms",
                        "lower_read_bytes", "lower_read_requests")
                }
                passes[mode]["kernel_read_path"] = {
                    key: kernel.get(key)
                    for key in KERNEL_READ_FIELDS
                } if isinstance(kernel, dict) else {}
                host_cpu = phase.get("host_cpu")
                passes[mode]["host_cpu"] = {
                    key: host_cpu.get(key)
                    for key in HOST_CPU_FIELDS
                } if isinstance(host_cpu, dict) else {}
            sessions.append({
                "round": index,
                "read_coalesce": row.get("read_coalesce"),
                "status": row.get("status"),
                "order": row.get("order"),
                "device_model": row.get("device_model"),
                "source_sha": arm.get("source_sha"),
                "packed_saved_blocks": arm.get("packed_saved_blocks"),
                "passes": passes,
            })
        return sessions

    physical_trial = result.get("algorithm_real_swap") or {}
    if not isinstance(physical_trial, dict):
        physical_trial = {}
    physical_qualification = result.get("physical_qualification") or {}
    if not isinstance(physical_qualification, dict):
        physical_qualification = {}
    host_identity = result.get("host_identity") or {}
    if not isinstance(host_identity, dict):
        host_identity = {}

    diagnostic = {
        "schema": "swapz-private-qualification-failure-v1",
        "architecture": host_identity.get("architecture"),
        "kernel_release": result.get("kernel_release"),
        "physical_trial": {
            "overall": physical_trial.get("overall"),
            "reason": physical_trial.get("reason"),
            "diagnostic": physical_trial.get("diagnostic"),
        },
        "physical_qualification": {
            "overall": physical_qualification.get("overall"),
            "reason": physical_qualification.get("reason"),
        },
        "source_sha": result.get("source_sha"),
        "tested_commit_sha": result.get("tested_commit_sha"),
        "overall": result.get("overall"),
        "git_result": git_notice if git_notice.startswith(
            "GIT_SYNC_FAILED") else "not_a_publication_failure",
        "post_test_main_sync": (
            public_main_sync_record(post_test_sync)
            if isinstance(post_test_sync, dict) else None),
        "checkout_preflight": result.get("checkout_preflight"),
        "stages": [{
            "name": stage.get("name"),
            "status": stage.get("status"),
            "failed_phase": stage.get("failed_phase"),
            "reason": stage.get("diagnostic"),
        } for stage in result.get("stages", []) if isinstance(stage, dict) and
            stage.get("status") in ("FAIL", "BLOCKED")],
        "fast_verdict": benchmarks.get("read_coalesce_ab"),
        "fast_sessions": collect_sessions("read_coalesce_ab_sessions"),
        "serial_verdict": benchmarks.get("sd_read_coalesce_ab"),
        "serial_sessions": collect_sessions("sd_read_coalesce_ab_sessions"),
    }
    path = None
    try:
        directory = ROOT / "build/tests"
        directory.mkdir(parents=True, exist_ok=True)
        if directory.is_symlink():
            return None
        descriptor, filename = tempfile.mkstemp(
            prefix="swapz-qualification-failure-", suffix=".json",
            dir=directory)
        path = Path(filename)
        with os.fdopen(descriptor, "w", encoding="utf-8") as output:
            json.dump(diagnostic, output, indent=2, sort_keys=True,
                      allow_nan=False)
            output.write("\n")
        return path.relative_to(ROOT).as_posix()
    except (OSError, TypeError, ValueError):
        if path is not None:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
        return None


def _validate_host_identity_metadata(metadata):
    if (not stat.S_ISREG(metadata.st_mode) or metadata.st_uid != 0 or
            metadata.st_nlink != 1 or (metadata.st_mode & 0o022)):
        raise ValueError("untrusted_metadata")


def _validate_host_identity_metadata_stable(before, after):
    stable_fields = ("st_dev", "st_ino", "st_mode", "st_uid", "st_gid",
                     "st_nlink", "st_size", "st_mtime_ns", "st_ctime_ns")
    if any(getattr(before, field) != getattr(after, field)
           for field in stable_fields):
        raise ValueError("changed_during_read")


def _read_host_identity_record_privileged(path, byte_limit):
    """Read a pinned protected identity using a fixed, bounded root command."""
    if path not in ("/sys/class/dmi/id/product_uuid", "/etc/machine-id"):
        raise PermissionError("privileged host identity path refused")

    # O_PATH pins the original inode without read permission. The root helper
    # opens that same inode through procfs, not a second pathname lookup.
    descriptor = os.open(path, os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        before = os.fstat(descriptor)
        _validate_host_identity_metadata(before)
        try:
            # Never execute checkout code as root, prompt for authorization,
            # or expose raw host identifiers in command arguments or stderr.
            completed = subprocess.run(
                ["/usr/bin/sudo", "-n", "--", "/usr/bin/head", "-c",
                 str(byte_limit), "--", f"/proc/{os.getpid()}/fd/{descriptor}"],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, timeout=8, check=False)
        except (OSError, subprocess.TimeoutExpired):
            raise PermissionError("privileged host identity read unavailable") from None
        if completed.returncode:
            raise PermissionError("privileged host identity read unavailable")
        record = completed.stdout
        after = os.fstat(descriptor)
        _validate_host_identity_metadata_stable(before, after)
    finally:
        os.close(descriptor)
    if len(record) == byte_limit:
        raise ValueError("oversized_file")
    return record


def _read_host_identity_record(path, byte_limit):
    """Read one trusted, stable host record without following a symlink."""
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_CLOEXEC |
                             os.O_NOFOLLOW | os.O_NONBLOCK)
    except PermissionError:
        # Read-only sudo is already required by the owned-RAM qualification.
        # A missing noninteractive privilege remains an ordinary refusal.
        return _read_host_identity_record_privileged(path, byte_limit)
    with os.fdopen(descriptor, "rb") as source:
        before = os.fstat(source.fileno())
        _validate_host_identity_metadata(before)
        record = source.read(byte_limit)
        after = os.fstat(source.fileno())
        _validate_host_identity_metadata_stable(before, after)
    if len(record) == byte_limit:
        raise ValueError("oversized_file")
    return record


def report_host_identity():
    """Stable hardware-and-OS identity; never publish raw identifiers or hostname."""
    # The qualification JSON parser still requires v1; its digest is v2.
    schema = "swapz-host-v1"

    def refusal(expected_class, observed_class, reason):
        return {"schema": schema, "status": "UNAVAILABLE",
                "phase": "host_identity", "expected_input_class": expected_class,
                "observed_validity_class": observed_class,
                "refusal_reason": reason}

    records = []
    inputs = (
        ("/sys/class/dmi/id/product_uuid", 40,
         rb"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}",
         "root_owned_regular_dmi_uuid_36_hex_hyphens_optional_lf"),
        ("/etc/machine-id", 64, rb"[0-9a-fA-F]{32}",
         "root_owned_regular_machine_id_32_hex_optional_lf"),
    )
    for path, byte_limit, pattern, expected_class in inputs:
        try:
            record = _read_host_identity_record(path, byte_limit)
        except FileNotFoundError:
            return refusal(expected_class, "missing", "file_missing")
        except OSError:
            return refusal(expected_class, "unreadable", "read_failed")
        except ValueError as error:
            reason = str(error)
            if reason not in ("untrusted_metadata", "changed_during_read",
                              "oversized_file"):
                reason = "invalid_file_state"
            observed = {"untrusted_metadata": "untrusted",
                        "changed_during_read": "changed",
                        "oversized_file": "malformed"}.get(reason, "untrusted")
            return refusal(expected_class, observed, reason)
        if record.endswith(b"\n"):
            record = record[:-1]
        if (re.fullmatch(pattern, record) is None or
                not any(byte not in (ord("0"), ord("-")) for byte in record)):
            return refusal(expected_class, "malformed", "invalid_format_or_zero")
        records.append(record.lower())

    try:
        architecture = os.uname().machine
    except OSError:
        return refusal("runtime_architecture", "unavailable", "uname_failed")
    return {"schema": schema, "architecture": architecture,
            "id_sha256": hashlib.sha256(
                b"swapz-host-v2\0" + b"".join(records)).hexdigest()}

def goal_scorecard(result):
    """Descriptive ID174 class goals; never an input to any qualification gate."""
    try:
        rows = product_goals.scorecard(product_goals.report_points(result))
    except (KeyError, TypeError, ValueError, ZeroDivisionError) as error:
        return {"overall": "UNAVAILABLE", "reason": type(error).__name__, "rows": []}
    if not any(row["status"] != "UNAVAILABLE" for row in rows):
        return {"overall": "UNAVAILABLE", "rows": rows}
    return {"overall": "DESCRIPTIVE",
            "guard_floor_pct": product_goals.GUARD_FLOOR_PCT, "rows": rows}


def tracked_source_checkout_preflight():
    """Reject uncommitted tracked source before any expensive qualification.

    Report only bounded, validated repository-relative names. Never execute
    external diff drivers, fetch credentials or touch untracked work.
    The generated canonical JSON report is intentionally not source.
    """
    branch = git_result(["symbolic-ref", "--quiet", "--short", "HEAD"])
    if branch is None or branch.returncode or branch.stdout.strip() != b"main":
        return {"reason": "checkout_not_on_main", "changed_paths": []}

    changed_paths = []
    seen = set()
    for cached in (False, True):
        command = ["diff", "--no-ext-diff", "--no-textconv"]
        if cached:
            command.append("--cached")
        command.extend((
            "--name-only", "-z", "--", ".", f":(exclude){GIT_RESULT}"))
        files = git_result(command)
        if files is None or files.returncode:
            return {"reason": "tracked_source_inspection_unavailable",
                    "changed_paths": []}
        for raw_path in files.stdout.split(b"\0"):
            if not raw_path:
                continue
            try:
                name = raw_path.decode("utf-8")
            except UnicodeDecodeError:
                return {"reason": "nonstandard_tracked_source_path",
                        "changed_paths": []}
            if (re.fullmatch(
                    r"(?:[A-Za-z0-9._+-]{1,96}/){0,6}"
                    r"[A-Za-z0-9._+-]{1,96}", name) is None or
                    any(part in (".", "..") for part in name.split("/"))):
                return {"reason": "nonstandard_tracked_source_path",
                        "changed_paths": []}
            if name not in seen:
                seen.add(name)
                changed_paths.append(name)
    if changed_paths:
        return {"reason": "uncommitted_tracked_source",
                "changed_paths": changed_paths[:8],
                "total_changed_paths": len(changed_paths)}
    return None


def qualification_overall(exit_code, stages):
    """Require the complete ordered owner matrix and integer-zero exits."""
    if any(stage.get("status") == "FAIL" for stage in stages):
        return "FAIL"
    if any(stage.get("status") == "BLOCKED" for stage in stages):
        return "BLOCKED"
    if exit_code:
        return "FAIL"
    if tuple(stage.get("name") for stage in stages) != OFFICIAL_STAGE_NAMES:
        return "INCOMPLETE"
    if any(stage.get("status") != "PASS" or
           type(stage.get("exit_code")) is not int or
           stage["exit_code"] != 0 for stage in stages):
        return "INCOMPLETE"
    return "PASS"


def required_benchmark_gates_pass(benchmarks, tier="full"):
    """Only current, non-retired loaded evidence may gate qualification."""
    if tier == "install":
        # Speed was not measured. The safety evidence alone must be complete.
        return benchmarks["loaded_correctness"].get("overall") == "PASS"
    return (
        benchmarks["verdicts"].get("overall") == "PASS_BOUNDED_RAM_MATRIX" and
        benchmarks["write_saturation"].get("overall") ==
        "PASS_WRITE_SATURATION_EVIDENCE"
    )


# Development-only reuse is intentionally narrower than qualification: only
# the three completed rootless/kernel-warning stages can be reused. Privileged
# loaded sessions are always recreated from the safety preflight.
DEVELOPMENT_RESUME_SCHEMA = "swapz-make-test-development-resume-v1"
DEVELOPMENT_RESUME_MAX_BYTES = 65536
DEVELOPMENT_RESUME_STAGES = OFFICIAL_STAGE_NAMES[1:4]
# Only these isolated, serial rootless fixtures may reuse a prior PASS.
# Native Make, concurrent fixture groups and privileged checks always rerun.
# Only shared-object-built, output-independent native targets with a complete
# executable digest inventory may skip *execution* after Make has rebuilt all
# prerequisites. Each target has its own private file for parallel Make jobs.
# GC must execute: its scan-scaling output is required parent evidence.
DEVELOPMENT_RESUME_NATIVE_SUITES = ("mapping", "lower-io")
DEVELOPMENT_RESUME_ROOTLESS_SUITES = (
    "tests/runtime/native/primary-lifecycle-audit-test.py",
    "tests/runtime/native/primary-lifecycle-nullblk-qualifier-test.py",
    "tests/runtime/native/primary-real-swap-test.py",
    "tests/runtime/native/primary-real-swap-parent-ownership-test.py",
    "tests/runtime/native/primary-real-swap-oracle-terminal-test.py",
    "tests/runtime/native/test-report-test.py",
    "tests/runtime/native/physical-swap-probe-test.py",
)


def validated_development_resume_suites(suites):
    """Require a reviewed, ordered, duplicate-free subset."""
    if (not isinstance(suites, list) or
            len(suites) > len(DEVELOPMENT_RESUME_ROOTLESS_SUITES) or
            any(type(name) is not str for name in suites)):
        return None
    return (suites if suites == [
        name for name in DEVELOPMENT_RESUME_ROOTLESS_SUITES
        if name in suites] else None)



def development_resume_directory(*, create=False):
    """Admit only a private owned directory, never a path substitution."""
    parent = ROOT / "build/tests"
    try:
        if create:
            parent.mkdir(parents=True, exist_ok=True)
        for path in (ROOT / "build", parent):
            metadata = path.lstat()
            if (not stat.S_ISDIR(metadata.st_mode) or
                    metadata.st_uid != os.geteuid()):
                return None
        directory = parent / "make-test-resume"
        if create:
            directory.mkdir(mode=0o700, exist_ok=True)
        metadata = directory.lstat()
        if (not stat.S_ISDIR(metadata.st_mode) or
                metadata.st_uid != os.geteuid() or
                stat.S_IMODE(metadata.st_mode) != 0o700):
            return None
        return directory
    except OSError:
        return None


def development_native_make_jobs():
    """Fingerprint effective native Make concurrency without ephemeral FDs."""
    explicit_jobs = os.environ.get("SWAPZ_TEST_JOBS")
    if explicit_jobs:
        return explicit_jobs
    makeflags = os.environ.get("MAKEFLAGS", "")
    # GNU Make exports -jN alongside an ephemeral FIFO path or jobserver FD
    # pair. Only the effective parallel count belongs in a reusable key.
    job_counts = re.findall(r"(?:^|\s)-j([0-9]*)(?=\s|$)", makeflags)
    if job_counts:
        # Multiple conflicting flags, zero and unbounded numeric values
        # cannot establish a reliable reusable scheduling identity.
        if len(set(job_counts)) != 1:
            return None
        count = job_counts[0]
        if count and (len(count) > 8 or int(count) == 0):
            return None
        return "inherited:" + (str(int(count)) if count else "unlimited")
    if "--jobserver-auth=" in makeflags or "--jobserver-fds=" in makeflags:
        # An opaque jobserver with no recoverable -j count runs fresh.
        return None
    return "serial"


def development_resume_context(result, kdir):
    """Bind cached work to the exact source, host, kernel and rebuilt bytes."""
    host = result.get("host_identity", {})
    source_sha = result.get("tested_commit_sha")
    artifacts = qualification_artifact_digests()
    native_make_jobs = development_native_make_jobs()
    if (native_make_jobs is None or
            not isinstance(host, dict) or
            not _valid_sha256(host.get("id_sha256")) or
            not isinstance(source_sha, str) or
            re.fullmatch(r"[0-9a-f]{40}", source_sha) is None or
            not owner_qualification_artifacts_available(artifacts) or
            not isinstance(kdir, str) or not kdir or len(kdir) > 4096):
        return None
    return {
        "source_sha": source_sha,
        "host_sha256": host["id_sha256"],
        "architecture": host.get("architecture"),
        "kernel_release": result.get("kernel_release"),
        "kdir": kdir,
        "rootless_jobs": os.environ.get("SWAPZ_ROOTLESS_JOBS", "auto"),
        # The effective count survives jobserver FD/FIFO path changes, but
        # a different inherited -jN invalidates the prior private PASS.
        "native_make_jobs": native_make_jobs,
        "artifacts": artifacts,
    }


def validated_development_resume_stages(stages):
    """Reject forged, out-of-order or unbounded checkpoint phase records."""
    if not isinstance(stages, list) or len(stages) > len(DEVELOPMENT_RESUME_STAGES):
        return None
    valid = []
    allowed_names = rootless_phase_names()
    for index, stage in enumerate(stages):
        if (not isinstance(stage, dict) or
                stage.get("name") != DEVELOPMENT_RESUME_STAGES[index] or
                stage.get("status") != "PASS" or
                type(stage.get("exit_code")) is not int or
                stage["exit_code"] != 0 or
                type(stage.get("elapsed_s")) not in (int, float) or
                not math.isfinite(stage["elapsed_s"]) or
                not 0 <= stage["elapsed_s"] <= 100000000):
            return None
        allowed = {"name", "status", "exit_code", "elapsed_s"}
        if index == 0:
            allowed.update(("phase_elapsed_s", "substage_elapsed_s"))
            timings = stage.get("substage_elapsed_s")
            if timings is not None and (
                    not isinstance(timings, dict) or
                    set(timings) != {"native_make_s", "remaining_contracts_s"} or
                    any(type(value) is not int or not 0 <= value <= 100000000
                        for value in timings.values())):
                return None
            phases = stage.get("phase_elapsed_s")
            if phases is not None:
                if not isinstance(phases, list) or len(phases) > 128:
                    return None
                seen = set()
                for phase in phases:
                    if (not isinstance(phase, dict) or
                            set(phase) != {"name", "elapsed_s"} or
                            not isinstance(phase["name"], str) or
                            not rootless_phase_name_allowed(
                                phase["name"], allowed_names) or
                            phase["name"] in seen or
                            type(phase["elapsed_s"]) is not int or
                            not 0 <= phase["elapsed_s"] <= 100000000):
                        return None
                    seen.add(phase["name"])
        if set(stage) - allowed:
            return None
        valid.append(stage)
    return valid


def read_development_resume_checkpoint(context, *, suites=False,
                                       native_suite=None):
    """Read a bounded owner-only checkpoint. Any mismatch runs fresh."""
    if (context is None or
            (native_suite is not None and (
                suites or native_suite not in DEVELOPMENT_RESUME_NATIVE_SUITES))):
        return None
    directory = development_resume_directory()
    if directory is None:
        return None
    descriptor = -1
    try:
        filename = ("native-" + native_suite + ".json" if native_suite
                    else "suites.json" if suites else "state.json")
        descriptor = os.open(
            directory / filename,
            os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
        before = os.fstat(descriptor)
        if (not stat.S_ISREG(before.st_mode) or
                before.st_uid != os.geteuid() or before.st_nlink != 1 or
                stat.S_IMODE(before.st_mode) != 0o600 or
                not 0 < before.st_size <= DEVELOPMENT_RESUME_MAX_BYTES):
            return None
        payload = os.read(descriptor, before.st_size + 1)
        after = os.fstat(descriptor)
        if (len(payload) != before.st_size or
                (before.st_ino, before.st_dev, before.st_size,
                 before.st_mtime_ns, before.st_ctime_ns) !=
                (after.st_ino, after.st_dev, after.st_size,
                 after.st_mtime_ns, after.st_ctime_ns)):
            return None

        def unique_object(pairs):
            value = {}
            for key, entry in pairs:
                if key in value:
                    raise ValueError("duplicate checkpoint field")
                value[key] = entry
            return value

        saved = json.loads(payload.decode("utf-8"),
                           object_pairs_hook=unique_object)
        field = ("native_suites" if native_suite else
                 "suites" if suites else "stages")
        schema = (DEVELOPMENT_RESUME_SCHEMA + "-native" if native_suite else
                  DEVELOPMENT_RESUME_SCHEMA + "-suites" if suites
                  else DEVELOPMENT_RESUME_SCHEMA)
        if (not isinstance(saved, dict) or
                set(saved) != {"schema", "context", field} or
                saved["schema"] != schema or saved["context"] != context):
            return None
        if native_suite:
            return ([native_suite] if type(saved[field]) is list and
                    saved[field] == [native_suite] else None)
        return (validated_development_resume_suites(saved[field]) if suites
                else validated_development_resume_stages(saved[field]))
    except (OSError, ValueError, TypeError, UnicodeError):
        return None
    finally:
        if descriptor >= 0:
            os.close(descriptor)


def write_development_resume_checkpoint(context, stages, *, suites=False,
                                        native_suite=None):
    """Durably save reviewed PASS evidence; never publish it to Git."""
    if native_suite is not None and (
            suites or native_suite not in DEVELOPMENT_RESUME_NATIVE_SUITES):
        return False
    validated = (
        [native_suite] if native_suite and type(stages) is list and
        stages == [native_suite] else
        validated_development_resume_suites(stages) if suites else
        validated_development_resume_stages(stages) if native_suite is None
        else None)
    if context is None or validated is None:
        return False
    directory = development_resume_directory(create=True)
    if directory is None:
        return False
    field = ("native_suites" if native_suite else
             "suites" if suites else "stages")
    schema = (DEVELOPMENT_RESUME_SCHEMA + "-native" if native_suite else
              DEVELOPMENT_RESUME_SCHEMA + "-suites" if suites
              else DEVELOPMENT_RESUME_SCHEMA)
    payload = (json.dumps({
        "schema": schema, "context": context, field: stages,
    }, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n").encode(
        "utf-8")
    if len(payload) > DEVELOPMENT_RESUME_MAX_BYTES:
        return False
    descriptor = -1
    temporary = None
    try:
        descriptor, temporary = tempfile.mkstemp(prefix=".state-", dir=directory)
        with os.fdopen(descriptor, "wb") as output:
            descriptor = -1
            output.write(payload)
            output.flush()
            os.fsync(output.fileno())
        filename = ("native-" + native_suite + ".json" if native_suite
                    else "suites.json" if suites else "state.json")
        os.replace(temporary, directory / filename)
        directory_descriptor = os.open(
            directory, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        try:
            os.fsync(directory_descriptor)
        finally:
            os.close(directory_descriptor)
        return True
    except OSError:
        return False
    finally:
        if descriptor >= 0:
            os.close(descriptor)
        if temporary is not None:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass
            except OSError:
                pass


def reset_development_resume_checkpoint():
    """A new fresh run invalidates an older PASS before it executes tests."""
    directory = development_resume_directory()
    if directory is None:
        return
    try:
        for filename in ("state.json", "suites.json", "native-mapping.json",
                         "native-lower-io.json"):
            (directory / filename).unlink(missing_ok=True)
    except OSError:
        pass


def development_resume_stage_record(stage):
    """Never copy uncontrolled output or raw host identifiers to a cache."""
    record = {key: stage[key] for key in (
        "name", "status", "exit_code", "elapsed_s")}
    if stage["name"] == DEVELOPMENT_RESUME_STAGES[0]:
        for key in ("phase_elapsed_s", "substage_elapsed_s"):
            if key in stage:
                record[key] = stage[key]
    return record


def display_development_resume_rootless(stage, progress_table):
    """Keep cached suites in the same unified progress table, not stdout notes."""
    phases = stage.get("phase_elapsed_s") or []
    if not phases:
        progress_table.complete(
            "Rootless", "Cached rootless contracts (dev)", "REUSED",
            f"{stage['elapsed_s']:.1f}s")
    else:
        for phase in phases:
            progress_table.complete(
                "Rootless", rootless_suite_display_name(phase["name"]),
                "REUSED", f"{phase['elapsed_s']}s")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--kdir", required=True)
    parser.add_argument("--tier", choices=("algorithm", "install", "full"),
                        default="full")
    args = parser.parse_args()
    resume_value = os.environ.get("RESUME", "")
    if resume_value not in ("", "0", "1"):
        print("  BLOCKED: RESUME accepts only 1 for development-only reuse",
              flush=True)
        return 2
    if resume_value == "1" and args.tier != "algorithm":
        print("  BLOCKED: development resume is available only for make test",
              flush=True)
        return 2
    lock_fd, expected_source, lock_error = acquire_make_test_lock()
    if lock_error is not None:
        print("  BLOCKED: phase=main-sync-lock "
              f"reason={lock_error}; no qualification stage started",
              flush=True)
        return 2
    try:
        sync_result = (local_main_source_for_test(expected_source)
                       if args.tier == "algorithm"
                       else sync_main_before_test(expected_source))
        if sync_result.get("status") == "PASS":
            if (expected_source is not None and
                    sync_result.get("source_sha") != expected_source):
                sync_result = _blocked_sync_result(
                    "source_advanced_again_before_test_start",
                    expected_source,
                    sync_result.get("source_sha"))
            elif sync_result.get("source_changed"):
                report_snapshot = sync_result.get("report_snapshot")
                print("  Main source advanced before qualification; "
                      "restarting the same make goal once", flush=True)
                if report_snapshot:
                    print("  Preserved prior report: "
                          f"{report_snapshot} (mode 0600)", flush=True)
                reason = reexecute_make_after_source_sync(
                    args, lock_fd, sync_result.get("source_sha", ""))
                sync_result = _blocked_sync_result(
                    reason, observed_source=sync_result.get("source_sha"),
                    report_snapshot=report_snapshot)
        # Even a locally BLOCKED algorithm run must not fall through into
        # legacy remote report publication or post-test main synchronization.
        if args.tier == "algorithm":
            sync_result["source_policy"] = "local"
        return _run_qualification(args, sync_result)
    finally:
        if lock_fd is not None:
            os.close(lock_fd)


def _run_qualification(args, sync_result):
    # Isolated historical report mocks supply only kdir.
    tier = args.tier if isinstance(getattr(args, "tier", None), str) else "full"
    resume_requested = os.environ.get("RESUME") == "1" and tier == "algorithm"
    local_only = (tier == "algorithm" and
                  (sync_result.get("source_policy") == "local" or
                   sync_result.get("reason") == "local_source_pinned"))
    result = {
        "schema": "swapz-test-results-v1",
        "host_identity": report_host_identity(),
        "source_sha": git_sha(),
        "tested_commit_sha": git_sha(),
        "kernel_release": os.uname().release,
        "qualification": "RAM_BACKED_NULL_BLK_ONLY",
        "qualification_tier": QUALIFICATION_TIERS[tier],
        "source_sync": public_main_sync_record(sync_result),
        "stages": [],
        "benchmarks": {"sessions": [], "verdicts": {"overall": "NOT_RUN"},
                       "loaded_correctness": {"overall": "NOT_RUN"},
                       "write_saturation_sessions": [],
                       "write_saturation": {"overall": "NOT_RUN"},
                       "storage_envelope_sessions": [],
                       "storage_envelopes": {"overall": "NOT_RUN"},
                       "lane_gap_attribution": []},
        "overall": "INCOMPLETE"
    }
    make_cmd, parallelism = make_invocation()
    sync_source = sync_result.get("source_sha")
    if not isinstance(sync_source, str):
        sync_source = "unavailable"
    print({"full": "swapz: full test and benchmark qualification",
           "install": "swapz: safety checks before an install; no speed comparison",
           "algorithm": "swapz: algorithm RAM qualification; physical admission "
                        "pending"}[tier])
    if resume_requested:
        result["development_resume"] = {
            "status": "DEVELOPMENT_ONLY", "reused_stages": [],
            "checkpoint": "NOT_AVAILABLE",
        }
        print("  Development resume requested: only matching completed "
              "rootless/kernel-warning stages may be reused; loaded device "
              "work is always fresh", flush=True)
    print("  " + ("Local source qualification: " if local_only
                   else "Main synchronization: ") +
          f"{sync_result.get('status', 'BLOCKED')} "
          f"reason={sync_result.get('reason', 'unavailable')} "
          f"source={sync_source[:12]}",
          flush=True)
    if sync_result.get("report_snapshot"):
        print("  Preserved prior report: "
              f"{sync_result['report_snapshot']} (mode 0600)", flush=True)
    rootless_override = os.environ.get("SWAPZ_ROOTLESS_JOBS", "auto")
    if rootless_override == "1":
        print(f"  Rootless serial diagnostic mode; "
              f"loaded qualification stays sequential; {parallelism}")
    elif rootless_override == "2":
        print(f"  Audited rootless groups use 2 workers; "
              f"loaded qualification stays sequential; {parallelism}")
    else:
        print("  Rootless: automatic CPU-aware groups; hardware benchmarks sequential.")
        print(f"  {parallelism}")
    progress_table = QualificationProgressTable()
    stages = [
        ("Build module and helpers", [*make_cmd, f"KDIR={args.kdir}"]),
        ("Native and rootless contracts",
         ["bash", "tests/tools/test-rootless.sh"] +
         {"algorithm": ["--algorithm"], "install": ["--install"]}.get(tier, [])),
        ("Kernel warnings W=1", [*make_cmd, "-C", "src/kernel",
                                 f"KDIR={args.kdir}", "W=1", "all"]),
        ("Kernel warnings W=2", [*make_cmd, "-C", "src/kernel",
                                 f"KDIR={args.kdir}", "W=2", "all"]),
        ("Owned RAM smoke + mixed/QD pilot",
         ["bash", "tests/tools/test-loaded.sh"] +
         (["--install"] if tier == "install" else []))
    ]
    checkout_preflight = (
        None if sync_result.get("status") == "PASS" else
        {"reason": "main_sync_" +
         str(sync_result.get("reason", "unavailable")),
         "changed_paths": sync_result.get("changed_paths", []),
         "total_changed_paths": sync_result.get(
             "total_changed_paths", len(sync_result.get("changed_paths", [])))})
    if checkout_preflight is None:
        checkout_preflight = tracked_source_checkout_preflight()
    exit_code = 0
    # A normal invocation must not inherit earlier success after new failures.
    # Only the explicit development mode may read a prior private checkpoint.
    if checkout_preflight is None and not resume_requested:
        reset_development_resume_checkpoint()
    checkpoint_context = None
    cached_stages = []
    checkpoint_stages = []
    rootless_cached_suites = []
    rootless_recorded_suites = []
    rootless_cache_context = None
    # Private only: never attach boot/kernel identity to the public result.
    qualification_identity = None

    def record_completed_rootless_suite(name):
        nonlocal rootless_cache_context, rootless_recorded_suites
        # A suite PASS observed during an uncommitted source edit is not
        # evidence for the original tested commit, even if the edit is
        # reverted before the containing rootless stage exits.
        if not source_checkout_stability(
                sync_result.get("head_sha"),
                sync_result.get("source_sha")).get("stable"):
            return
        # A native test may rebuild an existing artifact; rebind only a
        # newly observed PASS, never old PASS records, to its new identity.
        current_context = development_resume_context(result, args.kdir)
        if current_context is None:
            return
        if current_context != rootless_cache_context:
            rootless_cache_context = current_context
            rootless_recorded_suites = []
        if name not in rootless_recorded_suites:
            rootless_recorded_suites = [
                candidate for candidate in DEVELOPMENT_RESUME_ROOTLESS_SUITES
                if candidate == name or candidate in rootless_recorded_suites]
            write_development_resume_checkpoint(
                current_context, rootless_recorded_suites, suites=True)
    if checkout_preflight is not None:
        # A dirty nested unittest can fail while the production source is
        # unchanged. Refuse the long run before collecting misleading evidence.
        result["checkout_preflight"] = checkout_preflight
        if sync_result.get("status") != "PASS":
            print("  BLOCKED: pretest main synchronization failed; "
                  "qualification stages not started", flush=True)
            print("        phase=pretest-main-sync expected=clean-aligned-main "
                  f"observed={sync_result.get('reason', 'unavailable')}",
                  flush=True)
            print("  Next: resolve the reported Git state without discarding "
                  "local work, then rerun make test", flush=True)
        else:
            print("  BLOCKED: tracked source/index preflight failed; "
                  "qualification stages not started", flush=True)
            print(f"  Checkout cause: {checkout_preflight['reason']}", flush=True)
        for changed_path in checkout_preflight.get("changed_paths", []):
            print(f"        Modified tracked source: {changed_path}", flush=True)
        remaining = (
            checkout_preflight.get("total_changed_paths", 0) -
            len(checkout_preflight.get("changed_paths", [])))
        if remaining > 0:
            print(f"        Additional modified paths withheld: {remaining}",
                  flush=True)
        print("  Next: reconcile unpublished edits on main without discarding "
              "them, then rerun make test", flush=True)
        exit_code = 2
    else:
        expected_head = sync_result.get("head_sha")
        expected_source = sync_result.get("source_sha")
        for i, (title, command) in enumerate(stages):
            stability = source_checkout_stability(
                expected_head, expected_source)
            if not stability.get("stable"):
                checkout_preflight = {
                    "reason": "source_changed_before_stage",
                    "source_stability": stability.get("reason", "unknown"),
                    "changed_paths": stability.get("changed_paths", []),
                    "total_changed_paths": stability.get(
                        "total_changed_paths",
                        len(stability.get("changed_paths", []))) }
                result["source_stability"] = stability
                exit_code = 2
                break
            if tier == "algorithm":
                # A refusal is sticky: a later matching sample cannot repair
                # an unavailable or different earlier stage boundary.
                try:
                    current_identity = ram_qualification_identity.current_identity()
                except ValueError:
                    current_identity = None
                if i == 0:
                    qualification_identity = current_identity
                elif current_identity != qualification_identity:
                    qualification_identity = None
            if i == 1:
                # Build/provenance checks always run on the current checkout.
                checkpoint_context = development_resume_context(
                    result, args.kdir)
                rootless_cache_context = checkpoint_context
                if resume_requested:
                    cached_stages = (
                        read_development_resume_checkpoint(checkpoint_context)
                        or [])
                    rootless_cached_suites = (
                        read_development_resume_checkpoint(
                            checkpoint_context, suites=True) or [])
                    rootless_recorded_suites = list(rootless_cached_suites)
                    result["development_resume"]["checkpoint"] = (
                        "MATCHED" if cached_stages else "NOT_AVAILABLE")
            reused_stage = (
                resume_requested and 1 <= i <= len(cached_stages) and i <= 3)
            if reused_stage:
                saved_stage = cached_stages[i - 1]
                cached_record = dict(saved_stage)
                cached_record["status"] = "REUSED"
                cached_record["development_cache"] = "PASS_IN_PRIOR_RUN"
                result["stages"].append(cached_record)
                if i == 1:
                    display_development_resume_rootless(
                        saved_stage, progress_table)
                result["development_resume"]["reused_stages"].append(title)
                code = 0
            else:
                rootless_options = (
                    {"rootless_resume_suites": rootless_cached_suites,
                     "rootless_suite_completed": record_completed_rootless_suite,
                     "native_cache_mode": (
                         "resume" if resume_requested else "record"),
                     "native_cache_kdir": args.kdir}
                    if i == 1 and tier == "algorithm" else {})
                if i == 4 and tier == "algorithm":
                    # Ask at the loaded boundary, after source and rootless
                    # checks. Never grant recovery permission from a name.
                    offer_retained_physical_trial_reconciliation()
                code = run_stage(
                    title, command, result, parse_bench=(i == 4),
                    speed_comparisons=(tier != "install"),
                    stream_rootless_progress=(i == 1),
                    progress_table=progress_table,
                    retain_private_failure_output=(i == 4), **rootless_options)
                if i == 1 and resume_requested and result["stages"]:
                    result["development_resume"]["reused_rootless_suites"] = (
                        result["stages"][-1].get("reused_rootless_suites", []))
                    result["development_resume"]["reused_native_suites"] = (
                        result["stages"][-1].get("reused_native_suites", []))
            if code:
                exit_code = code
                break
            if i == 4 and tier == "algorithm":
                try:
                    if (ram_qualification_identity.current_identity() !=
                            qualification_identity):
                        qualification_identity = None
                except ValueError:
                    qualification_identity = None
            stability = source_checkout_stability(
                expected_head, expected_source)
            if not stability.get("stable"):
                if result["stages"]:
                    result["stages"][-1].update(
                        status="BLOCKED", exit_code=2,
                        source_stability=stability.get("reason", "unknown"))
                result["source_stability"] = stability
                exit_code = 2
                break
            if 1 <= i <= 3 and len(checkpoint_stages) == i - 1:
                # The native rootless stage may create the oracle binary
                # absent just after build; establish the key after that PASS.
                # It can also rebuild an existing oracle, so record the final
                # artifact digest instead of the pre-native-Make identity.
                if (checkpoint_context is None or
                        (i == 1 and not reused_stage)):
                    checkpoint_context = development_resume_context(
                        result, args.kdir)
                passed = (saved_stage if reused_stage else
                          development_resume_stage_record(result["stages"][-1]))
                if passed["status"] == "PASS":
                    checkpoint_stages.append(passed)
                    # This is a private best-effort development accelerator,
                    # never permission to bypass a qualification gate.
                    if not write_development_resume_checkpoint(
                            checkpoint_context, checkpoint_stages):
                        if resume_requested:
                            result["development_resume"]["checkpoint"] = (
                                "WRITE_UNAVAILABLE")
    print_stage_results(stages, result["stages"], progress_table)
    if result["stages"] and result["stages"][0].get("status") == "PASS":
        # Record the bytes left by the complete qualification sequence. Physical
        # smoke later requires this report identity, the signed review identity,
        # and the private snapshot identity to agree exactly.
        result["qualified_artifacts"] = qualification_artifact_digests()
    else:
        result["qualified_artifacts"] = {
            "status": "UNAVAILABLE",
            "reason": "build stage did not pass",
        }
    result["overall"] = (
        "BLOCKED" if checkout_preflight is not None
        else qualification_overall(exit_code, result["stages"]))
    if not exit_code:
        benchmark = result["benchmarks"]["verdicts"]
        if benchmark.get("overall") == "PASS_BOUNDED_RAM_MATRIX" and \
                re.fullmatch(r"[0-9a-f]{40}", result["tested_commit_sha"]):
            if any(session.get("source_sha") != result["tested_commit_sha"]
                   for session in result["benchmarks"]["sessions"]):
                benchmark["overall"] = "INCONCLUSIVE"
                benchmark["reason"] = "Loaded benchmark source Git ID mismatched tested checkout"
        saturation = result["benchmarks"]["write_saturation"]
        if saturation.get("overall") == "PASS_WRITE_SATURATION_EVIDENCE" and \
                re.fullmatch(r"[0-9a-f]{40}", result["tested_commit_sha"]):
            if any(session.get("source_sha") != result["tested_commit_sha"]
                   for session in result["benchmarks"]["write_saturation_sessions"]):
                saturation["overall"] = "INCONCLUSIVE"
                saturation["reason"] = "Write-only evidence source Git ID mismatched tested checkout"
        if not required_benchmark_gates_pass(result["benchmarks"], tier):
            result["overall"] = "FAIL"
            exit_code = 1
    if not exit_code and not owner_qualification_artifacts_available(
            result["qualified_artifacts"]):
        # Preserve passed stages; missing artifacts do not qualify source.
        result["overall"] = "INCOMPLETE"
        exit_code = 2
    if resume_requested and not exit_code and result["overall"] == "PASS":
        # Even when every stage actually ran, an opted-in development session
        # cannot publish a fresh qualification PASS or authorize a physical trial.
        result["overall"] = "INCOMPLETE"
        exit_code = 2
    if not exit_code and result["overall"] == "PASS" and tier == "algorithm":
        # This source-built, development-only trial never satisfies the
        # independently gated production physical qualification protocol.
        # Avoid any device discovery or prompt in CI and noninteractive runs.
        result["overall"] = "INCOMPLETE"
        result["physical_qualification"] = {
            "overall": "NOT_RUN",
            "reason": "physical_source_admission_protocol_not_qualified",
        }
        # Publish the five-stage RAM result before any interactive physical
        # trial. An interrupted terminal or host must not erase completed
        # source-bound RAM evidence. This checkpoint is never physical PASS.
        interactive_physical_trial = sys.stdin.isatty() and sys.stdout.isatty()
        pretrial_checkpoint_published = False
        if interactive_physical_trial and local_only:
            # Local evidence must be durable before any privileged selector.
            # Remote GitHub publication is not a qualification dependency.
            try:
                write_local_ram_checkpoint(result)
                pretrial_checkpoint_published = True
                print("  Pretrial RAM checkpoint: LOCAL_VERIFIED "
                      f"source={result['tested_commit_sha'][:12]}", flush=True)
            except (OSError, ValueError, TypeError):
                print("  Pretrial RAM checkpoint: BLOCKED "
                      "reason=local_checkpoint_unavailable", flush=True)
        elif interactive_physical_trial:
            try:
                write_report(result)
                pretrial_notice = publish(result["tested_commit_sha"])
            except Exception:
                # The terminal path retries reporting; never enter physical
                # admission while checkpoint publication is unconfirmed.
                pretrial_notice = "GIT_SYNC_FAILED: phase=pretrial-checkpoint"
            print(f"  Pretrial RAM checkpoint: {pretrial_notice}", flush=True)
            archived_checkpoint = pretrial_notice.startswith("ARCHIVED_GIT: ")
            # Local report bytes are replaced by canonical main during the
            # fast-forward; pin this run's archive blob before reconciliation.
            archived_report_blob = (
                pretrial_report_blob_sha() if archived_checkpoint else None)
            if (pretrial_notice.startswith("SYNCED_GIT") or
                    archived_checkpoint):
                try:
                    pretrial_main_sync = sync_main_after_test()
                except Exception:
                    pretrial_main_sync = {
                        "status": "BLOCKED",
                        "reason": "pretrial_main_sync_unavailable",
                    }
                pretrial_checkpoint_published = (
                    pretrial_main_sync.get("status") == "PASS")
                if pretrial_checkpoint_published and archived_checkpoint:
                    archive_refusal = archived_pretrial_checkpoint_refusal(
                        pretrial_notice, result["tested_commit_sha"],
                        archived_report_blob)
                    pretrial_checkpoint_published = archive_refusal is None
                    if archive_refusal is not None:
                        print(
                            "  Pretrial archive verification: BLOCKED "
                            f"reason={archive_refusal}; no physical admission",
                            flush=True)
                if pretrial_main_sync.get("status") != "PASS":
                    print(
                        "  Pretrial main synchronization: BLOCKED "
                        f"reason={pretrial_main_sync.get('reason', 'unavailable')}",
                        flush=True)
        if pretrial_checkpoint_published:
            print("  RAM qualification passed; checking optional physical "
                  "algorithm trial admission", flush=True)
            physical_started = time.monotonic()
            evidence_path = None
            physical_diagnostic = None
            physical_source_admission = None
            physical_private_log = None
            # A failed evidence write cannot start the physical selector.
            # Once the selector is called, its exit alone cannot prove cleanup.
            physical_selector_started = False
            pretrial_evidence_refusal = None
            try:
                if local_only and not source_checkout_stability(
                        sync_result.get("head_sha"),
                        result["tested_commit_sha"]).get("stable"):
                    raise ValueError(
                        "algorithm RAM evidence source changed after qualification")
                evidence_path, evidence_nonce = (
                    write_algorithm_ram_development_evidence(
                        result, qualification_identity))
                physical_env = os.environ.copy()
                physical_env["SWAPZ_ALGORITHM_RAM_EVIDENCE"] = str(evidence_path)
                physical_env["SWAPZ_ALGORITHM_RAM_NONCE"] = evidence_nonce
                # Keep stdin/stdout attached to the operator TTY for consent.
                # Capture only stderr in a private, self-deleting file, then
                # promote one strictly validated source-owned diagnostic.
                # No child stderr or privileged host identifiers reach Git.
                with tempfile.TemporaryFile(mode="w+t",
                                            encoding="utf-8") as error_stream:
                    if local_only:
                        physical_trial, source_lease_refusal, physical_selector_started = (
                            run_algorithm_physical_selector_if_leased(
                                result["tested_commit_sha"], physical_env,
                                error_stream,
                                expected_head_sha=sync_result.get("head_sha")))
                        if source_lease_refusal is not None:
                            raise ValueError(
                                "algorithm RAM source lease refused: " +
                                source_lease_refusal)
                    else:
                        physical_selector_started = True
                        physical_trial = subprocess.run(
                            [sys.executable, "-B",
                             str(ROOT / "tests/tools/algorithm-physical.py")],
                            cwd=ROOT, check=False, env=physical_env,
                            stderr=error_stream)
                    physical_exit = physical_trial.returncode
                    if physical_exit != 0:
                        error_stream.seek(0)
                        # Promote only strictly validated source-owned failure
                        # records; leave every other child stderr byte private.
                        physical_error_output = error_stream.read(32769)
                        try:
                            physical_private_log = retain_private_stage_output(
                                physical_error_output, result["tested_commit_sha"],
                                "Authorized physical swap trial (dev)")
                        except Exception:
                            # Evidence retention is secondary to the helper's
                            # original result and independently parsed refusal.
                            physical_private_log = None
                        physical_diagnostic = parse_algorithm_pageout_diagnostic(
                            physical_error_output)
                        if physical_exit == 2:
                            physical_source_admission = (
                                parse_algorithm_source_admission_diagnostic(
                                    physical_error_output))
            except (OSError, subprocess.SubprocessError, ValueError) as error:
                if not physical_selector_started:
                    # Only this exact source-defined error is eligible for
                    # attribution. Never echo arbitrary exception text, paths,
                    # Git output, host identifiers, or privileged stderr.
                    source_lease_prefix = "algorithm RAM source lease refused: "
                    lease_reason = (
                        str(error)[len(source_lease_prefix):]
                        if isinstance(error, ValueError) and
                        str(error).startswith(source_lease_prefix) else None)
                    pretrial_evidence_refusal = (
                        lease_reason if lease_reason in
                        ALGORITHM_RAM_LEASE_REFUSALS else
                        "source_advanced_after_ram"
                        if isinstance(error, ValueError) and str(error) ==
                        "algorithm RAM evidence source changed after qualification"
                        else "algorithm_ram_evidence_unavailable")
                    print("PHYSICAL_ALGORITHM_REAL_SWAP=BLOCKED "
                          f"reason={pretrial_evidence_refusal} "
                          "phase=before_physical_selector", flush=True)
                else:
                    print("PHYSICAL_ALGORITHM_REAL_SWAP=BLOCKED "
                          "reason=physical_selector_execution_unavailable",
                          flush=True)
                physical_exit = 2
            finally:
                if evidence_path is not None:
                    try:
                        evidence_path.unlink(missing_ok=True)
                    except OSError:
                        pass
            physical_duration = f"{max(0.0, time.monotonic() - physical_started):.2f}s"
            if physical_private_log is not None:
                print("  Physical private failure diagnostics: "
                      f"{physical_private_log} (mode 0600)", flush=True)
            elif pretrial_evidence_refusal is not None:
                print("  Physical private failure diagnostics: NOT_APPLICABLE; "
                      "selector not invoked", flush=True)
            elif physical_exit:
                print("  Physical private failure diagnostics: UNAVAILABLE; "
                      f"original_exit={physical_exit}", flush=True)
            if physical_exit == 0:
                result["algorithm_real_swap"] = {
                    "overall": "PASS_DEVELOPMENT_ONLY",
                    "reason": "source_built_bounded_swap_roundtrip",
                }
                print_physical_trial_result("PASS", physical_duration, progress_table)
            elif physical_exit in (1, 3):
                result["algorithm_real_swap"] = {
                    "overall": ("RECOVERY_REQUIRED" if physical_exit == 3
                                else "FAIL"),
                    "reason": "physical_oracle_or_cleanup_failure",
                }
                result["overall"] = "FAIL"
                exit_code = physical_exit
                print_physical_trial_result("FAIL", physical_duration, progress_table)
                if physical_diagnostic is not None:
                    result["algorithm_real_swap"]["diagnostic"] = physical_diagnostic
                    if physical_diagnostic.get("schema") == "swapz-algorithm-workload-diagnostic-v1":
                        print_algorithm_workload_diagnostic(physical_diagnostic)
                    elif physical_diagnostic.get("schema") == "swapz-algorithm-lifecycle-diagnostic-v1":
                        print_algorithm_lifecycle_failure_diagnostic(
                            physical_diagnostic)
                    else:
                        readback_detail = (
                            f"lower_read_bytes={physical_diagnostic['lower_read_bytes']} "
                            if physical_diagnostic["phase"] == "anonymous_pagein" else "")
                        print(
                            f"  Physical first failure: phase={physical_diagnostic['phase']} "
                            f"gate={physical_diagnostic['gate']} "
                            f"mapper_used_kib={physical_diagnostic['mapper_used_kib']} "
                            f"lower_write_bytes={physical_diagnostic['lower_write_bytes']} "
                            f"{readback_detail}"
                            f"zswap_enabled={physical_diagnostic['zswap_enabled']}",
                            flush=True)
                        print(
                            "        Host-global vmstat deltas (context, not "
                            "device attribution): " +
                            " ".join(
                                f"{key}={value if value is not None else 'NA'}"
                                for key, value in physical_diagnostic[
                                    "host_global_vmstat_delta"].items()),
                            flush=True)
                        print(
                            "        Next: check the missing proof before rerunning; "
                            "do not weaken real-swap I/O admission", flush=True)
                else:
                    print(
                        "  Physical first failure: no authenticated phase "
                        "diagnostic; private owner state retained",
                        flush=True)
                    print(
                        "        Next: inspect existing root-owned same-boot "
                        "physical results; do not rerun before recovery",
                        flush=True)
                print("  Physical trial cleanup: automatic recovery verification "
                      "is reported above; RECOVERY_REQUIRED or UNKNOWN "
                      "blocks further physical trials", flush=True)
            else:
                result["algorithm_real_swap"] = {
                    "overall": "NOT_RUN",
                    "reason": "physical_trial_declined_or_blocked",
                }
                if pretrial_evidence_refusal is not None:
                    result["algorithm_real_swap"]["reason"] = (
                        pretrial_evidence_refusal)
                    result["algorithm_real_swap"]["phase"] = (
                        "before_physical_selector")
                    result["algorithm_real_swap"]["tested_source_sha"] = (
                        result["tested_commit_sha"])
                    observed_source = git_sha()
                    result["algorithm_real_swap"]["current_main_source_sha"] = (
                        observed_source if isinstance(observed_source, str) and
                        re.fullmatch(r"[0-9a-f]{40}", observed_source) else
                        "unavailable")
                    print(
                        "  Physical admission first refusal: "
                        "phase=before_physical_selector gate=ram_evidence "
                        f"reason={pretrial_evidence_refusal} "
                        "mutation=not_started", flush=True)
                elif physical_source_admission is not None:
                    result["algorithm_real_swap"]["reason"] = (
                        physical_source_admission["reason"])
                    result["algorithm_real_swap"]["diagnostic"] = (
                        physical_source_admission)
                    print(
                        "  Physical admission first refusal: "
                        f"phase={physical_source_admission['phase']} "
                        f"reason={physical_source_admission['reason']}",
                        flush=True)
                elif (physical_diagnostic is not None and
                      physical_diagnostic.get("schema") == "swapz-algorithm-workload-diagnostic-v1" and
                      physical_diagnostic.get("phase") == "anonymous_preflight"):
                    result["algorithm_real_swap"]["reason"] = "bounded_workload_preflight_refused"
                    result["algorithm_real_swap"]["diagnostic"] = physical_diagnostic
                    if physical_diagnostic.get("schema") == "swapz-algorithm-workload-diagnostic-v1":
                        print_algorithm_workload_diagnostic(physical_diagnostic)
                elif (physical_diagnostic is not None and
                      physical_diagnostic.get("schema") ==
                      "swapz-algorithm-lifecycle-diagnostic-v1"):
                    # A refusal exits 2, not 1/3. Retain its authenticated
                    # phase and bounded activation snapshot for make test.
                    result["algorithm_real_swap"]["reason"] = (
                        physical_diagnostic["reason"])
                    result["algorithm_real_swap"]["diagnostic"] = physical_diagnostic
                    print_algorithm_lifecycle_failure_diagnostic(
                        physical_diagnostic)
                else:
                    # Exit 2 alone cannot prove that no physical mutation
                    # happened or that normal recovery completed.
                    print(
                        "  Physical first refusal: phase=privileged_trial "
                        "gate=authenticated_diagnostic reason=unavailable "
                        f"original_exit={physical_exit} "
                        "recovery_state=unverified", flush=True)
                print_physical_trial_result("NOT RUN", physical_duration, progress_table)
                if pretrial_evidence_refusal is not None:
                    print("  Physical trial disposition: NOT QUALIFIED; "
                          "selector not invoked by this run", flush=True)
                else:
                    print("  Physical trial disposition: NOT QUALIFIED; "
                          "verify same-boot recovery before another trial",
                          flush=True)
        elif interactive_physical_trial:
            # A successful local RAM run is not permission to start physical
            # work without a canonical source-bound report checkpoint.
            result["algorithm_real_swap"] = {
                "overall": "NOT_RUN",
                "reason": "pretrial_ram_checkpoint_unconfirmed",
            }
            print("  Physical trial: NOT RUN; RAM checkpoint unconfirmed",
                  flush=True)
            print_physical_trial_result("NOT RUN", "-", progress_table)
        else:
            print_physical_trial_result("NOT RUN", "-", progress_table)
            print("  Physical qualification: source/run/target admission "
                  "protocol is not yet qualified")
        if not exit_code:
            exit_code = 2
    if not exit_code and result["overall"] == "PASS":
        refusal = official_pass_binding_refusal(
            result, result["tested_commit_sha"])
        if refusal:
            result["overall"] = "INCOMPLETE"
            exit_code = 2
            print(f"  Qualification refusal: phase=report-binding reason={refusal}")
    if not exit_code and result["overall"] != "PASS":
        exit_code = 2
    # Both official tiers have now finished printing all verdict rows,
    # including the optional development-only physical trial when applicable.
    if resume_requested:
        reused_count = len(result["development_resume"]["reused_stages"])
        print(f"  Development resume: {reused_count} prior stage(s) reused; "
              "INCOMPLETE / not a fresh qualification", flush=True)
    print_rootless_timing_summary(result["stages"])
    print_owned_pair_phase_time_summary(result["benchmarks"])
    result["benchmarks"]["lane_gap_attribution"] = lane_gap_attribution_rows(
        result["benchmarks"])
    result["benchmarks"]["goal_scorecard"] = goal_scorecard(result)
    report_error = None
    try:
        write_report(result)
    except (Exception, KeyboardInterrupt) as error:
        report_error = error
    if report_error is not None:
        if not exit_code:
            result["overall"] = "INCOMPLETE"
        if isinstance(report_error, KeyboardInterrupt):
            observed = "interrupted"
        elif isinstance(report_error, OSError):
            observed = "os-error"
        elif isinstance(report_error, (TypeError, ValueError)):
            observed = "invalid-json"
        else:
            observed = "internal-error"
        origin_errno = (
            report_error.errno
            if isinstance(report_error, OSError) and
            type(report_error.errno) is int else "unavailable")
        print(f"\n  Overall qualification: {result['overall']}")
        print(f"  Tested Git commit: {result['tested_commit_sha']}", flush=True)
        print("  Report integrity: FAIL classification=NOT_PUBLISHED", flush=True)
        print(
            "        stage=report-write expected=current-json "
            f"observed={observed} errno={origin_errno}",
            flush=True)
        print(
            "  Report: NOT PUBLISHED (prior report, if any, is not this run)",
            flush=True)
        print(
            "  Git result: SKIPPED_GIT_SYNC: terminal report publication failed",
            flush=True)
        print(
            "  History plots: NOT UPDATED: terminal report publication failed",
            flush=True)
        if exit_code:
            return exit_code
        return 130 if isinstance(report_error, KeyboardInterrupt) else 1
    print_bench(result)
    print(f"\n  Overall qualification: {result['overall']}")
    print(f"  Report: {REPORT.relative_to(ROOT)} (single overwriteable artifact)")
    print(f"  Tested Git commit: {result['tested_commit_sha']}", flush=True)
    if local_only:
        notice = "SKIPPED_GIT_SYNC: local_source_pinned; report remains local"
        post_test_sync = {"status": "PASS", "reason": "local_source_preserved"}
    else:
        notice = publish(result["tested_commit_sha"])
        post_test_sync = sync_main_after_test()
    print(f"  Git result: {notice}", flush=True)
    print("  " + ("Post-test local source preservation: " if local_only
                   else "Post-test main synchronization: ") +
          f"{post_test_sync.get('status', 'BLOCKED')} "
          f"reason={post_test_sync.get('reason', 'unavailable')}",
          flush=True)
    if post_test_sync.get("report_snapshot"):
        print("  Preserved replaced report: "
              f"{post_test_sync['report_snapshot']} (mode 0600)", flush=True)
    if notice.startswith(
            "GIT_SYNC_FAILED: phase=push reason=credentials_or_repository_access"):
        print("  Upload recovery: no noninteractive GitHub write "
              "credential was accepted", flush=True)
        print("        HTTPS: gh auth login --git-protocol https",
              flush=True)
        print("        Then: gh auth setup-git; rerun make test on clean main",
              flush=True)
        print("        Local report retained; no upload was confirmed",
              flush=True)
    elif notice.startswith(
            "GIT_SYNC_FAILED: phase=push reason=remote_permission_or_policy"):
        print("  Upload recovery: resolve main-branch write permission "
              "or branch policy before rerunning make test", flush=True)
    diagnostic_path = write_failure_diagnostic(
        result, notice, post_test_sync)
    if diagnostic_path is not None:
        print(f"  Private failure diagnostics: {diagnostic_path} "
              "(mode 0600; upload for review)", flush=True)
    if post_test_sync.get("status") != "PASS" and not exit_code:
        print("  Qualification result is source-bound, but main refs could not "
              "be reconciled; safely inspect the reported sync reason",
              flush=True)
        return 2
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
