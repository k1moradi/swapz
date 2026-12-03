#!/usr/bin/env python3
"""Adversarial physical-campaign audit fixtures: rootless and synthetic only."""
from __future__ import annotations

import copy
import datetime
import hashlib
import importlib.util
import json
import runpy
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent


def import_helper(filename):
    spec = importlib.util.spec_from_file_location(
        filename.replace("-", "_").replace(".", "_"), HERE / filename)
    helper = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(helper)
    return helper


EVIDENCE = import_helper("physical-campaign-evidence.py")
QUALIFICATION = import_helper("qualification.py")
SUSTAINED = import_helper("sustained-replay.py")
RAM_FIXTURES = import_helper("metadata-ram-evidence-test.py")
READINESS = runpy.run_path(str(
    HERE.parents[1] / "tools" / "evaluate-production-readiness.py"))
BOOT = "11111111-2222-3333-4444-555555555555"
SOURCE = "a" * 40


def arm(candidate, timestamp, run_id, workload="sd-service-balanced"):
    result = {
        "candidate": candidate, "source_sha": SOURCE, "verdict": "PASS",
        "workload_id": run_id, "arm_boot_id": BOOT,
        "arm_started_monotonic_ns": timestamp,
        "arm_finished_monotonic_ns": timestamp + 100,
        "read_ops": 1, "write_ops": 1,
        "throughput": {
            "logical_write_mbps": 1.0,
            "useful_read_bytes": 4096,
        },
        "lower_io": {"lower_write_bytes": 4096,
                     "lower_write_requests": 1},
        "cpu": {"measured_cpu_seconds_per_useful_byte": 1e-9},
        "latency": {"read_p95_ns": 100, "read_p99_ns": 200,
                    "write_p95_ns": 100, "write_p99_ns": 200},
        "swapin_latency": {"p95_ns": 100, "p99_ns": 200},
        "measurement_snapshots": {
            "lower_before": [0] * 17, "lower_after": [1] * 17},
    }
    if workload == "sd-high-occupancy-churn":
        result.update(
            cold_read={"p99_ns": 200},
            minute_buckets=[], occupancy_transitions=[])
        if candidate == "swapz":
            result["gc"] = {"wall_fraction": 0.01, "gc_wall_ns": 10}
    return result


def pair(index, timestamp, run_id=None, workload="sd-service-balanced"):
    identifier = run_id or f"physical-run-{workload}-{index}"
    order = QUALIFICATION.WORKLOADS[workload][
        "counterbalanced_order"][index - 1]
    return {
        "schema": QUALIFICATION.PAIR_SCHEMA, "workload": workload,
        "pair_id": f"pair-{workload}-{index}", "pair_index": index,
        "order": order,
        "source_sha": SOURCE, "status": "PASS",
        "excluded": False, "analysis_usable": True,
        # Synthetic chronology must honor the prospective order, not merely
        # print its label. These are not physical measurements.
        "raw": arm("raw", timestamp + (200 if order == "swapz-first" else 0),
                   identifier, workload),
        "swapz": arm("swapz", timestamp + (0 if order == "swapz-first" else 200),
                     identifier, workload),
    }


def host_snapshots():
    return (
        {"source_sha": SOURCE, "captured_monotonic_ns": 500,
         "kernel": {"boot_id": BOOT}},
        {"source_sha": SOURCE, "captured_monotonic_ns": 10000,
         "kernel": {"boot_id": BOOT}},
    )


def inspect(rows, before=None, after=None, decisions=None,
            summary_status="PASS", raw_repeat_spread=None):
    baseline, finished = host_snapshots()
    result = EVIDENCE.audit_physical_pairs(
        {"status": summary_status, "records": rows,
         "decisions": decisions or {},
         "raw_repeat_spread": (
             {} if raw_repeat_spread is None else raw_repeat_spread)},
        baseline if before is None else before,
        finished if after is None else after)
    return result, {d["metric"] for d in result["diagnostics"]}


