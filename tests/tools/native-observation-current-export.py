#!/usr/bin/env python3
"""Current-source scope gate for the unchanged v2 observation wire.

Expected source is an independent exact build manifest input, not the old
header lineage or an assertion extracted from the capture. No authentication,
runtime admission, or device access. Legacy CLI/parser is unchanged. The optional
expected envelope and its canonical SHA256 must be retained independently of the
capture. They verify
digest claims, not page bytes, build provenance, freshness or native admission.
"""
import importlib.util
import json
import os
from pathlib import Path
import re
import stat
import struct
import sys

_spec = importlib.util.spec_from_file_location(
    "swapz_legacy_observation", Path(__file__).with_name("native-observation-export.py"))
legacy = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(legacy)


def validate_current(raw, scope, expected_source):
    legacy.require(type(expected_source) is str and
                   re.fullmatch("[0-9a-f]{40}", expected_source) is not None and
                   expected_source not in ("0" * 40, legacy.MAPPING_SOURCE),
                   "expected_build_source")
    legacy.check_scope(scope)
    legacy.require(scope["source"] == expected_source, "stale_build_source")
    return legacy.validate(raw, scope)


# One committed digest per exact source incarnation, one capture/publication,
# and at least one independently planned readback. The existing parser bounds
# all operation/token/lifetime state. This narrow mode refuses unsupported routes.
ENVELOPE_SCHEMA = "swapz-observation-expected-envelope"
MAX_ENVELOPE_BYTES = 512 * 1024
MAX_OPERATIONS = 1024
KEY_FIELDS = tuple(legacy.SOURCE_KEY.split())
PAGE_FIELDS = set(KEY_FIELDS) | {"page_sha256", "readbacks"}
SUCCESS = "CONSISTENT_RECORDER_OBSERVATIONS_ONLY"


def expected_pages(envelope, expected_digest, scope):
    require = legacy.require
    require(type(expected_digest) is str and
            re.fullmatch("[0-9a-f]{64}", expected_digest) is not None and
            expected_digest != "0" * 64, "expected_envelope_digest")
    require(type(envelope) is dict and set(envelope) == {"schema", "scope", "pages"} and
            envelope["schema"] == ENVELOPE_SCHEMA, "expected_envelope_shape")
    legacy.check_scope(envelope["scope"])
    require(envelope["scope"] == scope, "expected_scope_mismatch")
    pages = envelope["pages"]
    require(type(pages) is list and 0 < len(pages) <= MAX_OPERATIONS, "expected_page_bounds")
    commitments = {}
    logical_generations = set()
    incarnations = set()
    operations = len(pages)
    for page in pages:
        require(type(page) is dict and set(page) == PAGE_FIELDS, "expected_page_shape")
        require(all(type(page[field]) is int for field in (*KEY_FIELDS, "readbacks")) and
                scope["first_logical"] <= page["logical"] < scope["first_logical"] + scope["page_count"] and
                0 <= page["swap_type"] <= 255 and 0 < page["generation"] < 1 << 32 and
                all(0 < page[field] < 1 << 64 for field in ("slot", "area_epoch", "store")) and
                0 < page["readbacks"] <= MAX_OPERATIONS, "expected_page_identity")
        digest = page["page_sha256"]
        require(type(digest) is str and re.fullmatch("[0-9a-f]{64}", digest) is not None and
                digest != "0" * 64, "expected_page_digest")
        identity = legacy.key(page)
        logical_generation = (page["logical"], page["generation"])
        incarnation = tuple(page[field] for field in ("swap_type", "slot", "area_epoch", "store"))
        require(identity not in commitments and logical_generation not in logical_generations and
                incarnation not in incarnations, "duplicate_expected_page")
        commitments[identity] = (bytes.fromhex(digest), page["readbacks"])
        logical_generations.add(logical_generation)
        incarnations.add(incarnation)
        operations += page["readbacks"]
        require(operations <= MAX_OPERATIONS, "expected_operation_bound")
    # Hash only a fully shape-checked, bounded canonical object. The caller must
    # obtain expected_digest separately, never recompute it from observed claims.
    require(legacy.scope_digest(envelope).hex() == expected_digest, "expected_envelope_commitment")
    return commitments


