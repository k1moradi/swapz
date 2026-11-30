#!/usr/bin/env python3
"""Test actual C recorder exports with fabricated producers only."""
import copy
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

PARSER_PATH = Path(__file__).resolve().parents[2] / "tools/native-observation-export.py"
SPEC = importlib.util.spec_from_file_location("observation_export", PARSER_PATH)
P = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(P)
CURRENT_PATH = PARSER_PATH.with_name("native-observation-current-export.py")
CURRENT_SPEC = importlib.util.spec_from_file_location("current_observation_export", CURRENT_PATH)
C = importlib.util.module_from_spec(CURRENT_SPEC)
CURRENT_SPEC.loader.exec_module(C)
BINARY = sys.argv.pop(1)
SCOPE = dict(source=P.MAPPING_SOURCE, mapping_source=P.MAPPING_SOURCE,
             linux_source=P.LINUX_SOURCE, kernel_sha256="a" * 64,
             module_sha256="b" * 64, workload_sha256="c" * 64,
             run_nonce="d" * 32, target="e" * 32, session=1, epoch=2,
             target_epoch=3, registration_epoch=4, first_logical=1,
             page_count=16, profile="M3568")
DIGEST = P.scope_digest(SCOPE).hex()


def run_fixture(mode, digest=DIGEST):
    return subprocess.run([BINARY, mode, digest], capture_output=True, timeout=10,
                          check=True).stdout


def unpack(raw):
    header = list(P.HEADER.unpack_from(raw))
    footer = list(P.FOOTER.unpack_from(raw, len(raw) - P.FOOTER.size))
    rows = [dict(zip(P.FIELDS, P.RECORD.unpack_from(raw, P.HEADER.size + i * P.RECORD.size)))
            for i in range(header[3])]
    return header, rows, footer


def repack(header, rows, footer, renumber=False):
    if renumber:
        header[3] = footer[1] = len(rows)
        for i, row in enumerate(rows, 1):
            row["sequence"] = i
    return P.HEADER.pack(*header) + b"".join(
        P.RECORD.pack(*(row[name] for name in P.FIELDS)) for row in rows) + P.FOOTER.pack(*footer)


def event(rows, name, occurrence=0):
    return [row for row in rows if row["event"] == P.EVENTS.index(name) + 1][occurrence]