class AdversarialPhysicalCampaign(unittest.TestCase):
    def test_sustained_replay_requires_and_hashes_exact_swapspace2_header(self):
        device_bytes = 8193 * SUSTAINED.PAGE + 2048
        header = bytearray(SUSTAINED.PAGE)
        header[1024:1028] = (1).to_bytes(4, "little")
        header[1028:1032] = (8192).to_bytes(4, "little")
        header[-len(SUSTAINED.SWAP_SIGNATURE):] = SUSTAINED.SWAP_SIGNATURE
        header = bytes(header)
        expected = hashlib.sha256(header).hexdigest()
        self.assertEqual(
            SUSTAINED.validate_swapspace2_header(header, device_bytes),
            expected)

        changed = bytearray(header)
        changed[0] = 1
        self.assertNotEqual(
            SUSTAINED.validate_swapspace2_header(bytes(changed), device_bytes),
            expected)

        byte_swapped = bytearray(header)
        byte_swapped[1024:1028] = (1).to_bytes(4, "big")
        byte_swapped[1028:1032] = (8192).to_bytes(4, "big")
        self.assertEqual(
            SUSTAINED.validate_swapspace2_header(
                bytes(byte_swapped), device_bytes),
            hashlib.sha256(byte_swapped).hexdigest())

        invalid = bytearray(header)
        invalid[-1] ^= 1
        with self.assertRaisesRegex(ValueError, "ordinary SWAPSPACE2"):
            SUSTAINED.validate_swapspace2_header(bytes(invalid), device_bytes)
        with self.assertRaisesRegex(ValueError, "incomplete"):
            SUSTAINED.validate_swapspace2_header(header[:-1], device_bytes)
        for bad_device_size in (None, True, 0, 4096, 8191, 8192.0, 1 << 64):
            with self.subTest(bad_device_size=bad_device_size), \
                    self.assertRaisesRegex(ValueError, "geometry"):
                SUSTAINED.validate_swapspace2_header(
                    header, bad_device_size)

        for field, offset, value in (
                ("version", 1024, 2),
                ("last_page", 1028, 0),
                ("last_page", 1028, 8193),
                ("last_page", 1028, 8191),
                ("bad_pages", 1032, 1),
        ):
            with self.subTest(field=field, value=value):
                invalid_header = bytearray(header)
                invalid_header[offset:offset + 4] = value.to_bytes(4, "little")
                with self.assertRaisesRegex(
                        ValueError, "version|declared area|contiguous"):
                    SUSTAINED.validate_swapspace2_header(
                        bytes(invalid_header), device_bytes)

        source = (HERE / "sustained-replay.py").read_text(encoding="utf-8")
        self.assertIn(
            "raw SWAPSPACE2 header changed during physical replay", source)
        self.assertIn(
            '"raw_swap_header_sha256": raw_swap_header_sha256', source)

    def test_positive_timing_does_not_replace_real_physical_evidence(self):
        rows = [pair(index, 1100 + 500 * index) for index in range(1, 6)]
        self.assertEqual(inspect(rows)[0]["status"], "PASS")
        self.assertNotEqual(
            QUALIFICATION.evaluate(rows, protocol="v2")["status"], "PASS")

    def test_allocation_report_refuses_proxy_savings(self):
        record = pair(1, 1100, workload="sd-high-occupancy-churn")
        for label in ("raw", "swapz"):
            arm = record[label]
            arm.update(occupied_pages=8, operation_recipe_sha256="a" * 64,
                       oracle={"verified_pages": 8, "mismatches": 0,
                               "expected_sha256": "b" * 64,
                               "actual_sha256": "b" * 64})
            arm["lower_io"]["lower_write_bytes"] = (
                8 if label == "raw" else 2) * 4096
        record["swapz"].update(target_status_after={"cursor": 2},
                               allocated_m=2, packed_cost_c=2,
                               live_census_authority="HOST_FIXTURE_ONLY")
        report = EVIDENCE.physical_allocation_report([record])
        self.assertEqual(report["status"], "BLOCKED")
        self.assertEqual(report["live_census_authority"], "UNAVAILABLE")
        self.assertTrue(report["matched_final_image"])
        self.assertTrue(report["matched_operation_counts"])
        self.assertEqual(report["arms"]["swapz"]["lower_write_4k_blocks"], 2)
        self.assertEqual(report["arms"]["swapz"]["allocator_cursor_end"], 2)
        for name in ("logical_n", "allocated_m", "raw_cost_c", "packed_cost_c"):
            self.assertIsNone(report[name])
        record["swapz"]["oracle"]["actual_sha256"] = "c" * 64
        record["swapz"]["write_ops"] = 2
        record["swapz"]["lower_io"]["lower_write_bytes"] = 512
        report = EVIDENCE.physical_allocation_report([record])
        self.assertFalse(report["matched_final_image"])
        self.assertFalse(report["matched_operation_counts"])
        self.assertIsNone(report["arms"]["swapz"]["lower_write_4k_blocks"])
        self.assertEqual(report["status"], "BLOCKED")
        self.assertIsNone(EVIDENCE.physical_allocation_report(
            [record, record])["arms"])
        for invalid in (True, -1, 1 << 64, 4096.0):
            record["swapz"]["lower_io"]["lower_write_bytes"] = invalid
            report = EVIDENCE.physical_allocation_report([record])
            self.assertIsNone(report["arms"]["swapz"]["lower_write_4k_blocks"])
        record["analysis_usable"] = False
        self.assertIsNone(EVIDENCE.physical_allocation_report([record])["arms"])

    def test_incomplete_v2_cohort_is_blocked_without_measured_fail(self):
        # The producer must not turn an omitted frozen or amendment pair into
        # a physical FAIL merely because an evaluator summary is incomplete.
        records = [pair(1, 1600)]
        decisions = {
            workload: {"status": "INCOMPLETE"}
            for workload in QUALIFICATION.WORKLOADS
        }
        omitted_workload = next(iter(QUALIFICATION.AMENDMENT["workloads"]))
        for reported_status in ("FAIL_OR_INCOMPLETE", "PASS"):
            for omit_decision in (False, True):
                with self.subTest(reported_status=reported_status,
                                  omit_decision=omit_decision):
                    before, after = host_snapshots()
                    supplied_decisions = dict(decisions)
                    if omit_decision:
                        del supplied_decisions[omitted_workload]
                    audit = EVIDENCE.audit_physical_pairs({
                        "status": reported_status, "evaluation_protocol": "v2",
                        "records": records, "decisions": supplied_decisions,
                    }, before, after)
                    self.assertEqual(audit["status"], "BLOCKED",
                                     audit["diagnostics"])
                    self.assertEqual(audit["qualification_status"],
                                     reported_status)
                    self.assertIsNone(audit["first_failed_phase"])
                    missing = {
                        item["workload"]: (
                            item["expected"]["value"], item["observed"])
                        for item in audit["diagnostics"]
                        if item["metric"] == "qualification.attempted_pairs"
                    }
                    self.assertEqual(len(missing), len(QUALIFICATION.WORKLOADS))
                    self.assertEqual(
                        sum(expected for expected, _ in missing.values()), 24)
                    self.assertEqual(
                        sum(observed for _, observed in missing.values()), 1)
                    first_failure = audit["first_failed_evidence"]
                    self.assertEqual(first_failure["workload"],
                                     "sd-service-balanced")
                    self.assertEqual(first_failure["evidence_class"], "BLOCKED")
                    self.assertEqual(audit["admitted_source_sha"], SOURCE)
                    counts = audit["cohort_pair_counts"][omitted_workload]
                    self.assertEqual(counts["required_pairs"],
                                     QUALIFICATION.WORKLOADS[omitted_workload]["pairs"])
                    self.assertEqual(counts["attempted_pairs"], 0)
                    self.assertEqual(counts["accepted_pairs"], 0)
                    for workload in QUALIFICATION.AMENDMENT["workloads"]:
                        self.assertEqual(missing[workload][1], 0)
                    if omit_decision:
                        self.assertTrue(any(
                            item["metric"] == "qualification.decision" and
                            item["workload"] == omitted_workload
                            for item in audit["diagnostics"]))
                    self.assertFalse(any(
                        item["status"] == "FAIL" for item in audit["diagnostics"]))

    def test_unusable_cohort_cannot_claim_measured_decision_failure(self):
        # A numerically failing check is not a terminal measurement when one
        # of the frozen attempts was screened out of the accepted cohort.
        records = [pair(index, 1100 + 500 * index)
                   for index in range(1, 6)]
        records[1]["status"] = "EXCLUDED"
        records[1]["excluded"] = True
        records[1]["analysis_usable"] = False
        names = ("useful_write", "lower_write_bytes",
                 "lower_write_requests", "read_p95", "read_p99",
                 "write_p95", "write_p99", "cpu")
        decision = QUALIFICATION.service_decision(
            [{"deltas": {name: 0.0 for name in names}} for _ in range(5)],
            "sd-service-balanced")
        self.assertEqual(decision["status"], "FAIL")
        audit, _ = inspect(records, decisions={
            "sd-service-balanced": decision},
            summary_status="FAIL_OR_INCOMPLETE")
        self.assertEqual(audit["status"], "BLOCKED", audit["diagnostics"])
        self.assertIsNone(audit["first_failed_phase"])
        self.assertFalse(any(
            item["status"] == "FAIL" for item in audit["diagnostics"]))

    def test_unbound_producer_fail_does_not_claim_terminal_measurement(self):
        record = pair(1, 1100)
        record["status"] = "EXCLUDED"
        record["excluded"] = True
        record["analysis_usable"] = False
        record["raw"]["verdict"] = "FAIL"
        record["raw"]["stage"] = "measure"
        record["raw"]["failure_reason"] = "synthetic terminal measurement failure"
        record["raw"]["source_sha"] = "b" * 40
        audit, _ = inspect([record], summary_status="FAIL_OR_INCOMPLETE")
        self.assertEqual(audit["status"], "BLOCKED", audit["diagnostics"])
        self.assertIsNone(audit["first_failed_phase"])
        self.assertFalse(any(
            item["status"] == "FAIL" for item in audit["diagnostics"]))

    def test_foreign_target_blocks_terminal_producer_claim(self):
        record = pair(1, 1100)
        record["status"] = "EXCLUDED"
        record["excluded"] = True
        record["analysis_usable"] = False
        record["raw"]["verdict"] = "FAIL"
        record["raw"]["stage"] = "measure"
        record["raw"]["failure_reason"] = "synthetic terminal measurement failure"
        before, after = host_snapshots()
        for snapshot in (before, after):
            snapshot["device"] = {
                "partuuid": "12345678-aaaa", "size_bytes": 8 * 1024**3,
                "major_minor": "8:1", "parent_major_minor": "8:0",
                "model": "synthetic", "transport": "usb",
            }
        claimed = EVIDENCE.qualification_target_identity(before)
        claimed["physical_partuuid"] = "ffffffff-bbbb"
        audit = EVIDENCE.audit_physical_pairs({
            "status": "FAIL_OR_INCOMPLETE", "records": [record],
            "decisions": {}, "campaign_target_consistent": True,
            "campaign_target_identity": claimed,
        }, before, after)
        self.assertEqual(audit["status"], "BLOCKED", audit["diagnostics"])
        self.assertIsNone(audit["first_failed_phase"])
        self.assertEqual(audit["admitted_source_sha"], SOURCE)
        self.assertEqual(audit["admitted_target_partuuid"], "12345678-aaaa")
        self.assertIn("qualification.campaign_target_identity", {
            item["metric"] for item in audit["diagnostics"]})
        self.assertFalse(any(
            item["status"] == "FAIL" for item in audit["diagnostics"]))

    def test_authenticated_producer_keeps_phase_and_redacts_private_error(self):
        record = pair(1, 1100)
        record["status"] = "EXCLUDED"
        record["excluded"] = True
        record["analysis_usable"] = False
        record["raw"]["verdict"] = "FAIL"
        record["raw"]["stage"] = "measure"
        record["raw"]["failure_reason"] = "/private/host/error"
        audit, _ = inspect([record], summary_status="FAIL_OR_INCOMPLETE")
        self.assertEqual(audit["status"], "FAIL")
        self.assertEqual(audit["first_failed_phase"], "measure")
        self.assertEqual(audit["first_failed_evidence"]["workload"],
                         "sd-service-balanced")
        self.assertEqual(audit["first_failed_evidence"]["pair_index"], 1)
        self.assertEqual(audit["first_failed_evidence"]["evidence_class"],
                         "FAIL")
        self.assertEqual(audit["admitted_source_sha"], SOURCE)
        self.assertNotIn("/private/host", str(audit))
        self.assertEqual(record["raw"]["failure_reason"], "/private/host/error")

    def test_malformed_workload_cannot_hide_an_independent_producer_failure(self):
        failed = pair(1, 1100)
        failed["status"] = "EXCLUDED"
        failed["excluded"] = True
        failed["analysis_usable"] = False
        failed["raw"]["verdict"] = "FAIL"
        failed["raw"]["stage"] = "measure"
        failed["raw"]["failure_reason"] = "synthetic measurement failure"

        for malformed_workload in ([], {"private": "/private/host/secret"},
                                   None, False):
            with self.subTest(observed_type=type(malformed_workload).__name__):
                unrelated = pair(2, 1800)
                unrelated["workload"] = malformed_workload
                audit, metrics = inspect(
                    [failed, unrelated], summary_status="FAIL_OR_INCOMPLETE")
                self.assertEqual(audit["status"], "FAIL", audit["diagnostics"])
                self.assertIn("pair.workload", metrics)
                self.assertEqual(audit["first_failed_phase"], "measure")
                self.assertEqual(
                    audit["first_failed_evidence"]["evidence_class"], "FAIL")
                self.assertEqual(
                    audit["first_failed_evidence"]["pair_index"], 1)
                reason = next(d["reason"] for d in audit["diagnostics"]
                              if d["metric"] == "pair.workload")
                for item in ("failed_evidence_field=records[].workload",
                             "expected_type=str",
                             f"observed_type={type(malformed_workload).__name__}",
                             "safe_action=recapture_and_reseal_campaign"):
                    self.assertIn(item, reason)
                self.assertNotIn("/private/host/secret", str(audit))

                blocked, _ = inspect([unrelated])
                self.assertEqual(blocked["status"], "BLOCKED")
                self.assertIsNone(blocked["first_failed_phase"])

    def test_malformed_raw_spread_cannot_hide_producer_failure(self):
        failed = pair(1, 1100)
        failed["status"] = "EXCLUDED"
        failed["excluded"] = True
        failed["analysis_usable"] = False
        failed["raw"]["verdict"] = "FAIL"
        failed["raw"]["stage"] = "measure"
        failed["raw"]["failure_reason"] = "synthetic measurement failure"
        decisions = {"sd-service-balanced": {"status": "PASS", "checks": {}}}
        for malformed_spread in ([], [0.2], "/private/host/secret"):
            with self.subTest(observed_type=type(malformed_spread).__name__):
                audit, metrics = inspect(
                    [failed], decisions=decisions,
                    summary_status="FAIL_OR_INCOMPLETE",
                    raw_repeat_spread=malformed_spread)
                self.assertEqual(audit["status"], "FAIL", audit["diagnostics"])
                self.assertIn("raw_repeat_spread", metrics)
                self.assertEqual(audit["first_failed_phase"], "measure")
                self.assertEqual(
                    audit["first_failed_evidence"]["evidence_class"], "FAIL")
                reason = next(d["reason"] for d in audit["diagnostics"]
                              if d["metric"] == "raw_repeat_spread")
                self.assertIn("failed_evidence_field=raw_repeat_spread", reason)
                self.assertIn("expected_type=dict", reason)
                self.assertIn(
                    f"observed_type={type(malformed_spread).__name__}", reason)
                self.assertIn(
                    "safe_action=recapture_and_reseal_campaign", reason)
                self.assertNotIn("/private/host/secret", str(audit))

    def test_malformed_decision_checks_cannot_hide_producer_failure(self):
        failed = pair(1, 1100)
        failed["status"] = "EXCLUDED"
        failed["excluded"] = True
        failed["analysis_usable"] = False
        failed["raw"]["verdict"] = "FAIL"
        failed["raw"]["stage"] = "measure"
        failed["raw"]["failure_reason"] = "synthetic measurement failure"
        private_marker = "/private/physical/never-publish"

        for malformed_checks in ([False, private_marker], private_marker):
            with self.subTest(observed_type=type(malformed_checks).__name__):
                decisions = {
                    "sd-service-representative": {
                        "status": "PASS",
                        "checks": malformed_checks,
                    },
                }
                audit, metrics = inspect(
                    [failed], decisions=decisions,
                    summary_status="FAIL_OR_INCOMPLETE")
                self.assertEqual(audit["status"], "FAIL", audit["diagnostics"])
                self.assertIn("qualification.decision.checks", metrics)
                self.assertEqual(audit["first_failed_phase"], "measure")
                self.assertEqual(
                    audit["first_failed_evidence"]["evidence_class"], "FAIL")
                reason = next(
                    diagnostic["reason"] for diagnostic in audit["diagnostics"]
                    if diagnostic["metric"] == "qualification.decision.checks")
                for expected in (
                        "failed_evidence_field=decisions[].checks",
                        "expected_type=dict",
                        f"observed_type={type(malformed_checks).__name__}",
                        "safe_action=recapture_and_reseal_campaign"):
                    self.assertIn(expected, reason)
                self.assertNotIn(private_marker, str(audit))

                blocked, _ = inspect([], decisions=decisions)
                self.assertEqual(blocked["status"], "BLOCKED")
                self.assertIsNone(blocked["first_failed_phase"])

    def test_malformed_anonymous_decision_cannot_hide_producer_failure(self):
        failed = pair(1, 1100)
        failed["status"] = "EXCLUDED"
        failed["excluded"] = True
        failed["analysis_usable"] = False
        failed["raw"]["verdict"] = "FAIL"
        failed["raw"]["stage"] = "measure"
        failed["raw"]["failure_reason"] = "synthetic measurement failure"
        anonymous_rows = [
            pair(index, 2000 + 700 * index, workload="anonymous-swap")
            for index in range(1, 4)
        ]
        private_marker = "/private/physical/never-publish"
        malformed = (
            (private_marker, "decisions[].pairs", "list"),
            ([private_marker], "decisions[].pairs[]", "dict"),
            ([{"ratios": private_marker}],
             "decisions[].pairs[].ratios", "dict"),
        )
        for decision_pairs, field, expected_type in malformed:
            with self.subTest(field=field):
                decisions = {
                    "anonymous-swap": {
                        "status": "PASS",
                        "pairs": decision_pairs,
                    },
                }
                audit, _ = inspect(
                    [failed, *anonymous_rows], decisions=decisions,
                    summary_status="FAIL_OR_INCOMPLETE")
                self.assertEqual(audit["status"], "FAIL", audit["diagnostics"])
                self.assertEqual(audit["first_failed_phase"], "measure")
                self.assertEqual(
                    audit["first_failed_evidence"]["evidence_class"], "FAIL")
                reason = next(
                    diagnostic["reason"] for diagnostic in audit["diagnostics"]
                    if f"failed_evidence_field={field}" in diagnostic["reason"])
                self.assertIn(f"expected_type={expected_type}", reason)
                self.assertIn("observed_type=str", reason)
                self.assertIn("safe_action=recapture_and_reseal_campaign", reason)
                self.assertNotIn(private_marker, str(audit))

                blocked, _ = inspect(anonymous_rows, decisions=decisions)
                self.assertEqual(blocked["status"], "BLOCKED")
                self.assertIsNone(blocked["first_failed_phase"])

    def test_missing_or_unknown_producer_phase_is_blocked(self):
        # A FAIL verdict without the producer's real measurement phase cannot
        # be promoted by inventing a generic audit phase.
        for stage in (
                None, "unknown-private-phase", "preflight", "fill", "warmup",
                "teardown", "publish"):
            with self.subTest(stage=stage):
                record = pair(1, 1100)
                record["status"] = "EXCLUDED"
                record["excluded"] = True
                record["analysis_usable"] = False
                record["raw"]["verdict"] = "FAIL"
                record["raw"]["failure_reason"] = (
                    "synthetic producer phase failure")
                if stage is not None:
                    record["raw"]["stage"] = stage
                audit, _ = inspect(
                    [record], summary_status="FAIL_OR_INCOMPLETE")
                self.assertEqual(
                    audit["status"], "BLOCKED", audit["diagnostics"])
                self.assertIsNone(audit["first_failed_phase"])
                self.assertFalse(any(
                    item["status"] == "FAIL"
                    for item in audit["diagnostics"]))

    def test_missing_producer_error_is_blocked(self):
        for failure_reason in (None, "", "   "):
            with self.subTest(failure_reason=failure_reason):
                record = pair(1, 1100)
                record["status"] = "EXCLUDED"
                record["excluded"] = True
                record["analysis_usable"] = False
                record["raw"]["verdict"] = "FAIL"
                record["raw"]["stage"] = "measure"
                if failure_reason is not None:
                    record["raw"]["failure_reason"] = failure_reason
                audit, _ = inspect(
                    [record], summary_status="FAIL_OR_INCOMPLETE")
                self.assertEqual(
                    audit["status"], "BLOCKED", audit["diagnostics"])
                self.assertIsNone(audit["first_failed_phase"])
                self.assertFalse(any(
                    item["status"] == "FAIL"
                    for item in audit["diagnostics"]))

    def test_duplicate_identity_invalidates_both_failure_witnesses(self):
        def failed_pair(run_id):
            record = pair(1, 1100, run_id=run_id)
            record["status"] = "EXCLUDED"
            record["excluded"] = True
            record["analysis_usable"] = False
            record["raw"]["verdict"] = "FAIL"
            record["raw"]["stage"] = "measure"
            record["raw"]["failure_reason"] = (
                "synthetic terminal measurement failure")
            return record

        first = failed_pair("first-run")
        duplicate_pair = pair(2, 1800, run_id="second-run")
        duplicate_pair["pair_id"] = first["pair_id"]
        audit, metrics = inspect(
            [first, duplicate_pair], summary_status="FAIL_OR_INCOMPLETE")
        self.assertEqual(audit["status"], "BLOCKED", audit["diagnostics"])
        self.assertIn("pair.pair_id", metrics)
        self.assertFalse(any(
            item["status"] == "FAIL" for item in audit["diagnostics"]))

        first = failed_pair("duplicate-run")
        duplicate_run = pair(2, 1800, run_id="duplicate-run")
        audit, metrics = inspect(
            [first, duplicate_run], summary_status="FAIL_OR_INCOMPLETE")
        self.assertEqual(audit["status"], "BLOCKED", audit["diagnostics"])
        self.assertIn("arm.workload_id", metrics)
        self.assertFalse(any(
            item["status"] == "FAIL" for item in audit["diagnostics"]))

    def test_duplicate_pair_index_invalidates_first_failure_witness(self):
        first = pair(1, 1100, run_id="first-run")
        first["status"] = "EXCLUDED"
        first["excluded"] = True
        first["analysis_usable"] = False
        first["raw"]["verdict"] = "FAIL"
        first["raw"]["stage"] = "measure"
        first["raw"]["failure_reason"] = "synthetic terminal measurement failure"
        duplicate = pair(1, 1800, run_id="second-run")
        duplicate["pair_id"] = "different-pair-id"
        audit, metrics = inspect(
            [first, duplicate], summary_status="FAIL_OR_INCOMPLETE")
        self.assertEqual(audit["status"], "BLOCKED", audit["diagnostics"])
        self.assertIn("pair.pair_index", metrics)
        self.assertIsNone(audit["first_failed_phase"])
        self.assertFalse(any(
            item["status"] == "FAIL" for item in audit["diagnostics"]))

    def test_nested_overlap_invalidates_nonadjacent_failure_witness(self):
        first = pair(1, 1100)
        first["raw"]["arm_finished_monotonic_ns"] = 2000
        middle = pair(2, 1200)
        failed = pair(3, 1600)
        failed["status"] = "EXCLUDED"
        failed["excluded"] = True
        failed["analysis_usable"] = False
        failed["swapz"]["verdict"] = "FAIL"
        failed["swapz"]["stage"] = "measure"
        failed["swapz"]["failure_reason"] = (
            "synthetic terminal measurement failure")
        audit, metrics = inspect(
            [first, middle, failed], summary_status="FAIL_OR_INCOMPLETE")
        self.assertEqual(audit["status"], "BLOCKED", audit["diagnostics"])
        self.assertIn("arm.monotonic_window_ns", metrics)
        self.assertIsNone(audit["first_failed_phase"])
        self.assertFalse(any(
            item["status"] == "FAIL" for item in audit["diagnostics"]))

    def test_foreign_boot_overlap_does_not_erase_authenticated_failure(self):
        failed = pair(1, 1100)
        failed["status"] = "EXCLUDED"
        failed["excluded"] = True
        failed["analysis_usable"] = False
        failed["raw"]["verdict"] = "FAIL"
        failed["raw"]["stage"] = "measure"
        failed["raw"]["failure_reason"] = "synthetic terminal measurement failure"

        stale = pair(2, 1100)
        foreign_boot = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
        stale["raw"]["arm_boot_id"] = foreign_boot
        stale["swapz"]["arm_boot_id"] = foreign_boot
        stale["analysis_usable"] = False
        audit, metrics = inspect(
            [failed, stale], summary_status="FAIL_OR_INCOMPLETE")
        self.assertEqual(audit["status"], "FAIL", audit["diagnostics"])
        self.assertEqual(audit["first_failed_phase"], "measure")
        self.assertIn("arm.arm_boot_id", metrics)
        self.assertTrue(any(
            item["status"] == "FAIL" and item["metric"] == "arm.verdict" and
            item["pair_index"] == 1
            for item in audit["diagnostics"]))

    def test_overlap_invalidates_both_physical_failure_witnesses(self):
        first = pair(1, 1100)
        first["status"] = "EXCLUDED"
        first["excluded"] = True
        first["analysis_usable"] = False
        first["raw"]["verdict"] = "FAIL"
        first["raw"]["stage"] = "measure"
        first["raw"]["failure_reason"] = "synthetic terminal measurement failure"
        # Pair 2 overlaps both pair-1 arms. The later diagnostic must also
        # invalidate the earlier arm as an authenticated physical witness.
        second = pair(2, 1150)
        audit, metrics = inspect(
            [first, second], summary_status="FAIL_OR_INCOMPLETE")
        self.assertEqual(audit["status"], "BLOCKED", audit["diagnostics"])
        self.assertIn("arm.monotonic_window_ns", metrics)
        self.assertFalse(any(
            item["status"] == "FAIL" for item in audit["diagnostics"]))

    def test_explicit_v2_failure_requires_campaign_target_binding(self):
        record = pair(1, 1100)
        record["status"] = "EXCLUDED"
        record["excluded"] = True
        record["analysis_usable"] = False
        record["raw"]["verdict"] = "FAIL"
        record["raw"]["stage"] = "measure"
        record["raw"]["failure_reason"] = "synthetic terminal measurement failure"
        decisions = {
            workload: {"status": "INCOMPLETE"}
            for workload in QUALIFICATION.WORKLOADS
        }
        before, after = host_snapshots()
        audit = EVIDENCE.audit_physical_pairs({
            "status": "FAIL_OR_INCOMPLETE",
            "evaluation_protocol": "v2",
            "records": [record],
            "decisions": decisions,
        }, before, after)
        self.assertEqual(audit["status"], "BLOCKED", audit["diagnostics"])
        self.assertIsNone(audit["first_failed_phase"])
        self.assertFalse(any(
            item["status"] == "FAIL" for item in audit["diagnostics"]))

    def test_invalid_host_source_or_boot_cannot_authenticate_failure(self):
        for binding in ("source", "boot"):
            with self.subTest(binding=binding):
                record = pair(1, 1100)
                record["status"] = "EXCLUDED"
                record["excluded"] = True
                record["analysis_usable"] = False
                record["raw"]["verdict"] = "FAIL"
                record["raw"]["stage"] = "measure"
                record["raw"]["failure_reason"] = (
                    "synthetic terminal measurement failure")
                before, after = host_snapshots()
                if binding == "source":
                    for snapshot in (before, after):
                        snapshot["source_sha"] = "not-a-source-sha"
                    record["source_sha"] = "not-a-source-sha"
                    for label in ("raw", "swapz"):
                        record[label]["source_sha"] = "not-a-source-sha"
                else:
                    for snapshot in (before, after):
                        snapshot["kernel"]["boot_id"] = None
                    for label in ("raw", "swapz"):
                        record[label]["arm_boot_id"] = None
                audit, _ = inspect(
                    [record], before=before, after=after,
                    summary_status="FAIL_OR_INCOMPLETE")
                self.assertEqual(
                    audit["status"], "BLOCKED", audit["diagnostics"])
                self.assertIsNone(audit["first_failed_phase"])
                self.assertFalse(any(
                    item["status"] == "FAIL"
                    for item in audit["diagnostics"]))

    def test_summary_pass_cannot_authenticate_failed_decision(self):
        records = [pair(index, 1100 + 500 * index)
                   for index in range(1, 6)]
        names = ("useful_write", "lower_write_bytes",
                 "lower_write_requests", "read_p95", "read_p99",
                 "write_p95", "write_p99", "cpu")
        decision = QUALIFICATION.service_decision(
            [{"deltas": {name: 0.0 for name in names}} for _ in range(5)],
            "sd-service-balanced")
        self.assertEqual(decision["status"], "FAIL")
        audit, _ = inspect(
            records, decisions={"sd-service-balanced": decision},
            summary_status="PASS")
        self.assertEqual(audit["status"], "BLOCKED", audit["diagnostics"])
        self.assertIsNone(audit["first_failed_phase"])
        self.assertFalse(any(
            item["status"] == "FAIL" for item in audit["diagnostics"]))

    def test_producer_fail_requires_excluded_pair_disposition_and_schema(self):
        for mutation in ("pass-disposition", "wrong-schema"):
            with self.subTest(mutation=mutation):
                record = pair(1, 1100)
                record["raw"]["verdict"] = "FAIL"
                record["raw"]["stage"] = "measure"
                record["raw"]["failure_reason"] = (
                    "synthetic terminal measurement failure")
                if mutation == "pass-disposition":
                    # A producer FAIL cannot coexist with an evaluator-usable
                    # PASS pair and still become authenticated failure evidence.
                    pass
                else:
                    record["status"] = "EXCLUDED"
                    record["excluded"] = True
                    record["analysis_usable"] = False
                    record["schema"] = "not-the-physical-pair-schema"
                audit, metrics = inspect(
                    [record], summary_status="FAIL_OR_INCOMPLETE")
                self.assertEqual(
                    audit["status"], "BLOCKED", audit["diagnostics"])
                if mutation == "wrong-schema":
                    self.assertIn("pair.schema", metrics)
                self.assertIsNone(audit["first_failed_phase"])
                self.assertFalse(any(
                    item["status"] == "FAIL"
                    for item in audit["diagnostics"]))

    def test_release_failure_witness_rejects_invented_arm_phase(self):
        workload = "sd-service-balanced"
        specification = QUALIFICATION.WORKLOADS[workload]
        pair_artifact = {
            "name": "pair.json", "size_bytes": 1, "sha256": "0" * 64,
            "workload": workload, "pair_id": "pair-1", "pair_index": 1,
            "order": specification["counterbalanced_order"][0],
            "status": "EXCLUDED", "excluded": True,
        }
        audit = {
            "diagnostics": [{
                "status": "FAIL", "metric": "arm.verdict",
                "workload": workload, "pair_index": 1, "arm": "raw",
                "producer_status": "FAIL",
            }],
            "first_failed_phase": "arm",
            "first_failed_evidence": {
                "workload": workload, "pair_index": 1, "arm": "raw",
                "metric": "arm.verdict", "evidence_class": "FAIL",
            },
        }
        self.assertFalse(READINESS[
            "_physical_audit_failure_witness_is_valid"](
                audit, {workload: specification}, [pair_artifact]))

    def test_release_audit_binding_rejects_duplicate_artifact_identity(self):
        workload = "sd-service-balanced"
        specification = QUALIFICATION.WORKLOADS[workload]
        target_partuuid = "12345678-aaaa"
        target_bytes = 8 * 1024**3
        pairs = [{
            "name": f"pair-{index}.json",
            "size_bytes": 1,
            "sha256": f"{index:064x}",
            "workload": workload,
            "pair_id": f"pair-{index}",
            "pair_index": index,
            "order": specification["counterbalanced_order"][index - 1],
            "status": "PASS",
            "excluded": False,
        } for index in range(1, specification["pairs"] + 1)]
        audit = {
            "status": "FAIL",
            "diagnostics": [],
            "omitted_diagnostic_count": 0,
            "qualification_status": "FAIL_OR_INCOMPLETE",
            "first_failed_phase": "qualification",
            "first_failed_evidence": {
                "workload": workload, "pair_index": None, "arm": None,
                "metric": "qualification.decision_status",
                "evidence_class": "FAIL",
            },
            "cohort_pair_counts": {
                workload: {
                    "required_pairs": specification["pairs"],
                    "attempted_pairs": specification["pairs"],
                    "accepted_pairs": specification["pairs"],
                },
            },
            "admitted_source_sha": SOURCE,
            "admitted_target_partuuid": target_partuuid,
            "claim_boundary": QUALIFICATION.CONTRACT["claim_boundary"],
            "measurement_authority": "host-visible lower I/O, not NAND wear",
        }
        validator = READINESS["_physical_audit_binding_is_valid"]
        arguments = (
            audit, SOURCE, (target_partuuid, target_bytes),
            QUALIFICATION.CONTRACT, {workload: specification})
        self.assertTrue(validator(*arguments, pairs, "FAIL_OR_INCOMPLETE"))

        # Issue #100: an EXCLUDED witness cannot also be counted as accepted.
        excluded_pairs = copy.deepcopy(pairs)
        excluded_pairs[0].update(status="EXCLUDED", excluded=True)
        self.assertFalse(validator(
            *arguments, excluded_pairs, "FAIL_OR_INCOMPLETE"))
        # Analysis screening may legitimately accept fewer retained PASS pairs.
        screened_audit = copy.deepcopy(audit)
        screened_audit["cohort_pair_counts"][workload]["accepted_pairs"] -= 1
        self.assertTrue(validator(
            screened_audit, *arguments[1:], excluded_pairs,
            "FAIL_OR_INCOMPLETE"))

        mutations = {
            "name": lambda rows: rows[1].__setitem__(
                "name", rows[0]["name"]),
            "digest": lambda rows: rows[1].__setitem__(
                "sha256", rows[0]["sha256"]),
            "pair-id": lambda rows: rows[1].__setitem__(
                "pair_id", rows[0]["pair_id"]),
            "pair-index": lambda rows: rows[1].__setitem__(
                "pair_index", rows[0]["pair_index"]),
            "order": lambda rows: rows[1].__setitem__("order", "raw-first"),
            "disposition": lambda rows: rows[1].update(
                status="PASS", excluded=True),
            "disposition-type": lambda rows: rows[1].update(
                status="PASS", excluded=0),
        }
        for name, mutate in mutations.items():
            with self.subTest(name=name):
                changed = copy.deepcopy(pairs)
                mutate(changed)
                self.assertFalse(validator(
                    *arguments, changed, "FAIL_OR_INCOMPLETE"))

    def test_counterbalanced_order_and_duplicate_indices_block_audit(self):
        record = pair(1, 1100)
        record["order"] = "swapz-first"
        audit, metrics = inspect([record])
        self.assertEqual(audit["status"], "BLOCKED", audit["diagnostics"])
        self.assertIn("pair.order", metrics)

        first = pair(1, 1100)
        second = pair(1, 1600, run_id="second-attempt")
        second["pair_id"] = "different-id"
        audit, metrics = inspect([first, second])
        self.assertEqual(audit["status"], "BLOCKED", audit["diagnostics"])
        self.assertIn("pair.pair_index", metrics)

    def test_duplicate_pair_and_run_identifiers(self):
        records = [pair(1, 1100, "duplicate"),
                   pair(2, 1600, "duplicate")]
        self.assertIn("arm.workload_id", inspect(records)[1])
        records[1]["pair_id"] = records[0]["pair_id"]
        self.assertIn("pair.pair_id", inspect(records)[1])

    def test_run_identity_is_unique_across_cohorts(self):
        first = pair(
            1, 1100, run_id="reused-physical-run",
            workload="sd-service-balanced")
        second = pair(
            1, 1800, run_id="reused-physical-run",
            workload="sd-service-representative")
        audit, metrics = inspect([first, second])
        self.assertEqual(audit["status"], "BLOCKED", audit["diagnostics"])
        self.assertIn("arm.workload_id", metrics)

        # Reuse in another cohort also invalidates an earlier failure witness
        # that depends on the same physical run identity.
        first["status"] = "EXCLUDED"
        first["excluded"] = True
        first["analysis_usable"] = False
        first["raw"]["verdict"] = "FAIL"
        first["raw"]["stage"] = "measure"
        first["raw"]["failure_reason"] = (
            "synthetic terminal measurement failure")
        blocked, _ = inspect(
            [first, second], summary_status="FAIL_OR_INCOMPLETE")
        self.assertEqual(blocked["status"], "BLOCKED", blocked["diagnostics"])
        self.assertIsNone(blocked["first_failed_phase"])
        self.assertFalse(any(
            item["status"] == "FAIL" for item in blocked["diagnostics"]))

    def test_mismatched_paired_run_identity(self):
        record = pair(1, 1100)
        record["swapz"]["workload_id"] = "different-physical-run"
        audit, metrics = inspect([record])
        self.assertEqual(audit["status"], "BLOCKED")
        self.assertIn("pair.workload_id", metrics)
        problem = next(
            item for item in audit["diagnostics"]
            if item["metric"] == "pair.workload_id")
        self.assertEqual(
            problem["expected"], "matching raw/swapz physical run identity")
        self.assertIsNone(problem["observed"])
        self.assertEqual(problem["pair_index"], 1)
        self.assertIsNone(problem["arm"])
        self.assertEqual(
            problem["reason"], "paired raw/swapz run identity mismatch")

    def test_mixed_boot_and_changed_source(self):
        records = [pair(1, 1100)]
        records[0]["swapz"]["arm_boot_id"] = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
        self.assertIn("arm.arm_boot_id", inspect(records)[1])
        records[0]["swapz"]["arm_boot_id"] = BOOT
        records[0]["swapz"]["source_sha"] = "b" * 40
        self.assertIn("arm.source_sha", inspect(records)[1])

    def test_cached_records_and_reversed_chronology(self):
        records = [pair(1, 1100), pair(2, 1100)]
        metrics = inspect(records)[1]
        self.assertIn("arm.monotonic_window_ns", metrics)
        self.assertIn("pair.prospective_chronology_ns", metrics)
        before, after = host_snapshots()
        before["captured_monotonic_ns"] = 1200
        self.assertIn("arm.monotonic_window_ns",
                      inspect([pair(1, 1100)], before, after)[1])
        del before["captured_monotonic_ns"]
        self.assertIn("host.captured_monotonic_ns",
                      inspect([pair(1, 1100)], before, after)[1])

    def test_changed_parent_and_reverse_host_counters(self):
        before, after = host_snapshots()
        before["kernel"]["uptime_seconds"] = 100.0
        after["kernel"]["uptime_seconds"] = 110.0
        before["device"] = {"parent_major_minor": "8:0"}
        after["device"] = {"parent_major_minor": "8:16"}
        self.assertIn("device_parent_major_minor",
                      EVIDENCE.host_stability(before, after)["failed_checks"])
        after["captured_monotonic_ns"] = 1
        self.assertIn("capture_monotonic_increasing",
                      EVIDENCE.host_stability(before, after)["failed_checks"])

    def test_reversed_diskstats_and_overflow(self):
        record = arm("raw", 1100, "counters")
        starts, ends = [20] * 17, [21] * 17
        record["measurement_snapshots"] = {
            "lower_before": starts, "lower_after": ends}
        ends[1] = 19  # Linux diskstats merged-READ count (cumulative).
        reasons = QUALIFICATION.measurement_snapshot_reasons(
            record, "sd-service-balanced", "raw")
        self.assertTrue(any("counters reset" in r for r in reasons))
        ends[1] = 21
        ends[6] = (1 << 64) + 1
        reasons = QUALIFICATION.measurement_snapshot_reasons(
            record, "sd-service-balanced", "raw")
        self.assertTrue(any("counter snapshots are malformed" in r
                            for r in reasons))
        ends[6] = (1 << 64) - 1
        reasons = QUALIFICATION.measurement_snapshot_reasons(
            record, "sd-service-balanced", "raw")
        self.assertTrue(any("sector-to-byte counter overflow" in r
                            for r in reasons))

    def test_missing_tail_mismatched_fixture_and_fabrication(self):
        record = pair(1, 1100)
        del record["raw"]["latency"]["read_p95_ns"]
        self.assertIn("latency.read_p95_ns", inspect([record])[1])
        record["raw"]["fill_fixture_sha256"] = "a" * 64
        record["swapz"]["fill_fixture_sha256"] = "b" * 64
        paired = QUALIFICATION.compare_pair(
            record["raw"], record["swapz"], "sd-service-balanced",
            "pair-1", 1, "raw-first")
        self.assertTrue(any("pair provenance mismatch" in r
                            for r in paired["exclusion_reasons"]))
        forged = copy.deepcopy(record)
        forged["exclusion_reasons"] = []
        forged["deltas"] = {"useful_write": 100.0}
        evaluated = QUALIFICATION.evaluate([forged], protocol="v2")
        self.assertNotEqual(evaluated["status"], "PASS")
        self.assertFalse(evaluated["records"][0]["analysis_usable"])

    def test_sustained_gc_evidence_is_swapz_only(self):
        record = pair(1, 1100)
        record["workload"] = "sd-high-occupancy-churn"
        record["order"] = "raw-first"
        for label in ("raw", "swapz"):
            record[label]["cold_read"] = {"p99_ns": 200}
            record[label]["minute_buckets"] = []
            record[label]["occupancy_transitions"] = []
        # The raw producer deliberately emits no target-status/GC object.
        record["swapz"]["gc"] = {"wall_fraction": 0.01, "gc_wall_ns": 10}
        audited, _ = inspect([record])
        self.assertEqual(audited["status"], "PASS", audited["diagnostics"])
        self.assertFalse(any(
            item["arm"] == "raw" and item["metric"].startswith("gc.")
            for item in audited["diagnostics"]))

        del record["swapz"]["gc"]
        audited, _ = inspect([record])
        self.assertTrue(any(
            item["arm"] == "swapz" and item["metric"] == "gc.wall_fraction"
            and item["status"] == "UNAVAILABLE"
            for item in audited["diagnostics"]))

    def test_screened_raw_drift_cannot_claim_measured_decision_fail(self):
        records = [pair(index, 1100 + 500 * index)
                   for index in range(1, 6)]
        names = ("useful_write", "lower_write_bytes",
                 "lower_write_requests", "read_p95", "read_p99",
                 "write_p95", "write_p99", "cpu")
        decision = QUALIFICATION.service_decision(
            [{"deltas": {name: 0.0 for name in names}} for _ in range(5)],
            "sd-service-balanced")
        drift_bound = QUALIFICATION.CONTRACT["screening"][
            "same_workload_raw_spread_max"]
        audit, _ = inspect(
            records,
            decisions={"sd-service-balanced": decision},
            summary_status="FAIL_OR_INCOMPLETE",
            raw_repeat_spread={"sd-service-balanced": drift_bound + 0.01})
        self.assertEqual(audit["status"], "BLOCKED", audit["diagnostics"])
        self.assertIsNone(audit["first_failed_phase"])
        self.assertTrue(any(
            item["metric"] == "raw_repeat_spread" and
            item["status"] == "BLOCKED"
            for item in audit["diagnostics"]))
        self.assertFalse(any(
            item["status"] == "FAIL" for item in audit["diagnostics"]))

    def test_detached_decision_fail_cannot_replace_record_measurements(self):
        records = [pair(index, 1100 + 500 * index)
                   for index in range(1, 6)]
        names = ("useful_write", "lower_write_bytes",
                 "lower_write_requests", "read_p95", "read_p99",
                 "write_p95", "write_p99", "cpu")
        decision = QUALIFICATION.service_decision(
            [{"deltas": {name: 0.0 for name in names}} for _ in range(5)],
            "sd-service-balanced")
        audit, _ = inspect(
            records,
            decisions={"sd-service-balanced": decision},
            summary_status="FAIL_OR_INCOMPLETE")
        self.assertEqual(audit["status"], "BLOCKED", audit["diagnostics"])
        self.assertIsNone(audit["first_failed_phase"])
        self.assertTrue(any(
            item["metric"] == "qualification.decision_authentication"
            for item in audit["diagnostics"]))
        self.assertFalse(any(
            item["status"] == "FAIL" for item in audit["diagnostics"]))

    def test_failed_attempts_and_95_percent_bound(self):
        records = [pair(i, 1100 + 500 * i) for i in range(1, 6)]
        records[1]["status"] = "EXCLUDED"
        records[1]["excluded"] = True
        records[1]["analysis_usable"] = False
        self.assertIn("qualification.accepted_pairs",
                      inspect(records, decisions={
                          "sd-service-balanced": {"status": "INCOMPLETE"}})[1])
        keys = ("useful_write", "lower_write_bytes",
                "lower_write_requests", "read_p95", "read_p99",
                "write_p95", "write_p99", "cpu")
        samples = [{"deltas": {name: 0.0 for name in keys}}
                   for _ in range(5)]
        decision = QUALIFICATION.service_decision(
            samples, "sd-service-balanced")
        self.assertEqual(decision["status"], "FAIL")
        # Use a fully accepted synthetic cohort to exercise the numeric
        # diagnostic. The excluded attempt above is screening evidence only.
        accepted_records = [pair(i, 1100 + 500 * i) for i in range(1, 6)]
        for record, sample in zip(accepted_records, samples):
            record["deltas"] = dict(sample["deltas"])
        audited, metrics = inspect(accepted_records, decisions={
            "sd-service-balanced": decision}, summary_status="FAIL_OR_INCOMPLETE")
        self.assertEqual(audited["status"], "FAIL")
        self.assertIn("useful_write.paired_95pct_ci_lower", metrics)
        observed = next(
            item for item in audited["diagnostics"]
            if item["metric"] == "useful_write.paired_95pct_ci_lower")
        self.assertEqual(observed["expected"]["value"],
                         QUALIFICATION.CONTRACT["acceptance"]["service"][
                             "useful_write_ci_lower_min"])

    def test_truncated_diagnostics_preserve_blocked_status(self):
        # Twelve missing measured fields per arm fill the 96-entry cap before
        # the last arm's foreign boot is visited. The classification must not
        # depend on which diagnostics fit into the public result.
        records = [pair(index, 1100 + 500 * index)
                   for index in range(1, 6)]
        for record in records:
            for label in ("raw", "swapz"):
                candidate = record[label]
                for field in ("read_ops", "write_ops"):
                    candidate.pop(field)
                for field in ("lower_io", "throughput", "cpu",
                              "latency", "measurement_snapshots"):
                    candidate[field] = {}
        # Late duplicate/foreign identity blocks invalidate the first pair.
        # Put the genuine producer failure on the second, independent pair;
        # an invalidated producer identity can only establish BLOCKED.
        failed_record = records[1]
        failed_record["status"] = "EXCLUDED"
        failed_record["excluded"] = True
        failed_record["analysis_usable"] = False
        failed_record["raw"]["verdict"] = "FAIL"
        failed_record["raw"]["stage"] = "measure"
        failed_record["raw"]["failure_reason"] = (
            "synthetic terminal measurement failure")
        records[-1]["swapz"]["workload_id"] = records[0]["swapz"]["workload_id"]
        records[-1]["swapz"]["source_sha"] = "b" * 40
        records[-1]["swapz"]["arm_boot_id"] = (
            "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")
        audit, _ = inspect(
            records, summary_status="FAIL_OR_INCOMPLETE")
        # FAIL is authoritative once a producer arm failure is known;
        # later prerequisite blocks and unavailable observations stay distinct.
        self.assertEqual(audit["status"], "FAIL")
        self.assertEqual(len(audit["diagnostics"]),
                         EVIDENCE.MAX_EVIDENCE_DIAGNOSTICS)
        self.assertGreater(audit["omitted_diagnostic_count"], 0)
        self.assertEqual(
            {item["status"] for item in audit["diagnostics"]},
            {"FAIL", "BLOCKED", "UNAVAILABLE"})
        self.assertTrue(any(
            item["status"] == "FAIL" and item["metric"] == "arm.verdict" and
            item["pair_index"] == 2 and item.get("producer_status") == "FAIL" and
            item.get("failure_phase") == "measure"
            for item in audit["diagnostics"]))
        self.assertEqual(audit["first_failed_phase"], "measure")
        self.assertEqual(audit["first_failed_evidence"], {
            "workload": "sd-service-balanced", "pair_index": 2,
            "arm": "raw", "metric": "arm.verdict", "evidence_class": "FAIL"})
        self.assertTrue(any(
            item["status"] == "BLOCKED" and
            item["metric"] in {
                "arm.workload_id", "arm.source_sha", "arm.arm_boot_id"} and
            item["pair_index"] == 5 and item["arm"] == "swapz"
            for item in audit["diagnostics"]))

        # Negative control: moving the otherwise identical producer failure
        # onto pair 1 makes it unauthenticated by the late duplicate run ID.
        invalidated_records = copy.deepcopy(records)
        invalidated_records[1]["status"] = "PASS"
        invalidated_records[1]["excluded"] = False
        invalidated_records[1]["analysis_usable"] = True
        invalidated_records[1]["raw"]["verdict"] = "PASS"
        invalidated_records[1]["raw"].pop("stage", None)
        invalidated_records[1]["raw"].pop("failure_reason", None)
        invalidated_records[0]["status"] = "EXCLUDED"
        invalidated_records[0]["excluded"] = True
        invalidated_records[0]["analysis_usable"] = False
        invalidated_records[0]["raw"]["verdict"] = "FAIL"
        invalidated_records[0]["raw"]["stage"] = "measure"
        invalidated_records[0]["raw"]["failure_reason"] = (
            "synthetic terminal measurement failure")
        blocked, _ = inspect(
            invalidated_records, summary_status="FAIL_OR_INCOMPLETE")
        self.assertEqual(blocked["status"], "BLOCKED")
        self.assertIsNone(blocked["first_failed_phase"])
        self.assertEqual(len(blocked["diagnostics"]),
                         EVIDENCE.MAX_EVIDENCE_DIAGNOSTICS)
        self.assertGreater(blocked["omitted_diagnostic_count"], 0)
        first_blocked = blocked["first_failed_evidence"]
        self.assertEqual(first_blocked["evidence_class"], "BLOCKED")
        self.assertTrue(any(
            item["status"] == "BLOCKED" and
            item["metric"] == first_blocked["metric"] and
            item["workload"] == first_blocked["workload"] and
            item["pair_index"] == first_blocked["pair_index"] and
            item["arm"] == first_blocked["arm"]
            for item in blocked["diagnostics"]))
        self.assertFalse(any(
            item["status"] == "FAIL" for item in blocked["diagnostics"]))

    def test_distinct_evidence_failure_classifications(self):
        baseline = pair(1, 1100)
        missing = copy.deepcopy(baseline)
        missing["raw"]["latency"].pop("read_p95_ns")
        unavailable, _ = inspect([missing])
        # UNAVAILABLE describes the field; missing required evidence must have
        # a BLOCKED campaign disposition, never a measured FAIL.
        self.assertEqual(unavailable["status"], "BLOCKED")
        self.assertIn("UNAVAILABLE", {
            entry["status"] for entry in unavailable["diagnostics"]})
        blocked = copy.deepcopy(baseline)
        blocked["raw"]["source_sha"] = "b" * 40
        # Match the evaluator consequence of stale provenance. This must not
        # turn a prerequisite/identity problem into producer-proven failure.
        blocked["analysis_usable"] = False
        blocked_audit, _ = inspect(
            [blocked], summary_status="FAIL_OR_INCOMPLETE")
        self.assertEqual(blocked_audit["status"], "BLOCKED")
        self.assertIsNone(blocked_audit["first_failed_phase"])
        self.assertFalse(any(
            item["status"] == "FAIL"
            for item in blocked_audit["diagnostics"]))
        problem = next(item for item in blocked_audit["diagnostics"]
                       if item["metric"] == "arm.source_sha")
        self.assertEqual(problem["expected"], "admitted source")
        self.assertEqual(problem["observed"], None)
        self.assertEqual(problem["pair_index"], 1)
        self.assertEqual(problem["arm"], "raw")
        self.assertIn("stale source", problem["reason"])
        excluded = copy.deepcopy(baseline)
        excluded["status"] = "EXCLUDED"
        excluded["excluded"] = True
        excluded["analysis_usable"] = False
        incomplete, _ = inspect(
            [excluded], summary_status="FAIL_OR_INCOMPLETE")
        self.assertEqual(incomplete["status"], "BLOCKED")
        self.assertIsNone(incomplete["first_failed_phase"])

        drift_records = [pair(index, 1100 + 500 * index)
                         for index in range(1, 6)]
        drift_bound = QUALIFICATION.CONTRACT["screening"][
            "same_workload_raw_spread_max"]
        drift, _ = inspect(
            drift_records,
            decisions={"sd-service-balanced": {"status": "INCOMPLETE"}},
            summary_status="FAIL_OR_INCOMPLETE",
            raw_repeat_spread={"sd-service-balanced": drift_bound + 0.01})
        self.assertEqual(drift["status"], "BLOCKED")
        self.assertIsNone(drift["first_failed_phase"])
        self.assertFalse(any(
            item["status"] == "FAIL" for item in drift["diagnostics"]))
        self.assertTrue(any(
            item["metric"] == "raw_repeat_spread" and
            item["status"] == "BLOCKED"
            for item in drift["diagnostics"]))

        producer_failed = copy.deepcopy(excluded)
        producer_failed["raw"]["verdict"] = "FAIL"
        producer_failed["raw"]["stage"] = "measure"
        producer_failed["raw"]["failure_reason"] = (
            "synthetic terminal measurement failure")
        failed, _ = inspect(
            [producer_failed], summary_status="FAIL_OR_INCOMPLETE")
        self.assertEqual(failed["status"], "FAIL")
        producer_failure = next(
            item for item in failed["diagnostics"]
            if item["metric"] == "arm.verdict")
        self.assertEqual(producer_failure["producer_status"], "FAIL")
        self.assertEqual(producer_failure["failure_phase"], "measure")
        self.assertEqual(failed["first_failed_phase"], "measure")

    def test_different_workload_trace_excludes_pair(self):
        record = pair(1, 1100)
        record["raw"]["operation_recipe_sha256"] = "a" * 64
        record["swapz"]["operation_recipe_sha256"] = "b" * 64
        compared = QUALIFICATION.compare_pair(
            record["raw"], record["swapz"], record["workload"],
            record["pair_id"], record["pair_index"], record["order"])
        self.assertEqual(compared["status"], "EXCLUDED")
        self.assertTrue(any(
            "pair provenance mismatch" in reason and
            "operation_recipe_sha256" in reason
            for reason in compared["exclusion_reasons"]))

    def test_no_read_only_promotion_or_private_diagnostic(self):
        self.assertNotEqual(
            EVIDENCE.campaign_status("READY_READ_ONLY", True, True, "STABLE"),
            "PASS")
        self.assertEqual(
            EVIDENCE.campaign_status("PASS", True, True, "STABLE",
                                     physical_audit_ok=False),
            "BLOCKED_PHYSICAL_EVIDENCE")
        records = [pair(1, 1100)]
        records[0]["raw"]["arm_boot_id"] = None
        records[0]["raw"]["fill_fixture_sha256"] = "d" * 64
        audit, metrics = inspect(records)
        self.assertNotEqual(audit["status"], "PASS")
        self.assertIn("arm.arm_boot_id", metrics)
        self.assertNotIn("d" * 64, str(audit["diagnostics"]))
        self.assertLessEqual(
            len(audit["diagnostics"]), EVIDENCE.MAX_EVIDENCE_DIAGNOSTICS)
        self.assertIn("not direct NAND-wear", audit["claim_boundary"])



