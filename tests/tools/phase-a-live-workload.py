#!/usr/bin/env python3
"""Owner-local live ordinary workload binding; rootless preparation only.

The synchronous observer is trusted, cooperative code, not a sandbox. One
exclusive owner, no concurrent callers, reentry, external commands, mapping
access or native observation. Python private fields are not security barriers.
The callback receives only an expiring metadata handle; no fd, mmap, view or
callback result escapes through this API. Tokens are not native identities.
"""
from collections import namedtuple
from contextlib import contextmanager
import hashlib
import importlib.util
import os
from pathlib import Path
import re
import secrets
import stat
import tempfile

SPEC = importlib.util.spec_from_file_location(
    "workload_plan", Path(__file__).resolve().with_name("phase-a-workload-plan.py"))
producer = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(producer)
pressure = producer.pressure
PAGE_BYTES = producer.PAGE_BYTES
MAPPING_NAME = "workload-mapping-plan.json"
MAX_MAPPING_BYTES = 8192
BACKINGS = ("anonymous", "file-backed-tmpfs")
Binding = namedtuple("Binding", "logical object_token offset backing")
require = producer.require
canonical = producer.canonical


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def token_valid(token):
    return (type(token) is str and re.fullmatch(r"[0-9a-f]{32}", token) is not None
            and token != "0" * 32)


def mapping_plan(commitment, tokens):
    """Build independent logical/object/offset metadata, before mapping."""
    require(len(tokens) == 2 and all(token_valid(token) for token in tokens) and
            tokens[0] != tokens[1], "object_tokens")
    count = len(commitment["plan"]["pages"]) // 2
    require(2 <= count <= 8 and len(commitment["plan"]["pages"]) == 2 * count,
            "mapping_bounds")
    plan = dict(schema="swapz-live-mapping-plan", version=1,
                scope=dict(commitment["scope"]),
                objects=[dict(backing=backing, object_token=token)
                         for backing, token in zip(BACKINGS, tokens)],
                pages=[dict(logical=cohort * count + index + 1,
                            object_token=tokens[cohort], offset=index * PAGE_BYTES,
                            backing=BACKINGS[cohort])
                       for cohort in range(2) for index in range(count)])
    return dict(mapping_plan=plan, mapping_sha256=digest(plan))


def validate_mapping_plan(envelope, commitment):
    """Structural validation against the trusted v2 commitment, not a witness."""
    require(type(envelope) is dict and envelope.keys() == {"mapping_plan", "mapping_sha256"},
            "mapping_envelope")
    plan = envelope["mapping_plan"]
    require(type(plan) is dict and type(plan.get("objects")) is list and
            len(plan["objects"]) == 2 and all(type(obj) is dict and
            obj.keys() == {"backing", "object_token"} for obj in plan["objects"]),
            "mapping_objects")
    expected = mapping_plan(commitment, [obj["object_token"] for obj in plan["objects"]])
    # Canonical equality rejects bool/int aliases, extras, swapped offsets,
    # duplicate rows, wrong scope, mismatched digest and noncanonical ordering.
    require(canonical(envelope) == canonical(expected), "mapping_plan_mismatch")
    return tuple(Binding(**row) for row in plan["pages"])