class RecorderExport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = run_fixture("fixture")

    def test_interleaved_actual_c_export(self):
        result = P.validate(self.raw, SCOPE)
        self.assertEqual(result["status"], "CONSISTENT_RECORDER_OBSERVATIONS_ONLY")
        self.assertEqual({k: result[k] for k in P.GATES}, P.GATES)
        self.assertEqual(result["records"], 53)
        expected = {"accepted_bios": 4, "claims": 2, "publications": 2,
                    "lower_submissions": 4, "lower_completions": 4,
                    "clone_acks": 4, "upper_acks": 4, "verified_oracles": 2,
                    "candidate_release": 2, "carrier_release": 2,
                    "mm_decode": 2, "ordinary_prepared": 2, "preparation_discarded": 2}
        for field, value in expected.items():
            self.assertEqual(result["counts"][field], value, field)
        _, rows, _ = unpack(self.raw)
        self.assertLess(event(rows, "candidate_release")["sequence"],
                        event(rows, "clone_endio")["sequence"])
        self.assertGreater(event(rows, "candidate_release", 1)["sequence"],
                           event(rows, "upper_endio", 1)["sequence"])
        self.assertEqual(event(rows, "lower_complete", 2)["operation"],
                         event(rows, "lower_submit", 3)["operation"])
        self.assertEqual(event(rows, "lower_complete", 3)["operation"],
                         event(rows, "lower_submit", 2)["operation"])
        print("INTERLEAVED_EXPORT=" + json.dumps(
            {"records": result["records"], "counts": result["counts"]}, sort_keys=True))

    def test_hostile_transport(self):
        h, rows, f = unpack(self.raw)
        cases = [
            ("input_size", b""),
            ("input_size", b"x" * (P.MAX_BYTES + 1)),
            ("truncated_or_extra", self.raw[:-1]),
            ("truncated_or_extra", self.raw + b"x"),
            ("header_scope", repack([b"invalid!", *h[1:]], rows, f)),
            ("header_scope", repack([h[0], b"f" * 40, *h[2:]], rows, f)),
            ("header_scope", repack([*h[:2], b"x" * 32, *h[3:]], rows, f)),
            ("header_bounds", repack([*h[:3], 8193, *h[4:]], rows, f)),
            ("header_bounds", repack([*h[:4], 0, *h[5:]], rows, f)),
            ("header_bounds", repack([*h[:5], 8193, h[6]], rows, f)),
            ("header_bounds", repack([*h[:6], P.RECORD.size - 1], rows, f)),
            ("footer", repack(h, rows, [b"invalid!", *f[1:]])),
            ("footer", repack(h, rows, [f[0], f[1] + 1, *f[2:]])),
            ("footer", repack(h, rows, [*f[:3], 1])),
            ("recorder_loss", repack(h, rows, [*f[:2], 1, 0])),
            ("recorder_loss", run_fixture("loss")),
        ]
        for reason, raw in cases:
            with self.subTest(reason=reason):
                with self.assertRaisesRegex(P.Invalid, "^" + reason + "$"):
                    P.validate(raw, SCOPE)
        with self.assertRaisesRegex(P.Invalid, "^header_scope$"):
            P.validate(self.raw, dict(SCOPE, session=5))
        with self.assertRaisesRegex(P.Invalid, "^scope_profile$"):
            P.validate(self.raw, dict(SCOPE, profile="M4095"))
        with self.assertRaisesRegex(P.Invalid, "^scope_number$"):
            P.validate(self.raw, dict(SCOPE, session=True))
        print("TRANSPORT_NEGATIVES=" + str(len(cases) + 3))

    def test_hostile_concurrent_lifetimes(self):
        def update(name, occurrence=0, **changes):
            return lambda rows: event(rows, name, occurrence).update(changes)

        def drop(name, occurrence=0):
            return lambda rows: rows.remove(event(rows, name, occurrence))

        def duplicate(name, occurrence=0):
            def mutate(rows):
                row = event(rows, name, occurrence)
                rows.insert(rows.index(row) + 1, copy.deepcopy(row))
            return mutate

        def cross_completion(rows):
            event(rows, "lower_complete", 2)["operation"] = event(rows, "lower_submit", 2)["operation"]

        def early_upper(rows):
            row = event(rows, "upper_endio")
            rows.remove(row)
            rows.insert(rows.index(event(rows, "clone_endio")), row)

        cases = [
            ("event_fields", update("capture", event=999)),
            ("event_fields", update("capture", descriptor=(1 << 64) - 1)),
            ("event_fields", update("lower_complete", status=256)),
            ("unexpected_field", update("bind", slot=1)),
            ("unexpected_field", update("candidate_release", observed_sha256=b"x" * 32)),
            ("typed_payload", update("capture", dictionary=1)),
            ("typed_payload", update("capture", compressed_length=3569)),
            ("source_key", update("capture", store=0)),
            ("capture_binding", update("accept", generation=2)),
            ("token_role_or_reuse", lambda rows: event(rows, "accept").update(
                clone=event(rows, "accept")["descriptor"])),
            ("preparation_order", update("preparation", flags=8)),
            ("missing_dispatch", drop("dispatch")),
            ("claim_order", update("claim", credit=2)),
            ("lower_before_claim", drop("claim")),
            ("lower_payload", update("lower_submit", compressed_length=99)),
            ("lower_completion", cross_completion),
            ("lower_completion", duplicate("lower_complete", 2)),
            ("flush_order", drop("lower_complete")),
            ("publish_order", drop("flush")),
            ("publish_order", update("publish", new_generation=2)),
            ("publish_epoch", update("publish", gc_epoch=2)),
            ("early_success_ack", drop("publish")),
            ("upper_endio", early_upper),
            ("upper_endio", duplicate("upper_endio")),
            ("post_completion_or_unaccepted", duplicate("clone_endio")),
            ("candidate_release", duplicate("candidate_release", 1)),
            ("carrier_release", duplicate("carrier_release", 1)),
            ("incomplete_lifetime", drop("candidate_release", 1)),
            ("incomplete_lifetime", drop("carrier_release", 1)),
            ("incomplete_lifetime", drop("upper_endio", 3)),
            ("pin_authority", update("pin", generation=2)),
            ("lower_pin", drop("pin")),
            ("oracle_order", drop("lower_complete", 2)),
            ("pin_release", drop("oracle")),
            ("early_success_ack", update("oracle", compared=4095)),
            ("clone_endio", drop("pin_release")),
            ("cleanup_debt", update("cleanup", pins=1)),
            ("cleanup_debt", update("cleanup", flags=3)),
            ("missing_cleanup", drop("cleanup")),
            ("sequence", duplicate("cleanup")),
        ]
        for reason, mutate in cases:
            with self.subTest(reason=reason):
                h, rows, f = unpack(self.raw)
                mutate(rows)
                with self.assertRaisesRegex(P.Invalid, "^" + reason + "$"):
                    P.validate(repack(h, rows, f, True), SCOPE)
        h, rows, f = unpack(self.raw)
        rows[1]["sequence"] = 1
        with self.assertRaisesRegex(P.Invalid, "^sequence$"):
            P.validate(repack(h, rows, f), SCOPE)
        print("CONCURRENT_NEGATIVES=" + str(len(cases) + 1))

    def test_observed_failure_preserves_other_parallel_read(self):
        h, rows, f = unpack(self.raw)
        oracle = event(rows, "oracle")
        op = oracle["operation"]
        oracle["compared"] = 4095
        for row in rows:
            if row["operation"] == op and row["event"] in (
                    P.EVENTS.index("clone_endio") + 1, P.EVENTS.index("upper_endio") + 1):
                row["status"] = 5
        result = P.validate(repack(h, rows, f), SCOPE)
        self.assertEqual(result["status"], "OBSERVED_FAILURE_BLOCKED")
        self.assertEqual(result["first_failure"], {"event_id": oracle["sequence"],
                                                   "reason": "oracle_mismatch"})
        self.assertEqual(result["counts"]["verified_oracles"], 1)
        self.assertEqual(result["counts"]["upper_acks"], 4)
        self.assertEqual({k: result[k] for k in P.GATES}, P.GATES)

    def test_cli_no_identity_echo(self):
        scope_text = json.dumps(SCOPE)
        command = [sys.executable, "-B", str(PARSER_PATH), scope_text]
        good = subprocess.run(command, input=self.raw, capture_output=True, timeout=5, check=True)
        self.assertEqual(json.loads(good.stdout)["status"], "CONSISTENT_RECORDER_OBSERVATIONS_ONLY")
        self.assertNotIn(SCOPE["run_nonce"].encode(), good.stdout)
        h, rows, f = unpack(self.raw)
        event(rows, "bind")["observed_sha256"] = b"DO-NOT-ECHO".ljust(32, b"x")
        bad = subprocess.run(command, input=repack(h, rows, f), capture_output=True,
                             timeout=5, check=False)
        self.assertEqual(bad.returncode, 2)
        self.assertFalse(bad.stderr)
        self.assertNotIn(b"DO-NOT-ECHO", bad.stdout)
        self.assertEqual(json.loads(bad.stdout)["reason"], "unexpected_field")
        print("CLI_NEGATIVES=1")