class CapacityRamPropagation(unittest.TestCase):
    """Synthetic RAM traces exercise the sealer and release consumers, not RAM."""

    LIMIT = QUALIFICATION.CONTRACT["acceptance"]["sustained"][
        "metadata_and_target_peak_ram_bytes_max"]
    DEVICE_BYTES = 8 * 1024 * 1024 * 1024
    PARTUUID = "12345678-aaaa"

    def synthetic_capacity(self, peak_bytes):
        self.assertEqual(self.LIMIT, 1_342_177_280)
        self.assertEqual(peak_bytes % 1024, 0)
        trace, _ = RAM_FIXTURES.synthetic_trace()
        trace["host_boot_id"] = BOOT
        for sample in trace["samples"]:
            if sample["mapper_present"]:
                sample["mem_available_kib"] = 4_000_000 - peak_bytes // 1024

        record = pair(
            1, 2_100_000_000, workload="sd-high-occupancy-churn")
        swapz = record["swapz"]
        swapz["logical_pages"] = EVIDENCE.RAM_VALIDATOR[
            "maximum_logical_pages_for_partition"](self.DEVICE_BYTES)
        swapz["device_identity"] = {"dm_uuid": trace["mapper_uuid"]}
        swapz["resources"] = {"metadata_and_target_peak_ram_bytes": 0}
        swapz["arm_started_monotonic_ns"] = 2_200_000_000
        swapz["arm_finished_monotonic_ns"] = 2_700_000_000
        swapz["sustained_intervals"] = [{
            "start_monotonic_ns": 2_450_000_000,
            "end_monotonic_ns": 2_650_000_000,
            "gc": {"gc_wall_ns": 1, "gc_victims": 1, "gc_pages": 1},
        }]
        return record, trace

    def test_measured_below_at_and_over_frozen_limit(self):
        for offset in (-1024, 0, 1024):
            with self.subTest(offset=offset):
                record, trace = self.synthetic_capacity(self.LIMIT + offset)
                capacity = EVIDENCE.campaign_capacity_and_ram(
                    [record], self.DEVICE_BYTES, SOURCE, trace)
                self.assertIsNotNone(capacity)
                self.assertNotIn("ram_acceptance_status", capacity)
                self.assertNotIn("ram_limit_bytes", capacity)
                self.assertEqual(capacity["peak_ram_bytes"],
                                 self.LIMIT + offset)
                self.assertEqual(
                    capacity["logical_pages"],
                    EVIDENCE.RAM_VALIDATOR[
                        "maximum_logical_pages_for_partition"](
                            self.DEVICE_BYTES))
                self.assertEqual(
                    capacity["metadata_ram_summary"]["peak_ram_bytes"],
                    self.LIMIT + offset)

    def test_unverified_or_inconsistent_trace_is_never_measured_pass(self):
        record, trace = self.synthetic_capacity(self.LIMIT + 1024)
        def capacity(row=record, samples=trace, device_bytes=self.DEVICE_BYTES):
            return EVIDENCE.campaign_capacity_and_ram(
                [row], device_bytes, SOURCE, samples)
        self.assertIsNone(capacity(samples=None))
        self.assertIsNone(capacity(device_bytes=True))
        self.assertIsNone(capacity(device_bytes=1 << 80))
        for change in ("nonmaximum", "boolean_pages", "mapper",
                       "source", "boot", "replay_bool", "replay_float",
                       "replay_contradiction", "missing_gc"):
            with self.subTest(change=change):
                changed_record, changed_trace = copy.deepcopy((record, trace))
                swapz = changed_record["swapz"]
                if change == "nonmaximum":
                    swapz["logical_pages"] -= 1
                elif change == "boolean_pages":
                    swapz["logical_pages"] = True
                elif change == "mapper":
                    changed_trace["mapper_uuid"] = "SWAPZ-foreign"
                elif change == "source":
                    changed_trace["source_sha"] = "b" * 40
                elif change == "boot":
                    changed_trace["host_boot_id"] = "ffffffff-ffff-ffff-ffff-ffffffffffff"
                elif change == "replay_bool":
                    swapz["resources"]["metadata_and_target_peak_ram_bytes"] = False
                elif change == "replay_float":
                    swapz["resources"]["metadata_and_target_peak_ram_bytes"] = 0.0
                elif change == "replay_contradiction":
                    swapz["resources"]["metadata_and_target_peak_ram_bytes"] = 1
                else:
                    swapz["sustained_intervals"] = []
                if change == "boot":
                    # The arm validator is independent of the host snapshot.
                    before, after = self.synthetic_hosts()
                    checked = capacity(changed_record, changed_trace)
                    self.assertIsNotNone(checked)
                    self.assertFalse(EVIDENCE.metadata_ram_trace_within_host_window(
                        checked, before, after))
                else:
                    self.assertIsNone(capacity(changed_record, changed_trace))

    def synthetic_hosts(self):
        # Keep the positive stable-host fixture valid under the producer's
        # snapshot contract. Equal missing fields can otherwise make the
        # pairwise stability vector look complete through None == None.
        snapshot = {
            "schema": EVIDENCE.HOST_SCHEMA,
            "source_sha": SOURCE, "source_tree_sha": "b" * 40,
            "captured_at_utc": "2026-11-01T00:00:00Z",
            "captured_monotonic_ns": 2_000_000_000,
            "virtualization": "none",
            "kernel": {
                "node": "synthetic-host", "release": "synthetic-release",
                "machine": "x86_64", "version": "synthetic-version",
                "boot_id": BOOT, "uptime_seconds": 100.0,
            },
            "cpu": {
                "model_names": ["synthetic-cpu"],
                "configured_cpus": 4, "online_cpus": 4,
                "affinity_cpus": [0, 1, 2, 3],
                "governors": ["performance"],
                "frequency_drivers": ["synthetic-driver"],
                "scaling_min_khz": [1_000_000],
                "scaling_max_khz": [2_000_000],
            },
            "memory": {"total_bytes": self.DEVICE_BYTES},
            "device": {
                "partuuid": self.PARTUUID,
                "size_bytes": self.DEVICE_BYTES, "major_minor": "8:17",
                "parent_major_minor": "8:16",
                "physical_disk": "synthetic-disk",
                "model": "synthetic", "transport": "usb",
                "serial": "synthetic-serial", "wwid": "synthetic-wwid",
                "selected_scheduler": "none",
                "queue": {
                    "logical_block_size": 512,
                    "physical_block_size": 4096,
                },
                "holders": [],
            },
            "swap_inventory": [], "mount_inventory": "",
            "pressure": {"cpu": "", "io": "", "memory": ""},
            "thermal": [],
            "dm_swapz_module": {"status": "NOT_LOADED", "values": {}},
        }
        after = copy.deepcopy(snapshot)
        after["captured_at_utc"] = "2026-11-01T00:00:06Z"
        after["captured_monotonic_ns"] = 10_000_000_000
        after["kernel"]["uptime_seconds"] = 106.0
        return snapshot, after

    def synthetic_seal(self, peak_bytes, *, include_trace=True,
                       conflicting_host_boot=False, summary_mutation=None):
        capacity_record, trace = self.synthetic_capacity(peak_bytes)
        before, after = self.synthetic_hosts()
        if conflicting_host_boot:
            trace["host_boot_id"] = "ffffffff-ffff-ffff-ffff-ffffffffffff"
        policy = json.loads(EVIDENCE.ACCEPTANCE_MANIFEST.read_text())
        amendment = json.loads(EVIDENCE.AMENDMENT_MANIFEST.read_text())
        workload_specs = dict(policy["physical_qualification"]["workloads"])
        workload_specs.update(amendment["workloads"])
        workload_names = set(workload_specs)
        records = []
        timestamp = 3_000_000_000
        for workload, specification in workload_specs.items():
            if workload == "sd-high-occupancy-churn":
                records.append(capacity_record)
                continue
            for index in range(1, specification["pairs"] + 1):
                records.append(pair(
                    index, timestamp,
                    run_id=f"synthetic-{workload}-{index}",
                    workload=workload))
                timestamp += 50_000_000
        self.assertEqual(
            len(records), sum(item["pairs"] for item in workload_specs.values()))
        summary = {
            "schema": EVIDENCE.SUMMARY_SCHEMA,
            "acceptance_manifest_sha256": EVIDENCE.sha256_bytes(
                EVIDENCE.ACCEPTANCE_MANIFEST.read_bytes()),
            "contract": policy["physical_qualification"],
            "prospective_amendment": amendment,
            "evaluation_protocol": "v2", "amendment_active": True,
            "decisions": {
                workload: {"status": "PASS"} for workload in workload_names},
            "status": "PASS", "records": records,
            "campaign_source_sha": SOURCE,
            "campaign_target_identity":
                EVIDENCE.qualification_target_identity(before),
            "campaign_target_consistent": True,
        }

        # Retain the evaluator output before corrupting the serialized
        # summary; the sealer must catch every type drift.
        regenerated_summary = copy.deepcopy(summary)
        if summary_mutation is not None:
            summary = copy.deepcopy(summary)
            summary_mutation(summary)

        with tempfile.TemporaryDirectory() as directory:
            pair_paths = [
                Path(directory) /
                f"pair-{index:02d}-{record['workload']}.json"
                for index, record in enumerate(records, 1)]
            paths = [
                Path(directory) / "before.json",
                Path(directory) / "after.json",
                Path(directory) / "summary.json",
                *pair_paths,
                Path(directory) / "ram.json",
            ]
            values = [before, after, summary, *records, trace]
            for path, value in zip(paths, values):
                path.write_text(json.dumps(value, sort_keys=True, indent=2) + "\n")
            with (
                mock.patch.object(EVIDENCE, "require_clean_source"),
                mock.patch.object(EVIDENCE, "source_tree_sha",
                                  return_value="b" * 40),
                mock.patch.dict(EVIDENCE.QUALIFICATION, {
                    "evaluate": lambda records, protocol: regenerated_summary}),
            ):
                return EVIDENCE.seal_campaign(
                    SOURCE, *paths[:3], pair_paths,
                    paths[-1] if include_trace else None)

    def test_sealer_rejects_malformed_pair_identity_before_hashing(self):
        for field, malformed in (
                ("workload", []), ("pair_id", {"private": "/private/secret"}),
                ("pair_index", True), ("order", [])):
            with self.subTest(field=field, observed_type=type(malformed).__name__):
                def corrupt_summary(summary):
                    summary["records"][0][field] = malformed

                with self.assertRaises(ValueError) as caught:
                    self.synthetic_seal(
                        self.LIMIT, summary_mutation=corrupt_summary)
                error = str(caught.exception)
                self.assertIn(f"failed_evidence_field={field}", error)
                self.assertIn(f"observed_type={type(malformed).__name__}", error)
                self.assertIn(
                    "safe_action=recapture_and_reseal_campaign", error)
                self.assertNotIn("/private/secret", error)

    def test_sealer_rejects_type_coerced_evaluator_summary(self):
        # Python compares numeric 1 == True and 0 == False. These mutations
        # previously sealed PASS while changing the original pair, frozen
        # policy or regenerated evaluator result.
        def change_arm_count(summary):
            summary["records"][0]["raw"]["read_ops"] = True

        def change_arm_count_float(summary):
            summary["records"][0]["raw"]["read_ops"] = 1.0

        def change_frozen_limit(summary):
            summary["contract"]["acceptance"]["sustained"][
                "gc_no_headroom_skips_max"] = False

        def change_frozen_limit_float(summary):
            summary["contract"]["acceptance"]["sustained"][
                "gc_no_headroom_skips_max"] = 0.0

        def change_evaluator_flag(summary):
            summary["campaign_target_consistent"] = 1

        for mutation, rejected_field in (
                (change_arm_count, "summary changed original pair field raw"),
                (change_arm_count_float,
                 "summary changed original pair field raw"),
                (change_frozen_limit, "contract differs from frozen policy"),
                (change_frozen_limit_float,
                 "contract differs from frozen policy"),
                (change_evaluator_flag, "does not exactly match supplied pair")):
            with self.subTest(field=rejected_field):
                with self.assertRaisesRegex(ValueError, rejected_field):
                    self.synthetic_seal(self.LIMIT, summary_mutation=mutation)

    def test_release_rejects_fabricated_stable_host(self):
        campaign = self.synthetic_seal(self.LIMIT)
        observed_stability = campaign["host_stability"]
        self.assertEqual(
            observed_stability,
            EVIDENCE.host_stability(*self.synthetic_hosts()))
        self.assertEqual(observed_stability["status"], "STABLE")
        self.assertEqual(
            set(observed_stability["checks"]),
            READINESS["PHYSICAL_HOST_STABILITY_CHECKS"])
        self.assertTrue(all(
            check is True for check in observed_stability["checks"].values()))

        # Stability compares before/after values; it does not by itself prove
        # that required snapshot fields exist. The sealer must run the
        # independent snapshot validator before accepting this vector.
        incomplete_before, incomplete_after = self.synthetic_hosts()
        del incomplete_before["kernel"]["release"]
        del incomplete_after["kernel"]["release"]
        self.assertEqual(
            EVIDENCE.host_stability(
                incomplete_before, incomplete_after)["status"], "STABLE")
        with self.assertRaisesRegex(
                ValueError, "campaign host kernel identity is incomplete"):
            EVIDENCE.validate_host_snapshot(incomplete_before, SOURCE)

        policy_digest = EVIDENCE.sha256_bytes(
            EVIDENCE.ACCEPTANCE_MANIFEST.read_bytes())
        first_check = next(iter(observed_stability["checks"]))
        for mutation in ("incomplete", "coerced", "false", "failed_checks"):
            with self.subTest(mutation=mutation):
                forged = copy.deepcopy(campaign)
                stability = forged["host_stability"]
                if mutation == "incomplete":
                    stability["checks"] = {"same_boot": True}
                elif mutation == "coerced":
                    stability["checks"][first_check] = 1
                elif mutation == "false":
                    stability["checks"][first_check] = False
                else:
                    stability["failed_checks"] = [first_check]
                raw = (json.dumps(forged, sort_keys=True) + "\n").encode()
                issues = READINESS["validate_physical_campaign_evidence"](
                    forged, raw, SOURCE, policy_digest,
                    (self.PARTUUID, self.DEVICE_BYTES))
                self.assertIn(
                    "sealed campaign host stability is not STABLE or complete",
                    issues)

    def test_sealer_preserves_measured_fail_and_blocks_unverified(self):
        campaign = self.synthetic_seal(self.LIMIT + 1024)
        self.assertEqual(campaign["campaign_status"], "PASS")
        self.assertEqual(campaign["physical_allocation"]["status"], "BLOCKED")
        capacity = campaign["capacity_and_ram"]
        self.assertNotIn("ram_acceptance_status", capacity)
        self.assertNotIn("ram_limit_bytes", capacity)
        self.assertEqual(capacity["peak_ram_bytes"], self.LIMIT + 1024)
        for kwargs in ({"include_trace": False},
                       {"conflicting_host_boot": True}):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValueError) as caught:
                    self.synthetic_seal(self.LIMIT + 1024, **kwargs)
                message = str(caught.exception)
                for field in (
                        "BLOCKED", "phase=seal_campaign",
                        "metric=metadata_and_target_peak_ram_bytes",
                        f"limit={self.LIMIT}",
                        "observed=invalid_or_unavailable",
                        "next_prerequisite="):
                    self.assertIn(field, message)

    def test_report_and_verdict_rederive_measured_over_limit(self):
        policy_raw = EVIDENCE.ACCEPTANCE_MANIFEST.read_bytes()
        policy = json.loads(policy_raw)
        policy_digest = hashlib.sha256(policy_raw).hexdigest()
        target = {"partuuid": self.PARTUUID, "size_bytes": self.DEVICE_BYTES}
        for offset, expected in ((0, "MEASURED_WITHIN_LIMIT"),
                                 (1024, "MEASURED_OVER_LIMIT")):
            with self.subTest(offset=offset):
                campaign = self.synthetic_seal(self.LIMIT + offset)
                campaign_bytes = (json.dumps(
                    campaign, sort_keys=True) + "\n").encode()
                self.assertEqual(READINESS[
                    "validate_physical_campaign_evidence"](
                        campaign, campaign_bytes, SOURCE, policy_digest,
                        (self.PARTUUID, self.DEVICE_BYTES)), [])
                observed = (
                    datetime.datetime.fromisoformat(
                        campaign["sealed_at_utc"]) +
                    datetime.timedelta(seconds=2)).strftime(
                        "%Y-%m-%dT%H:%M:%SZ")
                # PASS here means the release receipt was supplied; the
                # independently measured over-limit RAM gate must still fail.
                capacity = campaign["capacity_and_ram"]
                release_record = {
                    "status": "PASS", "current": True, "source_sha": SOURCE,
                    "observed_at_utc": observed, "target": target,
                    "policy_sha256": policy_digest,
                    "evidence_sha256": hashlib.sha256(
                        campaign_bytes).hexdigest(),
                    "logical_capacity_bytes": capacity["logical_capacity_bytes"],
                    "peak_ram_bytes": capacity["peak_ram_bytes"],
                }
                evidence = {
                    "schema": "swapz-production-readiness-v2",
                    "snapshot_kind": "CURRENT",
                    "authorized_target": target,
                    "release_evidence": {
                        "maximum_capacity_and_ram": release_record},
                }
                verdict = READINESS["evaluate_release"](
                    SOURCE, {}, b"{}\n", evidence, policy, policy_raw,
                    physical_campaign_evidence=campaign,
                    physical_campaign_evidence_raw=campaign_bytes)
                self.assertEqual(
                    verdict["METADATA_RAM_MEASUREMENT"]["status"], expected)
                self.assertEqual(
                    verdict["METADATA_RAM_MEASUREMENT"][
                        "observed_peak_ram_bytes"], self.LIMIT + offset)
                self.assertEqual(verdict["release_verdict"], "BLOCKED")
                # Neither a below-limit nor over-limit receipt scalar may
                # override the independently sealed RAM trace measurement.
                mismatched_evidence = copy.deepcopy(evidence)
                mismatched_evidence["release_evidence"][
                    "maximum_capacity_and_ram"]["peak_ram_bytes"] = (
                        self.LIMIT + (1024 if offset == 0 else 0))
                mismatched_verdict = READINESS["evaluate_release"](
                    SOURCE, {}, b"{}\n", mismatched_evidence,
                    policy, policy_raw,
                    physical_campaign_evidence=campaign,
                    physical_campaign_evidence_raw=campaign_bytes)
                self.assertEqual(
                    mismatched_verdict["METADATA_RAM_MEASUREMENT"]["status"],
                    "NOT_MEASURED")
                self.assertEqual(mismatched_verdict["release_verdict"], "BLOCKED")
                self.assertTrue(any(
                    "sealed campaign measurement mismatch" in message
                    for message in mismatched_verdict["code_blockers"]))
                if offset:
                    self.assertTrue(any(
                        "claimed peak exceeds frozen limit" in message
                        for message in verdict["code_blockers"]))
                else:
                    self.assertFalse(any(
                        "claimed peak exceeds frozen limit" in message
                        for message in verdict["code_blockers"]))


if __name__ == "__main__":
    unittest.main()
