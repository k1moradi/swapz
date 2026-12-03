#!/usr/bin/env python3
"""Actual matched mmap owner + actual C fact recorder, no native folio claim."""
import copy
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location("live", HERE.parents[1] / "tools/phase-a-live-workload.py")
live = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(live)
FIXTURE = HERE / "fixtures/native-ordinary-facts-host.c"
FACT_FIELDS = ("sequence", "area_epoch", "target", "swap_type", "slot", "store", "cookie",
               "generation", "operation", "map_generation", "stage", "status", "logical_bytes", "page_length")


def request():
    return dict(schema="swapz-workload-plan-request", version=2,
                scope=dict(source="1" * 40, run_nonce="2" * 32, area_epoch=1, swap_type=3, target=2),
                page_count=4, hot_page_count=1, touch_count=3, seed=42, max_pages=16, max_operations=64)


class MixedOutcomesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if os.geteuid() == 0:
            raise RuntimeError("run unprivileged")
        cls.build = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.build.cleanup)
        cls.binaries = []
        for compiler in ("gcc", "clang"):
            binary = str(Path(cls.build.name) / compiler)
            command = [compiler, "-std=gnu11", "-O2", "-g", "-Wall", "-Wextra", "-Wconversion",
                       "-Wshadow", "-Wstrict-prototypes", "-Wmissing-prototypes", "-Werror", "-pthread",
                       "-DSWAPZ_ROUND120_ORDINARY_FACTS_TEST", "-DSWAPZ_ORDINARY_FACTS_HOST_TEST",
                       "-DSWAPZ_ROUND152_OWNER_TEST", "-I", str(FIXTURE.parent), str(FIXTURE),
                       "-fsanitize=address,undefined", "-fno-sanitize-recover=all", "-fno-omit-frame-pointer",
                       "-fno-pie", "-no-pie", "-o", binary]
            subprocess.run(command, check=True, timeout=60)
            cls.binaries.append(binary)

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name)
        self.commitment = live.producer.build_commitment(request())

    def prepare(self, mutation=None):
        retained = []

        def observe(handle):
            plan = json.loads((self.path / live.producer.ARTIFACT_NAME).read_bytes())
            ledger = live.MixedOutcomeLedger(handle, plan)
            # Fixture owner knows the independently minted C tokens, not from
            # a fact projection. Matched page bytes are deliberately identical.
            associations = [live.Association(binding, 100 + binding.logical, *values)
                            for binding, values in zip(handle.bindings, (
                                (None, None, None, None), (7, 1, 2, 5), (8, None, None, None),
                                (None, None, None, None), (None, None, None, None), (9, 7, 8, 5),
                                (10, None, None, None), (None, None, None, None)), strict=True)]
            outcomes = [live.OUTCOMES[index] for index in (2, 0, 1, 3, 2, 0, 1, 4)]
            if mutation == "wrong-plan":
                wrong = copy.deepcopy(plan)
                wrong["plan"]["pages"][0]["expected_page"] = "00" * 4096
                wrong["scope"]["workload_sha256"] = live.digest(wrong["plan"])
                live.MixedOutcomeLedger(handle, wrong)
            if mutation == "wrong-mapping":
                associations[1] = associations[1]._replace(binding=associations[1].binding._replace(
                    object_token=associations[5].binding.object_token))
            if mutation == "duplicate-folio":
                associations[1] = associations[1]._replace(folio=associations[0].folio)
            for association in associations:
                ledger.associate(association)
            if mutation == "duplicate-association":
                ledger.associate(associations[0])
            for index, (association, outcome) in enumerate(zip(associations, outcomes, strict=True)):
                if mutation == "missing-outcome" and index == 7:
                    continue
                if mutation == "wrong-folio" and index == 1:
                    ledger.outcome(association.binding, 999, outcome)
                if mutation == "fake-selected" and index == 2:
                    outcome = live.OUTCOMES[0]
                ledger.outcome(association.binding, association.folio, outcome)
                if mutation == "duplicate-outcome" and index == 0:
                    ledger.outcome(association.binding, association.folio, outcome)
            if mutation == "uncommitted":
                ledger.project(b"", [])
            committed = ledger.commit()
            with live.producer.open_private_directory(str(self.path)) as directory:
                with live.retained_artifacts(directory, (("mixed-commit.json", committed, 16384),)):
                    pass
            retained.append(ledger)

        result = live.run_live_workload(str(self.path), request(), observe)
        self.assertEqual(result["status"], "ROOTLESS_LIVE_PREPARATION_ONLY")
        data = (self.path / "mixed-commit.json").read_bytes()
        self.assertEqual(json.loads(data)["selected"], [2, 6])
        self.assertEqual(len(json.loads(data)["rows"]), 8)
        return retained[0], data

    def records(self, binary):
        pages = self.commitment["plan"]["pages"]
        source = b"".join(bytes.fromhex(pages[index - 1]["expected_page"]) for index in (2, 3, 6, 7))
        result = subprocess.run([binary, "owner-mixed-projection"], input=source, capture_output=True,
                                check=True, timeout=10, env=dict(os.environ, ASAN_OPTIONS="detect_leaks=1:halt_on_error=1",
                                                              UBSAN_OPTIONS="halt_on_error=1"))
        self.assertEqual(result.stderr, b"")
        rows = []
        for line in result.stdout.decode("ascii").splitlines():
            if line == "PASS: actual recorder host scenario only":
                continue
            values = line.split(" ")
            self.assertEqual(len(values), len(FACT_FIELDS) + 1)
            row = dict(zip(FACT_FIELDS, map(int, values[:-1]), strict=True))
            row["page"] = values[-1]
            rows.append(row)
        self.assertEqual(len(rows), 16)
        return rows

    def test_actual_mixed(self):
        for binary in self.binaries:
            with self.subTest(binary=Path(binary).name):
                ledger, committed = self.prepare()
                rows = self.records(binary)
                report = ledger.project(committed, rows)
                self.assertEqual(report["outcome_counts"], dict(zip(live.OUTCOMES, (2, 2, 2, 1, 1), strict=True)))
                self.assertEqual(report["fact_records"], 16)
                self.assertEqual(report["observation"], "UNKNOWN")
                self.assertEqual(report["native_owner"], "UNKNOWN")
                self.assertEqual(report["lower"], "UNKNOWN")
                self.assertEqual(report["allocator_release"], "UNKNOWN")
                self.assertEqual(report["phase_a"], "BLOCKED")
                self.assertFalse(report["authenticated"])
                with self.assertRaisesRegex(live.producer.PlanError, "mixed_not_committed"):
                    ledger.project(committed, rows)
                for artifact in self.path.iterdir():
                    artifact.unlink()

    def test_association_and_coverage_refusals(self):
        for mutation, reason in (("wrong-plan", "mixed_plan_scope"), ("wrong-mapping", "binding_mismatch"),
                                 ("duplicate-folio", "mixed_duplicate_token"),
                                 ("duplicate-association", "mixed_duplicate_association"),
                                 ("wrong-folio", "mixed_folio_binding"), ("missing-outcome", "mixed_outcome_coverage"),
                                 ("duplicate-outcome", "mixed_outcome"), ("fake-selected", "mixed_selected_identity"),
                                 ("uncommitted", "mixed_not_committed")):
            with self.subTest(mutation=mutation), self.assertRaisesRegex(live.producer.PlanError, reason):
                self.prepare(mutation)
            self.assertFalse(any(self.path.iterdir()))

    def test_projection_refusals(self):
        rows = self.records(self.binaries[0])
        for mutation in ("missing", "wrong-slot", "fake-stored-direct", "short-read", "duplicate", "changed-commit"):
            with self.subTest(mutation=mutation):
                ledger, committed = self.prepare()
                altered = copy.deepcopy(rows)
                if mutation == "missing":
                    altered.pop()
                elif mutation == "wrong-slot":
                    altered[0]["slot"] = 999
                elif mutation == "fake-stored-direct":
                    altered[5]["stage"] = 1
                elif mutation == "short-read":
                    altered[4]["page_length"] = 4095
                elif mutation == "duplicate":
                    altered.insert(1, copy.deepcopy(altered[0]))
                else:
                    committed += b" "
                with self.assertRaises(live.producer.PlanError):
                    ledger.project(committed, altered)
                with self.assertRaisesRegex(live.producer.PlanError, "mixed_not_committed"):
                    ledger.project(committed, rows)
                for artifact in self.path.iterdir():
                    artifact.unlink()


if __name__ == "__main__":
    unittest.main(verbosity=2)