@contextmanager
def retained_artifacts(directory, artifacts):
    """Exclusive private files; retain on success, remove only owned inodes on failure.

    Retention here is same-process file readback, not a media durability claim.
    No explicit flush or extra lower-device operation is requested.
    """
    records = []
    first_error = None
    try:
        for name, encoded, limit in artifacts:
            require(len(encoded) <= limit, "artifact_size")
            require(producer.private_dir(os.fstat(directory)), "private_directory_required")
            fd = os.open(name, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                         0o600, dir_fd=directory)
            record = [name, fd, None, encoded]
            records.append(record)
            record[2] = producer.identity(os.fstat(fd))
            os.fchmod(fd, 0o600)
            require(producer.private_regular(os.fstat(fd)), "private_artifact_required")
            offset = 0
            while offset < len(encoded):
                written = os.write(fd, memoryview(encoded)[offset:])
                require(written > 0, "artifact_write")
                offset += written

        def verify():
            require(producer.private_dir(os.fstat(directory)), "private_directory_required")
            for name, fd, identity, encoded in records:
                info = os.fstat(fd)
                named = os.stat(name, dir_fd=directory, follow_symlinks=False)
                require(producer.private_regular(info) and producer.private_regular(named) and
                        producer.identity(info) == identity == producer.identity(named) and
                        os.pread(fd, len(encoded) + 1, 0) == encoded, "artifact_changed")

        verify()
        yield verify
        verify()
    except BaseException as error:
        first_error = error
        raise
    finally:
        # Close each descriptor exactly once, even if another close fails.
        for record in reversed(records):
            name, fd, identity, _ = record
            try:
                os.close(fd)
            except OSError as error:
                if first_error is None:
                    first_error = producer.PlanError("artifact_close_failed")
                else:
                    first_error.add_note("artifact_close_failed")
        if first_error is not None:
            for name, _, identity, _ in reversed(records):
                try:
                    named = os.stat(name, dir_fd=directory, follow_symlinks=False)
                    require(identity is not None and producer.identity(named) == identity,
                            "artifact_replaced")
                    os.unlink(name, dir_fd=directory)
                except (OSError, producer.PlanError):
                    first_error.add_note("artifact_cleanup_failed")
            # On a successful body with a failed close, fail rather than return.
            raise first_error


@contextmanager
def owned_backing():
    """Preserve callback/verification failure if closing the owner fd fails."""
    backing = tempfile.TemporaryFile(dir="/dev/shm")
    first_error = None
    try:
        yield backing
    except BaseException as error:
        first_error = error
        raise
    finally:
        try:
            backing.close()
        except OSError:
            if first_error is None:
                raise producer.PlanError("backing_close_failed") from None
            first_error.add_note("backing_close_failed")
        else:
            if not backing.closed:
                if first_error is None:
                    raise producer.PlanError("backing_close_failed")
                first_error.add_note("backing_close_failed")


class LiveHandle:
    """Private metadata only; valid exclusively within the single callback."""
    __slots__ = ("__bindings", "__nonce", "__digest", "__check", "__commitment_digest")

    def __init__(self, bindings, nonce, mapping_digest, check, commitment_digest):
        self.__bindings = bindings
        self.__nonce = nonce
        self.__digest = mapping_digest
        self.__check = check
        self.__commitment_digest = commitment_digest

    def _expire(self):
        self.__check = None

    def _require_active(self):
        require(self.__check is not None, "observation_closed")
        self.__check()

    @property
    def bindings(self):
        self._require_active()
        return self.__bindings

    @property
    def run_nonce(self):
        self._require_active()
        return self.__nonce

    @property
    def mapping_sha256(self):
        self._require_active()
        return self.__digest

    def _validate_commitment(self, commitment):
        self._require_active()
        require(digest(commitment) == self.__commitment_digest, "mixed_plan_scope")

    def validate(self, binding, run_nonce, mapping_sha256):
        self._require_active()
        require(type(run_nonce) is str and run_nonce == self.__nonce and
                type(mapping_sha256) is str and mapping_sha256 == self.__digest,
                "binding_scope")
        require(type(binding) is Binding and type(binding.logical) is int and
                1 <= binding.logical <= len(self.__bindings) and
                type(binding.offset) is int and type(binding.object_token) is str and
                type(binding.backing) is str and binding == self.__bindings[binding.logical - 1],
                "binding_mismatch")
        return True


# Private diagnostic outcome ledger. The mapping owner and independent folio
# association owner must be trusted, live and exclusive; this does not attest
# native folio provenance. Never derive an association from capture bytes or
# from a swap slot. Existing native lower/allocator receipts remain absent.
Association = namedtuple("Association", "binding folio slot store cookie generation")
OUTCOMES = ("selected-stored-eviction", "rejected-direct-ordinary", "hot-not-selected",
            "excluded", "error-unknown")