def validate_bound(raw, scope, expected_source, envelope, expected_digest):
    """Offline digest binding only; no native capture, byte or build attestation.

    All state is per invocation. Scope and envelope are caller-owned, immutable
    inputs for the duration of this synchronous validation. A valid envelope
    cannot establish independently collected provenance or prevent total replay.
    """
    legacy.check_scope(scope)
    commitments = expected_pages(envelope, expected_digest, scope)
    prior = validate_current(raw, scope, expected_source)
    if prior["status"] != SUCCESS:
        return prior  # Retain the actual first legacy failure, never upgrade it.
    captured = {}
    published = set()
    read_pins = {}
    readbacks = {identity: 0 for identity in commitments}
    completed_reads = set()
    capture_identities = set()
    require = legacy.require
    for index in range(prior["records"]):
        row = dict(zip(legacy.FIELDS, legacy.RECORD.unpack_from(
            raw, legacy.HEADER.size + index * legacy.RECORD.size)))
        name = legacy.EVENTS[row["event"] - 1]
        operation = row["operation"]
        try:
            require(name not in ("capture_drop", "gc_begin", "gc_end", "fallback", "discard", "quarantine"),
                    "unsupported_bound_route")
            if name == "accept":
                require(row["operation_kind"] in (1, 2), "unsupported_bound_route")
            elif name == "capture":
                identity = legacy.key(row)
                require(identity in commitments and identity not in capture_identities,
                        "unexpected_capture_identity")
                require(row["page_sha256"] == commitments[identity][0], "capture_expected_digest")
                captured[operation] = identity
                capture_identities.add(identity)
            elif name == "publish":
                identity = captured.get(operation)
                require(identity is not None and identity not in published and row["tag"] == 90 and
                        row["new_generation"] == identity[-1], "unexpected_publication")
                require(row["page_sha256"] == commitments[identity][0], "publication_expected_digest")
                published.add(identity)
            elif name == "pin":
                identity = legacy.key(row)
                require(identity in published and operation not in read_pins, "unexpected_read_identity")
                read_pins[operation] = (identity, row["pin"])
            elif name == "oracle":
                pin = read_pins.get(operation)
                require(pin is not None and pin[1] == row["pin"] and operation not in completed_reads,
                        "unexpected_readback")
                identity = pin[0]
                require(row["page_sha256"] == row["observed_sha256"] == commitments[identity][0],
                        "readback_expected_digest")
                readbacks[identity] += 1
                require(readbacks[identity] <= commitments[identity][1], "unexpected_readback_count")
                completed_reads.add(operation)
            elif name == "cleanup":
                require(row["quarantines"] == 0, "bound_cleanup_debt")
        except legacy.Invalid as error:
            error.event_id = index + 1
            raise
    require(published == capture_identities == commitments.keys() and
            len(completed_reads) == len(read_pins) and
            all(readbacks[identity] == expected[1] for identity, expected in commitments.items()),
            "expected_page_coverage")
    return dict(prior, expected_envelope_checked=True,
                expected_page_commitments=len(commitments), expected_readbacks=len(completed_reads))


def read_envelope(path):
    # Refuse non-regular paths before open; the caller owns the private input
    # directory. Recheck identity/type/size after open, and bound the read.
    expected = os.lstat(path)
    legacy.require(stat.S_ISREG(expected.st_mode) and 0 < expected.st_size <= MAX_ENVELOPE_BYTES,
                   "expected_envelope_file")
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW), "rb") as stream:
        info = os.fstat(stream.fileno())
        legacy.require(stat.S_ISREG(info.st_mode) and
                       (info.st_dev, info.st_ino, info.st_size) ==
                       (expected.st_dev, expected.st_ino, expected.st_size),
                       "expected_envelope_file")
        data = stream.read(MAX_ENVELOPE_BYTES + 1)
        legacy.require(len(data) == info.st_size, "expected_envelope_file")
    return json.loads(data, object_pairs_hook=legacy.unique_object)


def main():
    try:
        legacy.require((len(sys.argv) == 3 or
                        (len(sys.argv) == 6 and sys.argv[3] == "--expected-envelope")) and
                       len(sys.argv[2]) <= 4096,
                       "current_scope_argument")
        scope = json.loads(sys.argv[2], object_pairs_hook=legacy.unique_object)
        raw = sys.stdin.buffer.read(legacy.MAX_BYTES + 1)
        if len(sys.argv) == 3:
            result = validate_current(raw, scope, sys.argv[1])
        else:
            result = validate_bound(raw, scope, sys.argv[1], read_envelope(sys.argv[4]), sys.argv[5])
    except legacy.Invalid as error:
        result = dict(status="BLOCKED", reason=str(error),
                      event_id=getattr(error, "event_id", None), **legacy.GATES)
    except (ValueError, TypeError, KeyError, RecursionError, OSError, struct.error):
        result = dict(status="BLOCKED", reason="invalid_input", **legacy.GATES)
    print(json.dumps(result, sort_keys=True))
    return 0 if result["status"] == "CONSISTENT_RECORDER_OBSERVATIONS_ONLY" else 2


if __name__ == "__main__":
    raise SystemExit(main())