class CurrentExpectedEnvelope(unittest.TestCase):
    # Independently supplied fixture claims from the documented C producer
    # constants, never reconstructed from observed records. Not real page hashes.
    source = "f" * 40

    @classmethod
    def setUpClass(cls):
        cls.scope = dict(SCOPE, source=cls.source)
        cls.raw = run_fixture("fixture", P.scope_digest(cls.scope).hex())

    def setUp(self):
        self.envelope = dict(schema=C.ENVELOPE_SCHEMA, scope=copy.deepcopy(self.scope), pages=[
            dict(logical=logical, swap_type=1, slot=logical, area_epoch=3, store=7,
                 generation=1, page_sha256=digest * 32, readbacks=1)
            for logical, digest in ((1, "22"), (2, "44"))])

    def validate(self, raw=None, scope=None, envelope=None, digest=None):
        expected = self.envelope if envelope is None else envelope
        return C.validate_bound(self.raw if raw is None else raw,
                                self.scope if scope is None else scope, self.source,
                                expected, P.scope_digest(expected).hex() if digest is None else digest)

    def reject(self, reason, **kwargs):
        with self.assertRaisesRegex(C.legacy.Invalid, "^" + reason + "$"):
            self.validate(**kwargs)

    def test_independent_current_success_and_legacy_unchanged(self):
        prior = C.validate_current(self.raw, self.scope, self.source)
        result = self.validate()
        self.assertEqual(result, dict(prior, expected_envelope_checked=True,
                                     expected_page_commitments=2, expected_readbacks=2))
        self.assertEqual({key: result[key] for key in P.GATES}, P.GATES)
        self.assertNotIn("expected_envelope_checked", prior)
        self.assertEqual(prior["counts"]["verified_oracles"], 2)

    def test_scope_and_build_substitutions(self):
        changes = {"kernel_sha256": "1" * 64, "module_sha256": "2" * 64,
                   "workload_sha256": "3" * 64, "run_nonce": "4" * 32,
                   "target": "5" * 32, "session": 11, "epoch": 12,
                   "target_epoch": 13, "registration_epoch": 14,
                   "page_count": 17, "first_logical": 2, "source": "6" * 40}
        for field, value in changes.items():
            with self.subTest(field=field):
                forged_scope = dict(self.scope, **{field: value})
                # Coherent substitution of capture and scope, against the
                # independently retained envelope, not merely a header mismatch.
                forged = run_fixture("fixture", P.scope_digest(forged_scope).hex())
                self.reject("expected_scope_mismatch", raw=forged, scope=forged_scope)
        with self.assertRaisesRegex(C.legacy.Invalid, "^stale_build_source$"):
            C.validate_bound(self.raw, self.scope, "7" * 40, self.envelope,
                             P.scope_digest(self.envelope).hex())
        forged = copy.deepcopy(self.envelope)
        forged["scope"]["kernel_sha256"] = "8" * 64
        scope = forged["scope"]
        raw = run_fixture("fixture", P.scope_digest(scope).hex())
        self.reject("expected_envelope_commitment", raw=raw, scope=scope, envelope=forged,
                    digest=P.scope_digest(self.envelope).hex())

    def test_expected_page_shape_identity_and_coverage(self):
        cases = [
            ("expected_page_bounds", lambda e: e.update(pages=[])),
            ("expected_page_bounds", lambda e: e.update(pages=[e["pages"][0]] * 1025)),
            ("expected_page_shape", lambda e: e["pages"][0].pop("page_sha256")),
            ("expected_page_digest", lambda e: e["pages"][0].update(page_sha256="0" * 64)),
            ("expected_page_digest", lambda e: e["pages"][0].update(page_sha256="22")),
            ("expected_page_identity", lambda e: e["pages"][0].update(readbacks=True)),
            ("expected_page_identity", lambda e: e["pages"][0].update(logical=17)),
            ("expected_page_identity", lambda e: e["pages"][0].update(slot=0)),
            ("expected_page_identity", lambda e: e["pages"][0].update(store=1 << 64)),
            ("expected_page_identity", lambda e: e["pages"][0].update(generation=1 << 32)),
            ("expected_operation_bound", lambda e: e["pages"][0].update(readbacks=1024)),
            ("duplicate_expected_page", lambda e: e["pages"].append(copy.deepcopy(e["pages"][0]))),
            ("duplicate_expected_page", lambda e: e["pages"][1].update(logical=1)),
            ("duplicate_expected_page", lambda e: e["pages"][1].update(slot=1)),
            ("unexpected_capture_identity", lambda e: e["pages"].pop()),
            ("unexpected_capture_identity", lambda e: e["pages"][0].update(generation=2)),
            ("unexpected_capture_identity", lambda e: e["pages"][0].update(store=8)),
            ("unexpected_capture_identity", lambda e: e["pages"][0].update(area_epoch=4)),
            ("capture_expected_digest", lambda e: e["pages"][0].update(page_sha256="66" * 32)),
            ("expected_page_coverage", lambda e: e["pages"][0].update(readbacks=2)),
            ("expected_page_coverage", lambda e: e["pages"].append(
                dict(e["pages"][0], logical=3, slot=3))),
        ]
        for reason, mutate in cases:
            with self.subTest(reason=reason, mutate=mutate):
                forged = copy.deepcopy(self.envelope)
                mutate(forged)
                self.reject(reason, envelope=forged)
        self.reject("expected_envelope_digest", digest="0" * 64)
        self.reject("expected_envelope_commitment", digest="9" * 64)

    def test_coherent_false_digest_and_equal_content_distinct_identity(self):
        h, rows, f = unpack(self.raw)
        for row in rows:
            for name in ("page_sha256", "observed_sha256"):
                if row[name] == bytes.fromhex("44" * 32):
                    row[name] = bytes.fromhex("22" * 32)
        raw = repack(h, rows, f)
        self.assertEqual(C.validate_current(raw, self.scope, self.source)["status"], C.SUCCESS)
        self.reject("capture_expected_digest", raw=raw)
        # Equal contents are allowed, but do not collapse two logical identities.
        expected = copy.deepcopy(self.envelope)
        expected["pages"][1]["page_sha256"] = "22" * 32
        result = self.validate(raw=raw, envelope=expected)
        self.assertEqual((result["expected_page_commitments"], result["expected_readbacks"]), (2, 2))
        expected["pages"].pop()
        self.reject("unexpected_capture_identity", raw=raw, envelope=expected)

    def test_missing_read_dropped_capture_and_exact_cleanup(self):
        h, rows, f = unpack(self.raw)
        read_operation = event(rows, "pin")["operation"]
        raw = repack(h, [row for row in rows if row["operation"] != read_operation], f, True)
        self.assertEqual(C.validate_current(raw, self.scope, self.source)["status"], C.SUCCESS)
        self.reject("expected_page_coverage", raw=raw)
        h, rows, f = unpack(self.raw)
        first = event(rows, "capture")["operation"]
        read = event(rows, "pin")["operation"]
        release = event(rows, "carrier_release")
        drop = dict.fromkeys(P.FIELDS, 0)
        for field in P.DIGESTS:
            drop[field] = P.ZERO
        drop.update(event=P.EVENTS.index("capture_drop") + 1, operation=first, status=5)
        rows = [row for row in rows if row["operation"] not in (first, read) or
                row is release or row["event"] in (P.EVENTS.index("capture") + 1,
                                                    P.EVENTS.index("bind") + 1)]
        rows.insert(rows.index(release), drop)
        raw = repack(h, rows, f, True)
        self.assertEqual(C.validate_current(raw, self.scope, self.source)["status"], C.SUCCESS)
        self.reject("unsupported_bound_route", raw=raw)
        h, rows, f = unpack(self.raw)
        for field in ("caps", "tickets", "pins", "reservations", "bios", "maps", "quarantines"):
            with self.subTest(field=field):
                modified = copy.deepcopy(rows)
                event(modified, "cleanup")[field] = 1
                self.reject("cleanup_debt", raw=repack(h, modified, f))
        self.reject("missing_cleanup", raw=repack(h, rows[:-1], f, True))
        self.reject("recorder_loss", raw=run_fixture("loss", P.scope_digest(self.scope).hex()))

    def test_extra_readback_is_not_another_page(self):
        h, rows, f = unpack(self.raw)
        operation = event(rows, "pin")["operation"]
        second_read = copy.deepcopy([row for row in rows if row["operation"] == operation])
        tokens = {}
        for row in second_read:
            for field in ("operation", "descriptor", "clone", "original", "lower", "pin"):
                value = row[field]
                if value:
                    if value not in tokens:
                        h[4] += 1
                        tokens[value] = h[4]
                    row[field] = tokens[value]
        raw = repack(h, rows[:-1] + second_read + rows[-1:], f, True)
        self.assertEqual(C.validate_current(raw, self.scope, self.source)["status"], C.SUCCESS)
        self.reject("unexpected_readback_count", raw=raw)
        expected = copy.deepcopy(self.envelope)
        expected["pages"][0]["readbacks"] = 2
        result = self.validate(raw=raw, envelope=expected)
        self.assertEqual((result["expected_page_commitments"], result["expected_readbacks"]), (2, 3))

    def test_readback_failure_preserves_legacy_first_error(self):
        h, rows, f = unpack(self.raw)
        oracle = event(rows, "oracle")
        oracle["observed_sha256"] = bytes.fromhex("77" * 32)
        for row in rows:
            if row["operation"] == oracle["operation"] and row["event"] in (
                    P.EVENTS.index("clone_endio") + 1, P.EVENTS.index("upper_endio") + 1):
                row["status"] = 5
        result = self.validate(raw=repack(h, rows, f))
        self.assertEqual(result["status"], "OBSERVED_FAILURE_BLOCKED")
        self.assertEqual(result["first_failure"], dict(event_id=oracle["sequence"], reason="oracle_mismatch"))
        self.assertNotIn("expected_envelope_checked", result)
        self.assertEqual({key: result[key] for key in P.GATES}, P.GATES)

    def test_cli_private_bounded_expected_input(self):
        command = [sys.executable, "-B", str(CURRENT_PATH), self.source, json.dumps(self.scope)]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "private-envelope"
            path.write_text(json.dumps(self.envelope))
            digest = P.scope_digest(self.envelope).hex()
            bound = command + ["--expected-envelope", str(path), digest]
            for args, checked in ((command, False), (bound, True)):
                good = subprocess.run(args, input=self.raw, capture_output=True, timeout=5, check=True)
                self.assertEqual(json.loads(good.stdout).get("expected_envelope_checked", False), checked)
                self.assertFalse(good.stderr)
                self.assertNotIn(digest.encode(), good.stdout)
            bad_inputs = [b'{"schema":1,"schema":2}', b"x" * (C.MAX_ENVELOPE_BYTES + 1), b"", b"{invalid"]
            for data in bad_inputs:
                path.write_bytes(data)
                bad = subprocess.run(bound, input=self.raw, capture_output=True, timeout=5, check=False)
                self.assertEqual(bad.returncode, 2)
                self.assertFalse(bad.stderr)
                self.assertNotIn(str(path).encode(), bad.stdout)
                self.assertNotIn(digest.encode(), bad.stdout)
                self.assertEqual(json.loads(bad.stdout)["status"], "BLOCKED")
            path.unlink()
            os.mkfifo(path)
            bad = subprocess.run(bound, input=self.raw, capture_output=True, timeout=5, check=False)
            self.assertEqual(bad.returncode, 2)
            self.assertFalse(bad.stderr)
            path.unlink()
            path.symlink_to("missing")
            bad = subprocess.run(bound, input=self.raw, capture_output=True, timeout=5, check=False)
            self.assertEqual(bad.returncode, 2)
            self.assertFalse(bad.stderr)
            self.assertEqual(json.loads(bad.stdout)["reason"], "expected_envelope_file")
            path.unlink()
            path.mkdir()
            bad = subprocess.run(bound, input=self.raw, capture_output=True, timeout=5, check=False)
            self.assertEqual(bad.returncode, 2)
            self.assertFalse(bad.stderr)
            self.assertEqual(json.loads(bad.stdout)["reason"], "expected_envelope_file")


if __name__ == "__main__":
    unittest.main()