class MixedOutcomeLedger:
    """One exclusive, cooperative owner; no native authority or public path.

    Register independent mapping/folio associations before classifying pages.
    Seal exact all-page outcomes and selected subset before projecting facts.
    Missing or inconsistent evidence cannot promote the unchanged gates.
    """
    def __init__(self, handle, commitment):
        handle._require_active()
        require(type(commitment) is dict and commitment.keys() == {"plan", "scope"},
                "mixed_commitment_shape")
        handle._validate_commitment(commitment)
        plan, scope = commitment["plan"], commitment["scope"]
        require(scope["run_nonce"] == handle.run_nonce and digest(plan) == scope["workload_sha256"],
                "mixed_plan_scope")
        require(len(plan["pages"]) == len(handle.bindings) and
                all(type(row["logical"]) is int and row["logical"] == binding.logical
                    for row, binding in zip(plan["pages"], handle.bindings, strict=True)),
                "mixed_plan_coverage")
        self._handle = handle
        self._scope = dict(scope)
        self._pages = tuple(row["expected_page"] for row in plan["pages"])
        self._associations = {}
        self._outcomes = {}
        self._sealed = None
        self._failed = False

    def _open(self):
        self._handle._require_active()
        require(not self._failed and self._sealed is None, "mixed_closed")

    def associate(self, association):
        """Receipt supplied by the independent association owner, not capture.

        Folio token is a run-local owner token, never a pointer. Excluded or
        unknown pages may lack a folio; every page retains its mapping key.
        """
        self._open()
        try:
            require(not self._outcomes and type(association) is Association, "mixed_association_order")
            binding = association.binding
            self._handle.validate(binding, self._handle.run_nonce, self._handle.mapping_sha256)
            require(binding.logical not in self._associations, "mixed_duplicate_association")
            for field in ("folio", "slot", "store", "cookie", "generation"):
                value = getattr(association, field)
                limit = (1 << 32) - 1 if field == "generation" else producer.U64
                require(value is None or producer.integer(value, 1, limit), "mixed_association_token")
                if value is not None and field != "generation":
                    require(all(getattr(old, field) != value for old in self._associations.values()),
                            "mixed_duplicate_token")
            if association.store is not None:
                require(all(value not in (old.store, old.cookie)
                            for old in self._associations.values()
                            for value in (association.store, association.cookie)), "mixed_duplicate_token")
            require((association.store is None) == (association.cookie is None) ==
                    (association.generation is None) and
                    (association.store is None or (association.slot is not None and
                                                    association.store != association.cookie)),
                    "mixed_store_identity")
            self._associations[binding.logical] = association
        except BaseException:
            self._failed = True
            raise

    def outcome(self, binding, folio, outcome):
        self._open()
        try:
            require(len(self._associations) == len(self._pages), "mixed_association_coverage")
            self._handle.validate(binding, self._handle.run_nonce, self._handle.mapping_sha256)
            association = self._associations[binding.logical]
            require(type(folio) is type(association.folio) and folio == association.folio,
                    "mixed_folio_binding")
            require(type(outcome) is str and outcome in OUTCOMES and
                    binding.logical not in self._outcomes, "mixed_outcome")
            if outcome == OUTCOMES[0]:
                require(folio is not None and association.slot is not None and
                        association.store is not None, "mixed_selected_identity")
            elif outcome == OUTCOMES[1]:
                require(folio is not None and association.slot is not None and
                        association.store is None, "mixed_direct_identity")
            elif outcome == OUTCOMES[2]:
                require(folio is not None, "mixed_hot_identity")
            self._outcomes[binding.logical] = outcome
        except BaseException:
            self._failed = True
            raise

    def commit(self):
        """Return immutable bytes; caller retains them independently before projection."""
        self._open()
        try:
            require(len(self._outcomes) == len(self._pages), "mixed_outcome_coverage")
            rows = []
            for logical in range(1, len(self._pages) + 1):
                association = self._associations[logical]
                row = association._asdict()
                row["binding"] = association.binding._asdict()
                row["outcome"] = self._outcomes[logical]
                rows.append(row)
            selected = [logical for logical in range(1, len(self._pages) + 1)
                        if self._outcomes[logical] == OUTCOMES[0]]
            self._sealed = canonical(dict(schema="swapz-mixed-outcome-commitment", version=1,
                                          scope=self._scope, mapping_sha256=self._handle.mapping_sha256,
                                          rows=rows, selected=selected))
            return self._sealed
        except BaseException:
            self._failed = True
            raise

    def project(self, retained_commitment, records):
        """Match existing R120 facts only; never synthesize STORED/SELECTED.

        Projection is single use and may run after the live handle expires.
        The trusted owner must independently retain the returned commit bytes
        before obtaining records, and provide only a joined, private snapshot.
        No lower completion, retirement or allocator credit is inferred.
        """
        require(not self._failed, "mixed_not_committed")
        self._failed = True  # One projection attempt, including failures.
        require(self._sealed is not None, "mixed_not_committed")
        require(type(retained_commitment) is bytes and retained_commitment == self._sealed,
                "mixed_commitment_changed")
        require(type(records) is list and len(records) <= 274, "mixed_fact_bounds")
        by_slot = {association.slot: logical for logical, association in self._associations.items()
                   if association.slot is not None}
        stages = {logical: [] for logical in self._associations}
        writes = {}
        operations = {token for association in self._associations.values()
                      for token in (association.store, association.cookie) if token is not None}
        fields = {"area_epoch", "target", "swap_type", "slot", "store", "cookie", "generation",
                  "operation", "map_generation", "stage", "status", "logical_bytes", "sequence",
                  "page_length", "page"}
        for ordinal, row in enumerate(records, 1):
            require(type(row) is dict and row.keys() == fields, "mixed_fact_shape")
            require(all(type(row[key]) is type(self._scope[key]) and row[key] == self._scope[key]
                        for key in ("area_epoch", "target", "swap_type")) and
                    producer.integer(row["sequence"], ordinal, ordinal) and
                    producer.integer(row["status"], 0, 0) and
                    producer.integer(row["logical_bytes"], PAGE_BYTES, PAGE_BYTES) and
                    producer.integer(row["slot"], 1, producer.U64) and row["slot"] in by_slot and
                    producer.integer(row["stage"], 1, 5), "mixed_fact_identity")
            logical = by_slot[row["slot"]]
            association, outcome = self._associations[logical], self._outcomes[logical]
            stage = row["stage"]
            allowed = (1, 2, 3, 4, 5) if outcome == OUTCOMES[0] else (
                (3, 4, 5) if outcome == OUTCOMES[1] else ((1,) if outcome == OUTCOMES[2] else ()))
            seen = stages[logical]
            require(len(seen) < len(allowed) and stage == allowed[len(seen)], "mixed_fact_order")
            if stage <= 2:
                require(association.store is not None and
                        all(type(row[key]) is int and row[key] == getattr(association, key)
                            for key in ("store", "cookie", "generation")) and
                        all(producer.integer(row[key], 0, 0) for key in ("operation", "map_generation")),
                        "mixed_fact_store")
            else:
                require(all(producer.integer(row[key], 0, 0) for key in ("store", "cookie", "generation")) and
                        all(producer.integer(row[key], 1, producer.U64) for key in ("operation", "map_generation")),
                        "mixed_fact_operation")
                operation = row["operation"]
                if stage == 4:
                    require(writes.get(logical) == (operation, row["map_generation"]), "mixed_write_binding")
                else:
                    require(operation not in operations, "mixed_duplicate_operation")
                    operations.add(operation)
                    if stage == 3:
                        writes[logical] = (operation, row["map_generation"])
                    else:
                        require(writes[logical][1] == row["map_generation"], "mixed_read_generation")
            if stage == 5:
                require(producer.integer(row["page_length"], PAGE_BYTES, PAGE_BYTES) and
                        type(row["page"]) is str and row["page"] == self._pages[logical - 1], "mixed_readback")
            else:
                require(producer.integer(row["page_length"], 0, 0) and type(row["page"]) is str and row["page"] == "", "mixed_fact_payload")
            seen.append(stage)
        for logical, outcome in self._outcomes.items():
            if outcome in OUTCOMES[:2]:
                require(stages[logical] == ([1, 2, 3, 4, 5] if outcome == OUTCOMES[0] else [3, 4, 5]),
                        "mixed_fact_coverage")
        outcomes = tuple(self._outcomes.values())
        return dict(status="MIXED_DIAGNOSTIC_ONLY",
                    outcome_counts={outcome: outcomes.count(outcome) for outcome in OUTCOMES},
                    fact_records=len(records), lower="UNKNOWN",
                    source_retirement="UNKNOWN", allocator_release="UNKNOWN", native_owner="UNKNOWN",
                    native_rejection="UNKNOWN",
                    persistence="UNPROVEN", **producer.GATES)


def run_live_workload(private_directory, request, observe):
    """Run one bounded synchronous mock observation; return redacted counts only.

    The owner must not mutate/rename the private directory or inspect/mutate
    helper state during the callback. No concurrency or native/pressure actions.
    A callback exception remains the first error; verification and cleanup are
    attempted afterwards. Any failure removes only artifacts created by us.
    """
    require(os.geteuid() != 0, "unprivileged_required")
    require(callable(observe), "observer_required")
    producer.validate_request(request)
    request = dict(request, scope=dict(request["scope"]))
    commitment = producer.build_commitment(request)
    envelope = mapping_plan(commitment, (secrets.token_hex(16), secrets.token_hex(16)))
    bindings = validate_mapping_plan(envelope, commitment)
    count, hot = request["page_count"], request["hot_page_count"]
    length = count * PAGE_BYTES
    artifacts = ((producer.ARTIFACT_NAME, canonical(commitment) + b"\n", producer.MAX_ARTIFACT_BYTES),
                 (MAPPING_NAME, canonical(envelope) + b"\n", MAX_MAPPING_BYTES))
    with producer.open_private_directory(private_directory) as directory:
        with retained_artifacts(directory, artifacts) as verify_artifacts:
            with owned_backing() as backing:
                fd = backing.fileno()
                pressure._require_private_tmpfs(fd)
                backing_identity = producer.identity(os.fstat(fd))
                with pressure.prepare_matched_cold_workload(page_count=count, hot_page_count=hot,
                                                           seed=request["seed"], tmpfs_fd=fd) as work:
                    # Frozen helper's private map references are intentionally
                    # pinned for owner-local object identity, not raw addresses.
                    anonymous, shmem = work._anonymous, work._shmem

                    def check_live():
                        info = os.fstat(fd)
                        require(work._usable and anonymous is not shmem and
                                work._anonymous is anonymous and work._shmem is shmem and
                                not anonymous.closed and not shmem.closed and
                                len(anonymous) == len(shmem) == length and
                                work.backing_kind == BACKINGS[1] and
                                work.logical_bytes_per_mapping == length and
                                work.hot_pages == range(hot) and work.cold_pages == range(hot, count),
                                "mapping_not_live")
                        require(producer.identity(info) == backing_identity and
                                stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid() and
                                stat.S_IMODE(info.st_mode) == 0o600 and info.st_nlink == 0 and
                                info.st_size == length, "backing_changed")

                    def verify_pages(indices):
                        for index in indices:
                            offset = index * PAGE_BYTES
                            for cohort, mapping in enumerate((anonymous, shmem)):
                                expected = bytes.fromhex(commitment["plan"]["pages"][cohort * count + index]["expected_page"])
                                require(mapping[offset:offset + PAGE_BYTES] == expected,
                                        "committed_page_mismatch")

                    check_live()
                    for _ in range(request["touch_count"]):
                        work.touch_hot()
                    verify_pages(range(hot))  # No cold read before observation.
                    verify_artifacts()
                    handle = LiveHandle(bindings, commitment["scope"]["run_nonce"],
                                        envelope["mapping_sha256"], check_live, digest(commitment))
                    first_error = None
                    try:
                        observe(handle)  # Ignore the result; no mapping or fd is exported.
                    except BaseException as error:
                        first_error = error
                        raise
                    finally:
                        handle._expire()  # End observation BEFORE reading cold pages.
                        try:
                            check_live()
                            work.verify()
                            verify_pages(range(count))
                        except BaseException:
                            if first_error is None:
                                raise
                            first_error.add_note("final_verification_failed")
                require(anonymous.closed and shmem.closed and os.fstat(fd).st_size == 0 and
                        producer.identity(os.fstat(fd)) == backing_identity, "mapping_cleanup")
            require(backing.closed, "backing_close")
    return dict(status="ROOTLESS_LIVE_PREPARATION_ONLY", pages=2 * count, cohorts=2,
                hot_touches=request["touch_count"], callbacks=1, byte_exact=True,
                precommit_retained=True, mapping_cleanup=True, **producer.GATES)
